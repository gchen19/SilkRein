"""Detect/emit + clean-lex for the opamp_inverting motif (inverting amplifier)."""
from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog
from kicad_mcp.authoring.sch_gd.verification import golden
from kicad_mcp.authoring.symbol_lib import SymbolNotFound

FIXTURE = "opamp_inverting"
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


def test_fixture_present():
    assert (golden.CORPUS / FIXTURE / "spec.json").exists()


def test_detect_fires_on_fixture():
    from kicad_mcp.authoring.sch_gd.layer2_templates.opamp_inverting import OpampInvertingPrimitive
    matches = OpampInvertingPrimitive().detect(_ctx(golden.load_spec(FIXTURE)))
    assert len(matches) == 1
    m = matches[0]
    assert m.anchor.ref == "U1"
    # Roles resolved by name/type, not number: OUT=1, −IN=2, +IN=3 for LM358.
    assert (m.meta["out_pad"], m.meta["inn_pad"], m.meta["inp_pad"]) == ("1", "2", "3")
    # Inverting signature: OUT and −IN are DISTINCT nets (Rf in the feedback slot),
    # +IN is grounded, and the −IN virtual-ground node carries Rf + Rin.
    assert m.meta["out_net"] == "OUT"
    assert m.meta["inn_net"] == "NINV"
    assert m.meta["inp_net"] == "GND"
    assert m.meta["in_net"] == "V_IN"
    assert m.meta["rf_ref"] == "Rf"
    assert m.meta["rin_ref"] == "Rin"


def test_does_not_fire_on_buffer():
    """A unity-gain buffer (OUT≡−IN, no feedback passive) is the opamp_buffer
    motif's job — the inverting recognizer must NOT claim it."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.opamp_inverting import OpampInvertingPrimitive
    spec = {
        "_lib_symbols": {},
        "parts": [
            {"ref": "U1", "value": "LM358", "symbol": LM358, "footprint": "SOIC-8",
             "at_mm": [110.0, 90.0]},
        ],
        "nets": [
            {"name": "VIN", "nodes": [["U1", "3"]]},
            {"name": "OUT", "nodes": [["U1", "1"], ["U1", "2"]]},
        ],
    }
    assert OpampInvertingPrimitive().detect(_ctx(spec)) == []


def test_does_not_fire_on_noninverting_amp():
    """A non-inverting amp carries the SIGNAL on +IN and a divider Rg→GND on −IN.
    Its +IN is NOT a ground reference, so the inverting recognizer must skip it."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.opamp_inverting import OpampInvertingPrimitive
    spec = {
        "_lib_symbols": {},
        "parts": [
            {"ref": "U1", "value": "LM358", "symbol": LM358, "footprint": "SOIC-8",
             "at_mm": [110.0, 90.0]},
            {"ref": "Rg", "value": "10k", "symbol": "Device:R", "footprint": "0402",
             "at_mm": [95.0, 95.0]},
            {"ref": "Rf", "value": "100k", "symbol": "Device:R", "footprint": "0402",
             "at_mm": [110.0, 80.0]},
        ],
        "nets": [
            # +IN carries the signal (not GND) → not an inverting amp.
            {"name": "VIN", "nodes": [["U1", "3"]]},
            {"name": "NINV", "nodes": [["Rg", "1"], ["U1", "2"], ["Rf", "1"]]},
            {"name": "GND", "nodes": [["Rg", "2"]]},
            {"name": "OUT", "nodes": [["U1", "1"], ["Rf", "2"]]},
        ],
    }
    assert OpampInvertingPrimitive().detect(_ctx(spec)) == []


