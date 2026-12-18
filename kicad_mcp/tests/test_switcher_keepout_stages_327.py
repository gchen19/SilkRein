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

from kicad_mcp.authoring.pcb import stitching

SQUARE = [(0.0, 0.0), (4.0, 0.0), (4.0, 4.0), (0.0, 4.0)]
# An L: the square with its upper-right quadrant cut away.
ELL = [(0.0, 0.0), (4.0, 0.0), (4.0, 2.0), (2.0, 2.0), (2.0, 4.0), (0.0, 4.0)]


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
