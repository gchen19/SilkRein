"""Detect/emit + clean-lex for the opamp_sallen_key motif (Sallen-Key filter).

The 2nd-order unity-gain low-pass Sallen-Key is the hardest op-amp recognizer:
OUT is shorted to −IN (buffer-like) AND a 2R/2C ladder feeds +IN with a C1
bootstrap from the R1–R2 node to OUT. These tests pin the strict recognizer (it
must NOT fire on a bare buffer, a standalone RC low-pass, or an inverting amp),
the owned feedback wiring, the rail-aware supply handling (single- vs dual-rail),
and a clean (0,0,*,*) production lex.
"""
from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog
from kicad_mcp.authoring.sch_gd.verification import golden
from kicad_mcp.authoring.symbol_lib import SymbolNotFound

FIXTURE = "opamp_sallen_key"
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
    from kicad_mcp.authoring.sch_gd.layer2_templates.opamp_sallen_key import (
        OpampSallenKeyPrimitive)
    return OpampSallenKeyPrimitive()


# --- fixture present + detect fires -----------------------------------------

def test_fixture_present():
    assert (golden.CORPUS / FIXTURE / "spec.json").exists()


def test_detect_fires_on_fixture():
    matches = _prim().detect(_ctx(golden.load_spec(FIXTURE)))
    assert len(matches) == 1
    m = matches[0]
    assert m.anchor.ref == "U1"
    # Roles resolved by name/type, not number: OUT=1, −IN=2, +IN=3 for LM358.
    assert (m.meta["out_pad"], m.meta["inn_pad"], m.meta["inp_pad"]) == ("1", "2", "3")
    # Sallen-Key signature: OUT≡−IN (unity short), +IN driven by the R2/C2 node,
    # MID = R1/R2/C1, and C1 bootstraps MID → OUT.
    assert m.meta["out_net"] == m.meta["inp_net"] == "OUT" or m.meta["out_net"] == "OUT"
    assert m.meta["out_net"] == "OUT"
    assert m.meta["inp_net"] == "PINP"
    assert m.meta["mid_net"] == "MID"
    assert m.meta["in_net"] == "V_IN"
    assert {m.meta["r1_ref"], m.meta["r2_ref"]} == {"R1", "R2"}
    assert {m.meta["c1_ref"], m.meta["c2_ref"]} == {"C1", "C2"}
    assert set(m.member_refs) == {"U1", "R1", "R2", "C1", "C2"}


# --- negative guards (strict, complementary recognizer) ---------------------

def test_does_not_fire_on_bare_buffer():
    """A unity-gain follower (OUT≡−IN, NO 2R/2C ladder on +IN) is opamp_buffer's
    job — the Sallen-Key recognizer must require the full ladder before firing."""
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
    assert _prim().detect(_ctx(spec)) == []


def test_does_not_fire_on_standalone_rc_lowpass():
    """A standalone series-R + shunt-C low-pass into a plain consumer (no op-amp
    gate) is rc_lowpass's job — the Sallen-Key recognizer needs an op-amp gate."""
    spec = {
        "_lib_symbols": {},
        "parts": [
            {"ref": "U1", "value": "MCU", "symbol": "Connector_Generic:Conn_01x04",
             "footprint": "Conn", "at_mm": [120.0, 90.0]},
            {"ref": "R1", "value": "1k", "symbol": "Device:R", "footprint": "0402",
             "at_mm": [100.0, 90.0]},
            {"ref": "C1", "value": "100nF", "symbol": "Device:C", "footprint": "0402",
             "at_mm": [108.0, 96.0]},
        ],
        "nets": [
            {"name": "SIG", "nodes": [["R1", "1"]]},
            {"name": "MID", "nodes": [["R1", "2"], ["C1", "1"], ["U1", "1"]]},
            {"name": "GND", "nodes": [["C1", "2"]]},
        ],
    }
    assert _prim().detect(_ctx(spec)) == []


def test_does_not_fire_on_inverting_amp():
    """An inverting amp has a passive in the feedback slot (OUT≠−IN) — the
    Sallen-Key unity short OUT≡−IN excludes it."""
    spec = {
        "_lib_symbols": {},
        "parts": [
            {"ref": "U1", "value": "LM358", "symbol": LM358, "footprint": "SOIC-8",
             "at_mm": [110.0, 90.0]},
            {"ref": "Rin", "value": "10k", "symbol": "Device:R", "footprint": "0402",
             "at_mm": [95.0, 88.0]},
            {"ref": "Rf", "value": "100k", "symbol": "Device:R", "footprint": "0402",
             "at_mm": [110.0, 78.0]},
        ],
        "nets": [
            {"name": "V_IN", "nodes": [["Rin", "1"]]},
            {"name": "NINV", "nodes": [["Rin", "2"], ["U1", "2"], ["Rf", "1"]]},
            {"name": "OUT", "nodes": [["U1", "1"], ["Rf", "2"]]},
            {"name": "GND", "nodes": [["U1", "3"]]},
        ],
    }
    assert _prim().detect(_ctx(spec)) == []


