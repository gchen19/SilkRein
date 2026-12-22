"""Detect/emit + clean-lex + no-false-trigger for the rc_lowpass motif.

The rc_lowpass Primitive recognizes a first-order RC low-pass (series Device:R +
shunt Device:C to GND on a signal node) and draws it idiomatically. These tests
assert it (1) fires on its own fixture, (2) emits a clean (0,0,*,*) lex, and
(3) does NOT false-trigger on the adjacent motifs the research note names
(decap chains, FB dividers, pull-ups). The corpus-wide byte-identity guard lives
in test_golden_harness.py.
"""
from __future__ import annotations

import tempfile
from pathlib import Path

from kicad_mcp.authoring.sch_gd.verification import golden

FIXTURE = "rc_lowpass"


def _spec():
    return golden.load_spec(FIXTURE)


def _ctx_for(fixture: str):
    """Build a post-placement TemplateContext for ``fixture`` (mirrors glue.py's
    ctx construction, using the final placed parts + catalog)."""
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once
    from kicad_mcp.authoring.sch_gd.layer2_templates.primitive import TemplateContext
    from kicad_mcp.authoring.sch.geometry import pin_world_position

    spec = golden.load_spec(fixture)
    res = cached_run_once(spec, None)
    parts = res.parts
    catalog = res.catalog

    def pin_world(ref, pad):
        p = parts.get(ref)
        if p is None:
            return None
        try:
            return pin_world_position(p, pad, catalog)
        except Exception:
            return None

    return TemplateContext(
        circuit=parse_spec(spec, strict=False),
        catalog=catalog,
        part_at=parts,
        pin_world=pin_world,
        symbol_of=lambda r: parts[r].symbol if r in parts else None,
    )


def test_fixture_present():
    assert (golden.CORPUS / FIXTURE / "spec.json").exists()


def test_detect_fires():
    from kicad_mcp.authoring.sch_gd.layer2_templates.rc_lowpass import RcLowpassPrimitive

    matches = RcLowpassPrimitive().detect(_ctx_for(FIXTURE))
    assert len(matches) == 1, f"expected one RC low-pass match, got {len(matches)}"
    m = matches[0]
    assert set(m.member_refs) == {"R1", "C1"}
    assert m.meta["mid_net"] == "AIN"
    assert m.meta["in_net"] == "V_IN"
    assert m.meta["gnd_net"] == "GND"
    assert m.meta["consumer_ref"] == "U1"


def test_emit_claims_only_mid_never_gnd():
    """A Primitive must claim only the internal signal node — never GND (the
    power-symbol router owns GND, per decoupler.py); claiming it regresses ERC
    power_pin_not_driven."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.rc_lowpass import RcLowpassPrimitive

    prim = RcLowpassPrimitive()
    ctx = _ctx_for(FIXTURE)
    (match,) = prim.detect(ctx)
    local = prim.emit(match, ctx)
    assert local.handled_nets == frozenset({"AIN"})
    assert "GND" not in local.handled_nets
    assert set(local.placed_parts) == {"R1", "C1"}
    # Every emitted wire carries the MID net (the shunt/series legs).
    assert all(w.net == "AIN" for w in local.wires)


def test_fixture_is_clean():
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once
    from kicad_mcp.authoring.sch_gd.serialize import serialize

    res = cached_run_once(_spec(), None)
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "c.kicad_sch"
        p.write_text(serialize(res.geometry, res.parts, res.catalog, **golden.SERIALIZE_KW))
        lex = tuple(diagnose(p, parse_spec(_spec(), strict=False))["lex"])
    assert lex[:2] == (0, 0), f"motif fixture carries lethal/HARD: {lex}"


def test_no_false_trigger_on_adjacent_motifs():
    """The recognizer must stay silent on the motifs the research note flags as
    look-alikes: decap chains (caps on power rails), an FB divider (R-R, no shunt
    C to GND on a signal node), and pull-ups (R to a rail)."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.rc_lowpass import RcLowpassPrimitive

    prim = RcLowpassPrimitive()
    for fixture in ("signal_chain_3block", "regulator_with_fb_and_indicator",
                    "i2c_bidir_ports", "mcu_quad_decoupling"):
        assert prim.detect(_ctx_for(fixture)) == [], \
            f"rc_lowpass false-triggered on {fixture}"


# --- SR-407 seam guard -------------------------------------------------------
# rc_lowpass's `_is_power` moved from the 10-name glyph table (`power_symbol_for`)
# to the shared classifier (`net_roles.is_power_net`), which reaches the
# vendor-extracted net names the glyph table missed. Under the SR-407 step-4 flip
# (symbol_of via _lib_id) that is what keeps guards (a)/(c) from posing an input
# bulk cap + EN pull-up as an anti-alias filter.

def _flipped_ctx(fixture: str):
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once
    from kicad_mcp.authoring.sch_gd.layer2_templates.primitive import TemplateContext
    from kicad_mcp.authoring.sch_gd._util import _lib_id
    from kicad_mcp.authoring.sch.geometry import pin_world_position

    spec = golden.load_spec(fixture)
    res = cached_run_once(spec, None)
    parts, catalog = res.parts, res.catalog

    def pin_world(ref, pad):
        p = parts.get(ref)
        try:
            return pin_world_position(p, pad, catalog) if p else None
        except Exception:
            return None

    return TemplateContext(
        circuit=parse_spec(spec, strict=False), catalog=catalog, part_at=parts,
        pin_world=pin_world,
        symbol_of=lambda r: _lib_id(parts[r]) if r in parts else None)


