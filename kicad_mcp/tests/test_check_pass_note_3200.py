"""SR-3200: the check pass keeps the SR-3184 frame note.

``_apply`` normalizes the corrected extraction into the KiCad frame, but
``_merge`` copies only the geometry fields, so the normalizer's note used to
be dropped. Hermetic: ``_apply`` is driven directly, no model call.
"""
from __future__ import annotations

from kicad_mcp.extraction.land_pattern_check import LandPatternCheck, _apply
from kicad_mcp.extraction.models import BodyDimensions, FootprintExtraction, Pad


def _soic8(*, rows_on_x: bool, notes: str | None = None) -> FootprintExtraction:
    pads = []
    for i in range(8):
        along = (i if i < 4 else 7 - i) * 1.27 - 1.5 * 1.27
        row = -2.7 if i < 4 else 2.7
        pos = [row, along] if rows_on_x else [along, row]
        size = [1.55, 0.6] if rows_on_x else [0.6, 1.55]
        pads.append(Pad(number=str(i + 1), position_mm=pos, size_mm=size,
                        shape="roundrect"))
    return FootprintExtraction(
        part_number="LM358", package_family="SOIC-8", pin_count=8,
        body_mm=BodyDimensions(width=3.9, length=4.9, height=1.75),
        pitch_mm=1.27, pads=pads, source_page=3, overall_confidence="high",
        notes=notes,
    )


def test_rows_on_y_reply_carries_the_3184_note_into_the_merged_extraction():
    original = _soic8(rows_on_x=True, notes="first pass note")
    reply = LandPatternCheck(corrected=_soic8(rows_on_x=False, notes="model"),
                             changes=[])
    res = _apply(original, reply, {})
    assert res.ok
    notes = res.extraction.notes
    assert notes.startswith("first pass note | ")     # first-pass notes kept
    assert "SR-3184" not in notes
    assert "model" not in notes                       # reply notes not taken
    # geometry normalized: rows back on ±X
    assert {abs(p.position_mm[0]) for p in res.extraction.pads} == {2.7}


def test_rows_on_y_reply_with_no_prior_notes_gets_just_the_note():
    res = _apply(_soic8(rows_on_x=True),
                 LandPatternCheck(corrected=_soic8(rows_on_x=False), changes=[]), {})
    assert res.extraction.notes and "SR-3184" not in res.extraction.notes
    assert " | " not in res.extraction.notes


def test_kicad_frame_reply_adds_no_note():
    original = _soic8(rows_on_x=True, notes="first pass note")
    res = _apply(original,
                 LandPatternCheck(corrected=_soic8(rows_on_x=True), changes=[]), {})
    assert res.ok
    assert res.extraction.notes == "first pass note"
    assert res.extraction == original
