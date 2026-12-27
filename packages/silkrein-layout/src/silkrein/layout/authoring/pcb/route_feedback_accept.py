"""The accept gate for router-in-the-loop placement repair (SR-1452).

A router-in-the-loop repair that keeps a round on ``(failures, router iterations)``
alone knows nothing about a datasheet recipe. Measured 2026-09-06 on bq25622: that key
closed the last net (SDA) by moving L1 8 mm, and our rule grade fell 1.000 → 0.968
(``path_short`` SYS↔VBUS 14.7 → 20.5 mm). :mod:`route_feedback_quench` asks this gate
after each round's route (:func:`judge`); as a command it grades one round by hand:
``CMD <placed> <routed> <route.json>`` prints one line ``SCORE=<float>`` (lower is
better), and a non-zero exit, or no SCORE line, **rejects** the round.

Verdict, in order (a REJECT is an exit code, a ranking is the SCORE):

1. **DRC in place** on the routed board, against the ORIGINAL project rules
   (``--rules-from``), after a zone refill — never the loop's staged copy,
   which the router may have written down (SR-1108/SR-1455). ``floor`` =
   unconnected + ERROR violations. A floor above the baseline REJECTS.
2. **The placement's own errors** (:func:`placement_errors`), of every kind DRC has: between
   parts, or between a part and an edge, a rule area or copper that was on the board before the
   route. The router did not make them and cannot repair them. They are counted by kind and
   by who is in them. A part with more of a kind against the same neighbour than on the best
   board so far (``--best-placement-errors``) REJECTS, whatever the round closes and whatever
   else it repairs: the floor alone would let two closed nets pay for a short.
   The loop asks the same of the placement BEFORE it routes it (:func:`placed_census`,
   :func:`at_fault`): there KiCad sees the parts alone, a pad in a pour included, and a DRC
   takes less than a second. Only a board from that check is routed and comes here.
3. **The recipe grade** (:func:`authoring.recipes.considerations_report.grade_considerations`, the
   body of the ``grade_layout_considerations`` tool)
   on the placed board. A ``placement_mean`` below the baseline minus
   ``--grade-tolerance`` REJECTS — the E3 regression is exactly this.
4. Otherwise ``SCORE = floor + 1e-9 · router_iterations`` (from the
   route.json when present): fewer open nets / errors first, cheaper route as
   the tie-break — the M5 key with the grade as a hard constraint rather than
   a weighted term (no measured exchange rate exists between them).

Runs as ``python -m silkrein.layout.authoring.pcb.route_feedback_accept …``.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import re
import sys
from collections import Counter
from collections.abc import Collection
from pathlib import Path
from typing import Any

REJECT_FLOOR = 3
REJECT_GRADE = 4
REJECT_ERROR = 5
REJECT_PLACEMENT = 6

#: What a kind may take the place of. KiCad reports two pads that touch as a short and not as
#: a clearance error too, so a part that comes out of a short but not yet far enough makes a
#: ``clearance`` error out of a ``shorting_items`` one. Of 129 rounds that the saved loop runs
#: of #908 had kept, this lets 8 repairs pass that a count of each kind alone would refuse.
_LESSER = {"clearance": ("shorting_items",)}
_EDGE = " on Edge.Cuts"
# What DRC quotes in an item's words: a net's name, a text on the board.
_QUOTED = re.compile(r"\[.*?\]|'.*?'", re.DOTALL)
# The words for a text that a part carries, which end in the text itself: "Value field of R1 (10k)".
_TEXT_OF = re.compile(r"^(?!Reference )(?:.* field|Footprint text) of ")
_AND = " / "
#: kicad-cli (10.0.9) lists no more errors of a kind than this, and not the same ones each run.
_LISTED = 199
#: Stands for the parts in the errors of a kind whose list was cut off there.
_ANY = "any parts"

#: Errors by kind and by who is in them: ``{"clearance": {"R1 / U1": 2}}``.
Errors = dict[str, dict[str, int]]


def census(routed: Path, rules_from: Path, cli=None) -> dict:
    """``{unconnected, open_nets, drc_errors, drc_kinds, placement_errors, floor}`` for
    ``routed`` graded in place against ``rules_from``'s project, refilled first when it has
    zones. ``open_nets``: the nets of the unconnected items, as DRC prints them."""
    from silkrein.core.cli import KiCadCli
    from silkrein.core.keepout_zone_flags import open_now, reopen_areas, shut_areas
    from silkrein.core.run_report import require_report
    from silkrein.route.explain_board import nets_of
    cli = cli or KiCadCli()
    with contextlib.suppress(Exception):               # a refill that cannot run is not a verdict
        if "(zone" in routed.read_text(errors="replace"):
            cli.refill_zones(routed, rules_from=rules_from)
    # a board that was shut for the router is graded as the original stands
    opened = reopen_areas(routed, open_now(rules_from))
    rep = require_report(cli.drc(routed, report_path=routed.with_suffix(".accept.drc.json"),
                                 schematic_parity=False, rules_from=rules_from))
    if opened:
        shut_areas(routed, rules_from)
    unc = rep.get("unconnected_items", []) or []
    errs = [v for v in rep.get("violations", []) if v.get("severity") == "error"]
    kinds: dict[str, int] = {}
    for v in errs:
        kinds[str(v.get("type"))] = kinds.get(str(v.get("type")), 0) + 1
    return {"unconnected": len(unc), "open_nets": sorted({n for v in unc for n in nets_of(v, {})}),
            "drc_errors": len(errs), "drc_kinds": kinds,
            "placement_errors": placement_errors(rep.get("violations", []), rules_from),
            "floor": len(unc) + len(errs)}


def _part_of(words: str) -> str | None:
    """The reference of the part that the item DRC words so is, or belongs to; ``None`` for
    an item of the board itself. A reference may hold spaces ("Pad 1 [A] of TP 1 on F.Cu")."""
    if text := _TEXT_OF.match(words):
        return words[text.end():].partition(" (")[0]
    head, sep, ref = words.partition("Footprint ")
    if sep and not head:
        return ref
    at = _QUOTED.sub(lambda m: "_" * len(m[0]), words).find(" of ")
    if at < 0:
        return None
    rest = words[at + len(" of "):]
    return rest.rpartition(" on ")[0] if " on " in rest else rest


def _who(error: dict) -> str:
    """The parts in ``error`` by their references, anything else by DRC's words for it up to
    the first comma (a track's length changes as it is cut up), the board's edge as one."""
    names = set()
    for item in error.get("items") or []:
        words = str(item.get("description", ""))
        ref = _part_of(words)
        if ref is None:
            ref = "the board's edge" if words.endswith(_EDGE) else words.partition(", ")[0]
        names.add(ref)
    return _AND.join(sorted(names))


def placement_errors(violations: list[dict], board: Path, *, routed: bool = True) -> Errors:
    """The errors among DRC's ``violations`` that the placement alone makes, counted by kind and
    by who is in them: a part, or anything a part carries, is in it, and nothing that the router
    laid. No kind is left out. One that a move cannot change (a ring too thin, a courtyard that
    does not close) is there as often before a move as after it.

    ``board`` is the board before the route: copper whose uuid it holds was there already.
    ``routed=False``: they are of ``board`` itself, where the router has laid nothing. On
    a routed board a zone counts as the router's: its fill goes round the new tracks, and a
    pad's thermal spokes with it.

    Two items at odds in one way count once: DRC names some pairs once or twice at random.
    Of a kind that DRC did not list to the end, it is chance who is on the list and what of it
    is the placement's: its row is the length of the list, under :data:`_ANY`."""
    before = board.read_text(errors="replace") if routed and board.is_file() else ""

    def laid(item: dict) -> bool:
        words, uuid = str(item.get("description", "")), str(item.get("uuid", ""))
        return not (_part_of(words) is not None or words.endswith(_EDGE)
                    or (not words.startswith("Zone") and uuid and uuid in before))
    out: Errors = {}
    seen: set[tuple] = set()
    listed = Counter(str(v.get("type")) for v in violations)
    for v in violations:
        if v.get("severity", "error") != "error":
            continue
        if listed[str(v.get("type"))] >= _LISTED:
            out[str(v.get("type"))] = {_ANY: listed[str(v.get("type"))]}
            continue
        items = v.get("items") or []
        ids = (v.get("type"), *sorted(str(i.get("uuid") or "") for i in items))
        if len(items) > 1 and all(ids):
            if ids in seen:
                continue
            seen.add(ids)
        if (any(_part_of(str(i.get("description", ""))) is not None for i in items)
                and not (routed and any(map(laid, items)))):
            row = out.setdefault(str(v.get("type")), {})
            row[_who(v)] = row.get(_who(v), 0) + 1
    return out


def more_errors(mine: Errors, best: Errors) -> dict[tuple[str, str], tuple[int, int]]:
    """Where ``mine`` has more than ``best``, ``{(kind, who): (best, mine)}``. Each is held to
    its own count, so that an error that goes away does not pay for a new one of another kind or
    between other parts; only the lesser half of a short may take its place (:data:`_LESSER`).
    A kind that DRC did not list to the end on one of the two is held to its total."""
    out = {}
    for kind in {k for c in (mine, best) for k, row in c.items() if _ANY in row}:
        mine, best = ({**c, kind: {_ANY: sum(c.get(kind, {}).values())}}
                      for c in (mine, best))
    for kind, row in sorted(mine.items()):
        for who, n in sorted(row.items()):
            was, now = (sum(c.get(k, {}).get(who, 0) for k in (kind, *_LESSER.get(kind, ())))
                        for c in (best, mine))
            if now > was:
                out[kind, who] = (best.get(kind, {}).get(who, 0), n)
    return out


def _wording(more: dict[tuple[str, str], tuple[int, int]], most: int = 6) -> str:
    said = [f"{kind} {was} -> {now} ({who})" for (kind, who), (was, now) in more.items()]
    return ", ".join(said[:most]) + (f" and {len(said) - most} more" if said[most:] else "")


# --- the placement before its route -------------------------------------------------------

def placed_census(placed: Path, rules_from: Path, cli=None) -> Errors:
    """KiCad's errors on a board that is placed and not yet routed, its zones filled for the
    check alone, as :func:`placement_errors` counts them."""
    from silkrein.core.cli import KiCadCli
    from silkrein.core.run_report import require_report
    rep = require_report((cli or KiCadCli()).drc(
        placed, report_path=placed.with_suffix(".placed.drc.json"), schematic_parity=False,
        rules_from=rules_from, refill_zones=True))
    return placement_errors(rep.get("violations", []), placed, routed=False)


def at_fault(new: Errors, best: Errors, moved: Collection[str]) -> tuple[set[str], str]:
    """``(refs, why)`` of a placement by the :func:`placed_census` of it and of the best one so
    far: the ``moved`` parts that its new errors name, and what those are. ``why`` is empty
    for a placement that is no worse."""
    more = more_errors(new, best)
    named = [f"{_AND}{who}{_AND}" for _kind, who in more]
    return {ref for ref in moved if any(f"{_AND}{ref}{_AND}" in who for who in named)}, (
        f"KiCad finds more errors on the placed board: {_wording(more)}" if more else "")


def grade(placed: Path, spec: dict, recipe: Any) -> float | None:
    """The recipe's ``placement_mean`` over every bound IC (min across ICs),
    or ``None`` when the recipe binds nothing on this board."""
    from ..recipes.considerations_report import grade_considerations as grade_layout_considerations
    g = grade_layout_considerations(str(placed), spec, recipe)
    means = [x.get("placement_mean") for x in (g.get("grades") or [])
             if isinstance(x.get("placement_mean"), (int, float))]
    return min(means) if means else None


def route_iterations(route_json: Path | None) -> int:
    if not route_json or not route_json.exists():
        return 0
    try:
        data = json.loads(route_json.read_text())
    except (OSError, json.JSONDecodeError):
        return 0
    for key in ("iterations", "total_iterations", "router_iterations"):
        v = data.get(key) if isinstance(data, dict) else None
        if isinstance(v, (int, float)):
            return int(v)
    return 0


def verdict(placed: Path, routed: Path, route_json: Path | None, *, spec: dict, recipe: Any,
            rules_from: Path, baseline_floor: int | None, baseline_mean: float | None,
            grade_tolerance: float, best_placement_errors: Errors | None = None,
            cli=None) -> dict:
    """The gate as data: ``{accept, exit_code, score, floor, mean, why, census}``.
    ``best_placement_errors``: the :func:`placement_errors` of the best board so far."""
    c = census(routed, rules_from, cli=cli)
    out: dict[str, Any] = {"census": c, "floor": c["floor"], "mean": None}
    if baseline_floor is not None and c["floor"] > baseline_floor:
        out.update(accept=False, exit_code=REJECT_FLOOR, score=None,
                   why=f"floor {c['floor']} > baseline {baseline_floor} "
                       f"({c['unconnected']}u + {c['drc_errors']}e: {c['drc_kinds']})")
        return out
    if best_placement_errors is not None and (
            more := more_errors(c.get("placement_errors") or {}, best_placement_errors)):
        out.update(accept=False, exit_code=REJECT_PLACEMENT, score=None,
                   why=f"the placement makes more errors than on the best board so far: "
                       f"{_wording(more)}")
        return out
    mean = grade(placed, spec, recipe)
    out["mean"] = mean
    if (mean is not None and baseline_mean is not None
            and mean < baseline_mean - grade_tolerance):
        out.update(accept=False, exit_code=REJECT_GRADE, score=None,
                   why=(f"placement_mean {mean:.4f} < baseline {baseline_mean:.4f} "
                        f"- tolerance {grade_tolerance}"))
        return out
    out.update(accept=True, exit_code=0, score=score(c["floor"], route_iterations(route_json)),
               why="ok")
    return out


def score(floor: int, iterations: int | None) -> float:
    """What ranks two placements the gate passes; lower is better."""
    return floor + 1e-9 * (iterations or 0)


def refusal(why: str) -> dict:
    """The verdict on a round that gave nothing to grade."""
    return {"accept": False, "exit_code": REJECT_ERROR, "score": None, "why": why,
            "floor": None, "mean": None}


def judge(placed: Path, routed: Path, route_json: Path | None, **kw) -> dict:
    """:func:`verdict`, with a round that cannot be graded refused, not raised."""
    try:
        return verdict(placed, routed, route_json, **kw)
    except Exception as exc:                          # the loop must see a REJECT, not a traceback
        return refusal(f"{type(exc).__name__}: {exc}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("placed", type=Path)
    ap.add_argument("routed", type=Path)
    ap.add_argument("route_json", type=Path, nargs="?")
    ap.add_argument("--spec", type=Path, required=True, help="circuit spec JSON")
    ap.add_argument("--recipe", required=True, help="library name or recipe JSON path")
    ap.add_argument("--rules-from", type=Path, required=True,
                    help="the ORIGINAL board (its .kicad_pro is the ruler)")
    ap.add_argument("--baseline-floor", type=int, default=None)
    ap.add_argument("--baseline-mean", type=float, default=None)
    ap.add_argument("--best-placement-errors", type=json.loads, default=None,
                    help="census.placement_errors of the best board so far, as JSON")
    ap.add_argument("--grade-tolerance", type=float, default=0.005)
    ap.add_argument("--log", type=Path, default=None, help="append the verdict as one JSON line")
    a = ap.parse_args(argv)
    try:
        spec = json.loads(a.spec.read_text())
        recipe: Any = a.recipe
        if a.recipe.endswith(".json") and Path(a.recipe).exists():
            recipe = json.loads(Path(a.recipe).read_text())
        v = judge(a.placed, a.routed, a.route_json, spec=spec, recipe=recipe,
                  rules_from=a.rules_from, baseline_floor=a.baseline_floor,
                  baseline_mean=a.baseline_mean, grade_tolerance=a.grade_tolerance,
                  best_placement_errors=a.best_placement_errors)
    except (OSError, ValueError) as exc:              # an unreadable spec or recipe
        v = refusal(f"{type(exc).__name__}: {exc}")
    v["placed"] = str(a.placed)
    v["routed"] = str(a.routed)
    if a.log:
        with a.log.open("a") as fh:
            fh.write(json.dumps(v, default=str) + "\n")
    brief = {k: v[k] for k in ("accept", "floor", "mean", "why")}
    print(f"ACCEPT_VERDICT: {json.dumps(brief, default=str)}")
    if v["accept"]:
        print(f"SCORE={v['score']}")
    return int(v["exit_code"])


if __name__ == "__main__":
    sys.exit(main())
