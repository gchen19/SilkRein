#!/usr/bin/env python3
"""Per-stage scorecard over the hand-authored reference corpus.

Replaces the "trust the lex row" view of ``run_sch_gd_pipeline.py``: for each
fixture it runs the sch_gd pipeline, then scores EACH stage (group / place /
pack_snap / templates / classify / route / power / serialize) and compares to the
fixture's ``hand_wired.kicad_sch``. A regression localizes to the stage whose
metric drifts.

The headline finding this surfaces (see design/sch_gd_measurement_redesign):
the pipeline gates on a LIGHT internal pool, but the serialized artifact scores
far worse — the ``gap`` column is that fidelity gap (serialized lex − light lex).

Usage:
    python3 scripts/sch_gd_scorecard.py [--verbose] [--fixture NAME]
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

_REPO = Path(__file__).resolve().parents[1]
_PKG = _REPO / "kicad_mcp"
if str(_PKG) not in sys.path:
    sys.path.insert(0, str(_PKG))

from kicad_mcp.authoring.sch_gd.glue import run_on_spec       # noqa: E402
from kicad_mcp.authoring.sch_gd.scorecard import score_stages  # noqa: E402

FIXTURES = _PKG / "tests" / "datasets" / "hand_authored_references"
FIXTURE_NAMES = [
    "bq25622_charger", "crystal_load_caps", "crystal_rotated",
    "dual_ldo_power_tree", "four_sided_chip", "mcu_quad_decoupling",
    "opamp_inverter", "signal_bus_crossing",
]


def _by_stage(stages) -> dict:
    return {s.stage: s for s in stages}


def _cell(auto, ref) -> str:
    """Format ``auto`` with a ``(ref)`` suffix when a reference exists, marking
    a miss with ``*`` (auto worse than ref by the obvious direction)."""
    if ref is None:
        return f"{auto}"
    miss = ""
    try:
        if isinstance(auto, bool):
            miss = "" if auto else "*"
        elif auto is not None and auto > ref:
            miss = "*"
    except TypeError:
        pass
    return f"{auto}/{ref}{miss}"


def run(fixture_filter: str | None, verbose: bool) -> str:
    lines: list[str] = []

    def out(s: str = "") -> None:
        print(s)
        lines.append(s)

    out(f"# sch_gd per-stage scorecard — {date.today()}")
    out("  cells show auto/ref; '*' = auto worse than the hand-wired GOLD reference.")
    out("  the GOLD(hand) column is the target; the gap to it is the work.")
    out("")
    hdr = (f"{'fixture':20} {'blk':>4} {'hpwl(a/r)':>12} {'ovl':>4} "
           f"{'grid%':>6} {'tmpl':>4} {'w/l/p':>8} {'cln/fb/wtb':>11} "
           f"{'brdg':>4} {'sch_gd_lex':>16} {'GOLD(hand)':>15} {'beats':>5}")
    out(hdr)
    out("-" * len(hdr))

    names = [fixture_filter] if fixture_filter else FIXTURE_NAMES
    for name in names:
        spec_path = FIXTURES / name / "spec.json"
        hand = FIXTURES / name / "hand_wired.kicad_sch"
        if not spec_path.exists():
            out(f"{name:20}  (no spec.json)")
            continue
        spec = json.loads(spec_path.read_text())
        try:
            res = run_on_spec(spec)
            stages = score_stages(res, spec, hand_sch=hand if hand.exists() else None)
        except Exception as e:  # noqa: BLE001
            out(f"{name:20}  ERROR: {type(e).__name__}: {e}")
            continue

        S = _by_stage(stages)
        g, pl, ps = S["group"], S["place"], S["pack_snap"]
        tm, cl, rt = S["templates"], S["classify"], S["route"]
        pw, sr = S["power"], S["serialize"]

        hpwl_cell = f"{pl.metrics['hpwl']:.0f}/{pl.reference.get('hpwl', float('nan')):.0f}" \
            if pl.reference else f"{pl.metrics['hpwl']:.0f}"
        wlp = f"{cl.metrics['wire']}/{cl.metrics['label']}/{cl.metrics['power']}"
        crf = f"{rt.metrics['clean_routed']}/{rt.metrics['label_fallback']}/{rt.metrics['wire_through_body']}"
        ser_lex = sr.metrics["serialized_lex"]
        gold_lex = sr.reference.get("serialized_lex")
        beats = sr.metrics.get("beats_reference")
        beats_s = ("yes" if beats else "NO") if beats is not None else "-"

        out(
            f"{name:20} {g.metrics['n_blocks']:>4} {hpwl_cell:>12} "
            f"{_cell(pl.metrics['residual_overlaps'], pl.reference.get('residual_overlaps')):>4} "
            f"{ps.metrics['on_grid_frac']*100:>5.0f}% {tm.metrics['applied']:>4} "
            f"{wlp:>8} {crf:>11} "
            f"{_cell(pw.metrics['cross_net_bridges'], pw.reference.get('cross_net_bridges')):>4} "
            f"{str(ser_lex):>16} {str(gold_lex):>15} {beats_s:>5}"
        )

        if verbose:
            for s in stages:
                out(f"    [{s.stage}] {s.metrics}")
                if s.reference:
                    out(f"        ref: {s.reference}")
                if s.notes:
                    out(f"        note: {s.notes}")

    out("")
    out("legend: blk=grouping blocks; hpwl=half-perimeter wirelength (auto/hand); "
        "ovl=residual body overlaps; grid%=on-grid parts; tmpl=templates applied; "
        "w/l/p=wire/label/power nets; cln/fb/wtb=clean-routed/label-fallback/"
        "wire-through-body; brdg=cross-net bridges (the short); "
        "sch_gd_lex=REAL serialized-artifact score; GOLD(hand)=hand_wired reference "
        "score (the target); beats=sch_gd_lex <= GOLD.")
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--verbose", action="store_true", help="dump every stage's full metrics")
    ap.add_argument("--fixture", help="run a single fixture by name")
    ap.add_argument("--save", action="store_true", help="also write a dated report under renders/")
    args = ap.parse_args()
    report = run(args.fixture, args.verbose)
    if args.save:
        outdir = _REPO / "renders" / f"sch_gd_scorecard_{date.today():%Y%m%d}"
        outdir.mkdir(parents=True, exist_ok=True)
        (outdir / "scorecard.md").write_text(report + "\n")
        print(f"\n(report saved to {outdir})")


if __name__ == "__main__":
    main()
