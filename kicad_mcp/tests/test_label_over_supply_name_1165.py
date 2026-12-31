"""#1165 — a net label printed over the name of a supply symbol was seen by nothing.

The scorer prices the symbol's arrow against a label, never the name past it. The overprint
is counted in the eyeball report's ``composition`` block, REPORT-ONLY: the last test holds
that no score moves. ``power("+3V3", x, y)`` draws its name centred at ``(x, y - 2)``; the
letters of a label stand above its anchor.
"""
from __future__ import annotations

import pytest
from silkrein.schematic import schematic_inspect as SI
from silkrein.schematic.authoring.sch import composition_report as CR

from tests.test_composition_report_158 import Sch

KIND = "label_over_supply_name"


class FlagSch(Sch):
    def flag(self, name, x, y, rot=0, justify="left"):
        self.items.append(f'(global_label "{name}" (shape bidirectional) (at {x} {y} {rot}) '
                          f'(effects (font (size 1.27 1.27)) (justify {justify})) '
                          f'(uuid "{self._uuid()}"))')
        return self


def _sheet() -> FlagSch:
    return FlagSch().power("+3V3", 100, 60)         # the name: 97.8..102.2 x 57.4..58.6


def _hits(s, tmp_path) -> list[dict]:
    rep = s.report(tmp_path)
    hits = [f for f in rep["findings"] if f["kind"] == KIND]
    assert rep["counts"][KIND] == len(hits)
    return hits


def test_a_label_over_the_name_is_reported(tmp_path):
    (hit,) = _hits(_sheet().label("SENSE", 97.9, 58.8), tmp_path)
    assert (hit["label"], hit["refs"], hit["same_net_name"]) == ("SENSE", ["+3V3"], False)
    x, y = hit["location"]
    assert 98 < x < 102 and 57 < y < 59
    assert "label 'SENSE' is printed over the name of the +3V3 power symbol" in hit["description"]


def test_the_symbols_own_net_is_said(tmp_path):
    (hit,) = _hits(_sheet().label("+3V3", 99.5, 58.8), tmp_path)
    assert hit["same_net_name"] is True


@pytest.mark.parametrize(("x", "y"), [
    (103.2, 58.8),          # 1 mm right of the last letter: the pad behind the anchor covers it
    (92.0, 58.8),           # its last letter ends before the first
    (99.0, 57.3),           # the line above
    (120.0, 58.8),
])
def test_a_label_beside_the_name_is_not(tmp_path, x, y):
    assert _hits(_sheet().label("SENSE", x, y), tmp_path) == []


@pytest.mark.parametrize("hidden", ["(effects (font (size 1.27 1.27)) (hide yes))",
                                    "(hide yes) (effects (font (size 1.27 1.27)))"])
def test_a_hidden_name_is_not_drawn(tmp_path, hidden):
    s = _sheet()
    head, _sep, tail = s.items[-1].rpartition("(effects (font (size 1.27 1.27)))")
    s.items[-1] = head + hidden + tail
    rep = s.label("SENSE", 97.9, 58.8).report(tmp_path)
    assert (rep["counts"][KIND], rep["examined"][KIND]) == (0, 0)


def test_a_turned_symbol_is_read_where_its_name_is_drawn(tmp_path):
    """On its side the name reads upwards, from y = 55.8 to 60.2, left of the arrow."""
    s = Sch().power("+3V3", 100, 58)
    s.items[-1] = (s.items[-1].replace("(at 100 58 0) (unit", "(at 100 58 90) (unit")
                   .replace("(at 100 56.0 0)", "(at 97 58 0)"))
    n = len(s.items)
    assert len(_hits(s.label("DISCH", 95, 59.9), tmp_path)) == 1
    del s.items[n:]
    assert _hits(s.label("DISCH", 98, 59.9), tmp_path) == []


def test_a_flag_over_the_name_is_reported_and_one_whose_point_clears_it_is_not(tmp_path):
    assert len(_hits(_sheet().flag("SENSE", 97.0, 57.5), tmp_path)) == 1
    # the corner of the flag's box is on the name, its point is not
    s = _sheet().flag("SENSE", 101.6, 56.5)
    assert _hits(s, tmp_path) == []


@pytest.mark.parametrize("lens", ["production", "eyeball"])
def test_the_finding_moves_no_score(tmp_path, lens):
    sch = str(_sheet().label("SENSE", 97.9, 58.8).write(tmp_path))
    full = SI.score_schematic_report(sch, lens=lens, composition=True)
    assert full.pop("composition")["counts"][KIND] == 1
    assert full == SI.score_schematic_report(sch, lens=lens, composition=False)
    kinds = {v["kind"] for vs in full["violations"].values() for v in vs}
    assert KIND in CR.KINDS and kinds.isdisjoint(CR.KINDS)
