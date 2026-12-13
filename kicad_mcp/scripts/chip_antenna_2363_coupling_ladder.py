#!/usr/bin/env python
"""SR-2363 — the counterpoise-coupling ladder: the chip-antenna surrogate on
the vendor EVB with ONE coupling knob moved at a time from the ``2270-v1``
record (feed slot past 1.0 mm with the line re-solved, the lateral plane
edge, ground under the block), each candidate a secant calibration of the
block's permittivity with the knobs held, every solve cached and read the
way the SR-2270 / SR-2325 ladders read their rows.

    PYTHONPATH=kicad_mcp python kicad_mcp/scripts/chip_antenna_2363_coupling_ladder.py \\
        --state <dir> --out <ladder.json> [--default-candidates | --candidate …] \\
        [--eps-range 7,200] [--max-solves 2] [--wait-for-gate-train] [--wait-for-window]

A ``--candidate`` is ``<name>:<knob>=<value>[,…]@<eps_r_start>`` (the SR-2325
grammar); ``--default-candidates`` is the pre-registered ladder of
``design/openems_2363_chip_coupling_2026-11-01.md``. **Every candidate must
name ``gcpw_gap_mm``** — absent, the rig falls back to the PACKAGE-RULE slot
(0.263 mm on the 2450AT18), not the record's 1.0 mm, which is how the SR-2325
ladder lost four solves (its A1pkg rows); ``--allow-package-slot`` is the
deliberate override. ``--feed-widths`` prints the per-slot 50 Ω width, its
cap at the pad and the model Z0 of what is drawn (no solve), ``--geometry``
prints each candidate's layout summary (no solve), ``--report`` the tables
from ``--out``.

Box etiquette, the SR-2325 script's: every solve under ``/tmp/silkroute-openems.lock``
(per solve, via :func:`cached_simulate`); ``--wait-for-gate-train`` waits
for ``/tmp/kicad_mcp_gate_train.lock``; ``--wait-for-window`` sleeps through
the nightly solver window AND while a ``nightly-heavy`` run's
``openems-solver`` JOB is queued or running on GitHub (checked per solve).
Nothing is recorded to the calibration sidecar here.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from chip_antenna_2251_match_calibrate import _stamp  # noqa: E402
from chip_antenna_2325_topology_ladder import (  # noqa: E402
    _report,
    _run_candidate,
    parse_candidates,
    wait_for_gate_train,
    wait_for_nightly,
)

ISSUE = 2363
EPS_RECORD = 33.846
#: The pre-registered ladder (design note §2), in run order.
LADDER = ["W1", "W2", "W3", "G1", "P1", "P2"]
_DEFAULTS = {
    "W1": "gcpw_gap_mm=1.0,feed_width_mm=1.6",
    "W2": "gcpw_gap_mm=1.5,feed_width_mm=1.6",
    "W3": "gcpw_gap_mm=2.0,feed_width_mm=1.6",
    "G1": "gcpw_gap_mm=1.0,ground_under_block=1",
    "P1": "gcpw_gap_mm=1.0,ground_side_gap_mm=1.5",
    "P2": "gcpw_gap_mm=1.0,ground_side_gap_mm=6.0",
}


def default_candidates(eps_start: float = EPS_RECORD) -> list:
    return parse_candidates([f"{n}:{_DEFAULTS[n]}@{eps_start:g}" for n in LADDER])


def require_slot(cands: list, *, allow_package_slot: bool) -> list:
    """Refuse a candidate without ``gcpw_gap_mm`` unless told otherwise."""
    missing = [n for n, k, _e in cands if "gcpw_gap_mm" not in k]
    if missing and not allow_package_slot:
        sys.exit(f"candidates {missing} do not name gcpw_gap_mm: absent, the rig uses the "
                 f"PACKAGE-RULE slot (0.263 mm), not the record's 1.0 mm (SR-2325's A1pkg "
                 f"lesson); name it, or pass --allow-package-slot on purpose")
    return cands


def _feed_widths(mpn: str) -> int:
    from kicad_mcp.openems.chip_antenna import evb_geometry
    from kicad_mcp.openems.chip_surrogate_coupling import feed_width_for_slot
    geo = evb_geometry(mpn)
    print("| slot (mm) | 50 Ω width solved | drawn (capped at the pad) | Z0 of the drawn line "
          "| Z0 of the rig rule's width |")
    print("|---|---|---|---|---|")
    for gap in (0.263, 0.3, 0.6, 1.0, 1.5, 2.0):
        r = feed_width_for_slot(mpn, geo, gap)
        print(f"| {gap:g} | {r['solved_mm']:.3f} | {r['width_mm']:.3f}"
              f"{' (capped)' if r['capped'] else ''} | {r['z0_model_ohm']:.1f} Ω | "
              f"{r['rule_width_mm']:.3f} mm → {r['z0_rule_width_ohm']:.1f} Ω |")
    return 0


def _geometry(mpn: str, cands: list) -> int:
    from kicad_mcp.openems.chip_antenna import evb_geometry, resolve_entry, surrogate_layout
    e = resolve_entry(mpn)
    base = {"limb_mm": e.package_mm.width, "limb2_mm": e.package_mm.width, "limb3_mm": 0.0,
            "stub_len_mm": e.package_mm.length}
    for name, knobs, eps0 in cands:
        lay = surrogate_layout(e, evb_geometry(e), {**base, "eps_r_block": eps0, **knobs})
        print(json.dumps({"name": name, "knobs": knobs, "eps_start": eps0,
                          **{k: lay[k] for k in ("feed_width_mm", "feed_width_from",
                                                 "feed_z0_model_ohm", "gcpw_gap_mm",
                                                 "notch_edge_x_mm", "ground_side_gap_mm",
                                                 "ground_under_block", "port_at",
                                                 "feed_unreferenced_mm")},
                          "ground_top": lay["ground_top"], "ground_bottom": lay["ground_bottom"]}))
    return 0


def _resume(out: Path, cands: list, doc: dict) -> dict:
    """Keep the candidates of an earlier run that this run does not redo."""
    if out.exists():
        try:
            doc["candidates"] = [c for c in json.loads(out.read_text()).get("candidates", [])
                                 if c["name"] not in {n for n, _k, _e in cands}]
        except ValueError:
            pass
    return doc


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--mpn", default="2450AT18A0100001E")
    ap.add_argument("--state")
    ap.add_argument("--out")
    ap.add_argument("--candidate", action="append", default=[])
    ap.add_argument("--default-candidates", action="store_true")
    ap.add_argument("--eps-start", type=float, default=EPS_RECORD)
    ap.add_argument("--eps-range", default="7,200")
    ap.add_argument("--max-solves", type=int, default=2)
    ap.add_argument("--end-criteria", type=float, default=1e-4)
    ap.add_argument("--f-tol-pct", type=float, default=1.0)
    ap.add_argument("--matching", default="catalog")
    ap.add_argument("--allow-package-slot", action="store_true")
    ap.add_argument("--wait-for-gate-train", action="store_true")
    ap.add_argument("--wait-for-window", action="store_true")
    ap.add_argument("--feed-widths", action="store_true")
    ap.add_argument("--geometry", action="store_true")
    ap.add_argument("--report", action="store_true")
    args = ap.parse_args()
    if args.feed_widths:
        return _feed_widths(args.mpn)
    if args.report:
        return _report(Path(args.out))
    cands = parse_candidates(args.candidate)
    if args.default_candidates:
        cands = default_candidates(args.eps_start) + cands
    if not cands:
        sys.exit("no --candidate given (or --default-candidates)")
    require_slot(cands, allow_package_slot=args.allow_package_slot)
    if args.geometry:
        return _geometry(args.mpn, cands)
    if not (args.state and args.out):
        sys.exit("--state and --out are required to solve")
    if args.wait_for_gate_train:
        wait_for_gate_train()
    state = Path(args.state)
    state.mkdir(parents=True, exist_ok=True)
    out = Path(args.out)
    eps_range = tuple(float(v) for v in args.eps_range.split(","))
    matching = None if args.matching.lower() in ("none", "off", "") else args.matching
    progress = state / "progress.json"
    log = json.loads(progress.read_text()) if progress.exists() else []
    doc = _resume(out, cands, {
        "issue": ISSUE, "mpn": args.mpn, "started": _stamp(), "eps_range": list(eps_range),
        "max_solves": args.max_solves, "end_criteria": args.end_criteria, "candidates": []})
    t0 = time.time()
    for name, knobs, eps0 in cands:
        wait_for_nightly(args.wait_for_window)
        doc["candidates"].append(_run_candidate(args, state, log, name, knobs, eps0,
                                                eps_range, matching))
        doc["updated"] = _stamp()
        out.write_text(json.dumps(doc, indent=1))
    doc["finished"], doc["wall_s"] = _stamp(), round(time.time() - t0)
    out.write_text(json.dumps(doc, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
