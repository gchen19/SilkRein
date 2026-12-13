"""Detect/emit + clean-lex for the hysteresis_comparator motif (Schmitt trigger).

An inverting Schmitt trigger built on a REAL multi-unit comparator
(``Comparator:LM393``): the signal on −IN, an input/reference divider + a
positive-feedback ``Rf`` (OUT → +IN) on the threshold node, and an open-drain
pull-up. The recognizer keys off the OUT→+IN feedback bridge (the hysteresis
signature) so it never steals an op-amp gain stage (feedback to −IN / OUT≡−IN).
"""
from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog
from kicad_mcp.authoring.sch_gd.verification import golden
from kicad_mcp.authoring.symbol_lib import SymbolNotFound

FIXTURE = "hysteresis_comparator"
LM393 = "Comparator:LM393"
LM358 = "Amplifier_Operational:LM358"


def _lib_present(lib_id: str) -> bool:
    try:
        SymbolCatalog().ensure(lib_id)
        return True
    except SymbolNotFound:
        return False


pytestmark = pytest.mark.skipif(
    not _lib_present(LM393), reason="KiCad Comparator library not installed")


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
    from kicad_mcp.authoring.sch_gd.layer2_templates.hysteresis_comparator import (
        HysteresisComparatorPrimitive)
    return HysteresisComparatorPrimitive()


def test_fixture_present():
    assert (golden.CORPUS / FIXTURE / "spec.json").exists()


def test_detect_fires_on_fixture():
    matches = _prim().detect(_ctx(golden.load_spec(FIXTURE)))
    assert len(matches) == 1
    m = matches[0]
    assert m.anchor.ref == "U1"
    # Roles resolved by name/type (OUT is open_collector, not output): for LM393
    # OUT=1, −IN=2, +IN=3 — never by hardcoded pad number.
    assert (m.meta["out_pad"], m.meta["inn_pad"], m.meta["inp_pad"]) == ("1", "2", "3")
    assert m.meta["out_net"] == "OUT"
    assert m.meta["inn_net"] == "VSENSE"
    assert m.meta["inp_net"] == "THR"
    # Hysteresis signature: Rf bridges OUT → +IN; the +IN divider is R1(→VCC)/R2(→GND).
    assert m.meta["rf"][0] == "Rf" and m.meta["rf"][3] == "OUT"
    assert m.meta["r_top"][0] == "R1" and m.meta["r_bot"][0] == "R2"
    assert m.meta["r_bot"][3] == "GND"
    # Open-drain pull-up claimed.
    assert m.meta["rpu"][0] == "Rpu"
    # Supply pins resolved across units (LM393 V+=8, V-=4).
    assert (m.meta["vpos_pad"], m.meta["vneg_pad"]) == ("8", "4")


def test_emit_feedback_is_a_drawn_wire():
    """The OUT and +IN (threshold) feedback nets are OWNED (handled_nets) and
    drawn as WIRE segments, not label-routed — the W1 wire-vs-label fix. The
    sensed-signal net is also owned (driver = the flag the motif stubs out)."""
    prim = _prim()
    ctx = _ctx(golden.load_spec(FIXTURE))
    m = prim.detect(ctx)[0]
    local = prim.emit(m, ctx)
    assert m.meta["out_net"] in local.handled_nets
    assert m.meta["inp_net"] in local.handled_nets
    assert m.meta["inn_net"] in local.handled_nets
    assert any(w.net == m.meta["out_net"] for w in local.wires)
    assert any(w.net == m.meta["inp_net"] for w in local.wires)
    # GND / VCC are NEVER claimed — left to the power-symbol router.
    assert "GND" not in local.handled_nets
    assert "VCC" not in local.handled_nets


def test_does_not_fire_on_inverting_opamp():
    """An inverting op-amp amp feeds Rf back to −IN with +IN at GND — no OUT→+IN
    bridge and no +IN divider, so the hysteresis recognizer must NOT claim it."""
    if not _lib_present(LM358):
        pytest.skip("LM358 not installed")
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
    assert _prim().detect(_ctx(spec)) == []


def test_does_not_fire_without_feedback_resistor():
    """A plain threshold detector (divider on +IN, signal on −IN, NO OUT→+IN Rf)
    is NOT a hysteresis comparator — without the positive-feedback bridge the
    recognizer must skip it (it is the degenerate threshold sub-case, not a
    Schmitt trigger)."""
    spec = {
        "_lib_symbols": {},
        "parts": [
            {"ref": "U1", "value": "LM393", "symbol": LM393, "footprint": "SOIC-8",
             "at_mm": [110.0, 100.0]},
            {"ref": "R1", "value": "100k", "symbol": "Device:R", "footprint": "0402",
             "at_mm": [92.0, 92.0]},
            {"ref": "R2", "value": "100k", "symbol": "Device:R", "footprint": "0402",
             "at_mm": [92.0, 104.0]},
        ],
        "nets": [
            {"name": "VSENSE", "nodes": [["U1", "2"]]},
            {"name": "THR", "nodes": [["U1", "3"], ["R1", "2"], ["R2", "1"]]},
            {"name": "OUT", "nodes": [["U1", "1"]]},
            {"name": "VCC", "nodes": [["U1", "8"], ["R1", "1"]]},
            {"name": "GND", "nodes": [["U1", "4"], ["R2", "2"]]},
        ],
    }
    assert _prim().detect(_ctx(spec)) == []


def test_fixture_emits_clean_lex():
    """The motif's fixture emits no lethal/HARD under the production selector —
    an idiomatic, scorable inverting Schmitt trigger."""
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
    assert lex[:2] == (0, 0), f"hysteresis-comparator fixture carries lethal/HARD: {lex}"
