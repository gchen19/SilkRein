"""SR-2461 — the report-only kind for a plain net label whose text a foreign net's
wire crosses PERPENDICULAR to its reading direction, and the corpus ratchet.

On the shipped ``tps546c23`` sheet ``SMB_ALERT`` and U1's ``PMB_DATA`` stand
vertical across ADDR0's horizontal run (and ``PMB_DATA`` across RT's stub too).
No scorer kind reported it: ``label_over_foreign_wire`` gates on shared area
(0.15 mm² for a 0.1 mm wire across a 1.27 mm font) or on a COLLINEAR run
(SR-2210), and ``wire_across_label_flag`` (SR-2036) is for global / hierarchical
flags. ``sch.label_crossed_by_foreign_wire`` is the plain-label twin, SOFT, in
the eyeball / ink lens only.

This PR changes no emission: the kind is OFF in ``score_schematic``'s default
and every ``diagnose(..., ink_overlaps=False)`` frame, SOFT (outside the SR-126
guard's ``(lethal, hard)`` ink clause), and pinned OFF in ``one_global_label``,
the one writer that sums the whole eyeball lex.
"""
from __future__ import annotations

import inspect
import itertools
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch import label_crossed_by_foreign_wire as LCW
from kicad_mcp.authoring.sch.boundary_score import (
    Tier,
    ViolationKind,
    score_pool,
    score_schematic,
)
from kicad_mcp.authoring.sch.emit import emit_global_label, emit_label, emit_wire_segment
from kicad_mcp.authoring.sch.obstacle_pool import Kind
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
from kicad_mcp.schematic_inspect import EYEBALL_SCORE_KWARGS

_PKG = Path(__file__).resolve().parent.parent
_GOLDENS = _PKG / "tests" / "goldens" / "sch_gd_emit"
_HAND = _PKG / "tests" / "datasets" / "hand_authored_references"
_KIND = "label_crossed_by_foreign_wire"

#: Every crossing on the emit goldens at main d0404995 (PYTHONHASHSEED=0), as
#: ``(fixture, label, location rounded to 0.01 mm)`` — 41 on 19 of 101 goldens;
#: 40 on 18 since the label slide re-poses a slid label off a foreign wire
#: (``label_wire_crossing``, tps56a37's ``VIN``); 33 on 17 since the ship step
#: returns a crossed label to its pin / walks it along its own wire
#: (``sch_gd.label_uncross``: tps546c23's three, tps59124's ``LL2`` / ``VFB2`` /
#: ``V5IN``, lt8640s ``INTVCC``, ltm4644 ``VIN3``, opamp_inverter ``OUT``); 32 on
#: 16 since the ship step returns a label the slide stood up at its pin
#: (``sch_gd.label_unturn``, SR-2985: regulator_with_fb_and_indicator's ``VOUT``).
#: Held against the ink oracle (``kicad-cli sch export svg`` glyph strokes): all
#: 41 are crossings of drawn ink, and the oracle finds 2 more this model misses
#: (see ``test_the_model_agrees_with_the_svg_ink_oracle``). Eyeballed on the
#: renders of tps546c23, usb_front_end_c, tps59124, tps65263, bq25622_charger
#: and opamp_inverter. Remove an entry when a fix takes it off its golden;
#: never add one (exceptions, argued in place: lt8640, SR-2857; two corrected
#: circuits, #366).
#: SR-3292 took 17 off (``sch_gd.trunk_destrike``: the crossing wire's net became
#: per-pin labels): bus_with_third_consumer, i2c_bidir_ports, lm2662,
#: opamp_inverter, timer_555_pwm, tps65263 and usb_front_end_c's eight.
_KNOWN: frozenset[tuple[str, str, tuple[float, float]]] = frozenset({
    ("bq25622", "VPULL", (186.69, 110.49)),
    # #366: the SAME two crossings, 7.62 mm to the right (was x = 167.64 / 172.72): the
    # corrected LED branch is wider and the page centring moved the charger block.
    ("bq25622_charger", "STAT_DRV", (175.26, 144.78)),
    ("bq25622_charger", "STAT_DRV", (180.34, 144.78)),
    # #366: two NEW ones, argued: the two specs were wired wrong (LED reversed; MCP1700
    # pins 1/2 swapped) and the corrected circuits are drawn anew by the same emitter.
    # dual_ldo: VDD_1V8's row through U2's stood-up VDD_3V3. mosfet: the gate net's drop
    # to Rpd through DRAIN at the LED. Both are defects on the sheet, read on renders.
    ("dual_ldo_power_tree", "VDD_3V3", (165.1, 95.25)),
    ("mosfet_gate_drive", "DRAIN", (165.1, 113.03)),
    # (i2c_bidir_ports INT left with SR-3564: the side comb stands R1, R2 and R3
    # on their pins' rows, INT is a wire and SCL's run passes no label.)
    ("indicator_not_anchored", "DOUT", (137.16, 114.3)),
    # (lt3045 VIN, the SR-2839 trade, left with SR-3437: the side comb gives C1 a
    # slot of its own and PGFB's run no longer passes its VIN label.)
    # (lt8640 VIN, the SR-2857 entry, left with #129: the re-pick
    # {decap_anchor, fb_divider, open_lanes, pin_anchor} draws no stub leg
    # through the label.)
    ("ltm4644", "VOUT3", (113.03, 118.11)),
    ("ltm4644", "VOUT3", (113.03, 120.65)),
    ("tps546c25", "VPULL", (127.0, 133.35)),
    # SR-2985 — the SAME four crossings, 1.27 mm to the left, not new ones: four
    # labels went back to their pins and took their slide stubs with them, the
    # drawing got 2.54 mm narrower and the page centring moved every object on
    # the sheet by (-1.27, 0) (all 37 symbols; was x = 200.66 / 149.86 / 104.14).
    ("tps59124", "DRVH2", (199.39, 115.57)),
    ("tps59124", "PGOOD1", (148.59, 143.51)),
    ("tps59124", "PGOOD1", (148.59, 146.05)),
    ("tps59124", "TRIP2", (102.87, 110.49)),
    ("tps61088", "VOUT", (163.83, 115.57)),
})

