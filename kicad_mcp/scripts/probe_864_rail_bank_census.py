"""SR-864 item 2 — trigger census for ``align_rail_banks`` before enrolling it as a
registry lever.

Phase 1 (cheap, every fixture incl. the large tier): does
``derive_rail_bank_alignment`` fire, and which bank groups does it emit?

Phase 2 (routine-tier fixtures where it fires): build the fixture's RECORDED
combo (``tests/goldens/sch_gd_emit/<fx>.combo.json``) with the lever OFF and ON
through ``selection._build_candidate`` — the exact candidate frame the registry
would judge — and report:

* ``scorecard.regularity_metrics`` rail_lines_max / shared_row_frac, OFF vs ON;
* bank rows: distinct snapped cross-axis coordinates among each bank's members
  (1 == the bank ships as one row/column), OFF vs ON vs the HAND sheet;
* the serialized legibility lex (lethal, HARD, SOFT, COSMETIC) OFF vs ON, and
  whether ``_override_holds`` (the default registry guard) accepts ON over OFF.

A fixture is a *positive* bank-pattern fixture when the HAND sheet draws a bank
as one line (bank rows == 1) and the lever moves the machine towards it without a
lethal/HARD regression.

Phase 3 (``--ship``): the two fixtures whose production pick moved once the
lever was enrolled with the narrowed trigger, scored on the SHIPPED frame with
the full diagnose lens. This is where the lever failed (see the design note).

Usage (from kicad_mcp/):
    .venv/bin/python scripts/probe_864_rail_bank_census.py [--jobs 6] [--out f.json]
    .venv/bin/python scripts/probe_864_rail_bank_census.py --triggers-only
    .venv/bin/python scripts/probe_864_rail_bank_census.py --ship
    .venv/bin/python scripts/probe_864_rail_bank_census.py --rehand f.json

Design note: design/sch_gd_864_rail_bank_census_2026-09-27.md
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

CORPUS = ROOT / "tests" / "datasets" / "hand_authored_references"
GOLDENS = ROOT / "tests" / "goldens" / "sch_gd_emit"


def _snap(v: float) -> float:
    return round(v / 1.27) * 1.27


def _bank_lines(positions: dict, refs) -> int | None:
    """Distinct snapped coordinates on the bank's ALIGNMENT axis (fewer-valued
    axis, same convention as ``regularity_metrics``); None if a member is
    missing from ``positions``."""
    if not all(r in positions for r in refs):
        return None
    xs = {_snap(positions[r][0][0]) for r in refs}
    ys = {_snap(positions[r][0][1]) for r in refs}
    return min(len(xs), len(ys))


def single_pin_banks(circuit) -> list:
    """The NARROWED trigger the census proposes (not shipped, see the design
    note). Keeps only the ``derive_rail_bank_alignment`` banks whose every
    non-ground signature net reaches exactly ONE multi-pin part (>2 pads) on
    exactly ONE pad, i.e. a bulk/bypass bank on a single supply pin. Per-pin
    decoupling (the IC has >=2 pads on the rail: mcu_quad, four_sided,
    congestion, ltm4644, tps65263, tps7h4012) and multi-IC rails are excluded;
    the hand keeps those pin-local."""
    from kicad_mcp.authoring.sch.net_roles import is_ground_net
    from kicad_mcp.authoring.sch_gd.layer3_judgment.grouping import (
        derive_rail_bank_alignment,
    )

    pads_of: dict = {}
    for net in circuit.nets:
        for r, p in net.nodes:
            pads_of.setdefault(r, set()).add(str(p))
    out = []
    for grp in derive_rail_bank_alignment(circuit):
        members = set(grp.refs)
        sig = [n for n in circuit.nets if members <= {r for r, _p in n.nodes}]
        rails = [n for n in sig if not is_ground_net(n.name)]
        ok = bool(rails)
        for net in rails:
            on_ic: dict = {}
            for r, p in net.nodes:
                if r not in members and len(pads_of.get(r, ())) > 2:
                    on_ic.setdefault(r, set()).add(str(p))
            if len(on_ic) != 1 or len(next(iter(on_ic.values()))) != 1:
                ok = False
                break
        if ok:
            out.append(list(grp.refs))
    return out


def ship_breakdown(fx: str, combos: dict) -> None:
    """The SHIP-frame check the candidate frame cannot make: the full
    ``corpus_render.diagnose`` lex (the ``registry._diag_lex_final`` lens) of the
    final emit under each named combo, broken down by lethal/HARD kind."""
    import collections
    import tempfile

    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.scorecard import regularity_metrics
    from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose
    from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once

    spec = json.loads((CORPUS / fx / "spec.json").read_text())
    circuit = parse_spec(spec, strict=False)
    for name, combo in combos.items():
        res = cached_run_once(spec, combo)
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "x.kicad_sch"
            serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                              driven_power_nets=getattr(res, "driven_power_nets", None))
            d = diagnose(out, circuit, ink_overlaps=False)
        kinds = collections.defaultdict(collections.Counter)
        for v in d.get("violations", []):
            kinds[v.get("severity", v.get("tier", "?"))][v.get("kind", "?")] += 1
        reg = regularity_metrics(res.positions, circuit.nets)
        print(f"  {fx} {name:14s} diag lex {tuple(d['lex'])} "
              f"rail_lines_max={reg['rail_lines_max']} "
              f"shared_row={reg['shared_row_frac']} "
              f"lethal/hard={ {k: dict(v) for k, v in kinds.items() if k in ('lethal', 'hard')} }",
              flush=True)


# The two fixtures whose production pick moved when align_rail_banks was enrolled
# as registry lever 19 with the single_pin_banks trigger (select_combo, measured
# 2026-09-27 on c079d2de): recorded combo vs the new pick, plus the two
# single-change controls that separate the lever from host_nudge.
SHIP_CASES = {
    "tps59124": {
        "recorded": {"derake_body_ride": True, "port_labels": True},
        "recorded+arb": {"derake_body_ride": True, "port_labels": True,
                         "align_rail_banks": True},
        "new_pick": {"port_labels": True, "align_rail_banks": True,
                     "host_nudge": True},
        "new_pick-arb": {"port_labels": True, "host_nudge": True},
    },
    "series_vref": {
        "recorded": {},
        "new_pick": {"align_rail_banks": True, "connection_aware_orient": True},
        "new_pick-arb": {"connection_aware_orient": True},
    },
}


def trigger(fx: str) -> dict:
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.layer3_judgment.grouping import (
        derive_rail_bank_alignment,
    )
    from kicad_mcp.authoring.sch_gd.verification.golden import fixture_tier

    spec = json.loads((CORPUS / fx / "spec.json").read_text())
    circuit = parse_spec(spec, strict=False)
    groups = derive_rail_bank_alignment(circuit)
    return {
        "fixture": fx,
        "tier": fixture_tier(fx),
        "n_parts": len(spec.get("parts", [])),
        "groups": [list(g.refs) for g in groups],
        "reasons": [g.reason for g in groups],
        "single_pin_banks": single_pin_banks(circuit),
    }


# The hand-drawn reference, in the order the corpus names it: the hand-wired
# sheet where one exists, else the hand placement (final, then WIP).
HAND_NAMES = ("hand_wired.kicad_sch", "good_placement.kicad_sch",
              "good_placement_wip.kicad_sch")


def add_hand(out: dict, circuit=None) -> dict:
    """Fill ``reg_hand`` / ``hand_sheet`` / ``bank_lines[*].hand`` in place."""
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.scorecard import (
        _positions_from_sch,
        regularity_metrics,
    )

    fx = out["fixture"]
    if circuit is None:
        circuit = parse_spec(json.loads((CORPUS / fx / "spec.json").read_text()),
                             strict=False)
    hand, hand_pos, unparsable = None, {}, []
    for n in HAND_NAMES:
        if not (CORPUS / fx / n).exists():
            continue
        try:
            hand_pos = _positions_from_sch(CORPUS / fx / n)
        except Exception:  # noqa: BLE001 — a malformed WIP sheet: try the next
            unparsable.append(n)
            continue
        hand = CORPUS / fx / n
        break
    out["hand_sheet"] = hand.name if hand is not None else None
    out["hand_unparsable"] = unparsable
    out["reg_hand"] = (regularity_metrics(hand_pos, circuit.nets)
                       if hand_pos else None)
    for b in out.get("bank_lines", []):
        b["hand"] = _bank_lines(hand_pos, b["refs"]) if hand_pos else None
    return out


def measure(row: dict) -> dict:
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.scorecard import (
        _positions_from_sch,
        regularity_metrics,
    )
    from kicad_mcp.authoring.sch_gd.selection import (
        _build_candidate,
        _override_holds,
    )

    fx = row["fixture"]
    spec = json.loads((CORPUS / fx / "spec.json").read_text())
    circuit = parse_spec(spec, strict=False)
    combo_p = GOLDENS / f"{fx}.combo.json"
    combo = json.loads(combo_p.read_text())["combo"] if combo_p.exists() else {}
    out = dict(row, combo=combo)
    t0 = time.time()
    off = _build_candidate(spec, circuit, dict(combo))
    on = _build_candidate(spec, circuit, dict(combo, align_rail_banks=True))
    out["seconds"] = round(time.time() - t0, 1)
    if off is None or on is None:
        out["error"] = f"build failed: off={off is None} on={on is None}"
        return out
    out["reg_off"] = regularity_metrics(off[1].positions, circuit.nets)
    out["reg_on"] = regularity_metrics(on[1].positions, circuit.nets)
    out["bank_lines"] = [
        {"refs": g,
         "off": _bank_lines(off[1].positions, g),
         "on": _bank_lines(on[1].positions, g)}
        for g in row["groups"]]
    add_hand(out, circuit)
    out["lex_off"] = list(off[3])
    out["lex_on"] = list(on[3])
    out["vis_off"] = {"xnet": off[4], "overlay": off[5], "crossing": off[6]}
    out["vis_on"] = {"xnet": on[4], "overlay": on[5], "crossing": on[6]}
    out["guard_holds"] = bool(_override_holds(on, off, circuit))
    out["moved"] = off[1].positions != on[1].positions
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--jobs", type=int, default=6)
    ap.add_argument("--out", default="")
    ap.add_argument("--only", nargs="*", default=None)
    ap.add_argument("--rehand", default="",
                    help="re-read the hand sheets for a saved --out JSON (no builds)")
    ap.add_argument("--triggers-only", action="store_true",
                    help="phase 1 only: kwarg grouping vs the narrowed trigger")
    ap.add_argument("--ship", action="store_true",
                    help="ship-frame diag breakdown of the two SHIP_CASES movers")
    args = ap.parse_args()

    if args.ship:
        for fx, combos in SHIP_CASES.items():
            ship_breakdown(fx, combos)
        return 0

    if args.rehand:
        data = json.loads(Path(args.rehand).read_text())
        data["measured"] = [add_hand(m) for m in data["measured"]]
        _print_table(data["measured"])
        Path(args.out or args.rehand).write_text(
            json.dumps(data, indent=1, default=str))
        return 0

    from kicad_mcp.authoring.sch_gd.verification.golden import list_fixtures

    fixtures = args.only or list_fixtures(tier="all")
    rows = [trigger(fx) for fx in fixtures]
    fired = [r for r in rows if r["groups"]]
    print(f"# trigger census: {len(fired)}/{len(rows)} fixtures fire")
    for r in fired:
        print(f"  {r['fixture']:32s} tier={r['tier']:8s} parts={r['n_parts']:3d} "
              f"groups={r['groups']} single_pin={r['single_pin_banks']}")
    narrowed = [r["fixture"] for r in rows if r["single_pin_banks"]]
    print(f"# narrowed (single-pin) trigger: {len(narrowed)} fixtures: {narrowed}")
    if args.triggers_only:
        return 0

    todo = [r for r in fired if r["tier"] != "large"]
    skipped = [r["fixture"] for r in fired if r["tier"] == "large"]
    if skipped:
        print(f"# large tier, not built: {skipped}")
    with ProcessPoolExecutor(max_workers=args.jobs) as ex:
        measured = list(ex.map(measure, todo))

    _print_table(measured)

    if args.out:
        Path(args.out).write_text(json.dumps(
            {"trigger": rows, "measured": measured, "large_skipped": skipped},
            indent=1, default=str))
        print(f"# wrote {args.out}")
    return 0


def _print_table(measured: list) -> None:
    print("\n# fixture | rail_lines_max off/on/hand | shared_row off/on/hand | "
          "bank lines off/on/hand | lex off -> on | guard")
    for m in measured:
        if "error" in m:
            print(f"  {m['fixture']}: {m['error']}")
            continue
        h = m["reg_hand"] or {}
        banks = "; ".join(f"{b['off']}/{b['on']}/{b['hand']}" for b in m["bank_lines"])
        print(f"  {m['fixture']:32s} {m['reg_off']['rail_lines_max']}/"
              f"{m['reg_on']['rail_lines_max']}/{h.get('rail_lines_max')} | "
              f"{m['reg_off']['shared_row_frac']}/{m['reg_on']['shared_row_frac']}/"
              f"{h.get('shared_row_frac')} | {banks} | "
              f"{tuple(m['lex_off'])} -> {tuple(m['lex_on'])} | "
              f"{'HOLDS' if m['guard_holds'] else 'declined'}"
              f"{'' if m['moved'] else ' (no move)'}"
              f"  [hand: {m.get('hand_sheet')}]")


if __name__ == "__main__":
    raise SystemExit(main())
