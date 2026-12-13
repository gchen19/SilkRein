"""Detect/emit + clean-lex for the window_comparator motif (dual-comparator
window detector). Mirrors test_sch_gd_opamp_inverting.py, plus the single-rail
vs dual-rail supply test the comparator family requires."""
from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog
from kicad_mcp.authoring.sch_gd.verification import golden
from kicad_mcp.authoring.symbol_lib import SymbolNotFound

FIXTURE = "window_comparator"
LM393 = "Comparator:LM393"


def _lib_present() -> bool:
    try:
        SymbolCatalog().ensure(LM393)
        return True
    except SymbolNotFound:
        return False


pytestmark = pytest.mark.skipif(
    not _lib_present(), reason="KiCad Comparator library not installed")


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
    from kicad_mcp.authoring.sch_gd.layer2_templates.window_comparator import (
        WindowComparatorPrimitive,
    )
    return WindowComparatorPrimitive()


# --- a minimal inline window comparator (single-rail; V− tied to GND) ---------
def _single_rail_spec(vneg_net: str = "GND") -> dict:
    """Two LM393 gates, a 3-R bias string, tied OUTs + pull-up. ``vneg_net`` is the
    comparator V− net: ``GND`` (single-rail) or a dedicated rail (dual-rail)."""
    gnd_nodes = [["R3", "2"]]
    nets = [
        {"name": "VREF", "nodes": [["R1", "1"]]},
        {"name": "THR_HI", "nodes": [["R1", "2"], ["R2", "1"], ["U1", "3"]]},
        {"name": "THR_LO", "nodes": [["R2", "2"], ["R3", "1"], ["U2", "2"]]},
        {"name": "VIN", "nodes": [["U1", "2"], ["U2", "3"]]},
        {"name": "FLAG", "nodes": [["U1", "1"], ["U2", "1"], ["Rpu", "2"]]},
        {"name": "VCC", "nodes": [["U1", "8"], ["U2", "8"], ["Rpu", "1"]]},
    ]
    if vneg_net == "GND":
        gnd_nodes = [["U1", "4"], ["U2", "4"], ["R3", "2"]]   # single-rail: V− IS GND
    else:
        nets.append({"name": vneg_net, "nodes": [["U1", "4"], ["U2", "4"]]})
    nets.append({"name": "GND", "nodes": gnd_nodes})
    return {
        "_lib_symbols": {},
        "parts": [
            {"ref": "U1", "value": "LM393", "symbol": LM393, "footprint": "SOIC-8",
             "at_mm": [120.0, 92.0]},
            {"ref": "U2", "value": "LM393", "symbol": LM393, "footprint": "SOIC-8",
             "at_mm": [120.0, 112.0]},
            {"ref": "R1", "value": "10k", "symbol": "Device:R", "footprint": "0402",
             "at_mm": [98.0, 80.0]},
            {"ref": "R2", "value": "10k", "symbol": "Device:R", "footprint": "0402",
             "at_mm": [98.0, 92.0]},
            {"ref": "R3", "value": "10k", "symbol": "Device:R", "footprint": "0402",
             "at_mm": [98.0, 104.0]},
            {"ref": "Rpu", "value": "10k", "symbol": "Device:R", "footprint": "0402",
             "at_mm": [142.0, 92.0]},
        ],
        "nets": nets,
    }


def test_fixture_present():
    assert (golden.CORPUS / FIXTURE / "spec.json").exists()


def test_detect_fires_on_fixture():
    matches = _prim().detect(_ctx(golden.load_spec(FIXTURE)))
    assert len(matches) == 1
    m = matches[0].meta
    # two gates with tied OUTs; the THR_HI gate is the upper, THR_LO the lower.
    assert {m["upper"]["ref"], m["lower"]["ref"]} == {"U1", "U2"}
    assert m["flag_net"] == "FLAG"
    assert m["vin_net"] == "VIN"
    assert m["thr_hi"] == "THR_HI"
    assert m["thr_lo"] == "THR_LO"
    # the 3-R bias string is claimed (top→mid→bottom), plus the shared pull-up.
    assert {m["r_top"], m["r_mid"], m["r_bot"]} == {"R1", "R2", "R3"}
    assert m["rpu"] == "Rpu"
    # roles resolved by name/type, never pad number: LM393 OUT=1, −IN=2, +IN=3.
    assert m["upper"]["out_pad"] == "1"


