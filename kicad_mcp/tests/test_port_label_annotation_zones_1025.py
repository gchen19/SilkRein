"""SR-1025 — the port-label slide is blind to part ANNOTATION zones.

`_slide_clear_anchor`'s obstacle set was bodies + pin-text zones + placed ports
+ foreign wires — never Reference/Value text. This adds the missing helper and
the lever that feeds it in, and MEASURES what it buys.

## The stated blocker dissolved

The issue records that "annotation boxes are currently derived at SERIALIZE time
by a text parser, so the placement-time caller needs a nominal-position helper
first". It does not: ``property_offsets(rotation, catalog.body_bbox(lib))``
derives them from body bbox + rotation alone — information the placer already
has — and ``serialize.py`` computes the shipped default the same way. So
``annotation_zones_by_ref`` reproduces the writer's DEFAULT anchor by
construction, exactly as ``pin_text_zones_by_pad`` does for pin text.

⚠ **Nominal, not contractual.** Measured across 4 fixtures, the serialize-time
occupancy pass (``serialize._annotation_overrides``) moves **14 of 25** parts'
annotations — so the nominal box is the shipped box for only ~44 % of parts.
Reserving it is a bet that fewer slide intrusions means fewer overrides are
needed. That bet is what the lever measures, and why it ships OFF.

## Measured: the lever works, and bq is still not fixed

    fixture           lever OFF              lever ON               verdict
    bq25622_charger   lex(0,0,11,13) aoa 1   lex(0,0,11,13) aoa 1   NO CHANGE
    i2c_bidir_ports   lex(0,0,6,6)   aoa 1   lex(0,0,6,6)   aoa 1   no change
    mcu_dec_bank      lex(0,0,9,7)   aoa 1   lex(0,0,8,6)   aoa 0   AOA 1 -> 0
    tps7h4012         lex(1,0,54,20) aoa 1   lex(1,0,53,19) aoa 1   lex improves
    opamp_inverting   lex(0,0,6,3)   aoa 2   lex(0,0,6,3)   aoa 2   no change

And the mechanism probe explains bq: with the lever OFF, two labels sit inside
annotation zones (``REGN`` in C5's, ``SYS`` in C4's); with it ON, **zero** do.
The lever removes exactly the intrusions it targets — and bq's caption stack is
unmoved. **So the issue's causal hypothesis does not hold for its own target
fixture**: C3's ref-on-value stack is not caused by a port label occupying the
zone. SR-1025's exit condition (drive bq's two scaffold ceilings to 0) is
therefore NOT met by this change, and the issue stays open.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch_gd.glue import _run_once
from kicad_mcp.authoring.sch_gd.layer1_geometry.port_label import annotation_zones_by_ref
from kicad_mcp.authoring.sch_gd.serialize import serialize

_BASE = Path(__file__).resolve().parent / "datasets" / "hand_authored_references"
_BQ = {"joint_power_annotation": True, "port_labels": True}


def _spec(fx):
    p = _BASE / fx / "spec.json"
    if not p.exists():
        pytest.skip("hand_authored_references corpus not available")
    return json.loads(p.read_text())


def _ship(fx, combo, **extra):
    res = _run_once(_spec(fx), **{**combo, **extra})
    return serialize(res.geometry, res.parts, res.catalog,
                     driven_power_nets=res.driven_power_nets)


def _zone_hits(fx, combo, flag):
    """(labels, sorted {(net, ref)} where a label anchor sits in a part's
    nominal annotation box)."""
    res = _run_once(_spec(fx), **{**combo, "port_label_annotation_zones": flag})
    z = annotation_zones_by_ref(res.parts, res.catalog)
    hits = set()
    for lab in res.geometry.labels:
        lx, ly = lab.at
        for ref, boxes in z.items():
            for b in boxes:
                if b[0] - 0.5 <= lx <= b[2] + 0.5 and b[1] - 0.5 <= ly <= b[3] + 0.5:
                    hits.add((lab.net, ref))
    return len(res.geometry.labels), sorted(hits)


# --- the helper --------------------------------------------------------------

def test_the_helper_reproduces_the_serializers_default_anchor():
    """``property_offsets`` + ``catalog.body_bbox`` is what ``serialize.py``
    uses; the helper must agree, or it is modelling a box the writer never
    emits.

    ⚠ The bbox must be LIBRARY-LOCAL. Handing ``property_offsets`` a
    ``body_world_bbox`` yields offsets a whole part-coordinate off (C3's
    Reference at y=-5 instead of y~136) — it does its own Y-flip and rotation.
    """
    from kicad_mcp.authoring.pcb_writer import default_symbol_for
    from kicad_mcp.authoring.sch.text_layout import property_offsets

    res = _run_once(_spec("bq25622_charger"), **_BQ)
    z = annotation_zones_by_ref(res.parts, res.catalog)
    assert z, "no annotation zones derived"
    for ref, part in sorted(res.parts.items()):
        if ref not in z:
            continue
        lib = part.symbol or default_symbol_for(part.ref, part.footprint)
        (roff, _), _ = property_offsets(part.rotation_deg,
                                        res.catalog.body_bbox(lib))
        want_x = part.at_mm[0] + roff[0]
        box = z[ref][0]
        assert box[0] - 0.01 <= want_x <= box[2] + 0.01, (
            f"{ref}: Reference anchor x={want_x} outside its own nominal box {box}")


def test_the_zones_cover_every_part_with_a_body():
    res = _run_once(_spec("bq25622_charger"), **_BQ)
    z = annotation_zones_by_ref(res.parts, res.catalog)
    assert len(z) == len(res.parts), (
        f"derived {len(z)} zones for {len(res.parts)} parts")


# --- the lever ---------------------------------------------------------------

def test_lever_off_is_byte_identical_with_a_live_control():
    """Default OFF ⇒ the plain emit. The second assertion is the control: on
    ``mcu_dec_bank`` the lever MUST change the emit, or the equality proves
    nothing."""
    base = _ship("mcu_dec_bank", {"port_labels": True})
    assert base == _ship("mcu_dec_bank", {"port_labels": True},
                         port_label_annotation_zones=False)
    assert base != _ship("mcu_dec_bank", {"port_labels": True},
                         port_label_annotation_zones=True), (
        "the lever no longer moves mcu_dec_bank — the equality above has "
        "stopped proving anything")


def test_the_lever_clears_label_intrusions_into_annotation_zones():
    """The mechanism, on the issue's own fixture: OFF puts two labels inside
    annotation boxes; ON puts none there."""
    n_off, off = _zone_hits("bq25622_charger", _BQ, False)
    n_on, on = _zone_hits("bq25622_charger", _BQ, True)
    assert off, "no intrusions with the lever OFF — this fixture no longer exercises SR-1025"
    assert not on, f"lever ON still parks labels in annotation zones: {on}"
    assert n_off == n_on, "the lever dropped a port label rather than relocating it"


def test_bq_caption_stack_is_NOT_fixed_by_this_and_that_is_the_finding():
    """⚠ SR-1025's exit condition is NOT met, and this pins why.

    Clearing every port-label intrusion out of bq's annotation zones (asserted
    above, 2 -> 0) leaves its emit byte-identical. So the caption stack is not
    caused by a port label occupying the zone — the issue's causal hypothesis
    does not hold for its own target fixture, and whoever picks this up should
    look elsewhere (the serialize-time occupancy pass overrides 14 of 25 parts'
    annotations; that is the likelier owner).

    ⚠ The emit DOES change — the labels genuinely relocate out of the zones.
    What does not change is the SCORE. That distinction is the whole finding:
    the relocation is real and buys nothing here.

    If the score ever improves, the lever HAS started helping bq — re-measure
    the scaffold ceilings, because the exit condition may be reachable.

    Resolution (SR-1025, 2026-09-06): the owner was indeed the serialize-time
    placer — its de-stack ladder never consulted the outward rings the fallback
    already enumerates (tests/test_destack_outward_rings_1025.py). That fix is
    lever-independent, so the invariant here (the zones lever moves the emit
    but not the score) still holds and is still worth pinning.
    """
    import tempfile

    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch.boundary_score import score_schematic
    from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file

    def scored(flag):
        spec = _spec("bq25622_charger")
        circ = parse_spec(spec, strict=False)
        res = _run_once(spec, **_BQ, port_label_annotation_zones=flag)
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "s.kicad_sch"
            serialize_to_file(res.geometry, res.parts, res.catalog, out,
                              paper="A4",
                              driven_power_nets=res.driven_power_nets)
            sc = score_schematic(out, spec=circ, detect_annotation_stack=True)
        # SR-1813 split the caption-stack kind in two by measured severity, so
        # "does bq still carry a stack" is a question about BOTH halves. bq's
        # pair (``[Reference] C3`` × ``[Value] 10uF``) measures 1.738 mm² of
        # glyph band on both sides — a merged token — so it now reports as the
        # HARD ``annotation_stack_illegible``; counting only the SOFT name
        # would read "no stack at all" and retire this gate by accident.
        stack = {"annotation_over_annotation", "annotation_stack_illegible"}
        aoa = sum(1 for v in sc.all()
                  if (getattr(v, "kind", None)
                      or (v.get("kind") if isinstance(v, dict) else None))
                  in stack)
        return sc.lex_tuple(), aoa

    off, on = scored(False), scored(True)
    assert off == on, (
        f"the lever now MOVES bq's score {off} -> {on} — SR-1025's exit condition "
        f"may be reachable; re-measure the two scaffold ceilings")
    # SR-2142: bq's stack (``[Reference] C3`` x ``[Value] 10uF``, the first cap of
    # its bypass row) is gone: the row now starts past the IC lead
    # (bypass_rail._row_start_mm), so that cap has a slot for each caption. The
    # zones lever still moves the emit and not the score (asserted above and
    # below); there is just no stack left for it to fail to clear. Two-sided:
    # a stack coming BACK is a regression of SR-2142's row start.
    assert off[1] == 0, (
        f"bq carries a caption stack again ({off[1]}) — SR-2142's bypass-row "
        f"start stopped clearing it")

    # And the emit really did change, so the equality above is about the SCORE,
    # not about the lever being inert.
    assert _ship("bq25622_charger", _BQ) != _ship(
        "bq25622_charger", _BQ, port_label_annotation_zones=True), (
        "the lever is inert on bq — the zero-intrusion result above would then "
        "prove nothing")
