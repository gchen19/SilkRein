"""Issue #73 — text or a power glyph drawn over a KiCad bus, and a bus entry with no
wire on it, were seen by nothing.

Both are counted in the eyeball report's ``composition`` block, REPORT-ONLY: the last
block of tests holds that ``score_pool`` never finds them and that ``lex``, ``summary``
and ``violations`` do not move. The sheets are written by hand with the small symbols
of ``test_composition_report_158.py``; the control on buses the emitter draws is in
``test_bus_run_3146.py``.

The bus is vertical at x = 120, from y = 90 to y = 130. Each entry's free end is at
``(117.46, y)`` with a wire coming in from the left.
"""
from __future__ import annotations

import json
import shutil
import subprocess

import pytest
from silkrein.schematic import schematic_inspect as SI
from silkrein.schematic.authoring.sch import composition_report as CR
from silkrein.schematic.authoring.sch import composition_sheet as CS

from tests.test_composition_report_158 import Sch

OVER, BARE = "text_or_glyph_over_bus", "bus_entry_without_wire"
_STROKE = "(stroke (width 0) (type default))"


class BusSch(Sch):
    def bus(self, a, b):
        self.items.append(f'(bus (pts (xy {a[0]} {a[1]}) (xy {b[0]} {b[1]})) {_STROKE} '
                          f'(uuid "{self._uuid()}"))')
        return self

    def entry(self, x, y, dx=2.54, dy=2.54):
        self.items.append(f'(bus_entry (at {x} {y}) (size {dx} {dy}) {_STROKE} '
                          f'(uuid "{self._uuid()}"))')
        return self


def _bus(rows=(100.0, 105.0)) -> BusSch:
    """A clean bus with a wired, labelled member in each of ``rows``."""
    s = BusSch().bus((120, 90), (120, 130))
    for i, y in enumerate(rows):
        s.entry(117.46, y).wire((105, y), (117.46, y)).label(f"D{i}", 106, y)
    return s


def _hits(s, tmp_path, kind):
    rep = s.report(tmp_path)
    hits = [f for f in rep["findings"] if f["kind"] == kind]
    assert rep["counts"][kind] == len(hits)
    return hits


# ------------------------------------------------------ text_or_glyph_over_bus

@pytest.mark.parametrize("field", ["reference", "value"])
def test_caption_over_the_bus_line_is_reported(tmp_path, field):
    kw = {"ref_at" if field == "reference" else "value_at": (118.5, 120.0)}
    hits = _hits(_bus().part("T:R", "R17", 140, 110, value="100k", **kw), tmp_path, OVER)
    assert [(h["refs"], h["field"], h["over"]) for h in hits] == [(["R17"], field, "bus line")]
    x, y = hits[0]["location"]
    assert 118 < x < 124 and 119 < y < 121


def test_caption_over_an_entry_is_reported(tmp_path):
    """The text ends left of the bus line, on the diagonal alone."""
    s = _bus().part("T:R", "R1", 140, 110, value="1", value_at=(118.2, 101.27))
    assert [(h["field"], h["over"]) for h in _hits(s, tmp_path, OVER)] == [("value", "bus entry")]


def test_caption_beside_the_line_is_not(tmp_path):
    s = _bus().part("T:R", "R1", 140, 110, value="100k", value_at=(120.3, 120))
    assert _hits(s, tmp_path, OVER) == []


@pytest.mark.parametrize("form", ["property", "effects", "bare"])
def test_hidden_caption_is_not_drawn(tmp_path, form):
    """KiCad 10 saves ``(hide yes)`` on the property, which the pool parser does not read:
    the text would be reported although nobody sees it."""
    s = _bus().part("T:R", "R1", 140, 110, value="100k", value_at=(118.5, 120.0))
    head, _sep, tail = s.items[-1].rpartition("(effects (font (size 1.27 1.27)) (justify left))")
    s.items[-1] = head + {
        "property": "(hide yes) (effects (font (size 1.27 1.27)) (justify left))",
        "effects": "(effects (font (size 1.27 1.27)) (justify left) (hide yes))",
        "bare": "(effects (font (size 1.27 1.27)) (justify left) hide)"}[form] + tail
    rep = s.report(tmp_path)
    assert (rep["counts"][OVER], rep["examined"][OVER]) == (0, 1)      # the reference


def test_glyph_symbol_over_the_line_is_reported(tmp_path):
    assert [h["field"] for h in _hits(_bus().power("+3V3", 120.5, 125), tmp_path, OVER)] == [
        "power_glyph"]


def test_glyph_name_alone_over_the_line_is_reported(tmp_path):
    """The case seen on rp2040_min: the arrow (0.76 mm to a side) clears the line, the
    name centred past its tip does not."""
    hits = _hits(_bus().power("+3V3", 121.6, 125), tmp_path, OVER)
    assert [(h["refs"], h["field"]) for h in hits] == [(["+3V3"], "power_glyph_name")]


def test_hidden_glyph_name_is_not_drawn(tmp_path):
    """Hidden in ``(effects …)`` as the emitter writes it, and on the property as
    KiCad 10 saves it."""
    s = _bus().power("+3V3", 121.6, 125)
    text = s.items[-1]
    head, _sep, tail = text.rpartition("(effects (font (size 1.27 1.27)))")
    for hidden in ("(effects (font (size 1.27 1.27)) (hide yes))",
                   "(hide yes) (effects (font (size 1.27 1.27)))"):
        s.items[-1] = head + hidden + tail
        assert _hits(s, tmp_path, OVER) == [], hidden


