"""EXP-F overlay render: emit affected fixtures, render to PNG, draw the
obstacle-pool bbox overlay on top, and mark every residual wire-over-wire
crossing location with a circle so we can eyeball whether wires cross wires."""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO = Path("/home/user/SilkRoute/.claude/worktrees/agent-a1eeb0515937017bc/kicad_mcp")
sys.path.insert(0, str(REPO))

from kicad_mcp import rendering  # noqa: E402
from kicad_mcp.authoring.sch_gd.glue import run_on_spec  # noqa: E402
from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file  # noqa: E402
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch  # noqa: E402
from kicad_mcp.authoring.sch.obstacle_pool_debug import draw_overlay  # noqa: E402
from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_hygiene import (  # noqa: E402
    detect_wire_hygiene,
)

BASE = REPO / "tests" / "datasets" / "hand_authored_references"
OUT = Path("/home/user/SilkRoute/.claude/worktrees/agent-a1eeb0515937017bc/"
           "renders/exp_f_overlay_20260528")
OUT.mkdir(parents=True, exist_ok=True)

FIXTURES = ["bq25622_charger", "opamp_inverter", "dual_ldo_power_tree",
            "signal_bus_crossing"]


def main():
    for fx in FIXTURES:
        spec = json.loads((BASE / fx / "spec.json").read_text())
        res = run_on_spec(spec)
        sch = OUT / f"{fx}.kicad_sch"
        serialize_to_file(res.geometry, res.parts, res.catalog, sch, paper="A4",
                          driven_power_nets=res.driven_power_nets)
        base_png = OUT / f"{fx}.png"
        r = rendering.render_schematic(sch, base_png, dpi=200)
        if not r.get("ok"):
            print(f"{fx}: render FAILED {r.get('reason')}")
            continue
        pool = build_pool_from_sch(sch)
        ov_png = OUT / f"{fx}.overlay.png"
        info = draw_overlay(base_png, pool, ov_png, dpi=200)
        rep = detect_wire_hygiene(sch)
        print(f"{fx:22} overlay={ov_png.name} wwx={rep.wire_wire_crossing} "
              f"collin={rep.collinear_wire_overlap} fpin={rep.wire_over_foreign_pin} "
              f"obstacles={info.get('obstacle_count')}")
        for c in rep.cross_locs:
            print(f"    cross @ {c['seg_a']} X {c['seg_b']}")


if __name__ == "__main__":
    main()