def test_does_not_fire_without_c1_bootstrap():
    """The discriminating signature is C1 from the R1–R2 node to OUT. Drop that
    bootstrap (C1 to GND instead) and it is no longer a Sallen-Key — don't fire."""
    spec = golden.load_spec(FIXTURE)
    # Re-point C1's far pad from OUT to GND (kills the bootstrap signature).
    for net in spec["nets"]:
        if net["name"] == "OUT":
            net["nodes"] = [n for n in net["nodes"] if n != ["C1", "2"]]
        if net["name"] == "GND":
            net["nodes"].append(["C1", "2"])
    assert _prim().detect(_ctx(spec)) == []


# --- owned feedback wiring ---------------------------------------------------

def test_feedback_and_short_are_drawn_wires():
    """OUT (the unity short + C1 bootstrap return), MID (R1/R2/C1 node) AND the
    +IN node (R2/C2 stage — rc_lowpass's bootstrap guard (e) declines it, #111a)
    are OWNED in handled_nets and drawn as WIRE segments (the W1 wire-vs-label
    fix). R2/C2 are placed by THIS motif now, not deferred."""
    prim = _prim()
    ctx = _ctx(golden.load_spec(FIXTURE))
    m = prim.detect(ctx)[0]
    local = prim.emit(m, ctx)
    assert m.meta["out_net"] in local.handled_nets
    assert m.meta["mid_net"] in local.handled_nets
    assert m.meta["inp_net"] in local.handled_nets       # +IN owned here (#111a)
    assert m.meta["r2_ref"] in local.placed_parts
    assert m.meta["c2_ref"] in local.placed_parts
    assert any(w.net == m.meta["out_net"] for w in local.wires)
    assert any(w.net == m.meta["mid_net"] for w in local.wires)
    assert any(w.net == m.meta["inp_net"] for w in local.wires)


def test_registration_order_independent():
    """#111a acceptance: with rc_lowpass's bootstrap guard (e) in place, the
    merged template application over the Sallen-Key fixture is IDENTICAL when
    the primitive registry runs in reverse order — the old registered-after
    workaround is dead, not merely dormant."""
    from kicad_mcp.authoring.sch_gd.layer2_templates import primitive as prim_mod

    def _run():
        ctx = _ctx(golden.load_spec(FIXTURE))   # fresh ctx: apply mutates part_at
        app = prim_mod.apply_templates(ctx)
        wires = sorted((w.a, w.b, w.net) for w in app.wires)
        flags = sorted((ps.at, ps.net, getattr(ps, "lib", None))
                       for ps in app.power_symbols)
        return (dict(app.position_overrides), wires,
                set(app.handled_nets), set(app.handled_parts), flags)

    forward = _run()
    saved = list(prim_mod.PRIMITIVES)
    try:
        prim_mod.PRIMITIVES[:] = list(reversed(saved))
        backward = _run()
    finally:
        prim_mod.PRIMITIVES[:] = saved
    assert forward == backward


# --- rail-aware supply: dual-rail vs single-rail ----------------------------

def test_dual_rail_flags_both_supplies():
    """MAIN fixture is dual-rail (V− is a dedicated negative net): BOTH V+ and V−
    get a PWR_FLAG."""
    prim = _prim()
    ctx = _ctx(golden.load_spec(FIXTURE))
    m = prim.detect(ctx)[0]
    local = prim.emit(m, ctx)
    flag_nets = {ps.net for ps in local.power_symbols}
    assert m.meta["vpos_net"] in flag_nets         # V+
    assert m.meta["vneg_net"] in flag_nets         # V- (dedicated rail)
    assert m.meta["vneg_net"] not in ("GND",)


def test_single_rail_omits_vneg_flag():
    """SINGLE-RAIL (V− tied to GND): detect still fires, and emit places NO
    PWR_FLAG on the GND-net V− pin (left to the power-symbol router)."""
    spec = golden.load_spec(FIXTURE)
    # Tie V- to GND (single-supply): merge the V- rail into GND, drop Cvn.
    spec["parts"] = [p for p in spec["parts"] if p["ref"] != "Cvn"]
    nets = []
    for net in spec["nets"]:
        if net["name"] == "V-":
            continue
        nodes = [n for n in net["nodes"] if n[0] != "Cvn"]
        if net["name"] == "GND":
            nodes = nodes + [["U1", "4"]]
        nets.append(dict(net, nodes=nodes))
    spec["nets"] = nets
    prim = _prim()
    ctx = _ctx(spec)
    matches = prim.detect(ctx)
    assert len(matches) == 1                        # detect fires for single-rail too
    m = matches[0]
    assert m.meta["vneg_net"] == "GND"
    local = prim.emit(m, ctx)
    flag_nets = {ps.net for ps in local.power_symbols}
    assert "GND" not in flag_nets                   # never flag the GND-tied V-
    assert m.meta["vpos_net"] in flag_nets          # V+ still flagged


# --- clean production lex ----------------------------------------------------

def test_fixture_emits_clean_lex():
    """Under the production selector the Sallen-Key fixture carries no lethal/HARD
    — the unity short, the C1 bootstrap and the +IN ladder are drawn un-crossed."""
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
        lex = tuple(diagnose(p, parse_spec(spec, strict=False))["lex"])
    assert lex[:2] == (0, 0), f"Sallen-Key fixture carries lethal/HARD: {lex}"
