"""Detect/emit + clean-lex + no-false-trigger for the rc_snubber motif.

The rc_snubber Primitive recognizes a series R+C snubber placed ACROSS a switching
node to GND — the R and C share a PRIVATE 2-member junction, one outer net is GND
and the other is a switch node (transistor / inductor / regulator-SW). These tests
assert it (1) fires on its own fixture, (2) claims only the private junction (never
GND, never the shared SW node), (3) emits a clean (0,0,*,*) lex, and (4) does NOT
false-trigger on the adjacent motifs the research note names (rc_lowpass — whose
shared R-C node carries a consumer, so it is not private; decap chains — C far-net
on a rail; FB dividers — R-R, no R-C junction; a low-side FET switch with no R-C
junction). The corpus-wide byte-identity guard lives in test_golden_harness.py.
"""
from __future__ import annotations

import tempfile
from pathlib import Path

from kicad_mcp.authoring.sch_gd.verification import golden

FIXTURE = "rc_snubber"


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
    from kicad_mcp.authoring.sch_gd.layer2_templates.rc_snubber import RcSnubberPrimitive

    matches = RcSnubberPrimitive().detect(_ctx_for(FIXTURE))
    assert len(matches) == 1, f"expected one RC snubber match, got {len(matches)}"
    m = matches[0]
    assert set(m.member_refs) == {"R1", "C1"}
    assert m.meta["j_net"] == "SNUB_J"
    assert m.meta["sw_net"] == "SW"
    assert m.meta["gnd_net"] == "GND"
    # SW-side element is the R, GND-side element is the C (idiomatic).
    assert m.meta["sw_elem"] == "R1"
    assert m.meta["gnd_elem"] == "C1"
    # The leg is anchored to the switch device on SW (the FET).
    assert m.meta["anchor_ref"] == "Q1"


def test_emit_claims_only_private_junction_never_gnd_or_sw():
    """A Primitive claims only the internal node it fully wires — here the PRIVATE
    R-C junction. It must NOT claim GND (the power-symbol router owns GND, per
    decoupler.py) nor SW (shared with the FET/inductor, owned by the generic
    router); claiming either regresses ERC / double-wires the shared node."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.rc_snubber import RcSnubberPrimitive

    prim = RcSnubberPrimitive()
    ctx = _ctx_for(FIXTURE)
    (match,) = prim.detect(ctx)
    local = prim.emit(match, ctx)
    assert local.handled_nets == frozenset({"SNUB_J"})
    assert "GND" not in local.handled_nets
    assert "SW" not in local.handled_nets
    assert set(local.placed_parts) == {"R1", "C1"}
    # Every emitted wire carries the private junction net (the internal leg).
    assert all(w.net == "SNUB_J" for w in local.wires)


def test_emit_draws_vertical_leg():
    """The idiomatic drawing is a vertical leg: the SW-side R sits ABOVE the
    GND-side C (same x, smaller y)."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.rc_snubber import RcSnubberPrimitive

    prim = RcSnubberPrimitive()
    ctx = _ctx_for(FIXTURE)
    (match,) = prim.detect(ctx)
    local = prim.emit(match, ctx)
    (r_xy, _r_rot) = local.placed_parts["R1"]
    (c_xy, _c_rot) = local.placed_parts["C1"]
    assert abs(r_xy[0] - c_xy[0]) < 1e-6, "snubber leg must be vertical (shared x)"
    assert r_xy[1] < c_xy[1], "SW-side R must sit above the GND-side C"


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
    """The recognizer must stay silent on look-alikes: an rc_lowpass (the shared
    R-C node carries a consumer => not private), decaps (C far-net on a rail), an
    FB divider (R-R, no R-C junction), and a low-side FET switch (no R-C junction
    on a switch node)."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.rc_snubber import RcSnubberPrimitive

    prim = RcSnubberPrimitive()
    for fixture in ("rc_lowpass", "regulator_with_fb_and_indicator",
                    "mcu_quad_decoupling", "mosfet_low_side_switch"):
        assert prim.detect(_ctx_for(fixture)) == [], \
            f"rc_snubber false-triggered on {fixture}"
