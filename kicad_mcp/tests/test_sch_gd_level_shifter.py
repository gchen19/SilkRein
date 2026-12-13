"""Detect/emit + complementarity for the level_shifter motif.

The motif is a Tier-A Primitive (the discrete bidirectional MOSFET logic
level-shifter — research note §3, the BSS138 / AN97055 cell). Its detector
resolves terminals by NET ROLE (gate->lower rail, source->pull-up to that same
rail, drain->pull-up to the higher rail), never by a hardcoded pad string, and
is gated by the distinctive "two signal buses pulled up to two DISTINCT rails
with the gate on the lower one" signature — so it never collides with the load
switches, the common-source amp, the source follower, or the pull-up lever.
"""
from __future__ import annotations

import tempfile
from pathlib import Path

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch.geometry import pin_world_position
from kicad_mcp.authoring.sch_gd._util import _catalog_for
from kicad_mcp.authoring.sch_gd.layer2_templates import TemplateContext
from kicad_mcp.authoring.sch_gd.layer2_templates.level_shifter import (
    LevelShifterPrimitive,
)
from kicad_mcp.authoring.sch_gd.layer2_templates.mosfet_low_side_switch import (
    MosfetLowSideSwitchPrimitive,
)
from kicad_mcp.authoring.sch_gd.layer2_templates.mosfet_high_side_switch import (
    MosfetHighSideSwitchPrimitive,
)
from kicad_mcp.authoring.sch_gd.layer2_templates.common_source_amp import (
    CommonSourceAmpPrimitive,
)
from kicad_mcp.authoring.sch_gd.layer2_templates.source_follower import (
    SourceFollowerPrimitive,
)
from kicad_mcp.authoring.sch_gd.verification import golden

FIXTURE = "level_shifter"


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
    ms = LevelShifterPrimitive().detect(_ctx(FIXTURE))
    assert len(ms) == 1, "detect must fire exactly once on the level-shifter fixture"
    m = ms[0].meta
    # terminals resolved by NET ROLE, not pad string: this install's Device:Q_NMOS
    # uses LETTER pads, so G/S/D must come back as letters.
    assert (m["gate_pad"], m["source_pad"], m["drain_pad"]) == ("G", "S", "D")
    assert m["q"] == "Q1"
    # source pulled up to the SAME (lower) rail the gate sits on; drain pulled up
    # to the OTHER (higher) rail — the defining two-rail straddle.
    assert m["gate_rail"] == "+3V3" and m["vl_net"] == "+3V3"
    assert m["vh_net"] == "+5V"
    assert m["lv_net"] == "SDA_LV" and m["hv_net"] == "SDA_HV"
    assert m["rpu_l"] == "Rpu_L" and m["rpu_h"] == "Rpu_H"
    # the whole cell is claimed (so the generic placer/router skips it).
    assert set(ms[0].member_refs) == {"Q1", "Rpu_L", "Rpu_H"}


def test_emit_canonical_orientation_and_handled_nets():
    ctx = _ctx(FIXTURE)
    prim = LevelShifterPrimitive()
    m = prim.detect(ctx)[0]
    local = prim.emit(m, ctx)
    meta = m.meta
    # canonical horizontal straddle: gate DOWN, source LEFT, drain RIGHT. The
    # x-mirror supplies the reflection a single rotation can't (gate-down AND
    # source-left/drain-right together).
    assert local.placed_mirror.get("Q1") in ("x", "y")
    q_rot = local.placed_parts["Q1"][1]
    qpart = ctx.part_at["Q1"]
    from dataclasses import replace as _replace
    q0 = _replace(qpart, at_mm=qpart.at_mm, rotation_deg=q_rot,
                  mirror=local.placed_mirror.get("Q1"))
    g = pin_world_position(q0, meta["gate_pad"], ctx.catalog)
    s = pin_world_position(q0, meta["source_pad"], ctx.catalog)
    d = pin_world_position(q0, meta["drain_pad"], ctx.catalog)
    assert g[1] > s[1] and g[1] > d[1], "gate must point DOWN (lowest pin)"
    assert s[0] < d[0], "source LEFT of drain"
    # both pull-ups rise ABOVE their power terminals.
    assert local.placed_parts["Rpu_L"][0][1] < s[1], "Rpu_L sits ABOVE the source"
    assert local.placed_parts["Rpu_H"][0][1] < d[1], "Rpu_H sits ABOVE the drain"
    # only the internal signal buses are claimed; the two +V rails are left to the
    # power-symbol router (never claimed).
    assert local.handled_nets == frozenset({"SDA_LV", "SDA_HV"})
    assert "+3V3" not in local.handled_nets and "+5V" not in local.handled_nets
    # the LV / HV buses exit as boundary ports.
    assert {l.net for l in local.labels} == {"SDA_LV", "SDA_HV"}
    assert all(l.is_port for l in local.labels)


def test_does_not_fire_on_load_switches_or_amp_or_follower():
    # the level-shifter signature (gate on a rail; two signal buses each pulled up
    # to a DISTINCT rail; no GND terminal) is disjoint from every sibling discrete
    # stage — none of their fixtures may cross-fire this detector.
    prim = LevelShifterPrimitive()
    for other in ("mosfet_low_side_switch", "mosfet_high_side_switch",
                  "common_source_amp", "source_follower", "mosfet_gate_drive"):
        assert prim.detect(_ctx(other)) == [], f"level_shifter cross-fired on {other}"


def test_siblings_do_not_fire_on_level_shifter():
    # and the reverse: no sibling discrete-stage detector may fire on the
    # level-shifter fixture (no GND terminal, gate on a rail, pull-ups to rails).
    ctx = _ctx(FIXTURE)
    assert MosfetLowSideSwitchPrimitive().detect(ctx) == []
    assert MosfetHighSideSwitchPrimitive().detect(ctx) == []
    assert CommonSourceAmpPrimitive().detect(ctx) == []
    assert SourceFollowerPrimitive().detect(ctx) == []


def test_fixture_emits_clean_lex():
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose
    from kicad_mcp.authoring.sch_gd.glue import run_on_spec
    from kicad_mcp.authoring.sch_gd.serialize import serialize

    spec = golden.load_spec(FIXTURE)
    res = run_on_spec(spec)  # the production auto-select path
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "c.kicad_sch"
        p.write_text(serialize(res.geometry, res.parts, res.catalog,
                               **golden.SERIALIZE_KW))
        lex = tuple(diagnose(p, parse_spec(spec, strict=False))["lex"])
    assert lex[:2] == (0, 0), f"level_shifter carries lethal/HARD: {lex}"