def test_feedback_is_a_drawn_wire():
    """The OUT and −IN (NINV) feedback nets are OWNED (handled_nets) and drawn as
    WIRE segments, not label-routed — the W1 wire-vs-label fix."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.opamp_inverting import OpampInvertingPrimitive
    prim = OpampInvertingPrimitive()
    ctx = _ctx(golden.load_spec(FIXTURE))
    m = prim.detect(ctx)[0]
    local = prim.emit(m, ctx)
    assert m.meta["out_net"] in local.handled_nets
    assert m.meta["inn_net"] in local.handled_nets
    assert any(w.net == m.meta["out_net"] for w in local.wires)
    assert any(w.net == m.meta["inn_net"] for w in local.wires)


def test_fixture_emits_clean_lex():
    """The motif's fixture emits no lethal/HARD under the production selector —
    an idiomatic, scorable inverting amp (the +IN→GND rail and the V+ bypass stub
    are kept un-crossed by the auto-selected lever combo)."""
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.glue import run_on_spec
    from kicad_mcp.authoring.sch_gd.serialize import serialize
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose
    spec = golden.load_spec(FIXTURE)
    res = run_on_spec(spec)
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "b.kicad_sch"
        p.write_text(serialize(res.geometry, res.parts, res.catalog, **golden.SERIALIZE_KW,
                  # SR-2314's ship-only PWR_FLAG turn, as the public writer and the
                  # golden harness serialize (SR-2059: the eyeball lens now prices a
                  # flag drawn back into the op-amp's V± pin, which this turn clears).
                  turn_flags_off_own_pin=True))
        d = diagnose(p, parse_spec(spec, strict=False))
        lex = tuple(d["lex"])
    # SR-2177: the eyeball lens prices a label drawn along its own wire or pin
    # line (HARD ``label_struck_by_own_wire``). This sheet carries 1, each
    # confirmed against the kicad-cli SVG ink; they are the carrier SR-2209
    # clears. More of them, or any other LETHAL/HARD, still fails.
    struck = sum(v["kind"] == "label_struck_by_own_wire" for v in d["violations"])
    assert struck <= 1, f"struck labels grew: {struck}"
    lex = (lex[0], lex[1] - struck, *lex[2:])
    assert lex[:2] == (0, 0), f"inverting-amp fixture carries lethal/HARD: {lex}"


# --- SR-106: single-rail retrofit (V- == GND skips the PWR_FLAG) ---------------


def _single_rail_spec() -> dict:
    """Single-rail inverting amp: V- (pin 4) tied to GND, only a V+ decap."""
    return {
        "_lib_symbols": {},
        "parts": [
            {"ref": "U1", "value": "LM358", "symbol": LM358, "footprint": "SOIC-8",
             "at_mm": [110.0, 90.0]},
            {"ref": "Rin", "value": "10k", "symbol": "Device:R", "footprint": "0402",
             "at_mm": [92.0, 87.0], "rotation_deg": 90.0},
            {"ref": "Rf", "value": "100k", "symbol": "Device:R", "footprint": "0402",
             "at_mm": [110.0, 76.0], "rotation_deg": 90.0},
            {"ref": "Cvp", "value": "100nF", "symbol": "Device:C", "footprint": "0402",
             "at_mm": [124.0, 96.0], "role": "decoupling"},
        ],
        "nets": [
            {"name": "V_IN", "nodes": [["Rin", "1"]]},
            {"name": "NINV", "nodes": [["Rin", "2"], ["U1", "2"], ["Rf", "1"]]},
            {"name": "OUT", "nodes": [["U1", "1"], ["Rf", "2"]]},
            {"name": "GND", "nodes": [["U1", "3"], ["U1", "4"], ["Cvp", "2"]]},
            {"name": "V+", "nodes": [["U1", "8"], ["Cvp", "1"]]},
        ],
    }


def test_dual_rail_flags_vneg():
    """Control: the dual-rail fixture still drops a PWR_FLAG on V-."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.opamp_inverting import OpampInvertingPrimitive
    prim = OpampInvertingPrimitive()
    ctx = _ctx(golden.load_spec(FIXTURE))
    m = prim.detect(ctx)[0]
    local = prim.emit(m, ctx)
    flag_nets = {ps.net for ps in local.power_symbols}
    assert m.meta["vneg_net"] in flag_nets


def test_single_rail_detects_and_skips_vneg_flag():
    """SINGLE-RAIL (SR-106): detect still fires; NO PWR_FLAG on the GND-tied V-."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.opamp_inverting import OpampInvertingPrimitive
    prim = OpampInvertingPrimitive()
    ctx = _ctx(_single_rail_spec())
    matches = prim.detect(ctx)
    assert len(matches) == 1
    m = matches[0]
    assert m.meta["vneg_net"] == "GND"
    local = prim.emit(m, ctx)
    flag_nets = {ps.net for ps in local.power_symbols}
    assert "V+" in flag_nets
    assert "GND" not in flag_nets
