"""IncrementalScorer must be BYTE-IDENTICAL to a full score_pool + area-weighted
recompute, for every bbox-only (rotation) change of a label/power glyph.

This is the correctness proof for the incremental oracle: if it ever diverges from
the full path, a refine pass could accept a move the real scorer would reject."""
import json
import tempfile
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch.boundary_score import Kind, score_pool
from kicad_mcp.authoring.sch.incremental_score import IncrementalScorer
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
from kicad_mcp.authoring.sch_gd.glue import run_on_spec
from kicad_mcp.authoring.sch_gd.layer0_invariants.legibility import (
    area_weighted_legibility_cost,
)
from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file

_FX = Path(__file__).parent / "datasets" / "hand_authored_references"
_FIXTURES = [
    "bq25622_charger", "crystal_load_caps", "crystal_rotated",
    "dual_ldo_power_tree", "four_sided_chip", "mcu_quad_decoupling",
    "opamp_inverter", "signal_bus_crossing",
]
_LABELISH = {Kind.LABEL, Kind.GLOBAL_LABEL, Kind.HIER_LABEL, Kind.POWER_SYMBOL}


def _pool(fx):
    spec = json.loads((_FX / fx / "spec.json").read_text())
    res = run_on_spec(spec)
    out = Path(tempfile.mkdtemp()) / f"{fx}.kicad_sch"
    serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                      driven_power_nets=res.driven_power_nets)
    return build_pool_from_sch(out)


def _full(pool):
    sc = score_pool(pool, detect_net_merge=True)
    return sc.lex_tuple(), area_weighted_legibility_cost(sc, pool).total


@pytest.mark.parametrize("fx", _FIXTURES)
def test_incremental_matches_full_for_every_rotation(fx):
    if not (_FX / fx / "spec.json").exists():
        pytest.skip("corpus not available")
    pool = _pool(fx)
    scorer = IncrementalScorer(pool, detect_net_merge=True)

    # current() must equal a full no-move score.
    base_full = _full(pool)
    base_inc = scorer.current()
    assert base_inc[0] == base_full[0], f"{fx}: base lex {base_inc[0]} != {base_full[0]}"
    assert abs(base_inc[1] - base_full[1]) < 1e-6, f"{fx}: base cost"

    checked = 0
    for ob in list(pool.iter_obstacles()):
        if ob.kind not in _LABELISH:
            continue
        table = getattr(ob, "bbox_at_rotation", None)
        if not table:
            continue
        for rot, new_bbox in table.items():
            new_bbox = tuple(new_bbox)
            # incremental (no commit)
            inc_lex, inc_cost = scorer.score_with_bbox(ob.uuid, new_bbox)
            # full reference: mutate (frozen dataclass → object.__setattr__), score, restore
            old = ob.bbox
            object.__setattr__(ob, "bbox", new_bbox)
            try:
                full_lex, full_cost = _full(pool)
            finally:
                object.__setattr__(ob, "bbox", old)
            assert inc_lex == full_lex, (
                f"{fx}: {ob.kind.value} {ob.name} rot {rot}: "
                f"lex {inc_lex} != {full_lex}")
            assert abs(inc_cost - full_cost) < 1e-6, (
                f"{fx}: {ob.kind.value} {ob.name} rot {rot}: "
                f"cost {inc_cost} != {full_cost}")
            checked += 1
    assert checked > 0, f"{fx}: no rotatable label/power obstacles exercised"
