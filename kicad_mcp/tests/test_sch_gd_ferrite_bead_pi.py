"""Detect/emit + clean-lex + no-false-trigger for the ferrite_bead_pi motif.

The ferrite_bead_pi Primitive recognizes a ferrite-bead pi supply filter (a
2-pin ferrite-bead-family series element between two non-GND rails, each rail
carrying a shunt Device:C to GND) and draws it idiomatically. These tests assert
it (1) fires on its own fixture with the right roles, (2) claims only the SIGNAL
rail nodes — never GND, (3) emits a clean (0,0,*,*) lex, and (4) does NOT
false-trigger on the adjacent motifs the research note names — above all the
decap fixtures (a bead between two caps is the look-alike risk; a *plain* decap
pair has no series bead). The corpus-wide byte-identity guard lives in
test_golden_harness.py.
"""
from __future__ import annotations

import tempfile
from pathlib import Path

from kicad_mcp.authoring.sch_gd.verification import golden

FIXTURE = "ferrite_bead_pi"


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
    from kicad_mcp.authoring.sch_gd.layer2_templates.ferrite_bead_pi import (
        FerriteBeadPiPrimitive)

    matches = FerriteBeadPiPrimitive().detect(_ctx_for(FIXTURE))
    assert len(matches) == 1, f"expected one ferrite-bead-pi match, got {len(matches)}"
    m = matches[0]
    assert set(m.member_refs) == {"FB1", "C1", "C2"}
    # Roles resolved by net role: +3V3 is the (recognised supply) INPUT rail,
    # AVDD the (signal) OUTPUT rail carrying the consumer, GND never an endpoint.
    assert m.meta["in_net"] == "+3V3"
    assert m.meta["out_net"] == "AVDD"
    assert m.meta["gnd_net"] == "GND"
    assert m.meta["consumer_ref"] == "U1"
    assert m.meta["in_is_power"] is True
    assert m.meta["out_is_power"] is False


def test_emit_claims_signal_rails_never_gnd():
    """A Primitive must claim only the internal SIGNAL rail nodes — never GND
    (the power-symbol router owns GND, per decoupler.py); claiming it regresses
    ERC power_pin_not_driven. The recognised +3V3 supply rail keeps a motif-emitted
    rail glyph so it is sourced once template-owned."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.ferrite_bead_pi import (
        FerriteBeadPiPrimitive)

    prim = FerriteBeadPiPrimitive()
    ctx = _ctx_for(FIXTURE)
    (match,) = prim.detect(ctx)
    local = prim.emit(match, ctx)
    assert local.handled_nets == frozenset({"AVDD", "+3V3"})
    assert "GND" not in local.handled_nets
    assert set(local.placed_parts) == {"FB1", "C1", "C2"}
    # Every emitted wire carries one of the claimed SIGNAL rails (no GND wires).
    assert all(w.net in ("AVDD", "+3V3") for w in local.wires)
    # The claimed supply rail (+3V3) gets exactly one motif rail glyph; AVDD (a
    # plain signal node fully wired to the consumer) needs none.
    assert {ps.net for ps in local.power_symbols} == {"+3V3"}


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
    """The recognizer must stay silent on the look-alikes the research note flags:
    plain decap pairs (caps on a rail to GND, but NO series bead) and an FB
    divider / signal chains. A bead between two caps is the headline risk — these
    fixtures have caps to GND but no ferrite-bead-family series element."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.ferrite_bead_pi import (
        FerriteBeadPiPrimitive)

    prim = FerriteBeadPiPrimitive()
    for fixture in ("mcu_quad_decoupling", "dual_ldo_power_tree",
                    "mcu_decoupling_congestion", "rc_lowpass",
                    "regulator_with_fb_and_indicator", "signal_chain_3block"):
        assert prim.detect(_ctx_for(fixture)) == [], \
            f"ferrite_bead_pi false-triggered on {fixture}"