def test_rail_guard_declines_vin_bulk_cap_under_the_seam_flip():
    """max38641/tlv70033 have R(EN<->VIN) + C(VIN<->GND). VIN is a rail and EN a
    control pin, so this is an input-side network, not an anti-alias RC. Before
    the widened `_is_power`, rc_lowpass matched it (mid_net='VIN'). The rail guard
    (a)/(c) must now decline both."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.rc_lowpass import RcLowpassPrimitive
    prim = RcLowpassPrimitive()
    offenders = {}
    for fx in ("max38641", "tlv70033"):
        ms = [m for m in prim.detect(_flipped_ctx(fx))
              if m.meta.get("mid_net", "").upper().startswith(("VIN", "PVIN"))]
        if ms:
            offenders[fx] = [m.meta["mid_net"] for m in ms]
    assert offenders == {}, f"rc_lowpass posed a VIN network as a filter: {offenders}"


# --- #111a op-amp bootstrap guard ------------------------------------------

def test_declines_sallen_key_inp_stage():
    """Guard (e) — op-amp bootstrap (#111a): the Sallen-Key fixture's R2/C2 shunt
    into the op-amp's +IN must NOT match (the far-node C1 returns to the op-amp
    OUT → opamp_sallen_key owns the whole +IN network). The plain rc_lowpass
    fixture (no bootstrap) must keep firing — the guard is surgical."""
    import pytest
    from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog
    from kicad_mcp.authoring.symbol_lib import SymbolNotFound
    from kicad_mcp.authoring.sch_gd.layer2_templates.rc_lowpass import RcLowpassPrimitive

    try:
        SymbolCatalog().ensure("Amplifier_Operational:LM358")
    except SymbolNotFound:
        pytest.skip("KiCad Amplifier_Operational library not installed")

    prim = RcLowpassPrimitive()
    assert prim.detect(_ctx_for("opamp_sallen_key")) == [], \
        "rc_lowpass matched the Sallen-Key +IN stage — bootstrap guard (e) inert"
    assert len(prim.detect(_ctx_for(FIXTURE))) == 1, \
        "guard (e) over-fired: the plain rc_lowpass fixture stopped matching"


# --- #56: a crystal's feedback R and its load cap are not a filter -----------

def _crystal_spec(across: bool):
    """U1 with R1 from pin OSCO to OSCI and C1 from OSCI to GND: with Y1 between
    the two nets when ``across``, without it otherwise (an ordinary RC)."""
    from types import SimpleNamespace
    parts = [SimpleNamespace(ref=r, symbol=s, value=v, unit=1) for r, s, v in (
        ("U1", "", "MCU"), ("R1", "Device:R", "1M"), ("C1", "Device:C", "18p"),
        *((("Y1", "Device:Crystal", "8MHz"),) if across else ()))]
    nets = [("OSCI", [("U1", "1"), ("R1", "1"), ("C1", "1")]),
            ("OSCO", [("U1", "2"), ("R1", "2")]),
            ("GND", [("U1", "3"), ("C1", "2")])]
    if across:
        nets[0][1].append(("Y1", "1"))
        nets[1][1].append(("Y1", "2"))
    return SimpleNamespace(parts=parts, nets=[SimpleNamespace(name=n, nodes=m) for n, m in nets])


def test_a_crystals_feedback_resistor_and_load_cap_are_declined(monkeypatch):
    from types import SimpleNamespace

    from silkroute.schematic.authoring.sch_gd.layer2_templates import rc_lowpass as rl
    # The detector is out of the picture on purpose: the guard holds without it.
    monkeypatch.setattr(rl, "detect_oscillator_motifs", lambda *_a: [])

    def matches(across):
        c = _crystal_spec(across)
        sym = {p.ref: p.symbol for p in c.parts}
        return rl.RcLowpassPrimitive().detect(
            SimpleNamespace(circuit=c, catalog=None, symbol_of=sym.get))

    assert [m.member_refs for m in matches(False)] == [("R1", "C1")]     # the control
    assert matches(True) == []


def test_the_held_out_carriers_keep_their_crystals_resistor():
    """``kit`` R125 + C107 across Y101 and ``interf_u`` R1 + C2 at X1."""
    import json
    from types import SimpleNamespace

    from silkroute.parts.authoring.pcb.spec_parse import parse_spec
    from silkroute.parts.authoring.sch.symbol_catalog import SymbolCatalog
    from silkroute.schematic.authoring.sch_gd.layer2_templates.rc_lowpass import (
        RcLowpassPrimitive,
    )
    held = Path(__file__).parent / "datasets" / "held_out"
    for name, pair in (("kit", {"R125", "C107"}), ("interf_u", {"R1", "C2"})):
        circuit = parse_spec(json.loads((held / name / "spec.json").read_text()), strict=False)
        sym = {p.ref: p.symbol for p in circuit.parts}
        got = RcLowpassPrimitive().detect(
            SimpleNamespace(circuit=circuit, catalog=SymbolCatalog(), symbol_of=sym.get))
        assert not any(pair & set(m.member_refs) for m in got), (name, got)
