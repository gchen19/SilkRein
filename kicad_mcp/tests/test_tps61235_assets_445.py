"""#445: the TPS61235P footprint and symbol are generated here, and match TI.

The phase-17 TPS61235 tests read ``RWL0009A.kicad_mod`` and
``TPS61235PRWLR.kicad_sym``. Those used to be an UltraLibrarian export that the
public repository does not redistribute, so the tests skipped. The files are
now written by ``tests/_tps61235_assets.py`` from TI SLVSCK4A. This module
checks that:

* the committed files are what the generator writes today;
* the lands are TI drawing 4221609/A's, and the mask openings its drawn sizes;
* every land but pin 2's tab sits where the UltraLibrarian footprint put it, as
  recorded in this folder's routed boards (which were built on it);
* the symbol's pins are the datasheet's pin table;
* neither file is treated as withheld, so a test that cannot read one fails.
"""
from __future__ import annotations

import math
import re
import shutil
from itertools import pairwise
from pathlib import Path

import pytest

from kicad_mcp.authoring.symbol_lib import extract_symbol_block
from kicad_mcp.footprints.parse import parse_kicad_mod
from tests import _tps61235_assets as assets
from tests import _withheld_data


def _lands(path: Path) -> list[tuple[str, float, float, float, float, float]]:
    """(number, x, y, w, h, solder mask margin) of every pad, sorted."""
    return sorted(
        (p.number, round(p.position_mm[0], 6), round(p.position_mm[1], 6),
         round(p.size_mm[0], 6), round(p.size_mm[1], 6),
         p.solder_mask_margin_mm or 0.0)
        for p in parse_kicad_mod(path).pads)


def test_committed_files_are_what_the_generator_writes(tmp_path):
    fp, sym = assets.generate(tmp_path)
    assert _lands(fp) == _lands(assets.FOOTPRINT_FILE)
    # KiCad gives every item a fresh uuid on upgrade; nothing else may differ.
    strip = lambda t: re.sub(r'\(uuid "[^"]+"\)', "", t)  # noqa: E731
    assert strip(fp.read_text()) == strip(assets.FOOTPRINT_FILE.read_text())
    assert sym.read_text() == assets.SYMBOL_FILE.read_text()


def test_kicad_saves_the_symbol_as_it_is_committed(tmp_path):
    """A machine may hold a copy saved by ``kicad-cli sym upgrade``; a sheet drawn
    with that copy and one drawn with the committed file must be the same (#621)."""
    from kicad_mcp.cli import KiCadCli

    saved = Path(shutil.copy(assets.SYMBOL_FILE, tmp_path))
    KiCadCli()._run("sym", "upgrade", "--force", str(saved))
    assert 'generator "kicad_symbol_editor"' in saved.read_text(), "KiCad did not rewrite it"
    lib_id = "TPS61235PRWLR:TPS61235PRWLR"
    assert (extract_symbol_block(lib_id, stock_library_root=tmp_path)
            == extract_symbol_block(lib_id, stock_library_root=assets.DATASET))


def _pad(number: str, index: int = 0):
    return [p for p in _lands(assets.FOOTPRINT_FILE) if p[0] == number][index]


def test_lands_match_the_datasheet_drawing():
    """TI SLVSCK4A drawing 4221609/A, EXAMPLE BOARD LAYOUT (all in mm)."""
    lands = _lands(assets.FOOTPRINT_FILE)
    assert sorted({p[0] for p in lands}, key=int) == [str(n) for n in range(1, 10)]
    assert len(lands) == 10                      # pin 2 is a bar and a tab
    inset = 0.07                                 # "0.07 MIN ALL AROUND"

    def opening(p):
        return (round(p[3] + 2 * p[5], 6), round(p[4] + 2 * p[5], 6))

    for n in ("1", "2", "9"):                    # solder-mask-defined
        assert all(p[5] == pytest.approx(-inset) for p in lands if p[0] == n)
    assert opening(_pad("1")) == (1.1, 0.3)
    assert opening(_pad("9")) == (1.45, 0.3)
    bar, tab = sorted((p for p in lands if p[0] == "2"), key=lambda p: p[3], reverse=True)
    assert opening(bar) == (2.9, 0.3)
    assert opening(tab)[0] == pytest.approx(0.975)
    # The tab's opening runs from the bar's lower edge to 0.15 below it.
    assert tab[2] - opening(tab)[1] / 2 == pytest.approx(bar[2] + 0.15)
    assert tab[2] + opening(tab)[1] / 2 == pytest.approx(bar[2] + 0.15 + 0.15)
    # Pads 1 / 9 span the (2.9) width, split at the centre line.
    assert _pad("1")[1] - opening(_pad("1"))[0] / 2 == pytest.approx(-1.45)
    assert _pad("9")[1] + opening(_pad("9"))[0] / 2 == pytest.approx(1.45)
    assert _pad("1")[2] == _pad("9")[2] == pytest.approx(-0.77)
    assert bar[2] == pytest.approx(-0.17)
    for n in ("3", "4", "5", "6", "7", "8"):     # non-solder-mask-defined
        p = _pad(n)
        assert p[5] == 0.0
        assert sorted((p[3], p[4])) == [0.25, 0.6]
    assert (_pad("3")[1], _pad("8")[1]) == (-1.15, 1.15)
    assert _pad("3")[2] == _pad("8")[2] == pytest.approx(0.475)
    xs = [_pad(n)[1] for n in ("4", "5", "6", "7")]
    assert [round(b - a, 6) for a, b in pairwise(xs)] == [0.5, 0.5, 0.5]
    assert all(_pad(n)[2] == pytest.approx(1.15) for n in ("4", "5", "6", "7"))
    # The #391 / SR-851 geometry: pin 1 <-> pin 3 centre distance.
    d = math.dist(_pad("1")[1:3], _pad("3")[1:3])
    assert d == pytest.approx(1.270, abs=5e-4)


