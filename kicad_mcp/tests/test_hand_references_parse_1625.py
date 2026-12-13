"""SR-1625 — every checked-in hand reference schematic must PARSE.

tps56a37/good_placement.kicad_sch carried one ``)`` too many for three months.
Every consumer (calibrate_scorer's hand-ref pass, the SR-1639 ledger, the SR-1554
audit) caught the exception and skipped it, so no gate ever went red. A hand
reference that does not load is now a failure here, not a skip there.
"""
from __future__ import annotations

from pathlib import Path

import pytest
import sexpdata

HAND = Path(__file__).resolve().parent / "datasets" / "hand_authored_references"
SHEETS = sorted(HAND.rglob("good_placement*.kicad_sch"))


def test_the_corpus_has_hand_references():
    # Guard against a vacuous parametrize (a moved directory would pass 0 cases).
    assert len(SHEETS) >= 40, SHEETS


@pytest.mark.parametrize("sheet", SHEETS,
                         ids=[str(p.relative_to(HAND)) for p in SHEETS])
def test_a_hand_reference_parses(sheet):
    tree = sexpdata.loads(sheet.read_text())
    assert isinstance(tree, list) and tree[0] == sexpdata.Symbol("kicad_sch"), (
        f"{sheet}: top-level form is not (kicad_sch ...)")
