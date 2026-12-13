"""Detect/emit + corpus byte-identity for the mosfet_high_side_switch motif.

The motif is a Tier-A Primitive (the standalone high-side P-MOSFET switch — the
inversion of the keystone low-side stage). Its detector resolves terminals by
NET ROLE (source→+V rail, drain→load→GND, gate←Rg), never by a hardcoded pad
string, and is gated to the STANDALONE case (gate driven by a port/label, not a
>=3-pin IC) so it never collides with the lane_arbiter gate-drive path. The
defining **source-on-rail** test keeps it disjoint from mosfet_low_side_switch
(which requires source==GND), so the two never co-fire on the same transistor.
"""
from __future__ import annotations

import tempfile
from pathlib import Path

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch.geometry import pin_world_position
from kicad_mcp.authoring.sch_gd._util import _catalog_for
from kicad_mcp.authoring.sch_gd.layer2_templates import TemplateContext
from kicad_mcp.authoring.sch_gd.layer2_templates.mosfet_high_side_switch import (
    MosfetHighSideSwitchPrimitive,
)
from kicad_mcp.authoring.sch_gd.layer2_templates.mosfet_low_side_switch import (
    MosfetLowSideSwitchPrimitive,
)
from kicad_mcp.authoring.sch_gd.verification import golden

FIXTURE = "mosfet_high_side_switch"


def _ctx(fixture):
    spec = golden.load_spec(fixture)
    circuit = parse_spec(spec, strict=False)
    cat = _catalog_for(circuit, spec.get("_lib_symbols", {}))
    parts = {p.ref: p for p in circuit.parts}

    def pw(ref, pad):
        try:
            return pin_world_position(parts[ref], pad, cat)
        except Exception:
            return None

    return TemplateContext(circuit=circuit, catalog=cat, part_at=parts,
                           pin_world=pw, symbol_of=lambda r: parts[r].symbol)


def test_fixture_present():
    assert (golden.CORPUS / FIXTURE / "spec.json").exists()


def test_detect_resolves_terminals_by_net_role():
    ms = MosfetHighSideSwitchPrimitive().detect(_ctx(FIXTURE))
    assert len(ms) == 1, "detect must fire exactly once on the high-side fixture"
    m = ms[0].meta
    # terminals resolved by NET ROLE, not pad string: this install's Device:Q_PMOS
    # uses LETTER pads, so G/S/D must come back as letters.
    assert (m["gate_pad"], m["source_pad"], m["drain_pad"]) == ("G", "S", "D")
    assert m["q"] == "Q1"
    assert m["rg"] == "Rg" and m["rpu"] == "Rpu"
    assert m["load"] == "RL"
    # source on the +V rail is what makes it high-side; load referenced to GND.
    assert m["rail_net"] == "+12V" and m["gnd_net"] == "GND"
    assert m["gate_drv_net"] == "GATE_DRV"
    # the whole motif is claimed (so the generic placer/router skips it).
    assert set(ms[0].member_refs) == {"Q1", "Rg", "Rpu", "RL"}


def test_emit_inverts_low_side_source_up_drain_down():
    ctx = _ctx(FIXTURE)
    prim = MosfetHighSideSwitchPrimitive()
    local = prim.emit(prim.detect(ctx)[0], ctx)
    cat = ctx.catalog
    from dataclasses import replace
    q = ctx.part_at["Q1"]
    (qxy, qrot) = local.placed_parts["Q1"]
    q_placed = replace(q, at_mm=qxy, rotation_deg=qrot)
    s_xy = pin_world_position(q_placed, "S", cat)
    d_xy = pin_world_position(q_placed, "D", cat)
    # the INVERSION: source UP (smaller y), drain DOWN (larger y).
    assert s_xy[1] < d_xy[1], "source must sit ABOVE the drain (high-side flip)"
    # load sits BELOW the drain (grounded load drops to GND).
    rl_xy = local.placed_parts["RL"][0]
    assert rl_xy[1] > qxy[1], "grounded load must sit BELOW the drain"
    # GND and the +V rail are left to the power-symbol router (never claimed);
    # only the internal signal nets GATE + DRAIN are wired here.
    assert local.handled_nets == frozenset({"GATE", "DRAIN"})
    assert "GND" not in local.handled_nets and "+12V" not in local.handled_nets


def test_disjoint_from_low_side_and_lane_arbiter():
    # source-on-rail (high-side) vs source-on-GND (low-side): the two switch
    # detectors must never co-fire on the same transistor.
    hs = MosfetHighSideSwitchPrimitive()
    ls = MosfetLowSideSwitchPrimitive()
    assert ls.detect(_ctx(FIXTURE)) == [], "low-side must not fire on high-side"
    assert hs.detect(_ctx("mosfet_low_side_switch")) == [], \
        "high-side must not fire on low-side"
    # mosfet_gate_drive's gate R goes to the MCU U1 (a >=3-pin IC) — the
    # lane_arbiter case, NOT this standalone primitive.
    assert hs.detect(_ctx("mosfet_gate_drive")) == []


def test_fixture_emits_clean_lex():
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose
    from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once
    from kicad_mcp.authoring.sch_gd.serialize import serialize

    spec = golden.load_spec(FIXTURE)
    res = cached_run_once(spec, None)
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "c.kicad_sch"
        p.write_text(serialize(res.geometry, res.parts, res.catalog,
                               **golden.SERIALIZE_KW))
        lex = tuple(diagnose(p, parse_spec(spec, strict=False))["lex"])
    assert lex[:2] == (0, 0), f"motif fixture carries lethal/HARD: {lex}"
