"""SR-3331 — the bare grounded-coplanar solve on corner boards, against the 2-D
oracle.

``coplanar_mask.BARE_LIMITS`` is the span of this grid (the coated solve's,
SR-3304, without the coat): laminates 0.06-3.2 mm, traces 0.075-3 mm (and
6 mm), slots 0.075-6 mm (and 7 mm), 0.5-2 oz copper, eps_r 2.2 and 10.2, air
as the laminate. The pass rule was fixed before the measurement: Z0 and
eps_eff within 2.5 % of the oracle at its default mesh. Measured over these
199 boards: Z0 -0.27..+2.24 %, eps_eff -2.19..+1.53 % (-0.42..+1.46 % and
-1.87..+1.65 % with the oracle's cells halved). The worst are 2 oz traces as
tall as they are wide on an eps_r 10.2 laminate, where the oracle's default
mesh is itself 1.7 % from its own limit.

Cost: about 60 s on one core of a loaded box (about 200 oracle solves; the
1.0 and 3.2 mm laminates are most of it).
"""
from __future__ import annotations

import itertools

import pytest
from silkroute.core.analysis import coplanar_mask as cm

from tests._fd_line_oracle import fd_line

Z_TOL = cm.BARE_ACCURACY_PCT["z0"] / 100
E_TOL = cm.BARE_ACCURACY_PCT["eps_eff"] / 100


def _check(h, w, s, t, er, n=6):
    assert cm.bare_out_of_range(w, s, h, t, er) == [], (h, w, s, t, er)
    z, e = fd_line("microstrip", w, h, t, er, coplanar=s, n=n)
    got = cm.coplanar_bare(w, s, h, t, er)
    assert got[0] == pytest.approx(z, rel=Z_TOL), (h, w, s, t, er)
    assert got[1] == pytest.approx(e, rel=E_TOL), (h, w, s, t, er)
    return got, (z, e)


@pytest.mark.parametrize("h", [0.06, 0.2, 1.0, 3.2])
def test_corner_boards_read_within_the_stated_accuracy(h):
    """The full (w, s, t, eps_r) product: 48 boards per laminate."""
    for w, s, t, er in itertools.product((0.075, 0.2, 1.0, 3.0), (0.075, 0.6, 6.0),
                                         (0.0175, 0.07), (2.2, 10.2)):
        _check(h, w, s, t, er)


@pytest.mark.parametrize(("h", "w", "s", "t", "er"), [
    # the ends of the width, slot and thickness ratios
    (1.5, 6.0, 0.2, 0.0175, 4.5),          # t/w 0.0029
    (1.0, 0.5, 7.0, 0.0175, 4.4),          # t/s 0.0025
    (0.06, 3.0, 0.075, 0.0175, 4.4),       # w/h 50, s/w 0.025
    (0.06, 3.0, 6.0, 0.07, 10.2),          # s/h 100
    (3.2, 0.07, 0.07, 0.07, 10.2),         # t/w = t/s = 1
    # air and near-air laminates
    (0.2, 0.15, 0.15, 0.035, 1.0),
    (0.2, 0.15, 0.15, 0.035, 1.5)])
def test_the_edges_of_the_range_read_within_the_stated_accuracy(h, w, s, t, er):
    _check(h, w, s, t, er)


def test_the_oracle_moves_toward_the_solve_where_they_differ_most():
    """The worst board of the sweep (Z0 +2.24 %, eps_eff -2.19 % at the
    oracle's default mesh): halving the oracle's cells takes a third of each
    off, and halving them again takes more — the difference is mostly the
    oracle's mesh, not the solve."""
    board = (0.06, 0.075, 0.6, 0.07, 10.2)
    (z, e), (z6, e6) = _check(*board)
    (_, _), (z12, e12) = _check(*board, n=12)
    z24, e24 = fd_line("microstrip", board[1], board[0], board[3], board[4],
                       coplanar=board[2], n=24)
    assert z6 < z12 < z24 < z and e6 > e12 > e24 > e
    assert z / z24 - 1 < 0.6 * (z / z6 - 1) and 1 - e / e24 < 0.6 * (1 - e / e6)
