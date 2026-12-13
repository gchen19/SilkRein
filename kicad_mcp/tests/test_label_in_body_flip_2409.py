"""SR-2409 — a plain label whose text runs into a part body is flipped to read away from it.

The emitter poses a label at a LEFT-side pin tip ``(at x y 180) (justify left)``;
KiCad takes horizontal text direction from justify, so at a short-pin part (an
LED's cathode) the text runs past the pin into the outline: ``label_inside_body``
HARD (led_single_sink's STAT, 6.80 mm² of text inside D1), which SR-2209's struck
flip never reached (the pin line under the text is below its struck floor).
``struck_label_flip`` now takes those labels as flip candidates too, keeps a flip
only when it takes ``IN_BODY_MIN_GAIN_MM2`` of text out of the body and adds no
finding naming the label, and keeps the sheet's flips only when the production
lex does not rise and ``(struck + in-body count, in-body area)`` drops.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from kicad_mcp.authoring.sch.boundary_score_model import (
    BoundaryScore,
    Tier,
    Violation,
    ViolationKind,
)
from kicad_mcp.authoring.sch.uuids import deterministic_uuid
from kicad_mcp.authoring.sch_gd import struck_label_flip as slf
from kicad_mcp.authoring.sch_gd.verification import golden as gh

_IN_BODY = ViolationKind.LABEL_INSIDE_BODY


# --- the decision rule, on a scripted scorer ----------------------------------

def _lab(net, justify=""):
    return SimpleNamespace(net=net, justify=justify)


def _uuid(i, lab):
    return deterministic_uuid(f"label/{i}/{lab.net}")


def _in_body(i, lab, area):
    return Violation(tier=Tier.HARD, kind=_IN_BODY, items=("body", _uuid(i, lab)),
                     overlap_area_mm2=9.9, location=(0.0, 0.0),
                     description=f"label '{lab.net}' overlaps body 'Device:LED' "
                                 f"({area:.2f} mm² of text)")


def _run(monkeypatch, labels, score_of, flag=True):
    import kicad_mcp.authoring.sch.boundary_score as bs
    import kicad_mcp.authoring.sch_gd.serialize as ser
    monkeypatch.setattr(ser, "serialize_to_file", lambda *a, **k: None)
    monkeypatch.setattr(bs, "score_schematic", lambda *a, **k: score_of(labels))
    monkeypatch.setattr(slf, "FLIP_LABELS_IN_BODY", flag)
    return slf.flip_struck_labels(SimpleNamespace(labels=labels), {}, None, None)


def _areas(left, right):
    """A scorer where label ``i`` reads ``left[i]`` mm² inside a body while its
    justify is left, ``right[i]`` once flipped (``0`` = clear)."""
    def score_of(labs):
        sc = BoundaryScore()
        for i, lab in enumerate(labs):
            a = (right if lab.justify == "right" else left)[i]
            if a:
                sc.hard.append(_in_body(i, lab, a))
        return sc
    return score_of


def test_a_label_printed_into_a_body_is_flipped(monkeypatch):
    labels = [_lab("STAT"), _lab("OK")]
    assert _run(monkeypatch, labels, _areas([6.8, 0], [0, 0])) == ["STAT"]
    assert [lab.justify for lab in labels] == ["right", ""]


def test_flag_off_leaves_it_alone(monkeypatch):
    labels = [_lab("STAT")]
    assert _run(monkeypatch, labels, _areas([6.8], [0]), flag=False) == []
    assert labels[0].justify == ""


def test_a_flip_that_leaves_a_bbox_corner_is_kept_when_it_clears_the_text(monkeypatch):
    """led_single_sink: the flipped STAT still reads 1.20 mm² against the LED's
    arrow-widened bbox. The text left the body (6.80 -> 1.20), so it is kept."""
    labels = [_lab("STAT")]
    assert _run(monkeypatch, labels, _areas([6.8], [1.2])) == ["STAT"]
    assert labels[0].justify == "right"


def test_a_flip_that_takes_too_little_out_is_put_back(monkeypatch):
    labels = [_lab("PGIND")]
    assert _run(monkeypatch, labels, _areas([1.35], [1.0])) == []
    assert labels[0].justify == ""


def test_a_flip_onto_a_glyph_is_put_back(monkeypatch):
    """timer_555_pwm's TIMING: the flip clears the 555 but lands on the VCC
    glyph (a LETHAL naming it), so the label stays as it was."""
    labels = [_lab("TIMING"), _lab("STAT")]
    base = _areas([7.2, 6.8], [0, 0])

    def score_of(labs):
        sc = base(labs)
        if labs[0].justify == "right":
            sc.lethal.append(Violation(
                tier=Tier.LETHAL, kind=ViolationKind.POWER_GLYPH_ON_LABEL,
                items=("vcc", _uuid(0, labs[0])), overlap_area_mm2=2.6,
                location=(0.0, 0.0), description=""))
        return sc
    assert _run(monkeypatch, labels, score_of) == ["STAT"]
    assert [lab.justify for lab in labels] == ["", "right"]


# --- the shipped sheet ----------------------------------------------------------

def _emit(tmp_path, fx="led_single_sink"):
    combo = json.loads(gh._combo_path(fx).read_text())["combo"]
    p = tmp_path / f"{fx}.kicad_sch"
    p.write_text(gh.emit_fixed(fx, combo))
    return p


_STAT = (r'\(label "STAT"\s*\(at ([-\d.]+) ([-\d.]+) 180\)\s*'
         r'\(effects \(font \(size 1\.27 1\.27\)\) \(justify (\w+)\)\)')


def test_led_single_sink_stat_reads_away_from_the_led(tmp_path):
    """The repro: STAT at D1's cathode shipped ``180 / justify left`` with 6.80 mm²
    of text inside the LED. It now ships ``justify right``, and what the scorer
    still charges is the arrows' empty bbox corner, not text on the diode."""
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch.boundary_score import score_schematic
    sch = _emit(tmp_path)
    poses = re.findall(_STAT, sch.read_text())
    assert [p[2] for p in poses] == ["right"]
    sc = score_schematic(sch, spec=parse_spec(gh.load_spec("led_single_sink"),
                                              strict=False))
    areas = [float(re.search(r"\(([\d.]+) mm² of text\)", v.description).group(1))
             for v in sc.hard if v.kind is _IN_BODY]
    assert all(a < 6.80 - slf.IN_BODY_MIN_GAIN_MM2 for a in areas), areas


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not installed")
def test_led_single_sink_stat_ink_clears_the_diode(tmp_path):
    """The ink oracle: in kicad-cli's SVG, STAT's glyphs lie wholly left of its
    anchor (D1's cathode pin tip), so none is drawn on the diode to its right."""
    sch = _emit(tmp_path)
    ax, ay, _ = re.search(_STAT, sch.read_text()).groups()
    ax, ay = float(ax), float(ay)
    subprocess.run(["kicad-cli", "sch", "export", "svg", "-o", str(tmp_path), str(sch)],
                   check=True, capture_output=True)
    svg = next(tmp_path.glob("*.svg")).read_text()
    inks = []
    for m in re.finditer(r'<g class="stroked-text"><desc>STAT</desc>(.*?)</g>', svg,
                         re.DOTALL):
        pts = [tuple(map(float, p)) for p in re.findall(r"([-\d.]+) ([-\d.]+)", m.group(1))]
        ys = [p[1] for p in pts]
        if min(ys) < ay < max(ys) + 1.0 and min(abs(p[0] - ax) for p in pts) < 1.0:
            inks.append(pts)
    assert len(inks) == 1
    assert max(p[0] for p in inks[0]) <= ax + 0.05


