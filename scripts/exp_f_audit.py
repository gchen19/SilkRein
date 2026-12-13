"""EXP-F exemption-free wire-defect audit.

Per fixture, emit our .kicad_sch and measure:
  - wire_through_body
  - collinear_overlap (collinear_wire_overlap)
  - wire_over_foreign_pin
  - wire_wire_crossing (raw interior crossings of two segments NOT sharing an
    endpoint — regardless of net; the visual "wire over wire").

Also measure the GOLD hand_wired.kicad_sch's wire_wire_crossing as the
irreducible bar.

Usage:
  python exp_f_audit.py                # all 8 fixtures
  python exp_f_audit.py bq25622_charger opamp_inverter
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1] / "kicad_mcp"
sys.path.insert(0, str(REPO))

from kicad_mcp.authoring.sch_gd.glue import run_on_spec  # noqa: E402
from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file  # noqa: E402
from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_hygiene import (  # noqa: E402
    detect_wire_hygiene,
)
from kicad_mcp.authoring.sch.boundary_score import score_schematic  # noqa: E402

BASE = REPO / "tests" / "datasets" / "hand_authored_references"

ALL = [
    "bq25622_charger", "crystal_load_caps", "crystal_rotated",
    "dual_ldo_power_tree", "four_sided_chip", "mcu_quad_decoupling",
    "opamp_inverter", "signal_bus_crossing",
]


def audit_emitted(fx: str):
    spec = json.loads((BASE / fx / "spec.json").read_text())
    res = run_on_spec(spec)
    td = Path(tempfile.mkdtemp())
    out = td / f"{fx}.kicad_sch"
    serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                      driven_power_nets=res.driven_power_nets)
    rep = detect_wire_hygiene(out)
    lex = score_schematic(out, spec=spec, detect_net_merge=True).lex_tuple()
    return rep, lex, out


def gold_crossings(fx: str):
    gold = BASE / fx / "hand_wired.kicad_sch"
    if not gold.exists():
        return None
    rep = detect_wire_hygiene(gold)
    return rep


def main():
    fixtures = sys.argv[1:] or ALL
    rows = []
    print(f"{'fixture':24} {'thru_body':>9} {'collin':>7} {'fpin':>5} "
          f"{'wwx':>4} {'gold_wwx':>8}  lex")
    print("-" * 90)
    for fx in fixtures:
        rep, lex, out = audit_emitted(fx)
        grep = gold_crossings(fx)
        gold_wwx = grep.wire_cross if grep is not None else "n/a"
        print(f"{fx:24} {rep.wire_through_body:>9} "
              f"{rep.collinear_wire_overlap:>7} {rep.wire_over_foreign_pin:>5} "
              f"{rep.wire_cross:>4} {str(gold_wwx):>8}  {lex}")
        rows.append({
            "fixture": fx,
            "wire_through_body": rep.wire_through_body,
            "collinear_overlap": rep.collinear_wire_overlap,
            "wire_over_foreign_pin": rep.wire_over_foreign_pin,
            "wire_wire_crossing": rep.wire_cross,
            "gold_wire_wire_crossing": gold_wwx,
            "lex": list(lex),
            "cross_locs": rep.cross_locs,
            "overlap_locs": rep.overlap_locs,
            "foreign_pin_locs": rep.foreign_pin_locs,
            "emitted": str(out),
        })
    if "--json" in sys.argv or True:
        outp = Path(__file__).resolve().parents[1] / "exp_results" / "exp_f_audit.json"
        outp.write_text(json.dumps(rows, indent=2, default=str))
        print(f"\nwrote {outp}")


if __name__ == "__main__":
    main()
