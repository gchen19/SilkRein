"""SR-3304 — the coated-coplanar solve on corner boards, against the 2-D oracle.

``coplanar_mask.LIMITS`` is the span of this grid: laminates 0.06-3.2 mm, traces
0.075-3 mm (and 6 mm), slots 0.075-6 mm, 0.5-2 oz copper, eps_r 2.2 and 10.2,
coats at the corners of ``line_models.MASK_LIMITS`` — plus slots filled to the
top of the coat, the thinnest coat, air as the laminate, and the points the
full sweep (2,880 boards) found worst: 2 oz traces as tall as they are wide on
an eps_r 10.2 laminate (Z0 +1.97 %, eps_eff -1.91 %).

Cost: about 75 s on one core of a loaded box (about 400 oracle solves; the
1.0 and 3.2 mm laminates are 40 s of it).
"""
from __future__ import annotations

import itertools

import pytest
from silkroute.core.analysis import coplanar_mask as cm
from silkroute.core.analysis import line_models as lm

from tests._fd_line_oracle import fd_line

Z_TOL = cm.ACCURACY_PCT["z0"] / 100
E_TOL = cm.ACCURACY_PCT["eps_eff"] / 100

#: (coat over the copper / t, dk, coat over the laminate / (t + coat) or None)
COATS = ((0.2, 3.3, None), (1.0, 4.2, 0.9), (1.5, 5.0, 0.3), (0.5, 1.5, 0.05))


def _check(h, w, s, t, er, tm, dk, base):
    assert cm.out_of_range(w, s, h, t, er, tm, dk, base) == [], (h, w, s, t, er, tm, dk, base)
    z, e = fd_line("microstrip", w, h, t, er, coplanar=s, mask=(tm, dk), mask_base=base)
    got = cm.coplanar_masked(w, s, h, t, er, tm, dk, base)
    assert got[0] == pytest.approx(z, rel=Z_TOL), (h, w, s, t, er, tm, dk, base)
    assert got[1] == pytest.approx(e, rel=E_TOL), (h, w, s, t, er, tm, dk, base)


@pytest.mark.parametrize("h", [0.06, 0.2, 1.0, 3.2])
def test_corner_boards_read_within_the_stated_accuracy(h):
    """Every other point of the full grid's (w, s, t, eps_r) product, each
    with two of the four coats: 96 boards per laminate."""
    grid = itertools.product((0.075, 0.2, 1.0, 3.0), (0.075, 0.6, 6.0), (0.0175, 0.07),
                             (2.2, 10.2))
    for i, (w, s, t, er) in enumerate(grid):
        for mt, dk, bf in COATS[i % 2::2]:
            tm = mt * t
            base = None if bf is None else bf * (t + tm)
            assert not lm.mask_out_of_range(t, tm, dk, base)
            _check(h, w, s, t, er, tm, dk, base)


@pytest.mark.parametrize(("h", "w", "s", "t", "er", "tm", "dk", "base"), [
    # the worst of the full corner sweep (Z0 +1.97 %, eps_eff -1.91 %)
    (3.2, 0.075, 0.075, 0.07, 10.2, 0.035, 1.5, 0.00525),
    (0.06, 0.075, 6.0, 0.07, 10.2, 0.07, 4.2, 0.126),
    (1.0, 0.075, 0.6, 0.07, 10.2, 0.035, 1.5, 0.00525),
    (3.2, 0.075, 6.0, 0.0175, 10.2, 0.00875, 1.5, 0.0013125),
    # the slot is filled to the top of the coat (s <= 2 x coat)
    (0.1, 0.1, 0.075, 0.07, 4.4, 0.07, 4.2, None),
    (0.1, 0.1, 0.075, 0.07, 4.4, 0.105, 5.0, 0.1),
    (0.2, 0.2, 0.06, 0.035, 4.4, 0.04, 3.8, None),
    (1.5, 1.0, 0.075, 0.035, 4.5, 0.05, 3.8, 0.03),
    (0.2, 0.2, 0.06, 0.035, 4.4, 0.03, 3.8, None),         # exactly 2 x
    # the thinnest coat, air and near-air laminates
    (0.1, 0.1, 0.1, 0.035, 4.4, 0.0035, 3.8, None),
    (1.5, 1.0, 0.2, 0.07, 4.5, 0.007, 5.0, None),
    (0.2, 0.15, 0.15, 0.035, 1.0, 0.02, 3.8, None),
    (0.2, 0.15, 0.15, 0.035, 1.5, 0.02, 1.2, None),
    # the ends of the width, slot and thickness ratios
    (1.5, 6.0, 0.2, 0.0175, 4.5, 0.0175, 3.8, None),       # t/w 0.0029
    (1.0, 0.5, 7.0, 0.0175, 4.4, 0.0175, 3.8, None),       # t/s 0.0025
    (0.06, 3.0, 0.075, 0.0175, 4.4, 0.02, 3.8, None),      # w/h 50, s/w 0.025
    (0.06, 3.0, 6.0, 0.07, 10.2, 0.07, 5.0, None),         # s/h 100
    (3.2, 0.07, 0.07, 0.07, 10.2, 0.1, 5.0, 0.15)])        # t/w = t/s = 1
def test_the_edges_of_the_range_read_within_the_stated_accuracy(h, w, s, t, er, tm, dk, base):
    _check(h, w, s, t, er, tm, dk, base)