#: The ``good_placement`` sheets that carry the kind, and how many crossings.
#: Those 43 sheets are GENERATED scaffolds for the hand-placed boards (each
#: fixture's README: "``good_placement.*`` — the scaffold project (generated)"),
#: not hand-drawn schematics: 5 carry 12 crossings. May only shrink.
_KNOWN_SCAFFOLD: dict[str, int] = {
    "lt3045/good_placement": 1,
    "lt8640/good_placement": 1,
    "tps546c25/good_placement": 5,
    "tps59124/good_placement": 3,
    "tps61088/good_placement": 2,
}

_U = "00000000-0000-4000-8000-{:012d}"
#: ``SIGNAL`` at (20, 20), reading +X: text zone x 20..26.48, ink band y 18.96..20.23.
_AT = (20.0, 20.0)


def _sheet(tmp_path, *wires, label=None, extra=()):
    blocks = [emit_wire_segment(a, b, _U.format(i)) for i, (a, b) in enumerate(wires, 1)]
    blocks.append(label or emit_label("SIGNAL", _AT, _U.format(900)))
    blocks.extend(extra)
    sch = tmp_path / "s.kicad_sch"
    sch.write_text("(kicad_sch\n" + "".join(b + "\n" for b in blocks) + ")\n")
    return sch


def _found(sch):
    return LCW.detect_labels_crossed_by_foreign_wire(build_pool_from_sch(sch))


def _real_uuids(text: str, out: Path) -> Path:
    """A ``.canon.sch`` writes every uuid as ``<UUID>``; the pool skips a
    duplicate uuid, so give each a distinct one before parsing."""
    n = itertools.count()
    out.write_text(re.sub("<UUID>", lambda _m: _U.format(next(n)), text))
    return out


def _hits(sch: Path) -> list[tuple[str, tuple[float, float]]]:
    pool = build_pool_from_sch(sch)
    return [(pool.get(v.items[0]).name, (round(v.location[0], 2), round(v.location[1], 2)))
            for v in LCW.detect_labels_crossed_by_foreign_wire(pool)]


# --- the kind ------------------------------------------------------------------

def test_a_foreign_wire_across_the_text_is_one_soft(tmp_path):
    vs = _found(_sheet(tmp_path, ((23.0, 15.0), (23.0, 25.0))))
    assert [(v.tier, v.kind) for v in vs] == [
        (Tier.SOFT, ViolationKind.LABEL_CROSSED_BY_FOREIGN_WIRE)]
    assert vs[0].location == (23.0, 20.0)
    assert "an unnamed net" in vs[0].description


