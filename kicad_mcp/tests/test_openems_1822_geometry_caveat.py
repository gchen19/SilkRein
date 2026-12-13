"""SR-1822 — a gate verdict says which copper GEOMETRY it was drawn with.

Lossy copper is drawn as 2-D sheets on each layer's dielectric-facing plane
(SR-1613), PEC copper as 3-D slabs one z cell thick. On the SR-744/SR-1345 915 MHz
fold at 0.6 mm the geometry alone moves the graded in-band max by 0.16 dB, and
refining z moves each model ~0.2 dB in opposite directions
(design/openems_1822_sheet_vs_slab_2026-11-28.md). The issue's third ask:
state in the gate caveat which geometry the verdict used. Solver-free.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.openems.antenna_gate import (
    GEOMETRY_SPREAD_DB,
    _geometry_caveat,
)
from kicad_mcp.openems.export import SHEET_GEOMETRY, SLAB_GEOMETRY

REPO = Path(__file__).resolve().parents[2]
COUPON = (REPO / "kicad_mcp" / "examples" / "phase_7c_openems"
          / "microstrip_50ohm.kicad_pcb")


def test_a_sheet_verdict_names_the_sheet_and_the_spread():
    (c,) = _geometry_caveat({"copper": "ConductingSheet", "copper_geometry": SHEET_GEOMETRY})
    assert "2-D sheets" in c and "dielectric-facing" in c and "SR-1822" not in c
    assert f"{GEOMETRY_SPREAD_DB:g} dB" in c and "mesh call" in c


def test_a_slab_verdict_names_the_slab():
    (c,) = _geometry_caveat({"copper": "PEC", "copper_geometry": SLAB_GEOMETRY})
    assert "3-D slabs" in c and "2-D" not in c


@pytest.mark.parametrize("lm", [None, {}, {"pec_conductor": True},
                                {"copper_geometry": "mystery"}])
def test_a_record_that_does_not_say_gets_no_geometry_claim(lm):
    """The IFA rig and every pre-SR-1822 sidecar carry no geometry key — the
    caveat must not invent one."""
    assert _geometry_caveat(lm) == []


@pytest.mark.parametrize("sigma,geom", [(None, SLAB_GEOMETRY), (5.8e7, SHEET_GEOMETRY)])
def test_the_export_records_the_geometry_it_drew(sigma, geom):
    pytest.importorskip("CSXCAD")
    from kicad_mcp.openems.export import export_to_csxcad
    m = export_to_csxcad(COUPON, copper_conductivity_s_per_m=sigma)
    assert m.summary["loss_model"]["copper_geometry"] == geom
    # …and it agrees with where the copper actually sits.
    assert bool(m.copper_sheet_z_mm) is (geom == SHEET_GEOMETRY)


def test_the_gate_carries_the_geometry_caveat(monkeypatch, tmp_path):
    from tests.test_openems_1345_gate_copper import _run_gate
    drawn = {"copper": "ConductingSheet", "copper_geometry": SHEET_GEOMETRY,
             "copper_conductivity_s_per_m": 5.8e7, "loss_tangent": 0.02}
    _, r = _run_gate(monkeypatch, tmp_path, sim_loss_model=drawn)
    assert any(c.startswith("copper geometry: 2-D sheets") for c in r["caveats"]), r["caveats"]
