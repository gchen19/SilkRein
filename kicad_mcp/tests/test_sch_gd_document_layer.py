"""SR-685 — the sch_gd DOCUMENT layer: ``(title_block …)`` + free-text annotations.

``engine='sch_gd'`` used to silently discard two spec fields the parser accepts
and the legacy writer emits: ``metadata`` (the title block) and ``annotations``
(free-text callouts). ``serialize()`` never took the ``CircuitSpec``, so
``build_project`` returned ``ok: True`` with an empty ``Title:`` and no caption.

These tests pin:
  * the title block reaches the file and is byte-identical to the legacy
    ``emit_title_block`` output (the emitter is reused, not reimplemented);
  * an annotation anchored in clear space emits at its EXACT ``at_mm`` — the
    anchor is PAGE-ABSOLUTE, matching legacy (see
    ``serialize._spec_annotation_lines`` for why it is deliberately not put
    through the page-centering translate);
  * an annotation anchored ON a symbol body is shifted clear of every body —
    the one thing sch_gd's re-framing genuinely changes vs legacy;
  * an off-page anchor warns instead of vanishing silently;
  * and the REGRESSION GUARD: a spec with neither field is byte-identical to
    the pre-SR-685 emit (both kwargs default empty), so no golden can move.
"""
from __future__ import annotations

import json
import re
import warnings
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb_writer import default_symbol_for, parse_spec
from kicad_mcp.authoring.sch.emit import emit_title_block
from kicad_mcp.authoring.sch.geometry import bbox_overlap, body_world_bbox
from kicad_mcp.authoring.sch.text_layout import annotation_text_bbox
from kicad_mcp.authoring.sch_gd.glue import run_on_spec
from kicad_mcp.authoring.sch_gd.serialize import serialize

_BASE = Path(__file__).parent / "datasets" / "hand_authored_references"
_FX = "opamp_inverter"

_METADATA = {
    "title": "NE555 Astable — 1 kHz, 60% duty",
    "rev": "A",
    "company": "visual reference",
    "comments": ["f = 1.44/((Ra+2Rb)C) = 1014 Hz"],
}
_CAPTION = "R1/R2/C1 set frequency and duty"


def _spec() -> dict:
    p = _BASE / _FX / "spec.json"
    if not p.exists():
        pytest.skip("hand_authored_references corpus not available")
    return json.loads(p.read_text())


@pytest.fixture(scope="module")
def run():
    """One ``run_on_spec`` for the whole module — the pipeline is slow, and every
    test here varies only the document-layer kwargs on the SAME geometry (so the
    comparisons are immune to run_on_spec's documented routing nondeterminism)."""
    return run_on_spec(_spec())


def _ser(run, **kw) -> str:
    """Serialize ``run``'s geometry in the raw placer frame (``center_on_page``
    OFF) so the part positions the tests anchor against are the ones in
    ``run.parts``."""
    return serialize(run.geometry, run.parts, run.catalog, paper="A4",
                     driven_power_nets=run.driven_power_nets,
                     center_on_page=False, **kw)


def _bodies(run) -> list[tuple[str, tuple[float, float, float, float]]]:
    def bbox(ref, p):
        try:
            return body_world_bbox(
                p, p.symbol or default_symbol_for(ref, p.footprint or ""), run.catalog)
        except Exception:
            return None

    return [(ref, bb) for ref, p in run.parts.items()
            if (bb := bbox(ref, p)) is not None]


# ---------------------------------------------------------------------------
# regression guard — the default path cannot move a golden
# ---------------------------------------------------------------------------

def test_default_emit_carries_no_document_layer(run) -> None:
    """No ``metadata`` / ``annotations`` ⇒ no ``(title_block``, and passing the
    empty defaults EXPLICITLY is byte-identical to omitting them. This is the
    property that makes SR-685 a no-op for every existing caller (the score-gated
    internal passes, the corpus/golden emit) and therefore for every golden."""
    plain = _ser(run)
    assert "(title_block" not in plain
    assert plain == _ser(run, metadata=None, annotations=())
    # an all-empty ProjectMetadata is also a no-op (emit_title_block returns None)
    empty = parse_spec({**_spec(), "metadata": {}}, strict=False).metadata
    assert _ser(run, metadata=empty, annotations=[]) == plain


# ---------------------------------------------------------------------------
# title block
# ---------------------------------------------------------------------------

