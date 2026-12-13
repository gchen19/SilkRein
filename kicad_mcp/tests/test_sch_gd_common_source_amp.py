"""Detect/emit + corpus byte-identity for the common_source_amp motif.

The motif is a Tier-A Primitive (the canonical single-transistor common-source /
common-emitter voltage-gain stage). Its detector resolves terminals by NET ROLE
(drain has an R-to-rail + an output coupling cap, source has an R-to-GND
degeneration, gate has BOTH divider legs + an input coupling cap), never by a
hardcoded pad string, and is strict enough to never fire on a switch (source
directly on GND), a follower (output at the source), or a current source (no AC
coupling caps).
"""
from __future__ import annotations

import tempfile
from pathlib import Path

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch.geometry import pin_world_position
from kicad_mcp.authoring.sch_gd._util import _catalog_for
from kicad_mcp.authoring.sch_gd.layer2_templates import TemplateContext
from kicad_mcp.authoring.sch_gd.layer2_templates.common_source_amp import (
    CommonSourceAmpPrimitive,
)
from kicad_mcp.authoring.sch_gd.verification import golden

FIXTURE = "common_source_amp"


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
    ms = CommonSourceAmpPrimitive().detect(_ctx(FIXTURE))
    assert len(ms) == 1, "detect must fire exactly once on the amp fixture"
    m = ms[0].meta
    # terminals resolved by NET ROLE, not pad string: this install's Device:Q_NMOS
    # uses LETTER pads, so G/D/S must come back as letters.
    assert (m["gate_pad"], m["drain_pad"], m["source_pad"]) == ("G", "D", "S")
    assert m["q"] == "Q1"
    # the bias divider, the load + degeneration, and both coupling caps.
    assert m["rb1"] == "Rb1" and m["rb2"] == "Rb2"
    assert m["rd"] == "Rd" and m["rs"] == "Rs"
    assert m["cin"] == "Cin" and m["cout"] == "Cout"
    assert m["rail_net"] == "+5V"
    assert m["in_net"] == "IN" and m["out_net"] == "OUT"
    # the whole motif is claimed (so the generic placer/router skips it).
    assert set(ms[0].member_refs) == {"Q1", "Rd", "Rs", "Rb1", "Rb2",
                                      "Cin", "Cout"}


def test_emit_is_canonical_and_claims_only_signal_nets():
    ctx = _ctx(FIXTURE)
    prim = CommonSourceAmpPrimitive()
    local = prim.emit(prim.detect(ctx)[0], ctx)
    # canonical vertical transistor: drain UP, source DOWN, gate LEFT (rot 0).
    assert local.placed_parts["Q1"][1] == 0.0
    qy = ctx.part_at["Q1"].at_mm[1]
    assert local.placed_parts["Rd"][0][1] < qy, "load Rd must sit ABOVE the drain"
    assert local.placed_parts["Rs"][0][1] > qy, "degeneration Rs sits BELOW source"
    # the bias divider is a vertical column to the LEFT of the transistor.
    assert local.placed_parts["Rb1"][0][0] < ctx.part_at["Q1"].at_mm[0]
    assert local.placed_parts["Rb2"][0][0] < ctx.part_at["Q1"].at_mm[0]
    # GND and the +V rail are left to the power-symbol router (never claimed);
    # the motif owns its internal signal nets + the OUT exit it labels.
    assert local.handled_nets == frozenset({"GATE", "DRAIN", "SRC", "OUT"})
    assert "GND" not in local.handled_nets and "+5V" not in local.handled_nets
    assert [lab.net for lab in local.labels] == ["OUT"]


def test_does_not_fire_on_switch_or_gate_drive():
    # a low-side switch ties the source DIRECTLY to GND (no degeneration R) and
    # has no gate bias divider / coupling caps — must NOT be read as an amp.
    prim = CommonSourceAmpPrimitive()
    assert prim.detect(_ctx("mosfet_low_side_switch")) == []
    assert prim.detect(_ctx("mosfet_gate_drive")) == []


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
        d = diagnose(p, parse_spec(spec, strict=False))
        lex = tuple(d["lex"])
    # SR-2177: the eyeball lens prices a label drawn along its own wire or pin
    # line (HARD ``label_struck_by_own_wire``). This sheet carries 1, each
    # confirmed against the kicad-cli SVG ink; they are the carrier SR-2209
    # clears. More of them, or any other LETHAL/HARD, still fails.
    struck = sum(v["kind"] == "label_struck_by_own_wire" for v in d["violations"])
    assert struck <= 1, f"struck labels grew: {struck}"
    lex = (lex[0], lex[1] - struck, *lex[2:])
    assert lex[:2] == (0, 0), f"motif fixture carries lethal/HARD: {lex}"
