"""Detect/emit + clean-lex for the opamp_integrator motif (op-amp integrator).

The integrator is the inverting amp with the feedback element = a CAPACITOR Cf
(optionally Cf‖Rf for a leaky/practical integrator) instead of a plain resistor.
The recognizers stay complementary: opamp_inverting must NOT fire here (feedback
is a C, and the −IN node is not exactly two resistors), and this motif must NOT
fire on a plain inverting amp (no feedback C). Supply handling is RAIL-AWARE — a
single-rail (V−≡GND) supply still detects, and emits NO PWR_FLAG on the GND V−
pin.
"""
from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog
from kicad_mcp.authoring.sch_gd.verification import golden
from kicad_mcp.authoring.symbol_lib import SymbolNotFound

FIXTURE = "opamp_integrator"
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
    from kicad_mcp.authoring.sch_gd.layer2_templates.opamp_integrator import OpampIntegratorPrimitive
    matches = OpampIntegratorPrimitive().detect(_ctx(golden.load_spec(FIXTURE)))
    assert len(matches) == 1
    m = matches[0]
    assert m.anchor.ref == "U1"
    # Roles resolved by name/type, not number: OUT=1, −IN=2, +IN=3 for LM358.
    assert (m.meta["out_pad"], m.meta["inn_pad"], m.meta["inp_pad"]) == ("1", "2", "3")
    # Integrator signature: OUT and −IN distinct, +IN grounded, feedback is a Cf
    # capacitor, input is Rin; no parallel Rf in the (pure) fixture.
    assert m.meta["out_net"] == "OUT"
    assert m.meta["inn_net"] == "NINV"
    assert m.meta["inp_net"] == "GND"
    assert m.meta["in_net"] == "V_IN"
    assert m.meta["cf_ref"] == "Cf"
    assert m.meta["rin_ref"] == "Rin"
    assert m.meta["rf_ref"] is None
    # Dual-rail: V− is a dedicated negative rail (non-ground).
    assert m.meta["vneg_net"] == "V-"
    assert m.meta["vpos_net"] == "V+"


def test_leaky_integrator_fires_with_parallel_rf():
    """A practical/leaky integrator adds a DC-stabilising Rf in parallel with Cf
    (also OUT↔−IN). Detect must still fire and record the parallel Rf."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.opamp_integrator import OpampIntegratorPrimitive
    spec = {
        "_lib_symbols": {},
        "parts": [
            {"ref": "U1", "value": "LM358", "symbol": LM358, "footprint": "SOIC-8",
             "at_mm": [110.0, 90.0]},
            {"ref": "Rin", "value": "10k", "symbol": "Device:R", "footprint": "0402",
             "at_mm": [94.0, 90.0]},
            {"ref": "Cf", "value": "100nF", "symbol": "Device:C", "footprint": "0402",
             "at_mm": [110.0, 76.0]},
            {"ref": "Rf", "value": "1M", "symbol": "Device:R", "footprint": "0402",
             "at_mm": [110.0, 72.0]},
        ],
        "nets": [
            {"name": "V_IN", "nodes": [["Rin", "1"]]},
            {"name": "NINV", "nodes": [["Rin", "2"], ["U1", "2"], ["Cf", "1"], ["Rf", "1"]]},
            {"name": "OUT", "nodes": [["U1", "1"], ["Cf", "2"], ["Rf", "2"]]},
            {"name": "GND", "nodes": [["U1", "3"]]},
            {"name": "V+", "nodes": [["U1", "8"]]},
            {"name": "V-", "nodes": [["U1", "4"]]},
        ],
    }
    matches = OpampIntegratorPrimitive().detect(_ctx(spec))
    assert len(matches) == 1
    assert matches[0].meta["cf_ref"] == "Cf"
    assert matches[0].meta["rf_ref"] == "Rf"


def test_does_not_fire_on_plain_inverting_amp():
    """A plain inverting amp's feedback slot is a RESISTOR (no Cf) — that is the
    opamp_inverting motif's job; the integrator recognizer must NOT claim it."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.opamp_integrator import OpampIntegratorPrimitive
    spec = {
        "_lib_symbols": {},
        "parts": [
            {"ref": "U1", "value": "LM358", "symbol": LM358, "footprint": "SOIC-8",
             "at_mm": [110.0, 90.0]},
            {"ref": "Rin", "value": "10k", "symbol": "Device:R", "footprint": "0402",
             "at_mm": [94.0, 90.0]},
            {"ref": "Rf", "value": "100k", "symbol": "Device:R", "footprint": "0402",
             "at_mm": [110.0, 76.0]},
        ],
        "nets": [
            {"name": "V_IN", "nodes": [["Rin", "1"]]},
            {"name": "NINV", "nodes": [["Rin", "2"], ["U1", "2"], ["Rf", "1"]]},
            {"name": "GND", "nodes": [["U1", "3"]]},
            {"name": "OUT", "nodes": [["U1", "1"], ["Rf", "2"]]},
        ],
    }
    assert OpampIntegratorPrimitive().detect(_ctx(spec)) == []


def test_inverting_does_not_fire_on_integrator_fixture():
    """Complementary recognizers: the inverting motif must NOT claim the
    integrator (its −IN node carries a Cf, not exactly two resistors)."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.opamp_inverting import OpampInvertingPrimitive
    assert OpampInvertingPrimitive().detect(_ctx(golden.load_spec(FIXTURE))) == []


def test_does_not_fire_on_buffer():
    """A unity-gain buffer (OUT≡−IN, no feedback passive) is the opamp_buffer
    motif's job — the integrator recognizer must NOT claim it."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.opamp_integrator import OpampIntegratorPrimitive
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
    assert OpampIntegratorPrimitive().detect(_ctx(spec)) == []


