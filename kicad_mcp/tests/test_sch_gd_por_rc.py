"""Detect/emit + clean-lex + complementarity for the por_rc motif.

The por_rc Primitive recognizes a power-on-reset RC (a series Device:R from a
supply RAIL to a reset/POR node + a shunt Device:C from that node to GND, the
node driving a reset/EN consumer) and draws it idiomatically. These tests assert
it (1) fires on its own fixture with the right roles/nets, (2) owns only the POR
node as drawn WIRE (never GND, never the rail), (3) emits a clean (0,0,*,*) lex,
and (4) stays strictly COMPLEMENTARY to rc_lowpass — the two partition the
series-R + shunt-C space on rail-vs-signal input, so neither fires on the other's
fixture — and silent on a plain decoupler and a bias divider.
"""
from __future__ import annotations

import tempfile
from pathlib import Path

from kicad_mcp.authoring.sch_gd.verification import golden

FIXTURE = "por_rc"


def _spec():
    return golden.load_spec(FIXTURE)


def _ctx(spec: dict):
    """Build a post-placement TemplateContext over any spec (corpus or inline),
    mirroring glue.py's ctx construction (final placed parts + catalog)."""
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch.geometry import pin_world_position
    from kicad_mcp.authoring.sch_gd._util import _assign_extra_units, _catalog_for
    from kicad_mcp.authoring.sch_gd.layer2_templates.primitive import TemplateContext

    circuit = parse_spec(spec, strict=False)
    catalog = _catalog_for(circuit, spec.get("_lib_symbols", {}))
    parts = {p.ref: p for p in circuit.parts}
    try:
        _assign_extra_units(parts, circuit, catalog)
    except Exception:
        pass

    def pin_world(ref, pad):
        p = parts.get(ref)
        if p is None:
            return None
        try:
            return pin_world_position(p, pad, catalog)
        except Exception:
            return None

    return TemplateContext(
        circuit=circuit, catalog=catalog, part_at=parts, pin_world=pin_world,
        symbol_of=lambda r: parts[r].symbol if r in parts else None)


def test_fixture_present():
    assert (golden.CORPUS / FIXTURE / "spec.json").exists()


def test_detect_fires():
    from kicad_mcp.authoring.sch_gd.layer2_templates.por_rc import PorRcPrimitive

    matches = PorRcPrimitive().detect(_ctx(_spec()))
    assert len(matches) == 1, f"expected one por_rc match, got {len(matches)}"
    m = matches[0]
    assert set(m.member_refs) == {"R1", "C1"}
    assert m.meta["por_net"] == "POR"
    assert m.meta["rail_net"] == "+3V3"   # series-R far net is a SUPPLY RAIL
    assert m.meta["gnd_net"] == "GND"
    assert m.meta["consumer_ref"] == "U1"  # POR drives the reset/EN consumer


def test_roles_resolved_not_pad_numbers():
    """Pins are resolved by net role: whichever R pad lands on POR is the POR pad,
    the other is the rail pad; likewise the C's POR vs GND pad."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.por_rc import PorRcPrimitive

    (m,) = PorRcPrimitive().detect(_ctx(_spec()))
    assert m.meta["r_por_pad"] != m.meta["r_rail_pad"]
    assert m.meta["c_por_pad"] != m.meta["c_gnd_pad"]


def test_emit_claims_only_por_never_gnd_or_rail():
    """A Primitive must claim only the internal signal node — never GND and never
    the rail (the power-symbol router owns both, per decoupler.py); claiming GND
    regresses ERC power_pin_not_driven."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.por_rc import PorRcPrimitive

    prim = PorRcPrimitive()
    ctx = _ctx(_spec())
    (match,) = prim.detect(ctx)
    local = prim.emit(match, ctx)
    assert local.handled_nets == frozenset({"POR"})
    assert "GND" not in local.handled_nets
    assert "+3V3" not in local.handled_nets
    assert set(local.placed_parts) == {"R1", "C1"}
    # Every emitted wire carries the POR node (the series/shunt legs).
    assert local.wires and all(w.net == "POR" for w in local.wires)


def test_fixture_is_clean():
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.glue import run_on_spec
    from kicad_mcp.authoring.sch_gd.serialize import serialize
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose

    res = run_on_spec(_spec())
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "c.kicad_sch"
        p.write_text(serialize(res.geometry, res.parts, res.catalog, **golden.SERIALIZE_KW))
        lex = tuple(diagnose(p, parse_spec(_spec(), strict=False))["lex"])
    assert lex[:2] == (0, 0), f"motif fixture carries lethal/HARD: {lex}"