def test_a_collision_between_a_struck_and_an_in_body_flip_blames_the_in_body_one(
        monkeypatch):
    """solar_charger_full: an in-body label flipped onto a ``+3V0`` label that the
    SR-2209 pass flips (struck). Both are named in the new label_over_label; only
    the in-body newcomer goes back, the struck flip main keeps stays."""
    labels = [_lab("+3V0"), _lab("Net-(D4-Pad1)")]
    struck = ViolationKind.LABEL_STRUCK_BY_OWN_WIRE

    def score_of(labs):
        sc = _areas([0, 8.0], [0, 0])(labs)
        if labs[0].justify != "right":
            sc.hard.append(Violation(tier=Tier.HARD, kind=struck,
                                     items=(_uuid(0, labs[0]),), overlap_area_mm2=0.0,
                                     location=(0.0, 0.0), description=""))
        if labs[0].justify == "right" and labs[1].justify == "right":
            sc.lethal.append(Violation(
                tier=Tier.LETHAL, kind=ViolationKind.LABEL_OVER_LABEL,
                items=(_uuid(0, labs[0]), _uuid(1, labs[1])), overlap_area_mm2=7.9,
                location=(0.0, 0.0), description=""))
        return sc
    assert _run(monkeypatch, labels, score_of) == ["+3V0"]
    assert [lab.justify for lab in labels] == ["right", ""]
