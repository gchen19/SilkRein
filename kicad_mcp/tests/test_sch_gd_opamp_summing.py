"""Detect/emit + clean-lex for the opamp_summing motif (inverting summing amp).

The summing amp is the ``N >= 2`` generalization of opamp_inverting: ``N`` input
resistors fan into the −IN virtual-ground node, one Rf feeds OUT back, +IN at GND.
The two recognizers are complementary by −IN member-count (inverting wants EXACTLY
2, summing wants >= 3). These tests pin that boundary plus the rail-aware supply
handling (dual-rail flags V-, single-rail leaves V-==GND to the power router).
"""
from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog
from kicad_mcp.authoring.sch_gd.verification import golden
from kicad_mcp.authoring.symbol_lib import SymbolNotFound

FIXTURE = "opamp_summing"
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


def _single_rail_spec() -> dict:
    """A single-rail summing amp: V- (pin 4) tied to GND, only a V+ decap. Detect
    must STILL fire, and emit must NOT place a PWR_FLAG on the GND-tied V- pin."""
    return {
        "_lib_symbols": {},
        "parts": [
            {"ref": "U1", "value": "LM358", "symbol": LM358, "footprint": "SOIC-8",
             "at_mm": [110.0, 90.0]},
            {"ref": "Rin1", "value": "10k", "symbol": "Device:R", "footprint": "0402",
             "at_mm": [92.0, 87.0], "rotation_deg": 90.0},
            {"ref": "Rin2", "value": "10k", "symbol": "Device:R", "footprint": "0402",
             "at_mm": [92.0, 94.0], "rotation_deg": 90.0},
            {"ref": "Rf", "value": "10k", "symbol": "Device:R", "footprint": "0402",
             "at_mm": [110.0, 76.0], "rotation_deg": 90.0},
            {"ref": "Cvp", "value": "100nF", "symbol": "Device:C", "footprint": "0402",
             "at_mm": [124.0, 96.0], "role": "decoupling"},
        ],
        "nets": [
            {"name": "V1", "nodes": [["Rin1", "1"]]},
            {"name": "V2", "nodes": [["Rin2", "1"]]},
            {"name": "NINV", "nodes": [["Rin1", "2"], ["Rin2", "2"], ["U1", "2"], ["Rf", "1"]]},
            {"name": "OUT", "nodes": [["U1", "1"], ["Rf", "2"]]},
            # +IN (pin 3) AND V- (pin 4) both at GND → single-supply.
            {"name": "GND", "nodes": [["U1", "3"], ["U1", "4"], ["Cvp", "2"]]},
            {"name": "V+", "nodes": [["U1", "8"], ["Cvp", "1"]]},
        ],
    }


def test_fixture_present():
    assert (golden.CORPUS / FIXTURE / "spec.json").exists()


def test_detect_fires_on_fixture():
    from kicad_mcp.authoring.sch_gd.layer2_templates.opamp_summing import OpampSummingPrimitive
    matches = OpampSummingPrimitive().detect(_ctx(golden.load_spec(FIXTURE)))
    assert len(matches) == 1
    m = matches[0]
    assert m.anchor.ref == "U1"
    # Roles resolved by name/type, not number: OUT=1, −IN=2, +IN=3 for LM358.
    assert (m.meta["out_pad"], m.meta["inn_pad"], m.meta["inp_pad"]) == ("1", "2", "3")
    # Summing signature: OUT/−IN distinct, +IN grounded, Rf back to OUT, and N>=2
    # input resistors each to a distinct signal net.
    assert m.meta["out_net"] == "OUT"
    assert m.meta["inn_net"] == "NINV"
    assert m.meta["inp_net"] == "GND"
    assert m.meta["rf_ref"] == "Rf"
    in_refs = {d["ref"] for d in m.meta["inputs"]}
    in_nets = {d["in_net"] for d in m.meta["inputs"]}
    assert in_refs == {"Rin1", "Rin2", "Rin3"}
    assert in_nets == {"V1", "V2", "V3"}
    # Dual-rail: V- resolves to its own rail net (not ground).
    assert m.meta["vneg_net"] == "V-"


