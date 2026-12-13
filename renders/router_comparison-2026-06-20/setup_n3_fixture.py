#!/usr/bin/env python3
"""N3 fixture — an escape-bound board WITH real design rules.

The K1 re-measurement was connectivity-only because the canonical kit-dev board
ships no project, so DRC ran against KiCad defaults (noise). To claim a
*shippable* net-class win we need a board that is (a) escape-bound (fine-pitch
parts whose pads need dogbones) and (b) carries real, valid rules so DRC is
meaningful.

This stamps kit-dev-coldfire-xilinx_5213 (160 parts, 1095 nets, fine-pitch
U102+U301 — KRT's canonical 121→184 board) with a realistic 4-layer fine-pitch
project: 0.15 mm track/clearance, 0.45/0.2 via, and matching board min
constraints. bq25622 (power-plane-bound, escape-insensitive) is the control the
N2 gate must correctly *skip*.

Usage: setup_n3_fixture.py <kit-dev.kicad_pcb> <out_dir>
"""
import json, shutil, sys
from pathlib import Path

# realistic fine-pitch 4-layer rules (JLCPCB 4-layer "fine" tier-ish)
RULES = dict(track=0.15, clearance=0.15, via_dia=0.45, via_drill=0.2)


def write_project(out_dir: Path, stem: str) -> None:
    pro = {
        "board": {"design_settings": {"rules": {
            "min_clearance": 0.1,
            "min_track_width": 0.1,
            "min_through_hole_diameter": 0.2,
            "min_via_diameter": 0.4,
            "min_hole_to_hole": 0.2,
            "min_hole_clearance": 0.1,
            "min_annular_width": 0.05,
        }}},
        "net_settings": {"classes": [{
            "name": "Default",
            "track_width": RULES["track"], "clearance": RULES["clearance"],
            "via_diameter": RULES["via_dia"], "via_drill": RULES["via_drill"],
        }]},
    }
    (out_dir / f"{stem}.kicad_pro").write_text(json.dumps(pro, indent=2))


def main() -> None:
    src = Path(sys.argv[1]).resolve()
    out_dir = Path(sys.argv[2]).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = "kit_n3"
    shutil.copy(src, out_dir / f"{stem}.kicad_pcb")
    write_project(out_dir, stem)
    print(f"N3 fixture: {out_dir/f'{stem}.kicad_pcb'}  (+ .kicad_pro, rules={RULES})")


if __name__ == "__main__":
    main()
