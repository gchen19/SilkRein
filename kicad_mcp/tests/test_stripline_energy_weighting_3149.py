"""SR-3149 — the offset stripline's effective permittivity in a cavity with two
dielectric constants.

Before: each face's charge was weighted by the dielectric it looks into, with
the side walls' all in the embedding dielectric. That made the model three
times as sensitive to WHICH dielectric the trace is embedded in as the field
is. Now each dielectric is weighted by the share of the air solve's field
energy in it.

The oracle is ``tests/_fd_line_oracle.py`` (``embedded="h1" | "h2"``). The
pass rule, as fixed in the brief before any result was seen: on every catalog
inner layer the model's embedded-in-h1 against embedded-in-h2 difference is
within 0.5 percentage points of the oracle's (measured: 0.05), and the model's
Z0 stays within 3 % of it (measured: 0.58 %; it was 1.14 %).
"""
from __future__ import annotations

import numpy as np
import pytest

from kicad_mcp.analysis import line_models as lm
from kicad_mcp.analysis.impedance import _sides, _z0_for, layer_geometry, stack_layers
from kicad_mcp.authoring.fab_stackup_catalog import load_catalog
from tests._fd_line_oracle import fd_line, fd_z0

MULTILAYER = sorted(n for n, e in load_catalog().items() if e.layers > 2)


def _inner_layers(name: str):
    stack = stack_layers(load_catalog()[name].to_layers())
    copper = [ly.name for ly in stack if ly.kind == "copper"]
    return [(layer, layer_geometry(stack, layer)) for layer in copper[1:-1]]


@pytest.mark.parametrize("name", MULTILAYER)
def test_the_embedding_moves_the_model_as_much_as_it_moves_the_field(name):
    """Each catalog inner layer, embedded in one dielectric and then in the
    other: the model's change is the 2-D solver's to 0.5 percentage points (it
    was three times the solver's, 1.4 points off on JLC04161H-1080), and the
    model's own figure stays within 3 % (measured: 0.6 %)."""
    for layer, geo in _inner_layers(name):
        h1, h2, e1, e2 = _sides(geo)
        t = geo["copper_thickness_mm"]
        for w in (0.09, 0.5):
            model = lm.offset_stripline(w, h1, h2, t, e1, e2)
            swapped = lm.offset_stripline(w, h2, h1, t, e2, e1)
            z, eps = fd_line("stripline", w, h1, t, e1, h2, e2, embedded="h1")
            z_swapped = fd_z0("stripline", w, h1, t, e1, h2, e2, embedded="h2")
            moved = 100.0 * (swapped[0] / model[0] - 1.0)
            field = 100.0 * (z_swapped / z - 1.0)
            assert abs(moved - field) < 0.5, (name, layer, w, moved, field)
            assert abs(moved - field) < 0.1, (name, layer, w, moved, field)   # measured 0.05
            assert model[0] == pytest.approx(z, rel=0.03), (name, layer, w)
            assert model[1] == pytest.approx(eps, rel=0.005), (name, layer, w)


@pytest.mark.parametrize(("w", "thin", "thick", "t"), [
    (0.09, 0.0764, 1.265, 0.0152), (0.5, 0.0764, 1.265, 0.0152), (0.2, 0.1, 0.5, 0.035),
    (0.15, 0.2, 0.2, 0.035), (1.0, 0.11, 0.3, 0.07)])
def test_the_embedding_at_the_top_of_the_contrast_limit(w, thin, thick, t):
    """``LIMITS["eps_max/eps_min"]`` (1.2), the trace embedded in the thin side
    and then in the THICK one — the case the SR-3037 sweep left out, where the old
    weighting was 1.5 % off."""
    lo, hi = 3.6, 4.32
    for h1, h2, e1, e2 in ((thin, thick, lo, hi), (thin, thick, hi, lo),
                           (thick, thin, lo, hi), (thick, thin, hi, lo)):
        assert not lm.out_of_range("stripline", w, h1, t, e1, h2, e2)
        model = lm.offset_stripline(w, h1, h2, t, e1, e2)
        z, eps = fd_line("stripline", w, h1, t, e1, h2, e2)
        assert model[1] == pytest.approx(eps, rel=0.005), (h1, h2, e1, e2)
        assert model[0] == pytest.approx(z, rel=0.015), (h1, h2, e1, e2)


def test_a_pair_is_weighted_like_a_single_trace():
    """Odd mode, both embeddings, against the 2-D solver; and the weighting of
    a pair tends to the single trace's as the gap opens."""
    h1, h2, t, e1, e2 = 0.0764, 1.265, 0.0152, 3.91, 4.6
    for a, b, ea, eb in ((h1, h2, e1, e2), (h2, h1, e2, e1)):
        odd = lm.offset_stripline_pair(0.1, 0.1, a, b, t, ea, eb)[0]
        assert odd == pytest.approx(fd_z0("stripline", 0.1, a, t, ea, b, eb, gap=0.1),
                                    rel=0.015)
    single = lm.offset_stripline(0.1, h1, h2, t, e1, e2)[0]
    wide = lm.offset_stripline_pair(0.1, 2.0, h1, h2, t, e1, e2)
    assert wide[0] == pytest.approx(single, rel=2e-3)
    assert wide[1] == pytest.approx(single, rel=2e-3)


def test_one_dielectric_keeps_the_expression_it_had():
    """With one dielectric constant the weighting has nothing to weight, and
    the pre-SR-3149 expression is kept: every face's charge times the dielectric
    constant, over the total. That was never the dielectric constant untouched
    — it is a weighted sum that rounds to it, ``4.3999999999999995`` on one
    BLAS build and ``4.4`` on another — so what is exact is the expression, in
    one process, and what holds across machines is the figure to rounding
    (main, 9bf4633d, on OpenBLAS / x86-64: 46.92904078812987; the macOS runner
    reads ...994, 1.5e-15 of it away)."""
    args = (0.2, 0.2, 0.3, 0.035)
    z, eps = lm.offset_stripline(*args, 4.4, 4.4)
    # exact, same process: the old expression on the same panel charges
    start, end, face = lm._panels(0.2, 0.2, 0.035, lm._panel_count(0.2, 0.2))
    q = lm._panel_charges(start, end, np.ones(len(face)), lm._between_planes(0.2 + 0.035 + 0.3))
    total = float(q.sum())
    old = (4.4 * float(q[face != lm._TOP].sum()) + 4.4 * float(q[face == lm._TOP].sum())) / total
    assert eps == old
    assert z == lm._z_from_charge(total, old)
    # across machines: main's figures, to rounding
    assert z == pytest.approx(46.92904078812987, rel=1e-12)
    assert eps == pytest.approx(4.4, rel=1e-12)
    assert lm.offset_stripline_pair(0.15, 0.15, 0.2, 0.3, 0.035, 4.4, 4.4) == pytest.approx(
        (41.732088161073136, 62.835677234467795), rel=1e-12)
    # two plies whose series combination comes out one ulp apart count as one
    # dielectric (OSH Park's 6-layer In2): the old expression, not the integral
    ulp = lm.offset_stripline(*args, 4.4, 4.400000000000001)
    assert ulp[0] == pytest.approx(z, rel=1e-14)
    geo = dict(_inner_layers("OSHPark-6L-FR408HR"))["In2.Cu"]
    assert geo["eps_r_sides"][0] != geo["eps_r_sides"][1]
    assert _z0_for(geo, 0.15) == pytest.approx((50.355130722115305, 3.66), rel=1e-12)