def test_it_names_the_net_it_lies_across(tmp_path):
    other = emit_label("OTHER", (23.0, 30.0), _U.format(901), rotation_deg=270,
                       justify="right")
    vs = _found(_sheet(tmp_path, ((23.0, 15.0), (23.0, 30.0)), extra=[other]))
    assert len(vs) == 1 and "wire of OTHER" in vs[0].description


def test_one_per_wire_run_not_per_segment(tmp_path):
    """Two segments of one run through the word are one crossing; a second run
    is a second."""
    one_run = (((23.0, 15.0), (23.0, 19.5)), ((23.0, 19.5), (23.0, 25.0)))
    assert len(_found(_sheet(tmp_path, *one_run))) == 1
    assert len(_found(_sheet(tmp_path, *one_run, ((25.0, 15.0), (25.0, 25.0))))) == 2


def test_a_wire_of_the_labels_own_net_is_not_foreign(tmp_path):
    """Named the same by a second label, or the run the label is anchored on."""
    twin = emit_label("SIGNAL", (23.0, 30.0), _U.format(901), rotation_deg=270,
                      justify="right")
    assert _found(_sheet(tmp_path, ((23.0, 15.0), (23.0, 30.0)), extra=[twin])) == []
    # the label's own run turns and comes back through its text
    own = (((20.0, 20.0), (20.0, 25.0)), ((20.0, 25.0), (23.0, 25.0)),
           ((23.0, 25.0), (23.0, 15.0)))
    assert _found(_sheet(tmp_path, *own)) == []


def test_a_wire_that_only_reaches_the_baseline_does_not_cross(tmp_path):
    """tps546c23's ``AVIN``: a GND wire ENDS on the label's anchor line, coming
    from the baseline side. It covers 0.23 of the 1.27 mm glyph height — the
    foot of the word, not through it. From the cap side the same end point has
    run through the whole glyph: that one is a crossing."""
    assert _found(_sheet(tmp_path, ((23.0, 20.0), (23.0, 25.0)))) == []
    assert len(_found(_sheet(tmp_path, ((23.0, 15.0), (23.0, 20.0))))) == 1


def test_a_wire_past_the_text_or_in_its_side_bearing_does_not_cross(tmp_path):
    for x in (19.0, 20.1, 27.0):     # before the anchor, in the bearing, past the end
        assert _found(_sheet(tmp_path, ((x, 15.0), (x, 25.0)))) == [], x


def test_a_parallel_wire_is_not_this_kind(tmp_path):
    """Along the text is ``label_over_foreign_wire`` (SR-2210), reported there."""
    sch = _sheet(tmp_path, ((21.0, 19.5), (26.0, 19.5)))
    assert _found(sch) == []
    kinds = [v.kind.value for v in score_schematic(sch, **EYEBALL_SCORE_KWARGS).all()]
    assert "label_over_foreign_wire" in kinds and _KIND not in kinds


def test_a_vertical_label_is_crossed_by_a_horizontal_wire(tmp_path):
    """The tps546c23 pose: ``(at … 90)``, text running up from the anchor."""
    lab = emit_label("SIGNAL", _AT, _U.format(900), rotation_deg=90)
    assert len(_found(_sheet(tmp_path, ((15.0, 17.0), (25.0, 17.0)), label=lab))) == 1
    assert _found(_sheet(tmp_path, ((15.0, 23.0), (25.0, 23.0)), label=lab)) == []


def test_a_flag_is_left_to_wire_across_label_flag(tmp_path):
    """A global label crossed the short way is SR-2036's kind, never both."""
    flag = emit_global_label("SIGNAL", _AT, _U.format(900), rotation_deg=0,
                             justify="left")
    sch = _sheet(tmp_path, ((23.0, 15.0), (23.0, 25.0)), label=flag)
    assert _found(sch) == []
    kinds = [v.kind.value for v in score_schematic(sch, **EYEBALL_SCORE_KWARGS).all()]
    assert "wire_across_label_flag" in kinds and _KIND not in kinds


# --- reporter-only -------------------------------------------------------------

