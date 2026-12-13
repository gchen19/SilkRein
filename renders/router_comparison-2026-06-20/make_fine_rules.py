#!/usr/bin/env python3
"""Produce a fine-rules (0.15/0.15) copy of a board for the K1 gate re-measure.

The K1 thesis (design/krt_autorouter_strategy_2026-06-20.md): at FAT default
rules the binding routing constraint is the static pad-pitch field, not the
router — so the fanout pre-pass can't help until rules are fine enough that a
dogbone actually fits the pad pitch. This rewrites a board's Default netclass +
board min-constraints to fine values so the gate can be measured.

Usage: make_fine_rules.py <src.kicad_pcb> <dst_dir> [track] [clearance] [via_dia] [via_drill]
"""
import json, shutil, sys
from pathlib import Path


def make_fine(src_pcb: Path, dst_dir: Path, track=0.15, clearance=0.15,
              via_dia=0.45, via_drill=0.2) -> Path:
    dst_dir.mkdir(parents=True, exist_ok=True)
    stem = src_pcb.stem
    for suf in (".kicad_pcb", ".kicad_pro", ".kicad_dru", ".kicad_prl"):
        s = src_pcb.with_suffix(suf)
        if s.exists():
            shutil.copy(s, dst_dir / f"{stem}{suf}")
    pro_path = dst_dir / f"{stem}.kicad_pro"
    pro = json.loads(pro_path.read_text())

    # Default netclass → fine geometry (FR routes to these; fanout derives from them).
    classes = pro.setdefault("net_settings", {}).setdefault("classes", [])
    if not classes:
        classes.append({"name": "Default"})
    for c in classes:
        if c.get("name") == "Default":
            c.update({"track_width": track, "clearance": clearance,
                      "via_diameter": via_dia, "via_drill": via_drill})

    # Board min-constraints → permit the fine geometry (defaults bar 0.2 drills).
    rules = pro.setdefault("board", {}).setdefault("design_settings", {}).setdefault("rules", {})
    rules.update({
        "min_clearance": min(clearance, 0.1),
        "min_track_width": min(track, 0.1),
        "min_through_hole_diameter": min(via_drill, 0.2),
        "min_via_diameter": min(via_dia, 0.4),
        "min_hole_to_hole": 0.2,
        "min_hole_clearance": 0.1,
        "min_annular_width": 0.05,
        "min_microvia_diameter": 0.2,
        "min_microvia_drill": 0.1,
    })
    pro_path.write_text(json.dumps(pro, indent=2))
    return dst_dir / f"{stem}.kicad_pcb"


if __name__ == "__main__":
    src = Path(sys.argv[1]).resolve()
    dst = Path(sys.argv[2]).resolve()
    args = [float(a) for a in sys.argv[3:]]
    out = make_fine(src, dst, *args)
    print("wrote fine-rules board:", out)
