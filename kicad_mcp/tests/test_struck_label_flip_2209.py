"""SR-2209 — a label drawn along its own pin line / wire is flipped to read away from it.

The emitter's base pose for a label at a LEFT-side IC pin tip is ``(at x y 180)
(justify left)``; KiCad takes horizontal text direction from justify, so the text
runs back along the pin into the body (SR-2177's HARD ``label_struck_by_own_wire``,
205 of 236 findings on the routine goldens). ``struck_label_flip`` flips those
labels' justify on the SHIPPED build (``selection.ship_build`` / ``run_on_spec``'s
unselected pass, after selection and the rescue), keeps a flip only when it clears
the label and adds no LETHAL/HARD/SOFT finding naming it, and keeps the sheet's
flips only when the production lex does not rise.
"""
from __future__ import annotations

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

_STRUCK = ViolationKind.LABEL_STRUCK_BY_OWN_WIRE


# --- the decision rule, on a scripted scorer ----------------------------------

def _lab(net, justify=""):
    return SimpleNamespace(net=net, justify=justify)


def _uuid(i, lab):
    return deterministic_uuid(f"label/{i}/{lab.net}")


def _v(tier, kind, *items):
    return Violation(tier=tier, kind=kind, items=tuple(items), overlap_area_mm2=0.0,
                     location=(0.0, 0.0), description="")


def _run(monkeypatch, labels, score_of):
    """Run the pass with serialization stubbed out and ``score_of(labels)`` standing in
    for ``score_schematic`` — the scorer is consulted on the CURRENT justify state."""
    import kicad_mcp.authoring.sch.boundary_score as bs
    import kicad_mcp.authoring.sch_gd.serialize as ser
    monkeypatch.setattr(ser, "serialize_to_file", lambda *a, **k: None)
    monkeypatch.setattr(bs, "score_schematic", lambda *a, **k: score_of(labels))
    geometry = SimpleNamespace(labels=labels)
    return slf.flip_struck_labels(geometry, {}, None, None)


def _score(labels, extra=()):
    sc = BoundaryScore()
    for i, lab in enumerate(labels):
        if (lab.justify or "left") == "left":
            sc.hard.append(_v(Tier.HARD, _STRUCK, _uuid(i, lab)))
    for tier, kind, idx in extra:
        if labels[idx].justify == "right":
            getattr(sc, tier.name.lower()).append(_v(tier, kind, _uuid(idx, labels[idx]), "x"))
    return sc


def test_struck_labels_are_flipped(monkeypatch):
    labels = [_lab("VIN"), _lab("VSENSE"), _lab("OK", "right")]
    out = _run(monkeypatch, labels, _score)
    assert out == ["VIN", "VSENSE"]
    assert [lab.justify for lab in labels] == ["right", "right", "right"]


def test_a_flip_that_adds_a_finding_naming_it_is_put_back(monkeypatch):
    labels = [_lab("SW"), _lab("TONSEL")]
    hit = [(Tier.LETHAL, ViolationKind.POWER_GLYPH_ON_LABEL, 1)]
    out = _run(monkeypatch, labels, lambda labs: _score(labs, hit))
    assert out == ["SW"]
    assert [lab.justify for lab in labels] == ["right", ""]


def test_a_soft_finding_naming_the_flip_also_puts_it_back(monkeypatch):
    labels = [_lab("A"), _lab("B")]
    hit = [(Tier.SOFT, ViolationKind.LABEL_OVER_PIN_TEXT, 0)]
    out = _run(monkeypatch, labels, lambda labs: _score(labs, hit))
    assert out == ["B"]
    assert [lab.justify for lab in labels] == ["", "right"]


def test_a_flip_that_stays_struck_is_put_back(monkeypatch):
    labels = [_lab("A"), _lab("B")]

    def score_of(labs):
        sc = _score(labs)
        if labs[1].justify == "right":      # B is struck either way (a T on its anchor)
            sc.hard.append(_v(Tier.HARD, _STRUCK, _uuid(1, labs[1])))
        return sc
    assert _run(monkeypatch, labels, score_of) == ["A"]
    assert [lab.justify for lab in labels] == ["right", ""]


def test_a_flip_that_hardens_a_finding_it_already_had_is_put_back(monkeypatch):
    """SR-3145: the same two labels, grazing before and covering after. The finding's kind and
    items are unchanged, so it was not "new", and the sheet rule undid every flip for it."""
    labels = [_lab("GPIO2"), _lab("SWCLK")]

    def score_of(labs):
        sc = _score(labs)
        over = labs[1].justify == "right"
        getattr(sc, "lethal" if over else "hard").append(
            _v(Tier.LETHAL if over else Tier.HARD, ViolationKind.LABEL_OVER_LABEL,
               _uuid(1, labs[1]), "label/9/VREG_AVDD"))
        return sc
    assert _run(monkeypatch, labels, score_of) == ["GPIO2"]
    assert [lab.justify for lab in labels] == ["right", ""]