def test_title_block_is_the_legacy_emitter_verbatim(run) -> None:
    circuit = parse_spec({**_spec(), "metadata": _METADATA}, strict=False)
    txt = _ser(run, metadata=circuit.metadata)
    block = emit_title_block(circuit.metadata)
    assert block is not None
    assert block in txt, txt[:600]
    # …and it sits between (paper …) and (lib_symbols …), where KiCad expects it
    assert txt.index("(paper ") < txt.index("(title_block") < txt.index("(lib_symbols")
    for frag in ('(title "NE555 Astable', '(rev "A")', '(company "visual reference")',
                 '(comment 1 "f = 1.44'):
        assert frag in txt, frag


# ---------------------------------------------------------------------------
# annotations
# ---------------------------------------------------------------------------

def _anchor_of(txt: str, text: str) -> tuple[float, float]:
    m = re.search(
        rf'\((?:text|text_box) "{re.escape(text)}"\n\s*\(at ([-\d.]+) ([-\d.]+)', txt)
    assert m is not None, f"annotation {text!r} not emitted:\n{txt[:400]}"
    return float(m.group(1)), float(m.group(2))


def test_annotation_in_clear_space_keeps_its_page_absolute_anchor(run) -> None:
    """``at_mm`` is a page-absolute coordinate: an anchor that collides with
    nothing emits at exactly that point, matching the legacy writer element for
    element."""
    spec = {**_spec(), "annotations": [
        {"text": _CAPTION, "at_mm": [40, 30], "style": "note"}]}
    circuit = parse_spec(spec, strict=False)
    txt = _ser(run, annotations=circuit.annotations)
    assert _anchor_of(txt, _CAPTION) == (40.0, 30.0)


def test_annotation_on_a_symbol_body_is_shifted_clear(run) -> None:
    """sch_gd re-frames the circuit, so a page-absolute anchor can land on a body
    that legacy's frame left clear. The anchor goes through the same
    ``collision_shift_annotation`` walk legacy uses — against the emitted-frame
    bodies — so a caption never renders on top of a symbol."""
    bodies = _bodies(run)
    assert bodies, "no resolvable part bodies in the fixture"
    ref, bb = max(bodies, key=lambda kv: (kv[1][2] - kv[1][0]) * (kv[1][3] - kv[1][1]))
    cx, cy = (bb[0] + bb[2]) / 2.0, (bb[1] + bb[3]) / 2.0
    text = "ON TOP OF " + ref
    circuit = parse_spec({**_spec(), "annotations": [
        {"text": text, "at_mm": [cx, cy], "style": "note"}]}, strict=False)
    txt = _ser(run, annotations=circuit.annotations)
    ax, ay = _anchor_of(txt, text)
    assert (ax, ay) != (cx, cy), "anchor was left sitting on the body"
    abox = annotation_text_bbox(text, (ax, ay), font_size_mm=1.27)
    hit = [r for r, b in bodies if bbox_overlap(abox, b, margin=0.01)]
    assert hit == [], f"shifted caption still overlaps {hit}"


def test_text_box_styles_emit_a_bordered_box(run) -> None:
    """``warning`` / ``callout`` styles use ``(text_box …)`` (legacy parity), so a
    caption can carry a border; ``note`` stays a plain ``(text …)``."""
    circuit = parse_spec({**_spec(), "annotations": [
        {"text": "WATCH OUT", "at_mm": [40, 30], "style": "warning"}]}, strict=False)
    txt = _ser(run, annotations=circuit.annotations)
    assert '(text_box "WATCH OUT"' in txt
    assert "(stroke (width 0.2) (type solid) (color 200 0 0 255))" in txt


def test_annotations_without_a_place_stand_apart_under_the_drawing(run) -> None:
    """#1006: two remarks on the whole circuit were written on the same point."""
    texts = ["A tester.", "Rev B only."]
    circuit = parse_spec({**_spec(), "annotations": [{"text": t} for t in texts]}, strict=False)
    txt = _ser(run, annotations=circuit.annotations)
    lowest = max(bb[3] for _ref, bb in _bodies(run))
    first, second = (_anchor_of(txt, t)[1] for t in texts)
    assert lowest < first < second - 1.65 * 1.27  # a line of KiCad's font


def test_off_page_annotation_warns(run) -> None:
    """A caption anchored past the page edge silently not rendering is the same
    class of defect as SR-685 itself — warn instead."""
    circuit = parse_spec({**_spec(), "annotations": [
        {"text": "OFF THE SHEET", "at_mm": [900, 30], "style": "note"}]},
        strict=False)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        txt = _ser(run, annotations=circuit.annotations)
    msgs = [str(w.message) for w in caught]
    assert any("outside the A4 page" in m for m in msgs), msgs
    assert '(text "OFF THE SHEET"' in txt   # still emitted, best-effort


# ---------------------------------------------------------------------------
# end to end: build_sch(engine='sch_gd') vs engine='legacy'
# ---------------------------------------------------------------------------

