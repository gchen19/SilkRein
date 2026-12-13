"""Scope A — wire-on-body / different-net crossing emit-block.

A wire drawn THROUGH a foreign component body, RIDING a body edge, or a
DIFFERENT-net wire×wire crossing reads as a connection KiCad never makes (no
junction ⇒ ERC 0/0). This gate (``_scan_lethal_wire_on_body`` + the
``strict_wire_on_body`` flag) surfaces them on every build (report-only) and can
REFUSE to emit when strict — the faithful, net-exact, own-connected-body-exempt
production LETHAL the prior scaffold-only ratchet escalates. Gold = 0 on all 8.
See design/sch_gd_scope_A_lethal_wire_hardening_2026-06-08.md.
"""
from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path

import pytest

from kicad_mcp.authoring import _scan_lethal_wire_on_body, build_project
from kicad_mcp.authoring.sch.boundary_score import (
    WIRE_BODY_KINDS, ViolationKind, wire_body_counts, score_schematic)

_FX = Path(__file__).parent / "datasets" / "hand_authored_references"
_CORPUS = ["bq25622_charger", "crystal_load_caps", "crystal_rotated",
           "dual_ldo_power_tree", "four_sided_chip", "mcu_quad_decoupling",
           "opamp_inverter", "signal_bus_crossing"]


def _sheet_dir(src_sch: Path, name: str) -> Path:
    d = Path(tempfile.mkdtemp())
    shutil.copy(src_sch, d / f"{name}.kicad_sch")
    return d


def test_wire_body_kinds_constant():
    """The Scope-A LETHAL family is exactly through-body + different-net crossing
    (own-body / same-net are excluded by the classifier, not by this constant)."""
    assert WIRE_BODY_KINDS == (
        ViolationKind.WIRE_THROUGH_BODY, ViolationKind.INTER_NET_WIRE_CROSSING)


@pytest.mark.parametrize("name", _CORPUS)
def test_scan_wire_on_body_gold_clean_passes_strict(name):
    """The GOLD hand-wired references carry ZERO wire-through-body / wire-on-body /
    different-net crossing → report all-zero AND strict PASSES (no raise). This is
    the existence proof that 0 is reachable — the terminal state the ratchet drives
    every design toward (and the bar ``test_gold_no_wire_over_pin_stub`` family
    asserts for the detector)."""
    gold = _FX / name / "hand_wired.kicad_sch"
    if not gold.exists():
        pytest.skip("hand_authored_references corpus not available")
    d = _sheet_dir(gold, name)
    rep = _scan_lethal_wire_on_body(d, strict_wire_on_body=True)  # strict + clean → ok
    assert rep == {"wire_through_body": 0, "wire_on_body": 0, "cross": 0,
                   "total": 0, "items": []}


def test_wire_body_counts_net_exact_and_own_body_exempt():
    """``wire_body_counts`` is net-exact: a wire through its OWN connected body is
    demoted to a COSMETIC structural stub by the classifier (so WIRE_THROUGH_BODY is
    foreign-body only), and a same-net crossing classifies as SAME_NET_WIRE_CROSSING
    (excluded). Verified on a gold sheet — both counts 0."""
    gold = _FX / "crystal_rotated" / "hand_wired.kicad_sch"
    if not gold.exists():
        pytest.skip("hand_authored_references corpus not available")
    sc = score_schematic(gold, detect_net_merge=True, detect_overlay_short=True)
    wtb, cross = wire_body_counts(sc)
    assert (wtb, cross) == (0, 0)


def test_scan_wire_on_body_dirty_reports_and_raises():
    """A built schematic that still carries a different-net crossing is surfaced by
    report-only (with item detail) and REFUSED by strict; a per-design floor >= the
    count is the Strategy-B ratchet escape hatch. Uses a synthetic two-wire crossing
    sheet so the test is independent of which fixtures still carry a residual."""
    # Two DIFFERENT-net wires crossing at an interior point, no junction → a
    # different-net crossing the gate must flag. Built as a minimal .kicad_sch with
    # two labelled wires whose interiors cross.
    sch = """(kicad_sch (version 20250114) (generator test)
  (wire (pts (xy 100 100) (xy 120 100)) (stroke (width 0)) (uuid a))
  (wire (pts (xy 110 90) (xy 110 110)) (stroke (width 0)) (uuid b))
  (label "NETA" (at 100 100 0) (uuid la))
  (label "NETB" (at 110 90 0) (uuid lb))
)
"""
    d = Path(tempfile.mkdtemp())
    (d / "cross.kicad_sch").write_text(sch)
    rep = _scan_lethal_wire_on_body(d, strict_wire_on_body=False)  # report-only
    assert rep["cross"] >= 1 and rep["total"] >= 1
    assert rep["items"] and {"sheet", "kind", "description"} <= set(rep["items"][0])

    with pytest.raises(ValueError, match="wire-on-body/crossing"):
        _scan_lethal_wire_on_body(d, strict_wire_on_body=True)

    # Strategy-B escape hatch: floor >= count does NOT raise.
    ok = _scan_lethal_wire_on_body(d, strict_wire_on_body=True, floor=rep["total"])
    assert ok["total"] == rep["total"]


def test_build_project_surfaces_wire_on_body_field():
    """build_project's result carries a well-formed lethal_wire_on_body report on
    every build (report-only by default — the field is always present)."""
    spec = {
        "parts": [
            {"ref": "U1", "value": "MCU", "symbol": "Connector_Generic:Conn_01x04",
             "footprint": "SOIC-8", "at_mm": [100.0, 100.0]},
            {"ref": "R1", "value": "10k", "symbol": "Device:R",
             "footprint": "0402", "at_mm": [120.0, 100.0]},
        ],
        "nets": [
            {"name": "VCC", "nodes": [["U1", "1"], ["R1", "1"]]},
            {"name": "OUT", "nodes": [["U1", "2"], ["R1", "2"]]},
        ],
    }
    out = Path(tempfile.mkdtemp())
    res = build_project(spec, out, project_name="wob_smoke", strict_footprints=False)
    assert res["ok"]
    wob = res["lethal_wire_on_body"]
    assert {"wire_through_body", "wire_on_body", "cross", "total", "items"} <= set(wob)
    assert all(isinstance(wob[k], int)
               for k in ("wire_through_body", "wire_on_body", "cross", "total"))
