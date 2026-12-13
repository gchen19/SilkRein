"""Issue SR-415 — build_project surfaces pin/pad disagreement as a WARNING.

Phase 11e shipped ``check_pin_pad_agreement`` but it was not wired into the
build. These tests pin the wiring: a part whose symbol pin count disagrees
with its footprint's pad count (the motif_test AFE bug — a 3-pin header on an
8-pad SOIC-8 land) lands in ``result["warnings"]`` alongside the SR-323
sourcing-backend warnings, and a clean spec stays quiet. Warning-only: the
build still succeeds — a strict-error flag is deferred until the corpus
mismatches are cleaned up.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest


def _stock_available() -> bool:
    from kicad_mcp.authoring import symbol_lib
    try:
        symbol_lib.extract_symbol_block("Connector_Generic:Conn_01x03")
        return True
    except Exception:
        return False


requires_stock = pytest.mark.skipif(
    not _stock_available(), reason="KiCad stock symbol libraries not installed")


MISMATCHED_SPEC = {
    "parts": [
        # The AFE bug class: a 3-pin header symbol on an 8-pad SOIC-8 land.
        {"ref": "J1", "value": "PWR_HDR", "footprint": "SOIC-8",
         "symbol": "Connector_Generic:Conn_01x03"},
        {"ref": "R1", "value": "10k", "footprint": "0603"},
    ],
    "nets": [
        {"name": "VIN", "nodes": [["J1", "1"], ["R1", "1"]]},
        {"name": "VOUT", "nodes": [["J1", "2"], ["R1", "2"]]},
        {"name": "GND", "nodes": [["J1", "3"]]},
    ],
}

CLEAN_SPEC = {
    "parts": [
        {"ref": "R1", "value": "10k", "footprint": "0603"},
        {"ref": "R2", "value": "10k", "footprint": "0603"},
    ],
    "nets": [
        {"name": "VIN", "nodes": [["R1", "1"]]},
        {"name": "VOUT", "nodes": [["R1", "2"], ["R2", "1"]]},
        {"name": "GND", "nodes": [["R2", "2"]]},
    ],
}


def _mismatch_warnings(result: dict) -> list[str]:
    return [w for w in result["warnings"] if "pin/pad mismatch" in w]


# --- build_project wiring ----------------------------------------------------


@requires_stock
def test_build_project_warns_on_pin_pad_mismatch(tmp_path):
    from kicad_mcp.authoring import build_project

    res = build_project(MISMATCHED_SPEC, tmp_path, project_name="afe_bug")
    assert res["ok"], "warning-only: a mismatch must never fail the build"
    warns = _mismatch_warnings(res)
    assert len(warns) == 1, res["warnings"]
    assert "J1" in warns[0]
    assert "3 pins" in warns[0] and "8 pads" in warns[0]
    # pads > pins is the direction that matters most (part doesn't fit).
    assert "more pads than pins" in warns[0]


@requires_stock
def test_build_project_clean_spec_has_no_mismatch_warning(tmp_path):
    from kicad_mcp.authoring import build_project

    res = build_project(CLEAN_SPEC, tmp_path, project_name="clean")
    assert res["ok"]
    assert _mismatch_warnings(res) == [], res["warnings"]


@requires_stock
def test_build_project_multi_sheet_path_warns_too(tmp_path):
    """The hierarchical (multi-sheet) return path carries the warning too."""
    from kicad_mcp.authoring import build_project

    spec = {
        "parts": [
            {"ref": "J1", "value": "PWR_HDR", "footprint": "SOIC-8",
             "symbol": "Connector_Generic:Conn_01x03", "sheet": "power"},
            {"ref": "R1", "value": "10k", "footprint": "0603",
             "sheet": "sense"},
        ],
        "nets": MISMATCHED_SPEC["nets"],
    }
    res = build_project(spec, tmp_path, project_name="hier")
    assert res["ok"]
    assert res.get("sub_sheets"), "expected the multi-sheet path"
    warns = _mismatch_warnings(res)
    assert len(warns) == 1 and "J1" in warns[0], res["warnings"]


# --- the helper itself -------------------------------------------------------


def _circuit_of(*parts: dict):
    return SimpleNamespace(parts=[SimpleNamespace(**p) for p in parts])


def test_helper_silent_on_unresolvable_sides():
    """Unknown is not wrong: an unresolvable symbol or footprint is silent."""
    from kicad_mcp.authoring import _pin_pad_agreement_warnings

    circuit = _circuit_of(
        {"ref": "U1", "symbol": "Custom_SYM:NOT_STOCK", "footprint": "SOIC-8"},
        {"ref": "U2", "symbol": "Device:R", "footprint": "SM1206POL"},
        {"ref": "U3", "symbol": None, "footprint": ""},
    )
    assert _pin_pad_agreement_warnings(circuit) == []


def test_helper_never_raises(monkeypatch):
    """A probe crash degrades to a single diagnostic, never an exception."""
    from kicad_mcp import authoring
    from kicad_mcp.authoring import symbol_resolver

    def boom(*a, **k):
        raise RuntimeError("kaboom")

    monkeypatch.setattr(symbol_resolver, "check_pin_pad_agreement", boom)
    circuit = _circuit_of({"ref": "R1", "symbol": "Device:R",
                           "footprint": "0603"})
    warns = authoring._pin_pad_agreement_warnings(circuit)
    # SR-3354: the diagnostic it always gave, then the sentence that calls it a defect
    assert len(warns) == 2 and warns[0] == "pin/pad agreement probe failed: kaboom"
    assert "defect in the check" in warns[1]
