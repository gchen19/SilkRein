"""Detect/emit + clean-lex for the opamp_noninverting motif (Rank 3 amplifier)."""
from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog
from kicad_mcp.authoring.sch_gd.verification import golden
from kicad_mcp.authoring.symbol_lib import SymbolNotFound

FIXTURE = "opamp_noninverting"
LM358 = "Amplifier_Operational:LM358"


def _lib_present() -> bool:
    try:
        SymbolCatalog().ensure(LM358)
        return True
    except SymbolNotFound:
        return False


pytestmark = pytest.mark.skipif(
    not _lib_present(), reason="KiCad Amplifier_Operational library not installed")


def _ctx(spec: dict):
    """Build a TemplateContext over a spec, the way glue.run_once does."""
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch.geometry import pin_world_position
    from kicad_mcp.authoring.sch_gd._util import _assign_extra_units, _catalog_for
    from kicad_mcp.authoring.sch_gd.layer2_templates import TemplateContext
    circuit = parse_spec(spec, strict=False)
    catalog = _catalog_for(circuit, spec.get("_lib_symbols", {}))
    parts = {p.ref: p for p in circuit.parts}
    _assign_extra_units(parts, circuit, catalog)

    def pin_world(ref, pad):
        part = parts.get(ref)
        if part is None:
            return None
        try:
            return pin_world_position(part, pad, catalog)
        except Exception:
            return None

    return TemplateContext(
        circuit=circuit, catalog=catalog, part_at=parts,
        pin_world=pin_world, symbol_of=lambda r: parts[r].symbol if r in parts else None)


def _prim():
    from kicad_mcp.authoring.sch_gd.layer2_templates.opamp_noninverting import (
        OpampNoninvertingPrimitive)
    return OpampNoninvertingPrimitive()


def test_fixture_present():
    assert (golden.CORPUS / FIXTURE / "spec.json").exists()


def test_detect_fires_on_fixture():
    matches = _prim().detect(_ctx(golden.load_spec(FIXTURE)))
    assert len(matches) == 1
    m = matches[0]
    assert m.anchor.ref == "U1"
    # Roles resolved by name/type, not number: OUT=1, −IN=2, +IN=3 for LM358.
    assert (m.meta["out_pad"], m.meta["inn_pad"], m.meta["inp_pad"]) == ("1", "2", "3")
    # Non-inverting signature: feedback Rf bridges OUT↔−IN, Rg drops −IN→GND,
    # the signal drives +IN.
    assert m.meta["out_net"] == "VOUT"
    assert m.meta["inn_net"] == "NINV"
    assert m.meta["in_net"] == "VIN"
    assert {m.meta["rf_ref"], m.meta["rg_ref"]} == {"Rf", "Rg"}


def test_does_not_steal_the_buffer():
    """The opamp_buffer fixture (OUT≡−IN short, NO divider) must NOT be claimed —
    the non-inverting recognizer requires a real Rf AND a real Rg-to-GND."""
    assert _prim().detect(_ctx(golden.load_spec("opamp_buffer"))) == []


def test_does_not_fire_on_inverting_amp():
    """A REAL LM358 inverting amp (signal enters via Rin to −IN, +IN at GND) is a
    different motif — the −IN ground-leg here is a SIGNAL series-R, not Rg→GND."""
    spec = {
        "_lib_symbols": {},
        "parts": [
            {"ref": "U1", "value": "LM358", "symbol": LM358, "footprint": "SOIC-8",
             "at_mm": [110.0, 90.0]},
            {"ref": "Rin", "value": "10k", "symbol": "Device:R", "footprint": "0402",
             "at_mm": [95.0, 92.0]},
            {"ref": "Rf", "value": "100k", "symbol": "Device:R", "footprint": "0402",
             "at_mm": [110.0, 80.0]},
        ],
        "nets": [
            {"name": "VIN", "nodes": [["Rin", "1"]]},
            {"name": "NINV", "nodes": [["Rin", "2"], ["U1", "2"], ["Rf", "1"]]},
            {"name": "GND", "nodes": [["U1", "3"]]},
            {"name": "OUT", "nodes": [["U1", "1"], ["Rf", "2"]]},
        ],
    }
    assert _prim().detect(_ctx(spec)) == []


