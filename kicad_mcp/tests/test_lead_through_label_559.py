"""#559 — a two-pin part's lead drawn through a net label is HARD ``lead_through_label``.

The sheet is ``test_label_text_ink_559``'s: C1's lower lead crosses U2's ``VBUS`` flag.
"""
from __future__ import annotations

import inspect
import re
from pathlib import Path

import pytest
from silkroute.schematic.authoring.sch.lead_through_label import detect_leads_through_labels
from silkroute.schematic.authoring.sch.one_global_label import REPORT_ONLY_KWARGS
from silkroute.schematic.authoring.sch_gd.verification.legibility_floor import (
    LEGIBILITY_KINDS,
    RESCUE_KINDS,
)
from silkroute.schematic.schematic_inspect import (
    EYEBALL_SCORE_KWARGS,
    LENSES,
    score_schematic_report,
)

from kicad_mcp.authoring.sch.boundary_score import score_pool, score_schematic
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch

SHEET = Path(__file__).parent / "data" / "label_ink_559" / "c1_over_vbus.kicad_sch"
_UUID = "00000000-0000-4000-8000-000000000559"


def _hits(path):
    return [(v.description, v.location) for v in
            detect_leads_through_labels(build_pool_from_sch(path))]


def _with_label(tmp_path, name, x, y, rot, just) -> Path:
    """The sheet without U2's flag, plus one plain label."""
    text = re.sub(r"\t\(global_label .*?\n\t\)\n", "", SHEET.read_text(), flags=re.DOTALL)
    label = (f'\t(label "{name}" (at {x} {y} {rot}) (effects (font (size 1.27 1.27)) '
             f'(justify {just})) (uuid "{_UUID}"))\n')
    out = tmp_path / "s.kicad_sch"
    out.write_text(text.rstrip()[:-1] + label + ")\n")
    return out


@pytest.mark.parametrize("lens", LENSES)
def test_the_lead_through_the_flag_is_found_in_both_lenses(lens):
    hits = [v for v in score_schematic_report(str(SHEET), lens=lens)["violations"]["hard"]
            if v["kind"] == "lead_through_label"]
    assert len(hits) == 1
    assert "C1.2 drawn through global_label 'VBUS' (2.54 mm)" in hits[0]["description"]


def test_the_flag_reaches_as_far_as_its_shape_draws_it(tmp_path):
    """C1's lead at 109.22 is 6.35 mm from the anchor: inside a bidirectional flag
    (8.46 mm), past the end of a passive one (6.23 mm)."""
    passive = tmp_path / "p.kicad_sch"
    passive.write_text(SHEET.read_text().replace("(shape bidirectional)", "(shape passive)"))
    assert len(_hits(SHEET)) == 1 and _hits(passive) == []


def test_a_label_on_its_own_lead_tip_is_not_flagged(tmp_path):
    """C1's own ``VBUS``, at its pin tip, in every pose: also the one whose text runs back
    down the lead, which ``label_struck_by_own_wire`` owns."""
    for rot, just in ((0, "left"), (180, "right"), (90, "left"), (270, "right")):
        assert _hits(_with_label(tmp_path, "OWN", 109.22, 93.98, rot, just)) == []


def test_a_plain_label_is_flagged_across_and_along_the_lead(tmp_path):
    across = _hits(_with_label(tmp_path, "SDA", 107.95, 92.71, 0, "left"))
    assert len(across) == 1 and "label 'SDA'" in across[0][0]
    # the text starts right of the lead: clear
    assert _hits(_with_label(tmp_path, "SDA", 109.22, 92.71, 0, "left")) == []
    # reading up the sheet from below, over the lead's own line
    along = _hits(_with_label(tmp_path, "SDA_1", 109.22, 96.52, 90, "left"))
    assert len(along) == 1


def test_an_ic_pin_is_not_a_two_pin_lead(tmp_path):
    assert _hits(_with_label(tmp_path, "SDA", 116.84, 91.44, 90, "left")) == []


def test_reporter_flag_shape():
    """Read by both lenses, by nothing that ranks."""
    name = "detect_lead_through_label"
    assert inspect.signature(score_schematic).parameters[name].default is False
    assert name not in inspect.signature(score_pool).parameters
    assert EYEBALL_SCORE_KWARGS[name] is True
    assert REPORT_ONLY_KWARGS[name] is False
    assert not {"lead_through_label"} & {getattr(k, "value", k)
                                         for k in LEGIBILITY_KINDS | RESCUE_KINDS}
