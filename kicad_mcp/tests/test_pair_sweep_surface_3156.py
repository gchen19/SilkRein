"""SR-3156 — both modes of an edge-coupled SURFACE pair, impedance and effective
permittivity, against the 2-D oracle over the whole of ``LIMITS``.

The grid, the pass rule and the inner-layer half of the sweep are in
``tests/_pair_sweep.py`` and ``tests/test_pair_modes_3156.py``.
"""
from __future__ import annotations

import pytest

pytest.importorskip("scipy", reason="the oracle is a sparse finite-difference solve")

from kicad_mcp.analysis import line_models as lm
from tests._pair_sweep import boards, swept


@pytest.mark.parametrize(("label", "board"), boards("microstrip"),
                         ids=[b[0] for b in boards("microstrip")])
def test_both_modes_of_a_surface_pair_over_limits(label, board):
    swept("microstrip", lm.DIFF_MICROSTRIP_MODEL, label, board)
