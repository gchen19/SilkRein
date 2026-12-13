"""SR-3304 — the mask sweep of the coated-coplanar solve against the 2-D oracle.

The pass rule of ``test_coplanar_mask_3304.py`` over the brief's mask box —
10 / 20 / 40 um over the copper x dk 3.3 / 3.8 / 4.2 — on each distinct
catalog outer layer: a trace at the fab's minimum, a routed width and an RF
feed, with slots at the clearance floor, 0.2 mm and 2 h. Worst measured over
the full grid this is a subset of (3,456 points): Z0 +1.13 %, eps_eff +0.46 %,
both at the oracle's default mesh.

Split from the main file so ``--dist=loadfile`` can run the two side by side.
Cost: about 65 s on one core of a loaded box (9 layers x 81 oracle solves; the
two 2-layer boards are 35 s of it).
"""
from __future__ import annotations

import itertools

import pytest

from kicad_mcp.analysis.impedance import BASIS_MASKED, SolderMask
from tests.test_coplanar_mask_3304 import (
    DISTINCT,
    E_TOL,
    Z_TOL,
    _outer,
    coplanar_reading,
    floor_mm,
    oracle,
)

MASKS = tuple(itertools.product((0.010, 0.020, 0.040), (3.3, 3.8, 4.2)))


@pytest.mark.parametrize("name", DISTINCT)
def test_the_mask_sweep_reads_within_the_stated_accuracy_of_the_2d_solver(name):
    worst_z = worst_e = 0.0
    for tm, dk in MASKS:
        mask = SolderMask(tm, dk)
        geo = _outer(name, mask)
        h = geo["height_mm"]
        lo = floor_mm(name, geo)
        feed = 3.0 if h > 1.0 else 1.2
        for w, s in ((0.09, lo), (0.09, 0.2), (0.09, max(2 * h, 0.5)),
                     (0.25, lo), (0.25, 0.2), (0.25, max(2 * h, 0.5)),
                     (feed, lo), (feed, 0.2), (feed, max(2 * h, 0.5))):
            r = coplanar_reading(geo, w, s)
            z, e = oracle(geo, w, s, mask)
            assert r["impedance_basis"] == BASIS_MASKED, (name, w, s, tm, dk)
            assert r["z0_masked_ohm"] == pytest.approx(z, rel=Z_TOL), (name, w, s, tm, dk)
            assert r["eps_eff_masked"] == pytest.approx(e, rel=E_TOL), (name, w, s, tm, dk)
            worst_z = max(worst_z, abs(r["z0_masked_ohm"] / z - 1))
            worst_e = max(worst_e, abs(r["eps_eff_masked"] / e - 1))
    # tighter than the stated figure on the catalog: 1.2 % and 0.6 %
    assert worst_z < 0.012 and worst_e < 0.006, (name, worst_z, worst_e)
