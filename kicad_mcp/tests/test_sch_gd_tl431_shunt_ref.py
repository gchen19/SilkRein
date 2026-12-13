"""Detect/emit + clean-lex + no-false-trigger for the tl431_shunt_ref motif.

The tl431_shunt_ref Primitive recognizes a TL431/TLV431 shunt voltage reference
plus its setpoint divider (cathode on the output node through a bias R, anode on
GND, REF on a Vout->R_top->REF->R_bot->GND divider midpoint) and draws it
cathode-up. These tests assert it (1) fires on its own fixture, (2) claims only
the internal signal nodes — never GND, (3) emits a clean (0,0,*,*) lex, and
(4) does NOT false-trigger on the adjacent motifs — critically the fb_divider
carrier ``regulator_with_fb_and_indicator`` (whose divider is a regulator's own
output string, not a TL431 reference). The corpus-wide byte-identity guard lives
in test_golden_harness.py.
"""
from __future__ import annotations

import tempfile
from pathlib import Path

from kicad_mcp.authoring.sch_gd.verification import golden

FIXTURE = "tl431_shunt_ref"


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
    from kicad_mcp.authoring.sch_gd.layer2_templates.tl431_shunt_ref import (
        Tl431ShuntRefPrimitive)

    matches = Tl431ShuntRefPrimitive().detect(_ctx_for(FIXTURE))
    assert len(matches) == 1, f"expected one TL431 match, got {len(matches)}"
    m = matches[0]
    assert set(m.member_refs) == {"U1", "Rs", "R1", "R2"}
    assert m.meta["u_ref"] == "U1"
    assert m.meta["vref_net"] == "VREF"
    assert m.meta["fb_net"] == "FB"
    assert m.meta["gnd_net"] == "GND"
    assert m.meta["rail_net"] == "+5V"
    # K / REF / A resolved by pin name on the real symbol.
    assert m.meta["k_pad"] == "1"
    assert m.meta["ref_pad"] == "2"
    assert m.meta["a_pad"] == "3"


def test_emit_claims_only_signal_nodes_never_gnd():
    """A Primitive must claim only internal signal nodes — never GND (the
    power-symbol router owns GND, per decoupler.py); claiming it regresses ERC
    power_pin_not_driven."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.tl431_shunt_ref import (
        Tl431ShuntRefPrimitive)

    prim = Tl431ShuntRefPrimitive()
    ctx = _ctx_for(FIXTURE)
    (match,) = prim.detect(ctx)
    local = prim.emit(match, ctx)
    assert local.handled_nets == frozenset({"VREF", "FB"})
    assert "GND" not in local.handled_nets
    assert "+5V" not in local.handled_nets
    assert set(local.placed_parts) == {"U1", "Rs", "R1", "R2"}
    # The TL431 is drawn cathode-up via a mirror flag.
    assert local.placed_mirror.get("U1") in ("x", "y")
    # Every emitted wire carries one of the two claimed signal nets.
    assert all(w.net in {"VREF", "FB"} for w in local.wires)


def test_cathode_up_pose():
    """K must sit above the body, A below, REF to the right — the universal
    TL431 drawing."""
    import dataclasses
    from kicad_mcp.authoring.sch.geometry import pin_world_position
    from kicad_mcp.authoring.sch_gd.layer2_templates.tl431_shunt_ref import (
        Tl431ShuntRefPrimitive)

    prim = Tl431ShuntRefPrimitive()
    ctx = _ctx_for(FIXTURE)
    (match,) = prim.detect(ctx)
    local = prim.emit(match, ctx)
    (cx, cy), rot = local.placed_parts["U1"]
    placed = dataclasses.replace(ctx.part_at["U1"], at_mm=(cx, cy),
                                 rotation_deg=rot,
                                 mirror=local.placed_mirror.get("U1"))
    k = pin_world_position(placed, match.meta["k_pad"], ctx.catalog)
    a = pin_world_position(placed, match.meta["a_pad"], ctx.catalog)
    r = pin_world_position(placed, match.meta["ref_pad"], ctx.catalog)
    assert k[1] < cy, "cathode K must be above the body (cathode-up)"
    assert a[1] > cy, "anode A must be below the body"
    assert r[0] > cx, "REF must tap to the right (toward the divider)"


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
    """The recognizer must stay silent on look-alikes — above all the fb_divider
    carrier (a real regulator FB string, NOT a TL431), plus decap chains, op-amp
    feedback, and pull-ups."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.tl431_shunt_ref import (
        Tl431ShuntRefPrimitive)

    prim = Tl431ShuntRefPrimitive()
    for fixture in ("regulator_with_fb_and_indicator", "rc_lowpass",
                    "opamp_inverting", "i2c_bidir_ports", "mcu_quad_decoupling"):
        assert prim.detect(_ctx_for(fixture)) == [], \
            f"tl431_shunt_ref false-triggered on {fixture}"
