"""Detect/emit + corpus byte-identity for the mosfet_low_side_switch motif.

The motif is a Tier-A Primitive (the standalone low-side N-MOSFET switch — the
research-note keystone). Its detector resolves terminals by NET ROLE (source→GND,
drain→load→rail, gate←Rg), never by a hardcoded pad string, and is gated to the
STANDALONE case (gate driven by a port/label, not a >=3-pin IC) so it never
collides with the lane_arbiter gate-drive path on ``mosfet_gate_drive``.
"""
from __future__ import annotations

import tempfile
from pathlib import Path

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch.geometry import pin_world_position
from kicad_mcp.authoring.sch_gd._util import _catalog_for
from kicad_mcp.authoring.sch_gd.layer2_templates import TemplateContext
from kicad_mcp.authoring.sch_gd.layer2_templates.mosfet_low_side_switch import (
    MosfetLowSideSwitchPrimitive,
)
from kicad_mcp.authoring.sch_gd.verification import golden

FIXTURE = "mosfet_low_side_switch"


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
    ms = MosfetLowSideSwitchPrimitive().detect(_ctx(FIXTURE))
    assert len(ms) == 1, "detect must fire exactly once on the keystone fixture"
    m = ms[0].meta
    # terminals resolved by NET ROLE, not pad string: this install's Device:Q_NMOS
    # uses LETTER pads, so G/S/D must come back as letters.
    assert (m["gate_pad"], m["source_pad"], m["drain_pad"]) == ("G", "S", "D")
    assert m["q"] == "Q1"
    assert m["rg"] == "Rg" and m["rpd"] == "Rpd"
    assert m["load"] == "L1" and m["flyback"] == "D1"
    assert m["rail_net"] == "+12V" and m["gate_drv_net"] == "GATE_DRV"
    # the whole motif is claimed (so the generic placer/router skips it).
    assert set(ms[0].member_refs) == {"Q1", "Rg", "Rpd", "L1", "D1"}


def test_emit_wires_only_internal_signal_nets():
    ctx = _ctx(FIXTURE)
    prim = MosfetLowSideSwitchPrimitive()
    local = prim.emit(prim.detect(ctx)[0], ctx)
    # canonical vertical transistor: drain UP, source DOWN, gate LEFT (rot 0).
    assert local.placed_parts["Q1"][1] == 0.0
    qx = ctx.part_at["Q1"].at_mm[0]
    lx = local.placed_parts["L1"][0]
    assert lx[1] < ctx.part_at["Q1"].at_mm[1], "load must sit ABOVE the drain"
    assert local.placed_parts["D1"][0][0] > lx[0], "flyback sits beside the load"
    # GND and the +V rail are left to the power-symbol router (never claimed);
    # only the internal signal nets GATE + DRAIN are wired here.
    assert local.handled_nets == frozenset({"GATE", "DRAIN"})
    assert "GND" not in local.handled_nets and "+12V" not in local.handled_nets


def test_does_not_fire_on_mcu_pin_gate_drive():
    # mosfet_gate_drive's gate R goes to the MCU U1 (a >=3-pin IC) — that is the
    # lane_arbiter case, NOT this standalone primitive. The disjointness is what
    # keeps the keystone golden byte-identical.
    assert MosfetLowSideSwitchPrimitive().detect(_ctx("mosfet_gate_drive")) == []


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
