"""SR-2034 — the glyph-off-label gate scores the sheet as it SHIPS.

``build_pool_from_geometry`` is ``serialize()`` with every optional flag off. The
ship frame (``golden.SERIALIZE_KW``) adds two power-glyph actors after the refine
passes — the crossing-stub relocate and the pierce-clear actor — and both move
the glyph-pierce count. Measured at the entry of ``refine_glyph_pierce`` on the
101 recorded combos + 2 large fixtures: the pool's count equalled the plain
serialize on 102 of 103 and was above the shipped file's on 35 (e.g.
four_sided_chip 11 vs 0, lmr33630 11 vs 4); the decomposition put the gap on
``pierce_clear``, with the crossing relocate moving it by -1..+2 on four
fixtures.

``ship_glyph_passes=True`` runs both actors where ``serialize`` runs them. The
contract checked here is the same one ``test_pool_from_geometry`` holds for the
plain frame: the obstacle multiset equals ``build_pool_from_sch`` of the file
serialized with those two flags. Geometry is taken with the last-actor glyph
passes off, so the pierce-clear actor has work to do on these fixtures.
"""
import copy
import json
import tempfile
from collections import Counter
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch.obstacle_pool_from_geometry import build_pool_from_geometry
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
from kicad_mcp.authoring.sch.pair_classify import count_glyph_pierces
from kicad_mcp.authoring.sch_gd.glue import _run_once
from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file

_FX = Path(__file__).parent / "datasets" / "hand_authored_references"
# four_sided_chip / lmr33630: the actor clears pierces; mcu_decoupling_congestion:
# the crossing relocate moves the count as well. lmr33630 (4 -> 0) replaced
# tlv70033 with SR-3535: with crossings counted on the drawn line that build has
# one pierce in either frame (it was 3 -> 0), so it no longer shows the actor.
_FIXTURES = ["four_sided_chip", "lmr33630", "mcu_decoupling_congestion"]


def _multiset(pool):
    c = Counter()
    for ob in pool.iter_obstacles():
        c[(ob.kind.value, tuple(round(v, 2) for v in ob.bbox), ob.name)] += 1
    return c


@pytest.fixture(scope="module", params=_FIXTURES)
def build(request):
    fx = request.param
    spec = json.loads((_FX / fx / "spec.json").read_text())
    return fx, _run_once(spec, glyph_pierce_refine=False)


def _file_pool(res, **kw):
    g, p = copy.deepcopy(res.geometry), copy.deepcopy(res.parts)
    out = Path(tempfile.mkdtemp()) / "s.kicad_sch"
    serialize_to_file(g, p, res.catalog, out, paper="A4",
                      driven_power_nets=res.driven_power_nets,
                      center_on_page=False, snap_wires=False, **kw)
    return build_pool_from_sch(out, drop_hidden_pin_names=True)


def _geom_pool(res, **kw):
    g, p = copy.deepcopy(res.geometry), copy.deepcopy(res.parts)
    return build_pool_from_geometry(g, p, res.catalog,
                                    driven_power_nets=res.driven_power_nets,
                                    drop_hidden_pin_names=True, **kw)


def test_the_ship_pool_is_the_ship_files_pool(build):
    fx, res = build
    direct = _geom_pool(res, ship_glyph_passes=True)
    parsed = _file_pool(res, relocate_crossing_stubs=True, pierce_clear=True)
    assert _multiset(direct) == _multiset(parsed), fx
    assert count_glyph_pierces(direct) == count_glyph_pierces(parsed)


def test_without_the_flag_the_pool_counts_the_pierces_the_actor_clears(build):
    fx, res = build
    plain = count_glyph_pierces(_geom_pool(res))
    ship = count_glyph_pierces(_geom_pool(res, ship_glyph_passes=True))
    assert plain == count_glyph_pierces(_file_pool(res, relocate_crossing_stubs=False))
    assert ship < plain, (fx, plain, ship)


def test_the_flag_leaves_the_callers_geometry_flag_alone(build):
    _fx, res = build
    g, p = copy.deepcopy(res.geometry), copy.deepcopy(res.parts)
    was = g.pierce_clear
    build_pool_from_geometry(g, p, res.catalog, driven_power_nets=res.driven_power_nets,
                             ship_glyph_passes=True)
    assert g.pierce_clear == was