def test_sheet_is_left_alone_when_production_lex_would_rise(monkeypatch):
    """A rise nobody's finding names (an annotation re-placed onto a wire, say) is
    caught by the sheet check: every flip is undone."""
    labels = [_lab("A"), _lab("B")]

    def score_of(labs):
        sc = _score(labs)
        if any(lab.justify == "right" for lab in labs):
            sc.soft.append(_v(Tier.SOFT, ViolationKind.LABEL_OVER_PIN_TEXT, "p", "q"))
        return sc
    assert _run(monkeypatch, labels, score_of) == []
    assert [lab.justify for lab in labels] == ["", ""]


def test_no_struck_label_means_no_change(monkeypatch):
    labels = [_lab("A", "right"), _lab("B", "right")]
    calls = []

    def score_of(labs):
        calls.append(1)
        return _score(labs)
    assert _run(monkeypatch, labels, score_of) == []
    assert len(calls) == 1                     # scored once, nothing flipped


# --- the shipped sheet ----------------------------------------------------------

def _cn_emit(tmp_path):
    import json
    combo = json.loads(gh._combo_path("compensation_network").read_text())["combo"]
    p = tmp_path / "compensation_network.kicad_sch"
    p.write_text(gh.emit_fixed("compensation_network", combo))
    return p


def test_compensation_network_labels_read_away_from_their_conductors(tmp_path):
    """The SR-2177 control sheet: VSENSE at its wire's free end and VIN at U1's pin tip
    were both ``180 / justify left`` (text run back along the wire / pin). They now
    ship ``justify right`` and the eyeball lens reports no struck label."""
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch.boundary_score import score_schematic
    from kicad_mcp.schematic_inspect import EYEBALL_SCORE_KWARGS
    sch = _cn_emit(tmp_path)
    text = sch.read_text()
    for net in ("VSENSE", "VIN"):
        m = re.search(rf'\(label "{net}"\s*\(at [-\d.]+ [-\d.]+ 180\)\s*'
                      r'\(effects \(font \(size 1\.27 1\.27\)\) \(justify (\w+)\)\)', text)
        assert m is not None and m.group(1) == "right", net
    spec = parse_spec(gh.load_spec("compensation_network"), strict=False)
    eye = score_schematic(sch, spec=spec, **EYEBALL_SCORE_KWARGS)
    assert [v for v in eye.all() if v.kind is _STRUCK] == []
    assert eye.lex_tuple()[:2] == (0, 0)
    assert score_schematic(sch, spec=spec).lex_tuple() == (0, 0, 0, 0)


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not installed")
def test_flipped_label_ink_clears_its_wire(tmp_path):
    """The ink oracle: in kicad-cli's SVG, VSENSE's glyphs now lie wholly on the far
    side of the anchor from its wire, and VIN's wholly outside U1's pin line."""
    sch = _cn_emit(tmp_path)
    text = sch.read_text()
    subprocess.run(["kicad-cli", "sch", "export", "svg", "-o", str(tmp_path), str(sch)],
                   check=True, capture_output=True)
    svg = next(tmp_path.glob("*.svg")).read_text()
    for net in ("VSENSE", "VIN"):
        ax, ay = map(float, re.search(rf'\(label "{net}"\s*\(at ([-\d.]+) ([-\d.]+) 180\)',
                                      text).groups())
        m = re.search(rf'<g class="stroked-text"><desc>{net}</desc>(.*?)</g>', svg, re.DOTALL)
        assert m is not None
        pts = [tuple(map(float, p)) for p in re.findall(r"([-\d.]+) ([-\d.]+)", m.group(1))]
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        assert min(ys) < ay < max(ys)              # on the anchor line ...
        assert max(xs) < ax                        # ... and read leftward, off the anchor
        # every own wire / pin line leaves the anchor rightward, so none is under the ink
        for x0, y0, x1, y1 in (tuple(map(float, w)) for w in re.findall(
                r'\(wire\s*\(pts \(xy ([-\d.]+) ([-\d.]+)\) \(xy ([-\d.]+) ([-\d.]+)\)\)', text)):
            if abs(y0 - ay) < 0.01 and abs(y1 - ay) < 0.01:
                assert min(x0, x1) >= max(xs) or max(x0, x1) <= min(xs)


def test_selection_never_sees_the_flip():
    """Ship-only: a bare ``_run_once`` (what every selector / rescue candidate is)
    leaves the struck pose; ``ship_build`` turns it."""
    from kicad_mcp.authoring.sch_gd.glue import _run_once
    from kicad_mcp.authoring.sch_gd.selection import ship_build
    spec = gh.load_spec("compensation_network")
    res = _run_once(spec)
    by_net = {lab.net: lab for lab in res.geometry.labels}
    assert (by_net["VSENSE"].justify, by_net["VIN"].justify) == ("", "")
    res = ship_build(spec, res)
    by_net = {lab.net: lab for lab in res.geometry.labels}
    assert (by_net["VSENSE"].justify, by_net["VIN"].justify) == ("right", "right")
