"""Detect/emit + complementarity for the current_source motif.

The motif is a Tier-A Primitive (a discrete current source / sink: one
transistor whose emitter/source returns to GND through a SENSE resistor that
programs the current, base/gate held at a FIXED bias divider, collector/drain
delivering the regulated current through a load to a rail). Its detector
resolves terminals by NET ROLE (base has BOTH divider legs, collector has an
R-to-rail and NO R-to-GND, emitter has an R-to-GND and NO R-to-rail), never by
a hardcoded pad string, and is strict enough to be COMPLEMENTARY with the other
discrete-transistor motifs:

* it does NOT fire on the common-source AMP (which AC-couples in/out — caps that
  a fixed-bias current source lacks), the FOLLOWER (drain directly on a rail),
  or the low-side SWITCH (emitter directly on GND, logic-driven gate);
* and none of those fire on the current_source fixture.
"""
from __future__ import annotations

import tempfile
from pathlib import Path

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch.geometry import pin_world_position
from kicad_mcp.authoring.sch_gd._util import _catalog_for
from kicad_mcp.authoring.sch_gd.layer2_templates import TemplateContext
from kicad_mcp.authoring.sch_gd.layer2_templates.current_source import (
    CurrentSourcePrimitive,
)
from kicad_mcp.authoring.sch_gd.layer2_templates.common_source_amp import (
    CommonSourceAmpPrimitive,
)
from kicad_mcp.authoring.sch_gd.layer2_templates.source_follower import (
    SourceFollowerPrimitive,
)
from kicad_mcp.authoring.sch_gd.layer2_templates.mosfet_low_side_switch import (
    MosfetLowSideSwitchPrimitive,
)
from kicad_mcp.authoring.sch_gd.verification import golden

FIXTURE = "current_source"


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
    ms = CurrentSourcePrimitive().detect(_ctx(FIXTURE))
    assert len(ms) == 1, "detect must fire exactly once on the current_source fixture"
    m = ms[0].meta
    # terminals resolved by NET ROLE, not pad string: this install's Device:Q_NPN
    # uses LETTER pads, so B/C/E must come back as letters.
    assert (m["base_pad"], m["coll_pad"], m["emit_pad"]) == ("B", "C", "E")
    assert m["q"] == "Q1"
    # the fixed bias divider, the load + the sense resistor.
    assert m["rb1"] == "Rb1" and m["rb2"] == "Rb2"
    assert m["rload"] == "Rload" and m["rset"] == "Rset"
    assert m["rail_net"] == "+5V"
    assert m["sense_net"] == "SENSE" and m["coll_net"] == "COLL"
    # the whole motif is claimed (so the generic placer/router skips it).
    assert set(ms[0].member_refs) == {"Q1", "Rload", "Rset", "Rb1", "Rb2"}


def test_emit_is_canonical_and_owns_only_internal_nodes():
    ctx = _ctx(FIXTURE)
    prim = CurrentSourcePrimitive()
    local = prim.emit(prim.detect(ctx)[0], ctx)
    # canonical vertical transistor: collector UP, emitter DOWN, base LEFT (rot 0).
    assert local.placed_parts["Q1"][1] == 0.0
    qx, qy = ctx.part_at["Q1"].at_mm
    assert local.placed_parts["Rload"][0][1] < qy, "load Rload sits ABOVE collector"
    assert local.placed_parts["Rset"][0][1] > qy, "sense Rset sits BELOW emitter"
    # the bias divider is a vertical column to the LEFT of the transistor.
    assert local.placed_parts["Rb1"][0][0] < qx
    assert local.placed_parts["Rb2"][0][0] < qx
    # the internal SENSE node is owned; GND and the +V rail are left to the
    # power-symbol router (never claimed) so power_pin_not_driven ERC stays clean.
    assert local.handled_nets == frozenset({"BIAS", "COLL", "SENSE"})
    assert "GND" not in local.handled_nets and "+5V" not in local.handled_nets


def test_does_not_fire_on_adjacent_transistor_motifs():
    # the amp (AC coupling caps), the follower (output at source / drain on rail),
    # and the low-side switch (source directly on GND) must NOT read as a current
    # source.
    prim = CurrentSourcePrimitive()
    assert prim.detect(_ctx("common_source_amp")) == []
    assert prim.detect(_ctx("source_follower")) == []
    assert prim.detect(_ctx("mosfet_low_side_switch")) == []


def test_adjacent_motifs_do_not_fire_on_current_source():
    # complementarity in the other direction: none of the sibling discrete-stage
    # detectors may claim the current_source fixture.
    ctx = _ctx(FIXTURE)
    assert CommonSourceAmpPrimitive().detect(ctx) == []
    assert SourceFollowerPrimitive().detect(ctx) == []
    assert MosfetLowSideSwitchPrimitive().detect(ctx) == []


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
