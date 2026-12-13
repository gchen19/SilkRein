"""Phase 17 C2 / T5a — the ground-coupling grader (DC transfer impedance).

Proves the metric that unblocks T5a: a split AGND/PGND ground joined at a single
tie couples LESS power-return current into the analog reference than a solid
plane — a *lower* transfer impedance ``Z_t = V_victim / I_aggressor`` — which is
the opposite of what the DC-spreading / continuity graders reward (the reason
T5a was deferred). The discrimination is shown on a synthetic resistor network
(the analysis the grader runs is a pure nodal solve); a smoke test exercises the
real-PCB path on the committed TPS61235 board.
"""
from __future__ import annotations

from pathlib import Path

import networkx as nx
import pytest

from kicad_mcp.authoring.recipes.coupling_grader import (
    compare_coupling, coupling_transfer_impedance, grade_ground_coupling,
)

_DATASET = Path(__file__).parent / "datasets" / "phase17_tps61235"


def _solid_plane() -> tuple[nx.Graph, str, str, str]:
    """A solid GND plane: aggressor (PGND), victim (AGND) and the tie/reference all
    share one continuous 2-D copper mesh, so the PGND→tie return current spreads
    under the victim → it sees an IR drop. Returns (graph, aggressor, victim, ref)."""
    g = nx.Graph()
    # a small mesh; the victim taps a mid node carrying part of the AGG→REF current.
    for u, v in [("AGG", "M"), ("M", "REF"), ("M", "VIC"), ("VIC", "REF")]:
        g.add_edge(u, v, resistance=1.0)
    return g, "AGG", "VIC", "REF"


def _split_tie() -> tuple[nx.Graph, str, str, str]:
    """A split ground: the PGND region (aggressor) and the AGND region (victim) meet
    ONLY at the single-point tie (= reference). The PGND return current flows
    aggressor → tie; the AGND region is a current-free branch off the grounded tie,
    so the victim sits at tie potential → ~0 coupling."""
    g = nx.Graph()
    g.add_edge("AGG", "PGND_CU", resistance=0.1)
    g.add_edge("PGND_CU", "TIE", resistance=0.1)
    g.add_edge("TIE", "AGND_CU", resistance=0.1)   # the single-point tie
    g.add_edge("AGND_CU", "VIC", resistance=0.1)
    return g, "AGG", "VIC", "TIE"


def test_split_couples_less_than_solid_plane():
    """The headline: split + single-point tie → lower transfer impedance than a
    solid plane (better isolation). This is the gradeable T5a win."""
    sg, sa, sv, sr = _solid_plane()
    z_solid = coupling_transfer_impedance(
        sg, reference_node=sr, aggressor_node=sa, victim_node=sv, current_a=1.0)
    pg, pa, pv, pr = _split_tie()
    z_split = coupling_transfer_impedance(
        pg, reference_node=pr, aggressor_node=pa, victim_node=pv, current_a=1.0)

    assert z_solid is not None and z_split is not None
    assert z_solid > 0.0                      # the plane couples the return current
    assert z_split == pytest.approx(0.0, abs=1e-9)   # the AGND branch is current-free
    assert z_split < z_solid                  # isolation win


def test_transfer_impedance_scales_with_current():
    """``Z_t`` is current-independent (a linear network) — the value is V/I, so a
    10× current gives the same impedance."""
    g, a, v, r = _solid_plane()
    z1 = coupling_transfer_impedance(g, reference_node=r, aggressor_node=a,
                                     victim_node=v, current_a=1.0)
    z10 = coupling_transfer_impedance(g, reference_node=r, aggressor_node=a,
                                      victim_node=v, current_a=10.0)
    assert z1 == pytest.approx(z10, rel=1e-9)


def test_victim_in_other_component_is_none():
    """No DC path from the reference to the victim → undefined potential → None
    (the grader reports unreachable rather than inventing a number)."""
    g = nx.Graph()
    g.add_edge("AGG", "REF", resistance=1.0)
    g.add_node("VIC")            # isolated
    assert coupling_transfer_impedance(
        g, reference_node="REF", aggressor_node="AGG", victim_node="VIC") is None


def test_zero_current_rejected():
    g, a, v, r = _solid_plane()
    with pytest.raises(ValueError):
        coupling_transfer_impedance(g, reference_node=r, aggressor_node=a,
                                    victim_node=v, current_a=0.0)


def test_compare_coupling_gate():
    sg, sa, sv, sr = _solid_plane()
    pg, pa, pv, pr = _split_tie()
    from kicad_mcp.authoring.recipes.coupling_grader import CouplingGrade
    solid = CouplingGrade("GND", "U1.1", "U1.5", "C2.2",
                          coupling_transfer_impedance(sg, reference_node=sr,
                              aggressor_node=sa, victim_node=sv), True)
    split = CouplingGrade("GND", "U1.1", "U1.5", "C2.2",
                          coupling_transfer_impedance(pg, reference_node=pr,
                              aggressor_node=pa, victim_node=pv), True)
    cmp = compare_coupling(split, solid)
    assert cmp.isolation_improved
    assert cmp.reduction_pct is not None and cmp.reduction_pct > 0


# --- real-PCB path smoke test ----------------------------------------------


def test_grade_ground_coupling_runs_on_real_board():
    """The PCB wrapper resolves pads on the GND net of the committed (solid-plane)
    TPS61235 board and returns a finite, non-negative transfer impedance — the
    real-PCB path runs end to end."""
    pcb = _DATASET / "recipe.routed.kicad_pcb"
    g = grade_ground_coupling(
        pcb, return_net="GND",
        aggressor_pad=("U1", "1"),      # PGND — the power-return pin
        victim_pad=("C5", "2"),         # the CC/compensation cap GND — analog side
        reference_pad=("C2", "2"),      # a bulk-cap GND = system-ground reference
    )
    assert g.reachable, g.note
    assert g.transfer_impedance_ohm is not None
    assert g.transfer_impedance_ohm >= 0.0
