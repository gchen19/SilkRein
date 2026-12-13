"""EXP-G overlay render: emit all 8 fixtures with the pin-text-escape pass ON,
render to PNG, and draw the obstacle-pool bbox overlay so the pin-text boxes and
the rerouted wires can be eyeballed. Reports the scorer's wire_over_pin_text per
fixture vs gold (the term EXP-G moves).

Run: PYTHONPATH=<worktree>/kicad_mcp .venv/bin/python scripts/exp_g_render_overlay.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1] / "kicad_mcp"
sys.path.insert(0, str(REPO))

from kicad_mcp import rendering  # noqa: E402
from kicad_mcp.authoring.sch_gd.glue import run_on_spec  # noqa: E402
from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file  # noqa: E402
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch  # noqa: E402
from kicad_mcp.authoring.sch.obstacle_pool_debug import draw_overlay  # noqa: E402
from kicad_mcp.authoring.sch.boundary_score import score_schematic  # noqa: E402

BASE = REPO / "tests" / "datasets" / "hand_authored_references"
OUT = Path(__file__).resolve().parents[1] / "renders" / "exp_g_overlay_20260528"
OUT.mkdir(parents=True, exist_ok=True)

FIXTURES = [
    "bq25622_charger", "crystal_load_caps", "crystal_rotated",
    "dual_ldo_power_tree", "four_sided_chip", "mcu_quad_decoupling",
    "opamp_inverter", "signal_bus_crossing",
]


def _wopt(sch, spec):
    sc = score_schematic(sch, spec=spec, detect_net_merge=True)
    return sum(1 for v in sc.all() if v.kind.value == "wire_over_pin_text"), sc.lex_tuple()


def main():
    print(f"{'fixture':22s} {'lex':>16s} {'wopt':>5s} {'gold_wopt':>9s}  overlay")
    for fx in FIXTURES:
        spec = json.loads((BASE / fx / "spec.json").read_text())
        res = run_on_spec(spec)
        sch = OUT / f"{fx}.kicad_sch"
        serialize_to_file(res.geometry, res.parts, res.catalog, sch, paper="A4")
        base_png = OUT / f"{fx}.png"
        r = rendering.render_schematic(sch, base_png, dpi=200)
        if not r.get("ok"):
            print(f"{fx}: render FAILED {r.get('reason')}")
            continue
        pool = build_pool_from_sch(sch)
        ov_png = OUT / f"{fx}.overlay.png"
        draw_overlay(base_png, pool, ov_png, dpi=200)
        wo, lex = _wopt(sch, spec)
        gwo, _ = _wopt(BASE / fx / "hand_wired.kicad_sch", spec)
        print(f"{fx:22s} {str(lex):>16s} {wo:5d} {gwo:9d}  {ov_png.name}")
    print(f"\nrenders + overlays written to: {OUT}")


if __name__ == "__main__":
    main()