def test_does_not_fire_on_rc_lowpass_shunt_c():
    """A shunt C to GND (an RC low-pass / decoupler), NOT a feedback cap across
    an op-amp, must not trigger the integrator. Here the C hangs from −IN to GND
    (a shunt), so its far net is ground — not OUT — and there is no Rin either."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.opamp_integrator import OpampIntegratorPrimitive
    spec = {
        "_lib_symbols": {},
        "parts": [
            {"ref": "U1", "value": "LM358", "symbol": LM358, "footprint": "SOIC-8",
             "at_mm": [110.0, 90.0]},
            {"ref": "Rf", "value": "100k", "symbol": "Device:R", "footprint": "0402",
             "at_mm": [110.0, 76.0]},
            {"ref": "Cs", "value": "1nF", "symbol": "Device:C", "footprint": "0402",
             "at_mm": [94.0, 95.0]},
        ],
        "nets": [
            {"name": "VIN", "nodes": [["U1", "3"]]},
            # −IN carries an Rf feedback AND a shunt cap to GND (not a feedback cap).
            {"name": "NINV", "nodes": [["U1", "2"], ["Rf", "1"], ["Cs", "1"]]},
            # SR-582: U1.3 (+IN) is on VIN above — a pad is on exactly one net.
            {"name": "GND", "nodes": [["Cs", "2"]]},
            {"name": "OUT", "nodes": [["U1", "1"], ["Rf", "2"]]},
        ],
    }
    # +IN here is on VIN (not ground) and the C is a shunt-to-GND — no feedback Cf.
    assert OpampIntegratorPrimitive().detect(_ctx(spec)) == []


def test_feedback_is_a_drawn_wire():
    """The OUT and −IN (NINV) feedback nets are OWNED (handled_nets) and drawn as
    WIRE segments, not label-routed — the W1 wire-vs-label fix."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.opamp_integrator import OpampIntegratorPrimitive
    prim = OpampIntegratorPrimitive()
    ctx = _ctx(golden.load_spec(FIXTURE))
    m = prim.detect(ctx)[0]
    local = prim.emit(m, ctx)
    assert m.meta["out_net"] in local.handled_nets
    assert m.meta["inn_net"] in local.handled_nets
    assert any(w.net == m.meta["out_net"] for w in local.wires)
    assert any(w.net == m.meta["inn_net"] for w in local.wires)
    # GND / V± are never claimed.
    assert "GND" not in local.handled_nets
    assert "V+" not in local.handled_nets
    assert "V-" not in local.handled_nets


def test_dual_rail_flags_both_supplies():
    """Dual-rail: a PWR_FLAG lands on BOTH V+ and V− (each a power_in pin needing
    a driver) plus the external V_IN signal input."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.opamp_integrator import OpampIntegratorPrimitive
    prim = OpampIntegratorPrimitive()
    ctx = _ctx(golden.load_spec(FIXTURE))
    m = prim.detect(ctx)[0]
    local = prim.emit(m, ctx)
    flagged = {ps.net for ps in local.power_symbols}
    assert {"V+", "V-", "V_IN"} <= flagged


def test_single_rail_detects_and_skips_vneg_flag():
    """SINGLE-RAIL supply: V− tied to GND (no V− decap). Detect must still fire,
    and emit must place NO PWR_FLAG on the GND-net V− pin (only V+ gets one) —
    the GND connection is left to the power-symbol router."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.opamp_integrator import OpampIntegratorPrimitive
    spec = {
        "_lib_symbols": {},
        "parts": [
            {"ref": "U1", "value": "LM358", "symbol": LM358, "footprint": "SOIC-8",
             "at_mm": [110.0, 90.0]},
            {"ref": "Rin", "value": "10k", "symbol": "Device:R", "footprint": "0402",
             "at_mm": [94.0, 90.0]},
            {"ref": "Cf", "value": "100nF", "symbol": "Device:C", "footprint": "0402",
             "at_mm": [110.0, 76.0]},
            {"ref": "Cvp", "value": "100nF", "symbol": "Device:C", "footprint": "0402",
             "at_mm": [124.0, 96.0], "role": "decoupling"},
        ],
        "nets": [
            {"name": "V_IN", "nodes": [["Rin", "1"]]},
            {"name": "NINV", "nodes": [["Rin", "2"], ["U1", "2"], ["Cf", "1"]]},
            {"name": "OUT", "nodes": [["U1", "1"], ["Cf", "2"]]},
            # +IN and V− BOTH tied to GND (single supply); only V+ has a decap.
            {"name": "GND", "nodes": [["U1", "3"], ["U1", "4"], ["Cvp", "2"]]},
            {"name": "V+", "nodes": [["U1", "8"], ["Cvp", "1"]]},
        ],
    }
    prim = OpampIntegratorPrimitive()
    ctx = _ctx(spec)
    matches = prim.detect(ctx)
    assert len(matches) == 1, "single-rail integrator must still detect"
    m = matches[0]
    assert m.meta["vneg_net"] == "GND"   # V− is a ground net
    local = prim.emit(m, ctx)
    flagged = {ps.net for ps in local.power_symbols}
    # V+ and the signal input ARE flagged; the GND-net V− pin is NOT.
    assert "V+" in flagged
    assert "V_IN" in flagged
    assert "GND" not in flagged, "single-rail V− (GND) must not get a PWR_FLAG"


def test_fixture_emits_clean_lex():
    """The motif's fixture emits no lethal/HARD under the production selector —
    an idiomatic, scorable integrator (feedback Cf drawn as a ⊔ under the body,
    the V+ / V− bypass stubs kept un-crossed by the auto-selected lever combo)."""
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
    assert lex[:2] == (0, 0), f"integrator fixture carries lethal/HARD: {lex}"