def test_it_rides_the_ink_frame_only(tmp_path):
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose
    sch = _sheet(tmp_path, ((23.0, 15.0), (23.0, 25.0)))
    kinds = lambda d: [v["kind"] for v in d["violations"]]  # noqa: E731
    assert kinds(diagnose(sch, None)).count(_KIND) == 1
    assert _KIND not in kinds(diagnose(sch, None, ink_overlaps=False))
    assert not any(v.kind.value == _KIND for v in score_schematic(sch).all())
    assert [v.kind.value for v in score_schematic(sch, **EYEBALL_SCORE_KWARGS).soft
            ].count(_KIND) == 1


def test_reporter_only_flag_shape():
    """OFF in ``score_schematic``'s default, ON in the eyeball lens, absent from
    ``score_pool`` (the in-memory refine frames cannot even ask for it), and in
    neither the legibility floor's nor the rescue ladder's kind set."""
    from kicad_mcp.authoring.sch_gd.verification.legibility_floor import (
        LEGIBILITY_KINDS,
        RESCUE_KINDS,
    )
    name = "detect_label_crossed_by_foreign_wire"
    assert inspect.signature(score_schematic).parameters[name].default is False
    assert EYEBALL_SCORE_KWARGS[name] is True
    assert name not in inspect.signature(score_pool).parameters
    assert _KIND not in LEGIBILITY_KINDS | RESCUE_KINDS


def test_the_two_ink_lens_writers_cannot_move_on_it(tmp_path):
    """The eyeball lens has two readers that decide emission.

    * The SR-126 guard's ink clause compares ``(lethal, hard)`` only, so a SOFT
      kind is outside it however many a sheet carries.
    * ``one_global_label`` sums the whole lex, so it scores with the kind OFF:
      its lexes are what they were before this kind existed."""
    from kicad_mcp.authoring.sch import one_global_label as OGL
    from kicad_mcp.authoring.sch_gd import ship_guard
    from kicad_mcp.schematic_inspect import _lens_kwargs

    assert ship_guard.GUARD_TIERS == 2
    assert not ship_guard.guard_regresses((0, 0, 99, 0), (0, 0, 0, 0))
    assert OGL.REPORT_ONLY_KWARGS["detect_label_crossed_by_foreign_wire"] is False

    sch = _sheet(tmp_path, ((23.0, 15.0), (23.0, 25.0)))
    kw = _lens_kwargs("eyeball", detect_net_merge=True, detect_annotation_stack=False)
    with_kind = score_schematic(sch, **kw).lex_tuple()
    as_ogl_scores = score_schematic(sch, **{**kw, **OGL.REPORT_ONLY_KWARGS}).lex_tuple()
    assert with_kind[2] == as_ogl_scores[2] + 1
    seen: list[dict] = []
    real = OGL._lex
    try:
        OGL._lex = lambda text, scratch, score_kws: (seen.extend(score_kws) or (0, 0, 0, 0))
        OGL.promote_one_label_per_net(sch, {"SIGNAL": "bidirectional"})
    finally:
        OGL._lex = real
    assert seen and all(k["detect_label_crossed_by_foreign_wire"] is False
                        for k in seen if "detect_wire_across_flag" in k)


# --- the corpus ----------------------------------------------------------------

