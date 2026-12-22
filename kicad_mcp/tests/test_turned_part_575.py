"""Turning a footprint takes its body and marks along (#575)."""
from __future__ import annotations

import pytest
from silkroute.parts.extraction.generate_part_result import GeneratePartResult
from silkroute.parts.extraction.turned_part import turned_footprint, verify_in_any_turn
from silkroute.parts.footprints.parse import parse_kicad_mod

from tests._footprint_text import footprint, pad, soic8, write

DRAWN = [
    '(fp_line (start 1 2) (end 3 4) (stroke (width 0.1) (type solid)) (layer "F.Fab"))',
    '(fp_arc (start 1 0) (mid 0 1) (end -1 0) (stroke (width 0.1) (type solid)) (layer "F.Fab"))',
    '(fp_circle (center 1 2) (end 1 3) (stroke (width 0.1) (type solid)) (layer "F.SilkS"))',
    '(fp_poly (pts (xy 1 2) (xy 3 4) (xy 5 0)) (layer "F.SilkS"))',
]


@pytest.mark.parametrize(("degrees", "x", "y"), [(0, 1, 2), (90, 2, -1), (180, -1, -2),
                                                 (270, -2, 1)])
def test_every_point_turns_with_the_pads(degrees, x, y):
    text = turned_footprint(
        footprint("T", [pad("1", 1, 2, 0.5, 0.6)], *DRAWN), degrees)
    flat = " ".join(text.split())
    for word in ("at", "start", "center", "xy"):
        assert f"({word} {float(x)} {float(y)}" in flat, word
    assert parse_kicad_mod(None, text=text).pads[0].rotation_deg == degrees


def test_what_is_no_footprint_is_not_turned():
    assert turned_footprint("(kicad_symbol_lib)", 90) is None


@pytest.mark.parametrize(("answers", "status", "turn"), [
    (["confirmed"], "confirmed", None),
    (["contradicted", "unconfirmed", "confirmed"], "confirmed", "180"),
    (["contradicted", "unconfirmed", "contradicted", "contradicted"], "unconfirmed", "90"),
    (["contradicted"] * 4, "contradicted", None)])
def test_the_best_turn_counts(tmp_path, answers, status, turn):
    asked = iter(answers)

    def verify(res: GeneratePartResult) -> None:
        said = next(asked)
        res.verification = {"status": said, "reasons": ["r"], "reference": None}
        if said == "contradicted":
            res.ok, res.error = False, "no"

    res = GeneratePartResult(ok=True, part_number="X", source="lcsc",
                             kicad_mod_path=write(tmp_path / "a.kicad_mod", soic8()))
    verify_in_any_turn(res, verify)
    assert res.verification["status"] == status
    assert res.ok is (status != "contradicted")
    assert (f"by {turn} degrees" in res.verification["reasons"][-1]) is (turn is not None)
    assert next(asked, None) is None