def test_fixture_emits_clean_lex():
    """The motif's fixture emits no lethal/HARD — an idiomatic, scorable amp."""
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.glue import run_on_spec
    from kicad_mcp.authoring.sch_gd.serialize import serialize
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose
    spec = golden.load_spec(FIXTURE)
    res = run_on_spec(spec)
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "n.kicad_sch"
        p.write_text(serialize(res.geometry, res.parts, res.catalog, **golden.SERIALIZE_KW,
                  # SR-2314's ship-only PWR_FLAG turn, as the public writer and the
                  # golden harness serialize (SR-2059: the eyeball lens now prices a
                  # flag drawn back into the op-amp's V± pin, which this turn clears).
                  turn_flags_off_own_pin=True))
        lex = tuple(diagnose(p, parse_spec(spec, strict=False))["lex"])
    assert lex[:2] == (0, 0), f"noninverting fixture carries lethal/HARD: {lex}"


def test_feedback_and_divider_are_drawn_wires():
    """The OUT↔−IN feedback and the −IN divider node are OWNED (handled_nets) and
    drawn as WIRE segments, not label-routed — the W1 fix; GND is never claimed."""
    prim = _prim()
    ctx = _ctx(golden.load_spec(FIXTURE))
    m = prim.detect(ctx)[0]
    local = prim.emit(m, ctx)
    assert m.meta["out_net"] in local.handled_nets
    assert m.meta["inn_net"] in local.handled_nets
    assert "GND" not in local.handled_nets
    assert any(w.net == m.meta["out_net"] for w in local.wires)
    assert any(w.net == m.meta["inn_net"] for w in local.wires)
    # No vertical mirror — the gate keeps KiCad's default orientation (the buffer's
    # documented lesson: a gate mirror flips the V± unit and the decoupler then
    # shoves the bypass caps past the critical-attach radius).
    assert not local.placed_mirror


# --- SR-106: single-rail retrofit (V- == GND skips the PWR_FLAG) ---------------


def _single_rail_spec() -> dict:
    """Single-rail non-inverting amp: V- (pin 4) tied to GND, only a V+ decap."""
    return {
        "_lib_symbols": {},
        "parts": [
            {"ref": "U1", "value": "LM358", "symbol": LM358, "footprint": "SOIC-8",
             "at_mm": [110.0, 90.0]},
            {"ref": "Rg", "value": "10k", "symbol": "Device:R", "footprint": "0402",
             "at_mm": [98.0, 100.0], "rotation_deg": 0.0},
            {"ref": "Rf", "value": "100k", "symbol": "Device:R", "footprint": "0402",
             "at_mm": [110.0, 76.0], "rotation_deg": 90.0},
            {"ref": "Cvp", "value": "100nF", "symbol": "Device:C", "footprint": "0402",
             "at_mm": [124.0, 96.0], "role": "decoupling"},
        ],
        "nets": [
            {"name": "V_IN", "nodes": [["U1", "3"]]},
            {"name": "FB", "nodes": [["Rg", "2"], ["U1", "2"], ["Rf", "1"]]},
            {"name": "OUT", "nodes": [["U1", "1"], ["Rf", "2"]]},
            {"name": "GND", "nodes": [["Rg", "1"], ["U1", "4"], ["Cvp", "2"]]},
            {"name": "V+", "nodes": [["U1", "8"], ["Cvp", "1"]]},
        ],
    }


def test_dual_rail_flags_vneg():
    """Control: the dual-rail fixture still drops a PWR_FLAG on V-."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.opamp_noninverting import (
        OpampNoninvertingPrimitive)
    prim = OpampNoninvertingPrimitive()
    ctx = _ctx(golden.load_spec(FIXTURE))
    m = prim.detect(ctx)[0]
    local = prim.emit(m, ctx)
    flag_nets = {ps.net for ps in local.power_symbols}
    assert m.meta["vneg_net"] in flag_nets


def test_single_rail_detects_and_skips_vneg_flag():
    """SINGLE-RAIL (SR-106): detect still fires; NO PWR_FLAG on the GND-tied V-."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.opamp_noninverting import (
        OpampNoninvertingPrimitive)
    prim = OpampNoninvertingPrimitive()
    ctx = _ctx(_single_rail_spec())
    matches = prim.detect(ctx)
    assert len(matches) == 1
    m = matches[0]
    assert m.meta["vneg_net"] == "GND"
    local = prim.emit(m, ctx)
    flag_nets = {ps.net for ps in local.power_symbols}
    assert "V+" in flag_nets
    assert "GND" not in flag_nets