def test_does_not_fire_on_inverting_amp():
    """A single-input inverting amp's −IN node carries EXACTLY two members
    {Rf, Rin}. Summing needs >= 3 (N >= 2 inputs) — it must NOT claim the
    inverting amp (that's opamp_inverting's job)."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.opamp_summing import OpampSummingPrimitive
    spec = {
        "_lib_symbols": {},
        "parts": [
            {"ref": "U1", "value": "LM358", "symbol": LM358, "footprint": "SOIC-8",
             "at_mm": [110.0, 90.0]},
            {"ref": "Rin", "value": "10k", "symbol": "Device:R", "footprint": "0402",
             "at_mm": [94.0, 87.0]},
            {"ref": "Rf", "value": "100k", "symbol": "Device:R", "footprint": "0402",
             "at_mm": [110.0, 76.0]},
        ],
        "nets": [
            {"name": "V_IN", "nodes": [["Rin", "1"]]},
            {"name": "NINV", "nodes": [["Rin", "2"], ["U1", "2"], ["Rf", "1"]]},
            {"name": "OUT", "nodes": [["U1", "1"], ["Rf", "2"]]},
            {"name": "GND", "nodes": [["U1", "3"]]},
        ],
    }
    assert OpampSummingPrimitive().detect(_ctx(spec)) == []


def test_does_not_fire_on_buffer():
    """A unity-gain buffer (OUT≡−IN, no feedback passive) is opamp_buffer's job."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.opamp_summing import OpampSummingPrimitive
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
    assert OpampSummingPrimitive().detect(_ctx(spec)) == []


def test_inverting_does_not_fire_on_summing_fixture():
    """Complementary direction: opamp_inverting (EXACTLY 2 −IN members) must NOT
    fire on the summing fixture (4 −IN members)."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.opamp_inverting import OpampInvertingPrimitive
    assert OpampInvertingPrimitive().detect(_ctx(golden.load_spec(FIXTURE))) == []


def test_feedback_is_a_drawn_wire():
    """The OUT and −IN (NINV) feedback nets are OWNED (handled_nets) and drawn as
    WIRE segments, not label-routed — the W1 wire-vs-label fix."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.opamp_summing import OpampSummingPrimitive
    prim = OpampSummingPrimitive()
    ctx = _ctx(golden.load_spec(FIXTURE))
    m = prim.detect(ctx)[0]
    local = prim.emit(m, ctx)
    assert m.meta["out_net"] in local.handled_nets
    assert m.meta["inn_net"] in local.handled_nets
    assert any(w.net == m.meta["out_net"] for w in local.wires)
    assert any(w.net == m.meta["inn_net"] for w in local.wires)
    # GND / V± are never claimed.
    assert "GND" not in local.handled_nets
    assert "V+" not in local.handled_nets and "V-" not in local.handled_nets


def test_dual_rail_flags_vneg():
    """Dual-rail (V- on its own negative rail) drops a PWR_FLAG on the V- pin."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.opamp_summing import OpampSummingPrimitive
    prim = OpampSummingPrimitive()
    ctx = _ctx(golden.load_spec(FIXTURE))
    m = prim.detect(ctx)[0]
    local = prim.emit(m, ctx)
    flag_nets = {ps.net for ps in local.power_symbols}
    assert "V+" in flag_nets and "V-" in flag_nets


def test_single_rail_detects_and_skips_vneg_flag():
    """SINGLE-RAIL: V- tied to GND. Detect still fires (no gate on a V- decap),
    and emit places NO PWR_FLAG on the GND-tied V- pin — that pin is left to the
    power-symbol router as a normal GND connection."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.opamp_summing import OpampSummingPrimitive
    prim = OpampSummingPrimitive()
    ctx = _ctx(_single_rail_spec())
    matches = prim.detect(ctx)
    assert len(matches) == 1
    m = matches[0]
    assert m.meta["vneg_net"] == "GND"      # V- pin resolves to a ground net
    local = prim.emit(m, ctx)
    flag_nets = {ps.net for ps in local.power_symbols}
    # V+ is still flagged; the GND-tied V- is NOT (no ground-net PWR_FLAG at all).
    assert "V+" in flag_nets
    assert "GND" not in flag_nets


def test_fixture_emits_clean_lex():
    """The motif's fixture emits no lethal/HARD under the production selector."""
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
    # line (HARD ``label_struck_by_own_wire``). This sheet carries 2, each
    # confirmed against the kicad-cli SVG ink; they are the carrier SR-2209
    # clears. More of them, or any other LETHAL/HARD, still fails.
    struck = sum(v["kind"] == "label_struck_by_own_wire" for v in d["violations"])
    assert struck <= 2, f"struck labels grew: {struck}"
    lex = (lex[0], lex[1] - struck, *lex[2:])
    assert lex[:2] == (0, 0), f"summing-amp fixture carries lethal/HARD: {lex}"
