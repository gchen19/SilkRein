"""Detect/emit + corpus byte-identity for the source_follower motif.

The motif is a Tier-A Primitive (the source-follower / common-drain buffer —
research-note motif #4). Its detector resolves terminals by NET ROLE
(drain→rail directly, source→Rs→GND + output, gate←Rg), never by a hardcoded
pad string, and is gated to the follower shape (drain on the rail, OUTPUT taken
at the SOURCE) so it never collides with the low-side-switch primitive (source
on GND) or the common-source amp (output on the drain through a load).
"""
from __future__ import annotations

import tempfile
from pathlib import Path

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch.geometry import pin_world_position
from kicad_mcp.authoring.sch_gd._util import _catalog_for
from kicad_mcp.authoring.sch_gd.layer2_templates import TemplateContext
from kicad_mcp.authoring.sch_gd.layer2_templates.source_follower import (
    SourceFollowerPrimitive,
)
from kicad_mcp.authoring.sch_gd.verification import golden

FIXTURE = "source_follower"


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
    ms = SourceFollowerPrimitive().detect(_ctx(FIXTURE))
    assert len(ms) == 1, "detect must fire exactly once on the keystone fixture"
    m = ms[0].meta
    # terminals resolved by NET ROLE, not pad string: this install's Device:Q_NMOS
    # uses LETTER pads, so G/S/D must come back as letters.
    assert (m["gate_pad"], m["source_pad"], m["drain_pad"]) == ("G", "S", "D")
    assert m["q"] == "Q1"
    # the DEFINING follower roles: drain DIRECTLY on the rail, output at SOURCE.
    assert m["rail_net"] == "+5V"
    assert m["vout_net"] == "VOUT" and m["out_net"] == "OUT"
    assert m["rs"] == "Rs" and m["cout"] == "Cout" and m["rg"] == "Rg"
    assert m["gate_drv_net"] == "IN"
    # the whole motif is claimed (so the generic placer/router skips it).
    assert set(ms[0].member_refs) == {"Q1", "Rs", "Cout", "Rg"}


def test_emit_takes_output_at_source():
    ctx = _ctx(FIXTURE)
    prim = SourceFollowerPrimitive()
    local = prim.emit(prim.detect(ctx)[0], ctx)
    # canonical vertical transistor: drain UP, source DOWN, gate LEFT (rot 0).
    assert local.placed_parts["Q1"][1] == 0.0
    qy = ctx.part_at["Q1"].at_mm[1]
    # Rs hangs BELOW the source (drops to GND); Cout sits to the RIGHT (output).
    assert local.placed_parts["Rs"][0][1] > qy, "Rs must sit below the source"
    cout_x = local.placed_parts["Cout"][0][0]
    rg_x = local.placed_parts["Rg"][0][0]
    qx = ctx.part_at["Q1"].at_mm[0]
    assert cout_x > qx, "Cout (output coupling) sits to the right of the source"
    assert rg_x < qx, "Rg (gate series) sits to the left of the gate"
    # GND, the +V rail and the IN/OUT ports are left to the power/port routers;
    # only the internal signal nets GATE + VOUT are wired here.
    assert local.handled_nets == frozenset({"GATE", "VOUT"})
    assert "GND" not in local.handled_nets and "+5V" not in local.handled_nets


def test_does_not_fire_on_low_side_switch():
    # The low-side switch ties its source DIRECTLY to GND and runs its drain
    # through a load to the rail — neither the source-on-Rs nor the
    # drain-on-rail-directly test holds, so this follower must not fire.
    assert SourceFollowerPrimitive().detect(_ctx("mosfet_low_side_switch")) == []
    assert SourceFollowerPrimitive().detect(_ctx("mosfet_gate_drive")) == []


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