def test_glyph_whose_keepout_alone_reaches_the_line_is_not_reported(tmp_path):
    """The pool box of a GND is 1.3 mm to a side and 4 mm deep, the triangle 2.54."""
    s = BusSch().bus((110, 100), (130, 100)).power("GND", 120, 97.0)
    s.items[-1] = s.items[-1].replace("(at 120 95.0 0)", "(at 120 95.0 0) (hide yes)")
    assert _hits(s, tmp_path, OVER) == []


# ------------------------------------------------------ bus_entry_without_wire

def test_entry_with_no_wire_is_reported(tmp_path):
    hits = _hits(_bus().entry(117.46, 115), tmp_path, BARE)
    assert [(h["location"], h["on_bus"]) for h in hits] == [([117.46, 115.0], True)]


def test_label_or_passing_wire_on_the_free_end_is_no_wire(tmp_path):
    """KiCad's reading: only a wire END connects."""
    s = _bus().entry(117.46, 115).label("D7", 117.46, 115)
    assert len(_hits(s, tmp_path, BARE)) == 1
    s = _bus().entry(117.46, 115).wire((117.46, 112), (117.46, 118))
    assert len(_hits(s, tmp_path, BARE)) == 1


@pytest.mark.parametrize("start", [(110, 107.54), (117.31, 115)], ids=["diagonal", "short"])
def test_a_diagonal_or_very_short_wire_is_a_wire(tmp_path, start):
    """A hand-drawn sheet can have either; KiCad's ERC calls the entry connected."""
    s = _bus().entry(117.46, 115).wire(start, (117.46, 115))
    assert _hits(s, tmp_path, BARE) == []


def test_entry_drawn_from_the_bus_outward_is_read_the_same(tmp_path):
    s = _bus().entry(120, 115, -2.54, 2.54)
    assert [h["location"] for h in _hits(s, tmp_path, BARE)] == [[117.46, 117.54]]
    assert _hits(s.wire((105, 117.54), (117.46, 117.54)), tmp_path, BARE) == []


def test_entry_between_two_buses_has_no_free_end(tmp_path):
    s = _bus().bus((122.54, 90), (122.54, 130)).entry(120, 115)
    assert _hits(s, tmp_path, BARE) == []


def test_entry_on_no_bus(tmp_path):
    """Bare it is reported; with a wire on it the wire is the scorer's dangling end."""
    s = _bus().entry(150, 115)
    assert [h["on_bus"] for h in _hits(s, tmp_path, BARE)] == [False]
    assert _hits(s.wire((140, 115), (150, 115)), tmp_path, BARE) == []


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli (the oracle)")
def test_kicad_erc_names_the_same_entries(tmp_path):
    """The rule is KiCad's: its ERC is silent about the wired entries and reports the
    bare one, with or without a label on its end."""
    def on_entries(s) -> int:
        out = tmp_path / "erc.json"
        subprocess.run(["kicad-cli", "sch", "erc", "--format", "json", "--severity-all",
                        "-o", str(out), str(s.write(tmp_path))], capture_output=True, check=False)
        return sum(v["type"] == "unconnected_wire_endpoint"
                   and any("wire entry" in i["description"] for i in v["items"])
                   for sheet in json.loads(out.read_text())["sheets"]
                   for v in sheet["violations"])
    assert on_entries(_bus()) == 0
    assert on_entries(_bus().entry(117.46, 115)) == 1
    assert on_entries(_bus().entry(117.46, 115).label("D7", 117.46, 115)) == 1


# ------------------------------------------------------------- clean, and report-only

def test_clean_bus_and_sheet_without_a_bus_count_nothing(tmp_path):
    s = _bus().part("T:R", "R1", 140, 110).power("+3V3", 140, 106.19)
    rep = s.report(tmp_path)
    assert rep["counts"][OVER] == rep["counts"][BARE] == 0
    assert (rep["examined"][OVER], rep["examined"][BARE]) == (3, 2)   # two captions, one glyph
    rep = Sch().part("T:R", "R1", 140, 110).power("+3V3", 140, 106.19).report(tmp_path)
    assert rep["counts"][OVER] == rep["counts"][BARE] == 0
    assert rep["examined"][OVER] == rep["examined"][BARE] == 0


@pytest.mark.parametrize("lens", ["production", "eyeball"])
def test_neither_kind_moves_a_score(tmp_path, monkeypatch, lens):
    """The planted sheet scores the same with the two detectors, without them, and
    without the block; no scorer kind carries either name."""
    s = (_bus().part("T:R", "R1", 140, 110, value="100k", value_at=(118.5, 120))
         .power("+3V3", 121.6, 128).entry(117.46, 115))
    sch = str(s.write(tmp_path))
    full = SI.score_schematic_report(sch, lens=lens, composition=True)
    block = full.pop("composition")
    assert (block["counts"][OVER], block["counts"][BARE]) == (2, 1)
    assert full == SI.score_schematic_report(sch, lens=lens, composition=False)
    kinds = {v["kind"] for vs in full["violations"].values() for v in vs}
    assert kinds.isdisjoint(CR.KINDS)

    def boom(*_a, **_k):
        pytest.fail("the scorer called a report-only detector")
    from silkrein.schematic.authoring.sch import bus_ink
    monkeypatch.setattr(bus_ink, "text_or_glyph_over_bus", boom)
    monkeypatch.setattr(bus_ink, "entry_without_wire", boom)
    assert full == SI.score_schematic_report(sch, lens=lens, composition=False)


def test_the_name_box_is_read_from_the_drawn_property(tmp_path):
    sheet = CS.build_sheet(CS.load_tree(_bus().power("+3V3", 140, 125).write(tmp_path)))
    (x0, y0, x1, y1), = sheet.glyph_names.values()
    assert (x0 + x1) / 2 == pytest.approx(140) and (y0 + y1) / 2 == pytest.approx(123)
