"""Page-centering pass (serialize ``center_on_page``).

The run_on_spec placer lays parts out from a fixed origin, leaving the left
~third of the sheet empty and letting a bottom cluster clip the title block.
``serialize_to_file`` now centers the content on the page by default. Centering
is a RIGID translation, so:

  1. every emitted fixture's content lands inside the page's usable margins,
  2. and clears the bottom-right title-block keepout,
  3. while the ``boundary_score`` lex tuple is UNCHANGED vs the un-centered emit
     (translation invariance) — so the legibility gate is unaffected.
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch.boundary_score import score_schematic
from kicad_mcp.authoring.sch.obstacle_pool import Kind
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
from kicad_mcp.authoring.sch_gd.glue import run_on_spec
from kicad_mcp.authoring.sch_gd.serialize import (
    _PAGE_DIMS,
    _PAGE_MARGIN_MM,
    _TITLE_BLOCK_H_MM,
    _TITLE_BLOCK_W_MM,
    serialize,
    serialize_to_file,
)

_BASE = Path(__file__).parent / "datasets" / "hand_authored_references"
_FIXTURES = [
    "bq25622_charger", "crystal_load_caps", "crystal_rotated",
    "dual_ldo_power_tree", "four_sided_chip", "mcu_quad_decoupling",
    "opamp_inverter", "signal_bus_crossing",
]


def _bbox_from_sch(path: Path) -> tuple[float, float, float, float]:
    pool = build_pool_from_sch(path)
    xs: list[float] = []
    ys: list[float] = []
    for kind in Kind:
        for ob in pool.iter_kind(kind):
            x0, y0, x1, y1 = ob.bbox
            xs += [x0, x1]
            ys += [y0, y1]
    return (min(xs), min(ys), max(xs), max(ys))


@pytest.mark.parametrize("fx", _FIXTURES)
def test_centered_emit_is_in_bounds_and_clears_title_block(fx: str) -> None:
    spec_path = _BASE / fx / "spec.json"
    if not spec_path.exists():
        pytest.skip("hand_authored_references corpus not available")
    res = run_on_spec(json.loads(spec_path.read_text()))
    out = Path(tempfile.mkdtemp()) / f"{fx}.kicad_sch"
    serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                      driven_power_nets=res.driven_power_nets)  # centered default

    pw, ph = _PAGE_DIMS["A4"]
    m = _PAGE_MARGIN_MM
    x0, y0, x1, y1 = _bbox_from_sch(out)
    tol = 0.5
    # 1. inside the usable margins
    assert x0 >= m - tol and y0 >= m - tol, f"{fx}: off top/left {(x0, y0)}"
    assert x1 <= pw - m + tol and y1 <= ph - m + tol, f"{fx}: off bottom/right {(x1, y1)}"
    # 2. clears the bottom-right title block (no overlap of its rect)
    tb_x0, tb_y0 = pw - _TITLE_BLOCK_W_MM, ph - _TITLE_BLOCK_H_MM
    assert not (x1 > tb_x0 + tol and y1 > tb_y0 + tol), (
        f"{fx}: content {(x1, y1)} clips title block {(tb_x0, tb_y0)}")


@pytest.mark.parametrize("fx", _FIXTURES)
def test_centering_is_lex_invariant(fx: str) -> None:
    """Centering is a rigid translation — the legibility lex tuple must not move."""
    spec_path = _BASE / fx / "spec.json"
    if not spec_path.exists():
        pytest.skip("hand_authored_references corpus not available")
    res = run_on_spec(json.loads(spec_path.read_text()))
    tmp = Path(tempfile.mkdtemp())
    off = tmp / "off.kicad_sch"
    on = tmp / "on.kicad_sch"
    off.write_text(serialize(res.geometry, res.parts, res.catalog, paper="A4",
                             driven_power_nets=res.driven_power_nets,
                             center_on_page=False))
    on.write_text(serialize(res.geometry, res.parts, res.catalog, paper="A4",
                            driven_power_nets=res.driven_power_nets,
                            center_on_page=True))
    assert score_schematic(off).lex_tuple() == score_schematic(on).lex_tuple()