def test_complementary_to_rc_lowpass():
    """The two motifs partition series-R + shunt-C on rail-vs-signal input:
    por_rc is silent on rc_lowpass's signal-fed fixture, and rc_lowpass is silent
    on por_rc's rail-fed fixture. Neither claims the other's network."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.por_rc import PorRcPrimitive
    from kicad_mcp.authoring.sch_gd.layer2_templates.rc_lowpass import RcLowpassPrimitive

    assert PorRcPrimitive().detect(_ctx(golden.load_spec("rc_lowpass"))) == [], \
        "por_rc false-triggered on the signal-fed rc_lowpass fixture"
    assert RcLowpassPrimitive().detect(_ctx(_spec())) == [], \
        "rc_lowpass false-triggered on the rail-fed por_rc fixture"


def test_no_false_trigger_on_decoupler():
    """A plain decoupling cap (C straight from a rail to GND, no series R into a
    signal node) has no POR node — por_rc must stay silent."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.por_rc import PorRcPrimitive

    spec = {
        "_lib_symbols": {},
        "parts": [
            {"ref": "U1", "value": "MCU", "symbol": "Connector_Generic:Conn_01x08",
             "footprint": "SOIC-8", "at_mm": [120.0, 90.0]},
            {"ref": "C1", "value": "100nF", "symbol": "Device:C",
             "footprint": "0402", "at_mm": [105.0, 95.0]},
        ],
        "nets": [
            {"name": "+3V3", "nodes": [["C1", "1"], ["U1", "1"]]},
            {"name": "GND", "nodes": [["C1", "2"], ["U1", "8"]]},
        ],
    }
    assert PorRcPrimitive().detect(_ctx(spec)) == []


def test_no_false_trigger_on_bias_divider():
    """A bias divider (R-to-rail + R-to-GND tapping a node, even with a bypass cap)
    carries TWO 2-pin resistors on the node — guard (d) bails rather than mis-claim
    the divider as a single series-R POR network."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.por_rc import PorRcPrimitive

    spec = {
        "_lib_symbols": {},
        "parts": [
            {"ref": "U1", "value": "MCU", "symbol": "Connector_Generic:Conn_01x08",
             "footprint": "SOIC-8", "at_mm": [120.0, 90.0]},
            {"ref": "R1", "value": "10k", "symbol": "Device:R",
             "footprint": "0402", "at_mm": [100.0, 88.0]},
            {"ref": "R2", "value": "10k", "symbol": "Device:R",
             "footprint": "0402", "at_mm": [105.0, 95.0]},
            {"ref": "C1", "value": "100nF", "symbol": "Device:C",
             "footprint": "0402", "at_mm": [110.0, 95.0]},
        ],
        "nets": [
            {"name": "+3V3", "nodes": [["R1", "1"]]},
            {"name": "BIAS", "nodes": [["R1", "2"], ["R2", "1"], ["C1", "1"], ["U1", "1"]]},
            {"name": "GND", "nodes": [["R2", "2"], ["C1", "2"], ["U1", "8"]]},
        ],
    }
    assert PorRcPrimitive().detect(_ctx(spec)) == []


def test_no_false_trigger_on_signal_rc():
    """A signal-to-signal RC (series R between two NON-power nets) is rc_lowpass's
    job; por_rc requires the series-R far net to be a supply rail and must skip it."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.por_rc import PorRcPrimitive

    spec = {
        "_lib_symbols": {},
        "parts": [
            {"ref": "U1", "value": "ADC", "symbol": "Connector_Generic:Conn_01x08",
             "footprint": "SOIC-8", "at_mm": [120.0, 90.0]},
            {"ref": "R1", "value": "1k", "symbol": "Device:R",
             "footprint": "0402", "at_mm": [100.0, 90.0]},
            {"ref": "C1", "value": "100nF", "symbol": "Device:C",
             "footprint": "0402", "at_mm": [110.0, 95.0]},
        ],
        "nets": [
            {"name": "V_IN", "nodes": [["R1", "1"]]},        # plain signal, not a rail
            {"name": "AIN", "nodes": [["R1", "2"], ["C1", "1"], ["U1", "1"]]},
            {"name": "GND", "nodes": [["C1", "2"], ["U1", "8"]]},
        ],
    }
    assert PorRcPrimitive().detect(_ctx(spec)) == []
