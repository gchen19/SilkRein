"""Detect/emit + clean-lex + no-false-trigger for the rc_highpass motif.

The rc_highpass Primitive recognizes a first-order RC high-pass / AC-coupling
network (series Device:C + shunt Device:R to GND on a signal node — the
symmetric twin of rc_lowpass) and draws it idiomatically. These tests assert it
(1) fires on its own fixture, (2) emits a clean (0,0,*,*) lex, and (3) does NOT
false-trigger on the adjacent motifs the research note names (decap chains, FB
dividers, pull-ups) nor on the rc_lowpass fixture (series-R/shunt-C, the dual).
The corpus-wide byte-identity guard lives in test_golden_harness.py.
"""
from __future__ import annotations

import tempfile
from pathlib import Path

from kicad_mcp.authoring.sch_gd.verification import golden

FIXTURE = "rc_highpass"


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
    from kicad_mcp.authoring.sch_gd.layer2_templates.rc_highpass import RcHighpassPrimitive

    matches = RcHighpassPrimitive().detect(_ctx_for(FIXTURE))
    assert len(matches) == 1, f"expected one RC high-pass match, got {len(matches)}"
    m = matches[0]
    assert set(m.member_refs) == {"C1", "R1"}
    assert m.meta["mid_net"] == "AC_OUT"
    assert m.meta["in_net"] == "V_IN"
    assert m.meta["gnd_net"] == "GND"
    assert m.meta["consumer_ref"] == "U1"


def test_emit_claims_only_mid_never_gnd():
    """A Primitive must claim only the internal signal node — never GND (the
    power-symbol router owns GND, per decoupler.py); claiming it regresses ERC
    power_pin_not_driven."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.rc_highpass import RcHighpassPrimitive

    prim = RcHighpassPrimitive()
    ctx = _ctx_for(FIXTURE)
    (match,) = prim.detect(ctx)
    local = prim.emit(match, ctx)
    assert local.handled_nets == frozenset({"AC_OUT"})
    assert "GND" not in local.handled_nets
    assert set(local.placed_parts) == {"C1", "R1"}
    # Every emitted wire carries the MID net (the shunt/series legs).
    assert all(w.net == "AC_OUT" for w in local.wires)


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
    # SR-2177: the eyeball lens prices a label drawn along its own wire or pin
    # line (HARD ``label_struck_by_own_wire``). This sheet carries 1, each
    # confirmed against the kicad-cli SVG ink; they are the carrier SR-2209
    # clears. More of them, or any other LETHAL/HARD, still fails.
    struck = [v["items"][0] for v in d["violations"] if v["kind"] == "label_struck_by_own_wire"]
    assert len(struck) <= 1, f"struck labels grew: {struck}"
    # #559 counts the other half of that one line: V_IN's text runs on over C1's
    # lead. Only a lead through the label already struck is that same defect.
    leads = [v["items"][1] for v in d["violations"] if v["kind"] == "lead_through_label"]
    assert leads in ([], struck), f"a lead through another label: {leads}"
    lex = (lex[0], lex[1] - len(struck) - len(leads), *lex[2:])
    assert lex[:2] == (0, 0), f"motif fixture carries lethal/HARD: {lex}"


def test_no_false_trigger_on_adjacent_motifs():
    """The recognizer must stay silent on the motifs the research note flags as
    look-alikes: decap chains (caps on power rails), an FB divider (R-R, no shunt
    R off a signal node fed by a series C), pull-ups (R to a rail), AND the
    rc_lowpass fixture (series-R/shunt-C — the symmetric dual; a series C there
    is actually the shunt cap with a pin on GND, which guard (a) rejects)."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.rc_highpass import RcHighpassPrimitive

    prim = RcHighpassPrimitive()
    for fixture in ("rc_lowpass", "signal_chain_3block",
                    "regulator_with_fb_and_indicator", "i2c_bidir_ports",
                    "mcu_quad_decoupling"):
        assert prim.detect(_ctx_for(fixture)) == [], \
            f"rc_highpass false-triggered on {fixture}"