@pytest.fixture(scope="module")
def canon(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("canon")
    return {c.name[: -len(".canon.sch")]:
            _real_uuids(c.read_text(), tmp / f"{c.name[: -len('.canon.sch')]}.kicad_sch")
            for c in sorted(_GOLDENS.glob("*.canon.sch"))}


@pytest.fixture(scope="module")
def golden_hits(canon):
    return {(name, lab, at) for name, sch in canon.items() for lab, at in _hits(sch)}


def test_the_reported_tps546c23_labels_are_gone(golden_hits):
    """SR-2461's re-measure named SMB_ALERT and U1's PMB_DATA across ADDR0's run,
    and PMB_DATA across RT's stub. ``sch_gd.label_uncross`` takes all three off
    the shipped sheet; that the reporter SEES them on the sheet built without
    that pass is ``test_label_uncross_2461.py``'s to hold."""
    assert not {(lab, at) for n, lab, at in golden_hits if n == "tps546c23"}


def test_no_golden_crosses_a_label_in_a_new_place(golden_hits):
    new = sorted(golden_hits - _KNOWN)
    assert not new, f"SR-2461 — a plain label crossed by a foreign wire in a new place: {new}"


def test_the_ledger_only_shrinks(golden_hits):
    """An entry a fix took off its golden must leave the ledger with it."""
    gone = sorted(_KNOWN - golden_hits)
    assert not gone, f"SR-2461 — fixed; remove from _KNOWN: {gone}"


def test_no_hand_wired_reference_carries_it():
    """The 18 sheets wired by hand in KiCad: zero. That is what makes the kind a
    defect signal rather than a drawing idiom."""
    sheets = sorted(_HAND.glob("*/hand_wired.kicad_sch"))
    assert len(sheets) >= 18
    hits = {s.parent.name: h for s in sheets if (h := _hits(s))}
    assert not hits, hits


def test_the_generated_scaffold_sheets_do_not_gain_any():
    sheets = sorted(_HAND.glob("*/good_placement.kicad_sch"))
    assert len(sheets) >= 43
    got = {f"{s.parent.name}/{s.stem}": len(h) for s in sheets if (h := _hits(s))}
    worse = {k: n for k, n in got.items() if n > _KNOWN_SCAFFOLD.get(k, 0)}
    assert not worse, worse


# --- the ink oracle --------------------------------------------------------------

def _svg_ink(sch: Path, out: Path) -> list[tuple[str, float, float, float, float]]:
    """``(text, x0, y0, x1, y1)`` of every stroked text kicad-cli draws."""
    subprocess.run(["kicad-cli", "sch", "export", "svg", "-o", str(out), str(sch)],
                   capture_output=True, check=True)
    svg = (out / f"{sch.stem}.svg").read_text()
    boxes = []
    for m in re.finditer(r'<g class="stroked-text"><desc>([^<]*)</desc>(.*?)</g>', svg, re.DOTALL):
        pts = [(float(x), float(y))
               for x, y in re.findall(r"[ML](-?[\d.]+) (-?[\d.]+)", m.group(2))]
        if pts:
            xs, ys = zip(*pts, strict=True)
            boxes.append((m.group(1), min(xs), min(ys), max(xs), max(ys)))
    return boxes


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")
# SR-3292's trunk pass cleared every crossing on tps65263 and usb_front_end_c; the
# oracle needs crossings to agree on, so it reads the densest sheets left.
@pytest.mark.parametrize("fixture", ["tps59124", "ltm4644", "bq25622_charger"])
def test_the_model_agrees_with_the_svg_ink_oracle(fixture, canon, tmp_path, monkeypatch):
    """Swap the modelled ink box for the glyph strokes ``kicad-cli sch export
    svg`` draws and ask the same question: the same crossings, on the three
    densest ledger sheets (15 of the 32; tps546c23 was one until its three were
    cleared).

    Over all 101 goldens (measured for this PR, 757 plain labels): the band
    across the text is the oracle's to 0.01 mm (0.12 mm short of an underscore's
    descender); the model's 41 crossings are all the oracle's, and the oracle has
    2 more — lt8640s ``SW`` and opamp_difference ``V-``, at the far end of the
    word, where the fixed-advance text length the pool sizes labels with falls
    short of the drawn ink (by up to 1.9 mm on an 11-character name). So the
    kind under-reports there and never invents a crossing."""
    sch = canon[fixture]
    pool = build_pool_from_sch(sch)
    model = {(lab.uuid, w.uuid) for lab, w, *_ in LCW.crossings(pool)}
    inks = _svg_ink(sch, tmp_path)
    oracle_box = {}
    for lab in pool.iter_kind(Kind.LABEL):
        horiz = lab.rotation_deg % 180 == 0
        ax, ay = lab.anchor

        def off(b, horiz=horiz, ax=ax, ay=ay):
            gap = max(b[1] - ax, 0.0, ax - b[3]) + max(b[2] - ay, 0.0, ay - b[4])
            return gap + (0.0 if ((b[3] - b[1]) >= (b[4] - b[2])) == horiz else 100.0)
        mine = min((b for b in inks if b[0] == lab.name), key=off, default=None)
        assert mine is not None and off(mine) < 1.5, (lab.name, lab.anchor)
        oracle_box[lab.uuid] = (((mine[1], mine[3]), (mine[2], mine[4]), True) if horiz
                                else ((mine[2], mine[4]), (mine[1], mine[3]), False))
    monkeypatch.setattr(LCW, "ink_box", lambda lab: oracle_box.get(lab.uuid))
    oracle = {(lab.uuid, w.uuid) for lab, w, *_ in LCW.crossings(pool)}
    assert model == oracle and model
