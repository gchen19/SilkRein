"""R2/R3 scope diagnostic (2026-05-31).

For each hand-authored fixture, quantify:
  R2 — power-symbol polarity orientation: GND glyph must point DOWN, positive
       rails must point UP. We read each PowerSym's PLACED rotation and compare
       it to the polarity-conventional rotation (0 for both styles in KiCad's
       glyph convention). A non-zero placed rotation == a potential R2 violation.
  R3 — annotation/label text horizontal: net-label rotation and part
       Reference/Value property rotation parsed from the emitted .kicad_sch.
       Any text at 90/270 (vertical) is a potential R3 violation.

Measurement only — no assertions. Prints a per-fixture table + corpus totals.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from kicad_mcp.authoring.sch.label_geometry import is_rail_net
from kicad_mcp.authoring.sch_gd.glue import run_on_spec
from kicad_mcp.authoring.sch_gd.serialize import serialize

FIX_DIR = Path(__file__).resolve().parents[1] / "tests" / "datasets" / "hand_authored_references"
FIXTURES = sorted(p.name for p in FIX_DIR.iterdir() if (p / "spec.json").exists())


def conventional_rot() -> int:
    """KiCad convention: both power:GND (triangle down) and power:VCC/+nV
    (arrow up) are correct at rotation 0. So the polarity-conventional emit
    rotation is 0 for every power symbol."""
    return 0


# Parse the emitted sch for label + property text rotation.
_LABEL_RE = re.compile(r'\(label "([^"]*)"\s*\(at [\-0-9.]+ [\-0-9.]+ (\d+)\)')
_SYMBOL_BLOCK_RE = re.compile(r'\(symbol\n.*?(?=\n\t\(symbol|\n\t\(sheet_instances)', re.DOTALL)
_PROP_RE = re.compile(r'\(property "(Reference|Value)" "([^"]*)"\s*\(at [\-0-9.]+ [\-0-9.]+ (\d+)\)')
_LIBID_RE = re.compile(r'\(lib_id "([^"]+)"\)')


def scan(fixture: str) -> dict:
    spec = json.loads((FIX_DIR / fixture / "spec.json").read_text())
    res = run_on_spec(spec)
    geo = res.geometry
    text = serialize(geo, res.parts, res.catalog,
                     driven_power_nets=res.driven_power_nets)

    # R2: power symbols
    pwr_rows = []
    for ps in geo.power_symbols:
        placed = int(round(getattr(ps, "rotation", 0) or 0)) % 360
        conv = conventional_rot()
        pwr_rows.append({
            "net": ps.net, "rail": is_rail_net(ps.net),
            "outward": tuple(round(c, 2) for c in ps.outward),
            "placed_rot": placed, "conv_rot": conv,
            "violates": placed != conv,
        })

    # R3a: net labels (from geometry)
    label_rows = []
    for lab in geo.labels:
        rot = int(round(lab.rotation)) % 360
        label_rows.append({"net": lab.net, "rot": rot,
                           "vertical": rot in (90, 270)})

    # R3b: part Reference/Value property text rotation (from emitted sch)
    prop_rows = []
    for block in _SYMBOL_BLOCK_RE.findall(text):
        libm = _LIBID_RE.search(block)
        lib = libm.group(1) if libm else "?"
        if lib.startswith("power:"):
            continue  # power Ref is hidden; Value handled under R2 glyph
        for kind, val, rot in _PROP_RE.findall(block):
            r = int(rot) % 360
            # only count visible-ish text; Reference is always shown for parts
            prop_rows.append({"lib": lib, "kind": kind, "val": val,
                              "rot": r, "vertical": r in (90, 270)})

    return {"pwr": pwr_rows, "labels": label_rows, "props": prop_rows}


def main() -> None:
    tot_pwr_v = tot_pwr = tot_lab_v = tot_lab = tot_prop_v = tot_prop = 0
    for fx in FIXTURES:
        d = scan(fx)
        pv = sum(1 for r in d["pwr"] if r["violates"])
        lv = sum(1 for r in d["labels"] if r["vertical"])
        prv = sum(1 for r in d["props"] if r["vertical"])
        tot_pwr_v += pv; tot_pwr += len(d["pwr"])
        tot_lab_v += lv; tot_lab += len(d["labels"])
        tot_prop_v += prv; tot_prop += len(d["props"])
        print(f"\n### {fx}")
        print(f"  R2 power: {pv}/{len(d['pwr'])} non-conventional rotation")
        for r in d["pwr"]:
            if r["violates"]:
                style = "RAIL" if r["rail"] else "GND/ret"
                print(f"      [{style}] {r['net']:<10} outward={r['outward']} "
                      f"placed_rot={r['placed_rot']} (conv {r['conv_rot']})")
        print(f"  R3 net-labels: {lv}/{len(d['labels'])} vertical")
        for r in d["labels"]:
            if r["vertical"]:
                print(f"      label {r['net']:<12} rot={r['rot']}")
        print(f"  R3 refdes/value: {prv}/{len(d['props'])} vertical")
        for r in d["props"]:
            if r["vertical"]:
                print(f"      {r['lib']:<20} {r['kind']:<10} '{r['val']}' rot={r['rot']}")
    print("\n===== CORPUS TOTALS =====")
    print(f"R2 power non-conventional: {tot_pwr_v}/{tot_pwr}")
    print(f"R3 net-labels vertical:    {tot_lab_v}/{tot_lab}")
    print(f"R3 refdes/value vertical:  {tot_prop_v}/{tot_prop}")


if __name__ == "__main__":
    main()
