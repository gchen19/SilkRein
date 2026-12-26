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
2. **The recipe grade** (:func:`authoring.recipes.considerations_report.grade_considerations`, the
   body of the ``grade_layout_considerations`` tool)
   on the placed board. A ``placement_mean`` below the baseline minus
   ``--grade-tolerance`` REJECTS — the E3 regression is exactly this.
3. Otherwise ``SCORE = floor + 1e-9 · router_iterations`` (from the
   route.json when present): fewer open nets / errors first, cheaper route as
   the tie-break — the M5 key with the grade as a hard constraint rather than
   a weighted term (no measured exchange rate exists between them).

Runs as ``python -m silkrein.layout.authoring.pcb.route_feedback_accept …``.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import sys
from pathlib import Path
from typing import Any

REJECT_FLOOR = 3
REJECT_GRADE = 4
REJECT_ERROR = 5


def census(routed: Path, rules_from: Path, cli=None) -> dict:
    """``{unconnected, drc_errors, drc_kinds, floor}`` for ``routed`` graded in
    place against ``rules_from``'s project, refilled first when it has zones."""
    from silkrein.core.cli import KiCadCli
    from silkrein.core.run_report import require_report
    cli = cli or KiCadCli()
    with contextlib.suppress(Exception):               # a refill that cannot run is not a verdict
        if "(zone" in routed.read_text(errors="replace"):
            cli.refill_zones(routed, rules_from=rules_from)
    rep = require_report(cli.drc(routed, report_path=routed.with_suffix(".accept.drc.json"),
                                 schematic_parity=False, rules_from=rules_from))
    unc = rep.get("unconnected_items", []) or []
    errs = [v for v in rep.get("violations", []) if v.get("severity") == "error"]
    kinds: dict[str, int] = {}
    for v in errs:
        kinds[str(v.get("type"))] = kinds.get(str(v.get("type")), 0) + 1
    return {"unconnected": len(unc), "drc_errors": len(errs), "drc_kinds": kinds,
            "floor": len(unc) + len(errs)}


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
            grade_tolerance: float, cli=None) -> dict:
    """The gate as data: ``{accept, exit_code, score, floor, mean, why, census}``."""
    c = census(routed, rules_from, cli=cli)
    out: dict[str, Any] = {"census": c, "floor": c["floor"], "mean": None}
    if baseline_floor is not None and c["floor"] > baseline_floor:
        out.update(accept=False, exit_code=REJECT_FLOOR, score=None,
                   why=f"floor {c['floor']} > baseline {baseline_floor} "
                       f"({c['unconnected']}u + {c['drc_errors']}e: {c['drc_kinds']})")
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
                  baseline_mean=a.baseline_mean, grade_tolerance=a.grade_tolerance)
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
