"""#191: synthesized op-amps carry a real op-amp symbol, so op-amp motifs fire.

The filter synthesizer's active stages and the buffered bias rail used to emit
every op-amp as ``Connector_Generic:Conn_01x08``. The Layer-2 op-amp
recognizers find pins by NAME and TYPE (``+``/``-`` inputs, ``output``,
``power_in``), which a connector's eight passive pins do not have, so no op-amp
motif could fire on a synthesized design (an order-2 Sallen-Key was misread as
an ``rc_lowpass`` anchored on the op-amp). These tests pin the contract, not the
symbol name: every pin an emitter wires on an op-amp resolves to the op-amp role
its SPICE map gives it, and the Sallen-Key recognizer fires on a synthesized
Sallen-Key. The filter's op-amp is a single-unit symbol: a dual left half
placed fails ERC-clean with ``missing_unit`` / ``missing_input_pin``.
"""
from __future__ import annotations

import pytest
from silkroute.authoring.authoring.filter_synth_emit import GENERIC_OPAMP_SYMBOL
from silkroute.authoring.authoring.power_synth_bias import BIAS_OPAMP_SYMBOL

from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog
from kicad_mcp.authoring.symbol_lib import SymbolNotFound


def _lib_present() -> bool:
    try:
        for lib_id in (GENERIC_OPAMP_SYMBOL, BIAS_OPAMP_SYMBOL):
            SymbolCatalog().ensure(lib_id)
    except SymbolNotFound:
        return False
    return True


pytestmark = pytest.mark.skipif(
    not _lib_present(), reason="KiCad Amplifier_Operational library not installed")

# SPICE port name -> the role the recognizers' ``_opamp_role`` must read.
SPICE_TO_ROLE = {"in+": "in+", "in-": "in-", "out": "out", "vcc": "vpos", "vee": "vneg"}

ACTIVE_REQUESTS = {
    "sallen_key_lp": {"kind": "lowpass", "family": "butterworth", "topology": "sallen_key",
                      "cutoff_hz": 1000, "order": 2},
    "sallen_key_hp": {"kind": "highpass", "family": "butterworth", "topology": "sallen_key",
                      "cutoff_hz": 1000, "order": 2},
    "mfb_lp": {"kind": "lowpass", "family": "butterworth", "topology": "mfb",
               "cutoff_hz": 1000, "order": 2},
    "mfb_bp": {"kind": "bandpass", "family": "butterworth", "topology": "mfb",
               "center_hz": 1000, "bandwidth_hz": 200, "order": 2},
    "sallen_key_lp_order3": {"kind": "lowpass", "family": "butterworth",
                             "topology": "sallen_key", "cutoff_hz": 1000, "order": 3},
}


def _synth(request: dict) -> dict:
    from kicad_mcp.authoring.filter_synthesis import synthesize_filter
    return synthesize_filter(request)["circuit_spec"]


def _opamp_role(lib_id: str, pad: str):
    from kicad_mcp.authoring.sch_gd.layer2_templates.opamp_buffer import _opamp_role
    return _opamp_role(SymbolCatalog(), lib_id, pad)


def _wired_pads(spec: dict, ref: str) -> set[str]:
    return {pad for net in spec["nets"] for r, pad in net["nodes"] if r == ref}


@pytest.mark.parametrize("name", sorted(ACTIVE_REQUESTS))
def test_filter_opamps_have_opamp_pin_roles(name):
    spec = _synth(ACTIVE_REQUESTS[name])
    opamps = [p for p in spec["parts"] if p["ref"].startswith("U")]
    assert opamps, f"{name}: an active filter with no op-amp"
    for part in opamps:
        assert part["symbol"] == GENERIC_OPAMP_SYMBOL
        # Each pad the SPICE map names reads as that role on the symbol...
        port_of = dict(tok.split("=") for tok in part["spice"]["pins"].split())
        for pad, port in port_of.items():
            role = _opamp_role(part["symbol"], pad)
            assert role == SPICE_TO_ROLE[port], (name, part["ref"], pad)
        # ...and the emitter wires nothing else on the op-amp.
        assert _wired_pads(spec, part["ref"]) <= set(port_of), (name, part["ref"])


def test_filter_opamp_is_single_unit():
    """A multi-unit op-amp leaves an unused gate, which ERC warns about."""
    catalog = SymbolCatalog()
    catalog.ensure(GENERIC_OPAMP_SYMBOL)
    assert not catalog.is_multi_unit(GENERIC_OPAMP_SYMBOL)


def test_buffered_bias_opamp_has_opamp_pin_roles():
    from kicad_mcp.authoring.power_synthesis import bias_subcircuit_spec, synthesize_power_tree
    parts = [{"ref": "U9", "value": "OPA333", "supply_spec": {"rails": [{
        "name": "VMID", "v_nom": 2.5, "role": "bias", "i_quiescent_a": 5e-3, "i_active_a": 0.0}]}}]
    source = {"name": "+5V", "v_nom": 5.0, "regulated": True}
    tree = synthesize_power_tree(parts, source, verify=False)
    (rail,) = [r for r in tree["rails"] if "bias_network" in r]
    assert rail["bias_network"]["buffer_required"]
    frag = bias_subcircuit_spec(rail)
    (u,) = [p for p in frag["parts"] if p["ref"].startswith("U_")]
    assert u["symbol"] == BIAS_OPAMP_SYMBOL
    roles = {pad: _opamp_role(u["symbol"], pad) for pad in _wired_pads(frag, u["ref"])}
    assert roles == {"1": "out", "2": "in-", "3": "in+", "4": "vneg", "8": "vpos"}


def test_sallen_key_motif_fires_on_synthesized_filter():
    """On main this matched nothing: the op-amp was a connector."""
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch.geometry import pin_world_position
    from kicad_mcp.authoring.sch_gd._util import _assign_extra_units, _catalog_for
    from kicad_mcp.authoring.sch_gd.layer2_templates import TemplateContext
    from kicad_mcp.authoring.sch_gd.layer2_templates.opamp_sallen_key import OpampSallenKeyPrimitive

    spec = _synth(ACTIVE_REQUESTS["sallen_key_lp"])
    circuit = parse_spec(spec, strict=False)
    catalog = _catalog_for(circuit, {})
    parts = {p.ref: p for p in circuit.parts}
    _assign_extra_units(parts, circuit, catalog)

    def pin_world(ref, pad):
        try:
            return pin_world_position(parts[ref], pad, catalog)
        except Exception:
            return None

    ctx = TemplateContext(circuit=circuit, catalog=catalog, part_at=parts, pin_world=pin_world,
                          symbol_of=lambda r: parts[r].symbol if r in parts else None)
    matches = OpampSallenKeyPrimitive().detect(ctx)
    assert [m.anchor.ref for m in matches] == ["U1"]
    m = matches[0]
    assert (m.meta["out_pad"], m.meta["inn_pad"], m.meta["inp_pad"]) == ("6", "2", "3")