def test_does_not_fire_on_hysteresis_comparator():
    """A SINGLE comparator gate with a positive-feedback Rf (OUT→+IN) is the
    hysteresis_comparator motif — the window recognizer needs TWO gates with
    tied OUTs and must NOT claim it."""
    assert _prim().detect(_ctx(golden.load_spec("hysteresis_comparator"))) == []


def test_does_not_fire_on_bias_string():
    """A bare 3-R divider feeding an IC stand-in (no comparator gates, no tied
    OUTs) is the bias_string motif's job."""
    assert _prim().detect(_ctx(golden.load_spec("bias_string"))) == []


def test_siblings_do_not_cross_fire_on_fixture():
    """hysteresis_comparator and bias_string must NOT fire on the window fixture
    (the window's reference rail VREF isn't a recognised power glyph, so the bias
    string never seeds; neither gate has an OUT→input feedback resistor)."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.bias_string import BiasStringPrimitive
    from kicad_mcp.authoring.sch_gd.layer2_templates.hysteresis_comparator import (
        HysteresisComparatorPrimitive,
    )
    ctx = _ctx(golden.load_spec(FIXTURE))
    assert HysteresisComparatorPrimitive().detect(ctx) == []
    assert BiasStringPrimitive().detect(ctx) == []


def test_owns_internal_nets_not_rails():
    """THR_HI / THR_LO / FLAG (and the sensed VIN, label-routed here) are OWNED
    and drawn as WIRE segments; GND and the VCC rail are LEFT to the router."""
    prim = _prim()
    ctx = _ctx(golden.load_spec(FIXTURE))
    m = prim.detect(ctx)[0]
    local = prim.emit(m, ctx)
    for net in ("THR_HI", "THR_LO", "FLAG", "VIN"):
        assert net in local.handled_nets
        assert any(w.net == net for w in local.wires), net
    assert "GND" not in local.handled_nets
    assert "VCC" not in local.handled_nets


def test_single_rail_emits_no_vneg_flag():
    """V− tied to GND (single-supply): detect fires and NO PWR_FLAG is dropped on
    V− — it IS ground, left to the power-symbol router (the op-amp family rule)."""
    spec = _single_rail_spec(vneg_net="GND")
    prim = _prim()
    ctx = _ctx(spec)
    matches = prim.detect(ctx)
    assert len(matches) == 1
    local = prim.emit(matches[0], ctx)
    # no PWR_FLAG sits on either comparator's V− pin tip (pad 4).
    from kicad_mcp.authoring.sch.geometry import pin_world_position
    for ref in ("U1", "U2"):
        vneg_tip = pin_world_position(ctx.part_at[ref], "4", ctx.catalog)
        for ps in local.power_symbols:
            assert not (ps.lib == "power:PWR_FLAG"
                        and abs(ps.at[0] - vneg_tip[0]) < 0.6
                        and abs(ps.at[1] - vneg_tip[1]) < 0.6), \
                f"single-rail V− on {ref} should carry NO PWR_FLAG"


def test_dual_rail_flags_vneg():
    """V− on a dedicated negative rail (unrecognised, non-ground) DOES get a
    PWR_FLAG on each comparator's V− pin (ERC power_pin_not_driven)."""
    spec = _single_rail_spec(vneg_net="VEE")
    prim = _prim()
    ctx = _ctx(spec)
    matches = prim.detect(ctx)
    assert len(matches) == 1
    local = prim.emit(matches[0], ctx)
    vee_flags = [ps for ps in local.power_symbols
                 if ps.lib == "power:PWR_FLAG" and ps.net == "VEE"]
    assert len(vee_flags) == 2, "each comparator's dedicated V− rail needs a flag"


def test_fixture_emits_clean_lex():
    """The motif's fixture emits no lethal/HARD under the production selector —
    an idiomatic, scorable window detector (stacked triangles, bias string on the
    reference side, tied open-drain OUTs up to the shared pull-up)."""
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.glue import run_on_spec
    from kicad_mcp.authoring.sch_gd.serialize import serialize
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose
    spec = golden.load_spec(FIXTURE)
    res = run_on_spec(spec)
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "b.kicad_sch"
        p.write_text(serialize(res.geometry, res.parts, res.catalog, **golden.SERIALIZE_KW))
        lex = tuple(diagnose(p, parse_spec(spec, strict=False))["lex"])
    assert lex[:2] == (0, 0), f"window-comparator fixture carries lethal/HARD: {lex}"
