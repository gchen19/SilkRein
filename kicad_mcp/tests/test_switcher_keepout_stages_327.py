"""Direct tests for the stages extracted from ``_generate_switcher_keepout_zones`` (#327).

Before #327 these were closures inside one 378-line function, reachable only
by running the whole thing and reading the answer off the emitted polygon.
Each is now a module-level function with explicit inputs, tested here on
inputs small enough to check by hand. That the extraction changed no output is
a different gate: ``test_switcher_keepout_corpus_327``.
"""
from __future__ import annotations

import math

import pytest

from kicad_mcp.authoring.pcb import footprint_geom as geom
from kicad_mcp.authoring.pcb import stitching
from kicad_mcp.authoring.pcb_writer import parse_spec
from tests import switcher_keepout_corpus_327 as corpus
from tests.test_switcher_keepout_branches_327 import DRAGGED, IC_RECT, _board, _keepout

SQUARE = [(0.0, 0.0), (4.0, 0.0), (4.0, 4.0), (0.0, 4.0)]
# An L: the square with its upper-right quadrant cut away.
ELL = [(0.0, 0.0), (4.0, 0.0), (4.0, 2.0), (2.0, 2.0), (2.0, 4.0), (0.0, 4.0)]


def _placed(circuit) -> tuple[dict, dict]:
    """``(positions, by_ref)`` the way ``_generate_switcher_keepout_zones`` builds them."""
    return ({p.ref: tuple(p.pcb_at_mm) for p in circuit.parts},
            {p.ref: p for p in circuit.parts})


def _rounded(values):
    return tuple(round(v, 6) for v in values)


# --- _point_in_poly / _point_poly_min_dist ----------------------------------

@pytest.mark.parametrize("pt, poly, inside", [
    ((2.0, 2.0), SQUARE, True),
    ((5.0, 2.0), SQUARE, False),
    ((-0.1, 2.0), SQUARE, False),
    ((2.0, 4.1), SQUARE, False),
    ((1.0, 3.0), ELL, True),            # the upright of the L
    ((3.0, 1.0), ELL, True),            # the foot of the L
    ((3.0, 3.0), ELL, False),           # the cut-away quadrant
])
def test_point_in_poly(pt, poly, inside):
    assert stitching._point_in_poly(pt, poly) is inside
    assert stitching._point_in_poly(pt, poly[::-1]) is inside, "winding must not matter"


@pytest.mark.parametrize("pt, poly, dist", [
    ((6.0, 2.0), SQUARE, 2.0),                  # beside an edge
    ((2.0, 3.0), SQUARE, 1.0),                  # inside: unsigned, nearest edge
    ((5.0, 5.0), SQUARE, math.sqrt(2.0)),       # off a corner
    ((4.0, 1.0), SQUARE, 0.0),                  # on an edge
    ((3.0, 3.0), ELL, 1.0),                     # in the notch, 1 mm from both arms
])
def test_point_poly_min_dist(pt, poly, dist):
    assert stitching._point_poly_min_dist(pt, poly) == pytest.approx(dist, abs=1e-9)


def test_point_poly_min_dist_survives_a_repeated_vertex():
    """A zero-length edge (a clipped polygon can repeat a vertex) is a point,
    not a division by zero."""
    poly = [(0.0, 0.0), (0.0, 0.0), (4.0, 0.0), (4.0, 4.0)]
    assert stitching._point_poly_min_dist((-3.0, 0.0), poly) == pytest.approx(3.0)


# --- _aggressor_ic_rect ------------------------------------------------------

def test_aggressor_rect_is_the_ic_courtyard_grown_by_0p3():
    circuit = _board()
    positions, by_ref = _placed(circuit)
    x0, y0, x1, y1 = geom.courtyard_rect_world(by_ref["U1"], at=(100.0, 100.0))
    rect = stitching._aggressor_ic_rect(_keepout(), circuit, positions, by_ref)
    assert _rounded(rect) == _rounded((x0 - 0.3, y0 - 0.3, x1 + 0.3, y1 + 0.3)) == IC_RECT


def test_aggressor_rect_never_picks_an_inductor_however_many_pads_it_has():
    """L1 on the 9-pad SOIC-8-EP land out-pads the 8-pad U1 and is on SW too."""
    circuit = _board("syn_buck_centre_pad")
    positions, by_ref = _placed(circuit)
    rect = stitching._aggressor_ic_rect(_keepout(), circuit, positions, by_ref)
    assert _rounded(rect) == IC_RECT
    not_an_inductor = _keepout(inductors=[])
    l1 = geom.courtyard_rect_world(by_ref["L1"], at=(106.0, 100.0))
    assert _rounded(stitching._aggressor_ic_rect(
        not_an_inductor, circuit, positions, by_ref)) == _rounded(
            (l1[0] - 0.3, l1[1] - 0.3, l1[2] + 0.3, l1[3] + 0.3))


def test_aggressor_rect_is_none_when_only_two_terminal_parts_are_on_the_net():
    """SNUB joins R9 and C9: nothing with five pads, so nothing to keep clear of."""
    circuit = _board()
    positions, by_ref = _placed(circuit)
    assert stitching._aggressor_ic_rect(
        _keepout(switch_nets=["SNUB"]), circuit, positions, by_ref) is None


def test_aggressor_rect_skips_an_unplaced_part_and_an_unknown_land():
    circuit = _board()
    positions, by_ref = _placed(circuit)
    without_u1 = {ref: at for ref, at in positions.items() if ref != "U1"}
    assert stitching._aggressor_ic_rect(_keepout(), circuit, without_u1, by_ref) is None

    spec = corpus._spec({"U1": "NO-SUCH-LAND-8", "L1": "0805"},
                        {"SW": ["U1.1", "L1.1"], "VOUT": ["L1.2"]})
    unknown = parse_spec(spec, strict=False)
    for part in unknown.parts:
        part.pcb_at_mm, part.pcb_rotation_deg = (100.0, 100.0), 0.0
    positions, by_ref = _placed(unknown)
    assert stitching._aggressor_ic_rect(_keepout(), unknown, positions, by_ref) is None


def test_aggressor_rect_is_none_when_the_courtyard_cannot_be_read(monkeypatch):
    def refuse(*_a, **_k):
        raise RuntimeError("no courtyard")

    circuit = _board()
    positions, by_ref = _placed(circuit)
    monkeypatch.setattr(geom, "courtyard_rect_world", refuse)
    assert stitching._aggressor_ic_rect(_keepout(), circuit, positions, by_ref) is None
