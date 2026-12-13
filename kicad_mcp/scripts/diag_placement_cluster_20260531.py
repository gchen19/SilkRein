"""Placement-cluster (R9/R10/R11/R12) gold-vs-ours measurement (2026-05-31).

The placement cluster is the documented "deepest work" and prior placement
attempts were repeatedly killed by measurement. So before any code: quantify
each rule gold-vs-ours and keep only the validated gaps (gold strictly better
than ours). This script is the evidence behind the ruleset doc's section D.

Findings (8-fixture hand-authored corpus):
  R9  alignment      — REFUTED. Cap X/Y spread is as-low-or-lower in ours than
                       gold on most fixtures (opamp caps at identical X; mcu
                       4.7 vs gold 6.7). gold<=ours fails.
  R10 near-pin       — at parity (corpus wire length ~1.02x gold; no sprawl).
  R11 orientation    — tiny. Real 90-deg body differences only on opamp Rf
                       (ours vertical / gold horizontal) + crystal_rotated Cvcc.
                       Everything else is a 0<->180 / 90<->270 PIN-FLIP =
                       identical body orientation for non-polarized R/C.
  R12 flow/block-ord — THE validated gap, but DATA-BLOCKED. Both multi-IC
                       fixtures place blocks in the WRONG L->R order vs gold
                       (alphabetical block id, not signal flow): signal_bus
                       MCU(source) ends up RIGHT of DAC(sink); dual_ldo 1v8
                       LEFT of 3v3. Gold orders source-left/sink-right. Fixing
                       it needs flow DIRECTION, which the corpus lacks:
                       NetSpec.direction is empty AND the generic IC symbols
                       emit every signal pin as `passive` (only power pins are
                       typed). So `grouping._flow_constraints` stays a stub
                       until a direction source exists (annotate specs / Phase-11
                       datasheet extraction / a semantic heuristic).
"""
from __future__ import annotations

import json
import re
import statistics
from pathlib import Path

from kicad_mcp.authoring.sch_gd.glue import run_on_spec

FIX = Path(__file__).resolve().parents[1] / "tests" / "datasets" / "hand_authored_references"


def gold_parts(p: Path) -> dict:
    """ref -> (lib_id, rotation_deg, (x, y)) from a hand_wired.kicad_sch."""
    t = (p / "hand_wired.kicad_sch").read_text()
    out = {}
    for m in re.finditer(r"\(symbol\b(?:(?!\n\t\(symbol\b).)*", t, re.DOTALL):
        blk = m.group(0)
        lib = re.search(r'\(lib_id "([^"]+)"\)', blk)
        at = re.search(r"\(at ([\-0-9.]+) ([\-0-9.]+) (\d+)\)", blk)
        ref = re.search(r'\(property "Reference" "([^"]+)"', blk)
        if lib and at and ref and not lib.group(1).startswith("power:"):
            out[ref.group(1)] = (lib.group(1), int(at.group(3)) % 360,
                                 (float(at.group(1)), float(at.group(2))))
    return out


def _body_horizontal(lib: str, rot: int) -> bool:
    """For a 2-pin R/C, body is horizontal at 90/270, vertical at 0/180."""
    return rot in (90, 270)


def main() -> None:
    fixtures = sorted(p.name for p in FIX.iterdir() if (p / "spec.json").exists())
    print("=== R11 orientation: real 90-deg body differences (pin-flips ignored) ===")
    for fx in fixtures:
        r = run_on_spec(json.loads((FIX / fx / "spec.json").read_text()))
        g = gold_parts(FIX / fx)
        for ref in sorted(r.parts):
            lib = r.parts[ref].symbol or ""
            if not (lib.endswith(":R") or lib.endswith(":C") or lib.endswith(":LED")
                    or lib.endswith(":Crystal")):
                continue
            o_rot = int(round(r.parts[ref].rotation_deg)) % 360
            if ref not in g:
                continue
            g_rot = g[ref][1]
            if _body_horizontal(lib, o_rot) != _body_horizontal(lib, g_rot):
                print(f"  {fx:22} {ref:6} {lib.split(':')[-1]:8} "
                      f"ours={'H' if _body_horizontal(lib,o_rot) else 'V'} "
                      f"gold={'H' if _body_horizontal(lib,g_rot) else 'V'}")

    print("\n=== R9 alignment: cap X/Y spread (low on one axis = aligned) ===")
    for fx in fixtures:
        r = run_on_spec(json.loads((FIX / fx / "spec.json").read_text()))
        g = gold_parts(FIX / fx)
        caps = [ref for ref in r.parts if (r.parts[ref].symbol or "").endswith(":C")]
        if len(caps) < 2:
            continue
        ours = [r.parts[c].at_mm for c in caps]
        gold = [g[c][2] for c in caps if c in g]

        def sp(xy):
            return (round(statistics.pstdev([c[0] for c in xy]), 1),
                    round(statistics.pstdev([c[1] for c in xy]), 1))
        print(f"  {fx:22} ours={sp(ours)} gold={sp(gold)}")

    print("\n=== R12 flow: IC x-order ours vs gold (multi-IC) ===")
    for fx in fixtures:
        r = run_on_spec(json.loads((FIX / fx / "spec.json").read_text()))
        g = gold_parts(FIX / fx)
        ics = sorted(ref for ref in r.parts if ref.startswith("U"))
        if len(ics) < 2:
            continue
        print(f"  {fx}:")
        for ic in ics:
            ox = round(r.parts[ic].at_mm[0], 1)
            gx = round(g[ic][2][0], 1) if ic in g else None
            print(f"     {ic} ours_x={ox} gold_x={gx}")


if __name__ == "__main__":
    main()