def _routed_board_lands() -> list[tuple[str, float, float, float, float]]:
    """The RWL0009A pads in the shipped routed board, which was built on the
    UltraLibrarian footprint: what that footprint's lands were."""
    text = (assets.DATASET / "baseline.routed.kicad_pcb").read_text()
    start = text.index('(footprint "RWL0009A"')
    block = text[start:text.index("\n\t(footprint ", start + 1)]
    out = []
    for m in re.finditer(
            r'\(pad "(\d+)" smd \w+\s*\(at ([-\d.]+) ([-\d.]+)\)\s*\(size ([\d.]+) ([\d.]+)\)',
            block):
        n, x, y, w, h = m.groups()
        out.append((n, float(x), float(y), float(w), float(h)))
    return sorted(out)


def test_lands_agree_with_the_ultralibrarian_footprint_but_the_tab():
    """Same copper as the vendor file the tests were written on, except pin 2's
    tab: UltraLibrarian drew its metal at the mask opening (0.975 x 0.15), TI
    draws it 0.07 larger all around like the rest of pin 2."""
    old = _routed_board_lands()
    new = [p[:5] for p in _lands(assets.FOOTPRINT_FILE)]
    assert len(old) == len(new) == 10
    tab_old = (old.pop(next(i for i, p in enumerate(old)
                            if p[0] == "2" and p[3] < 1.0)))
    tab_new = new.pop(next(i for i, p in enumerate(new) if p[0] == "2" and p[3] < 2.0))
    assert old == new
    assert tab_old == ("2", 0.0, 0.055, 0.975, 0.15)
    assert tab_new == ("2", 0.0, 0.055, 1.115, 0.29)


def test_symbol_pins_are_the_datasheet_pin_table():
    text = assets.SYMBOL_FILE.read_text()
    assert '(symbol "TPS61235PRWLR"' in text
    pins = re.findall(
        r'\(pin (\w+) line\s+\(at ([-\d.]+) ([-\d.]+) (\d+)\)\s+\(length ([\d.]+)\)'
        r'.*?\(name "([^"]+)".*?\(number "([^"]+)"', text, re.DOTALL)
    assert {num: (name, etype) for etype, _x, _y, _a, _l, name, num in pins} == {
        n: (name, etype) for n, name, etype in assets.PIN_TABLE}
    # The layout the phase-17 schematic gates were recorded on: two columns,
    # tips at x = +-20.32 on the 2.54 mm grid, 5.08 mm pins, number order.
    assert [p[6] for p in pins] == [str(n) for n in range(1, 10)]
    for _etype, x, y, angle, length, _name, num in pins:
        side, y_want = assets.PIN_LAYOUT[num]
        assert (float(x), float(y), int(angle), float(length)) == (
            -20.32 if side == "L" else 20.32, y_want, 0 if side == "L" else 180, 5.08)
    body = re.search(r"\(rectangle\s+\(start ([-\d.]+) ([-\d.]+)\)\s+\(end ([-\d.]+) ([-\d.]+)\)",
                     text)
    assert tuple(map(float, body.groups())) == (-15.24, -17.78, 15.24, 17.78)


@pytest.mark.parametrize("path", [assets.FOOTPRINT_FILE, assets.SYMBOL_FILE],
                         ids=lambda p: p.name)
def test_generated_files_are_never_skipped_as_withheld(path):
    assert path.exists()
    assert not _withheld_data.is_withheld(path)
    rel = path.resolve().relative_to(_withheld_data.REPO).as_posix()
    assert rel not in _withheld_data.WITHHELD_NAMES.values()
