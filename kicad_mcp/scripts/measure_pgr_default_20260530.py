"""1a measurement: build-time hit + lex/cost of making power_glyph_refine default-on.

For all 8 scorecard fixtures: run_on_spec WITHOUT vs WITH power_glyph_refine —
report (lex, honest area-cost, wall time) for each, and the deltas. Writes JSON +
single-token summary lines (sandbox-corruption protocol). Renders before/after for
the eyeball pass."""
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from kicad_mcp.authoring.sch_gd.glue import run_on_spec
from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
from kicad_mcp.authoring.sch.boundary_score import score_pool
from kicad_mcp.authoring.sch_gd.layer0_invariants.legibility import (
    area_weighted_legibility_cost,
)
from kicad_mcp.rendering import render_schematic
from kicad_mcp.scratch_dir import scratch_dir

BASE = ROOT / "tests/datasets/hand_authored_references"
FIXTURES = [
    "bq25622_charger", "crystal_load_caps", "crystal_rotated",
    "dual_ldo_power_tree", "four_sided_chip", "mcu_quad_decoupling",
    "opamp_inverter", "signal_bus_crossing",
]
RENDERS = ROOT / "renders/pgr-default-20260530"
RENDERS.mkdir(parents=True, exist_ok=True)


def score_and_render(res, png):
    out = scratch_dir(prefix="measure_pgr_default_") / "c.kicad_sch"
    serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                      driven_power_nets=res.driven_power_nets)
    pool = build_pool_from_sch(out)
    sc = score_pool(pool, detect_net_merge=True)
    cost = area_weighted_legibility_cost(sc, pool).total
    render_schematic(str(out), str(png), dpi=150)
    return list(sc.lex_tuple()), round(cost, 2)


results = {}
for fx in FIXTURES:
    spec = json.loads((BASE / fx / "spec.json").read_text())

    t0 = time.perf_counter()
    res_off = run_on_spec(spec)
    t_off = time.perf_counter() - t0
    lex_off, cost_off = score_and_render(res_off, RENDERS / f"{fx}_default.png")

    t0 = time.perf_counter()
    res_on = run_on_spec(spec, power_glyph_refine=True)
    t_on = time.perf_counter() - t0
    lex_on, cost_on = score_and_render(res_on, RENDERS / f"{fx}_refine.png")

    cosmetic_rose = lex_on[3] > lex_off[3]
    results[fx] = {
        "off": {"lex": lex_off, "cost": cost_off, "sec": round(t_off, 2)},
        "on": {"lex": lex_on, "cost": cost_on, "sec": round(t_on, 2)},
        "lethal_hard_held": lex_on[0] <= lex_off[0] and lex_on[1] <= lex_off[1],
        "soft_held": lex_on[2] <= lex_off[2],
        "cosmetic_rose": cosmetic_rose,
        "cost_delta": round(cost_off - cost_on, 2),
        "added_sec": round(t_on - t_off, 2),
    }
    Path(f"/tmp/pgr_{fx}.txt").write_text(
        f"{fx}: off lex={lex_off} cost={cost_off} | on lex={lex_on} cost={cost_on} "
        f"| dcost={results[fx]['cost_delta']} +{results[fx]['added_sec']}s "
        f"held={results[fx]['lethal_hard_held']} soft_held={results[fx]['soft_held']} "
        f"cosm_rose={cosmetic_rose}\n")

(ROOT / "exp_results").mkdir(exist_ok=True)
(ROOT / "exp_results/pgr_default_measure.json").write_text(json.dumps(results, indent=2))
print("WROTE exp_results/pgr_default_measure.json")
for fx, r in results.items():
    print(f"{fx:24s} off {r['off']['lex']} {r['off']['cost']:7.2f} "
          f"-> on {r['on']['lex']} {r['on']['cost']:7.2f} "
          f"| dcost {r['cost_delta']:+7.2f} | +{r['added_sec']:.1f}s "
          f"| held={r['lethal_hard_held']} soft_held={r['soft_held']} cosm_rose={r['cosmetic_rose']}")
