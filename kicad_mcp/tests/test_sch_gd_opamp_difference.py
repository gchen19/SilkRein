"""Detect/emit + clean-lex for the opamp_difference motif (4-resistor diff amp)."""
from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog
from kicad_mcp.authoring.sch_gd.verification import golden
from kicad_mcp.authoring.symbol_lib import SymbolNotFound

FIXTURE = "opamp_difference"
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


def test_detect_fires():
    """The fixture is recognized as a difference amp: roles resolved by name/type
    (OUT=1, −IN=2, +IN=3 for the LM358), and the two loaded inputs decomposed into
    {R1, Rf} on −IN and {R3, R4} on +IN."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.opamp_difference import (
        OpampDifferencePrimitive,
    )
    matches = OpampDifferencePrimitive().detect(_ctx(golden.load_spec(FIXTURE)))
    assert len(matches) == 1
    m = matches[0]
    assert m.anchor.ref == "U1"
    assert (m.meta["out_pad"], m.meta["inn_pad"], m.meta["inp_pad"]) == ("1", "2", "3")
    assert (m.meta["out_net"], m.meta["inn_net"], m.meta["inp_net"]) == (
        "OUT", "NINV", "PINV")
    # −IN node = {R1 (→signal), Rf (→OUT)}; +IN node = {R3 (→signal), R4 (→GND)}.
    assert m.meta["rin"][0] == "R1" and m.meta["rin"][3] == "IN_N"
    assert m.meta["rf"][0] == "Rf" and m.meta["rf"][3] == "OUT"
    assert m.meta["r3"][0] == "R3" and m.meta["r3"][3] == "IN_P"
    assert m.meta["r4"][0] == "R4" and m.meta["r4"][3] == "GND"


def test_does_not_fire_on_inverting_amp():
    """A REAL LM358 inverting amp grounds +IN DIRECTLY (no R3/R4 divider), so the
    +IN node carries no input-R pair — it must NOT be read as a difference amp."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.opamp_difference import (
        OpampDifferencePrimitive,
    )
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
            {"name": "GND", "nodes": [["U1", "3"]]},   # +IN grounded directly
            {"name": "OUT", "nodes": [["U1", "1"], ["Rf", "2"]]},
        ],
    }
    assert OpampDifferencePrimitive().detect(_ctx(spec)) == []


# Named work item (the corpus floor's KNOWN_LETHAL_CARRIERS idiom, SR-1534-SR-1536,
# 2026-09-08): the ink-priced ruler found the fixture is NOT clean. Fixing the
# emitter turns the xfail into a pass and this entry is deleted — never a
# silent assertion change.
KNOWN_LETHAL_HARD_CARRIER = (
    "opamp_difference: two 'V-' net labels overprint each other at Cvn's pin "
    "into a 'V>' mash — HARD label_over_label (same net), 2.32 mm² of text, "
    "59 % of the smaller label obscured, at (144.2, 93.4); render: "
    "renders/schematic/2026-09-08/1534-scorer-rules/adj_opamp_difference_0.png. "
    "Emitter lane: the pin_anchor + port_labels pick emits the rail label twice "
    "on one stub (group_same_net_pin_labels is the lever that exists for it)."
)


def test_fixture_is_clean():
    """The motif's fixture emits no lethal/HARD — an idiomatic, scorable diff amp."""
    pytest.xfail(f"named work item: {KNOWN_LETHAL_HARD_CARRIER}")
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.glue import run_on_spec
    from kicad_mcp.authoring.sch_gd.serialize import serialize
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose
    spec = golden.load_spec(FIXTURE)
    res = run_on_spec(spec)
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "d.kicad_sch"
        p.write_text(serialize(res.geometry, res.parts, res.catalog, **golden.SERIALIZE_KW))
        lex = tuple(diagnose(p, parse_spec(spec, strict=False))["lex"])
    assert lex[:2] == (0, 0), f"diff-amp fixture carries lethal/HARD: {lex}"


def test_internal_nets_are_drawn_wires():
    """The −IN/+IN nodes and the OUT feedback are OWNED (handled_nets) and drawn as
    WIRE segments, not label-routed — the W1 wire-vs-label fix. GND is NEVER claimed."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.opamp_difference import (
        OpampDifferencePrimitive,
    )
    prim = OpampDifferencePrimitive()
    ctx = _ctx(golden.load_spec(FIXTURE))
    m = prim.detect(ctx)[0]
    local = prim.emit(m, ctx)
    for net in (m.meta["inn_net"], m.meta["inp_net"], m.meta["out_net"]):
        assert net in local.handled_nets
        assert any(w.net == net for w in local.wires)
    # GND / V± rails are left to the power-symbol router.
    assert "GND" not in local.handled_nets
    assert not any(ps.net == "GND" for ps in local.power_symbols)
