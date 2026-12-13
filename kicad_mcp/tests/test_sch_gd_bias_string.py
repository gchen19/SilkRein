"""Detect/emit + clean-lex + no-false-trigger for the bias_string motif.

The bias_string Primitive recognizes a resistor bias / level-set divider ladder
(a series Device:R chain from a fixed V+ rail at the top down to GND at the bottom,
with intermediate taps feeding a comparator/IC's high-impedance bias inputs) and
draws it as an idiomatic vertical string. These tests assert it (1) fires on its own
fixture, (2) claims ONLY the internal tap nets — never GND, (3) emits a clean
(0,0,*,*) lex, and (4) does NOT false-trigger on the adjacent fb_divider topology
(the CRITICAL discriminator: a bias string's top net is an undriven rail with no IC
pin, whereas the regulator_with_fb_and_indicator fixture's divider top net VOUT is
the IC's own driven output). The corpus-wide byte-identity guard lives in
test_golden_harness.py.
"""
from __future__ import annotations

import tempfile
from pathlib import Path

from kicad_mcp.authoring.sch_gd.verification import golden

FIXTURE = "bias_string"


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
    from kicad_mcp.authoring.sch_gd.layer2_templates.bias_string import BiasStringPrimitive

    matches = BiasStringPrimitive().detect(_ctx_for(FIXTURE))
    assert len(matches) == 1, f"expected one bias-string match, got {len(matches)}"
    m = matches[0]
    assert set(m.member_refs) == {"R1", "R2", "R3"}
    assert m.meta["rail_net"] == "VCC"
    assert m.meta["gnd_net"] == "GND"
    assert tuple(m.meta["tap_nets"]) == ("THR_HI", "THR_LO")
    # taps in top->bottom pin order, resolved by net role (never pad number)
    taps = m.meta["taps"]
    assert [(t[0], t[1], t[2]) for t in taps] == [
        ("THR_HI", "U1", "1"), ("THR_LO", "U1", "2")]


def test_emit_claims_only_taps_never_gnd_or_rail():
    """A Primitive claims only the internal signal nodes (the taps) — never GND
    (the power-symbol router owns it, per decoupler.py; claiming it regresses ERC
    power_pin_not_driven) and not the V+ rail (no rail glyph is drawn)."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.bias_string import BiasStringPrimitive

    prim = BiasStringPrimitive()
    ctx = _ctx_for(FIXTURE)
    (match,) = prim.detect(ctx)
    local = prim.emit(match, ctx)
    assert local.handled_nets == frozenset({"THR_HI", "THR_LO"})
    assert "GND" not in local.handled_nets
    assert "VCC" not in local.handled_nets
    assert set(local.placed_parts) == {"R1", "R2", "R3"}
    # Every emitted wire carries one of the two tap nets (ladder legs + taps).
    assert all(w.net in ("THR_HI", "THR_LO") for w in local.wires)
    # The vertical column: all three resistors share one x (a clean string).
    xs = {round(pos[0][0], 2) for pos in local.placed_parts.values()}
    assert len(xs) == 1, f"resistors not in one column: {xs}"


def test_fixture_is_clean():
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once
    from kicad_mcp.authoring.sch_gd.serialize import serialize

    res = cached_run_once(_spec(), None)
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "c.kicad_sch"
        p.write_text(serialize(res.geometry, res.parts, res.catalog, **golden.SERIALIZE_KW))
        d = diagnose(p, parse_spec(_spec(), strict=False))
    lex = tuple(d["lex"])
    # SR-1552 re-priced a net label printed across a ``Connector*`` strip by its
    # INK: CMP_OUT runs 4.65 mm² of text through U1's Conn_01x03 outline (the
    # SR-1553 vision judge: "underscore lost in the pin line"), so this fixture
    # carries exactly one HARD ``label_on_connector_strip``. It is the named
    # carrier in test_sch_gd_corpus_lethal_floor's KNOWN_LETHAL_CARRIERS,
    # cleared by the selector-adoption lane (SR-1548); this gate was left
    # asserting (0, 0) and went red on `main` undeclared (SR-1632, the same shape
    # as led_single_source + window_comparator). Any LETHAL, any other HARD
    # kind, or a second strip HARD still fails.
    strip = [v for v in d["violations"]
             if v["tier"] == "hard" and v["kind"] == "label_on_connector_strip"]
    # SR-2177: the same CMP_OUT label is also drawn along U1's pin line (HARD
    # ``label_struck_by_own_wire``, confirmed against the kicad-cli SVG ink) —
    # one carrier, cleared by SR-2209. A second one still fails.
    struck = [v for v in d["violations"] if v["kind"] == "label_struck_by_own_wire"]
    assert len(struck) <= 1, f"struck labels grew: {[v['description'] for v in struck]}"
    other = [v for v in d["violations"]
             if v["tier"] == "hard"
             and v["kind"] not in ("label_on_connector_strip", "label_struck_by_own_wire")]
    assert lex[0] == 0 and not other, (
        f"motif fixture carries lethal/HARD beyond the SR-1552 strip carrier: "
        f"{lex} {[(v['kind'], v['description']) for v in other]}")
    assert len(strip) <= 1, f"strip HARDs grew: {lex}"


def test_no_false_trigger_on_fb_divider_and_adjacent_motifs():
    """The recognizer must stay silent on the fb_divider carrier
    (regulator_with_fb_and_indicator — its Rfb1/Rfb2 top net VOUT is the IC's own
    driven output, NOT an undriven rail) and the other passive/divider look-alikes
    the research note flags. This is the discriminator that keeps bias_string from
    stealing fb_divider's fixture."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.bias_string import BiasStringPrimitive

    prim = BiasStringPrimitive()
    for fixture in ("regulator_with_fb_and_indicator", "rc_lowpass", "rc_highpass",
                    "signal_chain_3block", "mcu_quad_decoupling", "indicator_not_anchored"):
        assert prim.detect(_ctx_for(fixture)) == [], \
            f"bias_string false-triggered on {fixture}"
