"""#942: the TPS56A37 symbol and footprint are generated here and match TI's datasheet.

The ``tps56a37`` corpus fixture cited files the public repository does not
redistribute, so its rows skipped. ``tests/_tps56a37_assets.py`` writes them from TI
SLVSHC9 instead. This module checks that the committed files are what the generators
write, that pins and lands are the datasheet's, and that a test which cannot read one
fails.
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from kicad_mcp import sexpr
from kicad_mcp.authoring.sch_gd.verification import golden
from kicad_mcp.authoring.symbol_lib import extract_symbol_block, parse_pins_from_symbol_block
from tests import _tps56a37_assets as assets
from tests import _withheld_data

LIB_ID = f"{assets.NAME}:{assets.NAME}"


def _block(root: Path = assets.DATASET) -> str:
    return extract_symbol_block(LIB_ID, stock_library_root=root)


def test_committed_file_is_what_the_generator_writes(tmp_path):
    assert assets.generate(tmp_path).read_text() == assets.SYMBOL_FILE.read_text()


def test_kicad_saves_the_symbol_as_it_is_committed(tmp_path):
    """A sheet drawn with a copy KiCad saved is the sheet drawn with this file."""
    from kicad_mcp.cli import KiCadCli

    saved = Path(shutil.copy(assets.SYMBOL_FILE, tmp_path))
    KiCadCli()._run("sym", "upgrade", "--force", str(saved))
    assert 'generator "kicad_symbol_editor"' in saved.read_text(), "KiCad did not rewrite it"
    assert _block(tmp_path) == _block()


def test_pins_are_the_datasheet_pin_table():
    """TI SLVSHC9 (January 2024), Table 4-1: number -> name, spelled out here so a
    slip in the module's own table does not pass."""
    names = {n: name for n, name, _ in assets.PIN_TABLE}
    assert names == {"1": "EN", "2": "FB", "3": "AGND", "4": "PG", "5": "SS",
                     "6": "SW", "7": "BOOT", "8": "VIN", "9": "PGND", "10": "MODE"}
    pins = parse_pins_from_symbol_block(_block())
    assert [p["number"] for p in pins] == [str(n) for n in range(1, 11)]
    assert {p["number"]: p["name"] for p in pins} == names
    text = _block()
    for etype in {e for _, _, e in assets.PIN_TABLE}:
        assert text.count(f"(pin {etype} line") == sum(e == etype for *_, e in assets.PIN_TABLE)


def test_the_spec_builds_on_it_and_is_never_skipped_as_withheld():
    spec = golden.load_spec("tps56a37")
    assert LIB_ID in {p.get("symbol") for p in spec["parts"]}
    assert _withheld_data.missing_for_spec(spec) == []
    assert assets.SYMBOL_FILE.exists()
    assert not _withheld_data.is_withheld(assets.SYMBOL_FILE)
    assert assets.NAME not in _withheld_data.WITHHELD_NAMES
    assert assets.FOOTPRINT_FILE.exists()
    assert not _withheld_data.is_withheld(assets.FOOTPRINT_FILE)
    assert assets.FOOTPRINT_NAME not in _withheld_data.WITHHELD_NAMES


# --- the footprint: TI SLVSHC9 (January 2024), drawing 4224047/A 01/2018 ------------
# PDF page 26 "PACKAGE OUTLINE", page 27 "EXAMPLE BOARD LAYOUT", page 28 "EXAMPLE STENCIL
# DESIGN". Every number below is typed from the page named beside it, not imported from
# the builder. Coordinates: mm, +y down, origin at the two PKG centre lines.


def _land():
    from kicad_mcp.footprints.parse import parse_kicad_mod
    return parse_kicad_mod(assets.FOOTPRINT_FILE)


def _box(pad):
    """(left, top, right, bottom) of a pad's copper; a custom pad's polygon included."""
    (x, y), (w, h) = pad.position_mm, pad.size_mm
    pts = [(x + sx * w / 2, y + sy * h / 2) for sx in (-1, 1) for sy in (-1, 1)]
    if pad.number == "8":
        pts += [(x + px, y + py) for px, py in _comb()]
    xs, ys = zip(*pts, strict=True)
    return tuple(round(v, 4) for v in (min(xs), min(ys), max(xs), max(ys)))


def _comb():
    pad = next(n for n in sexpr.loads(assets.FOOTPRINT_FILE.read_text())
               if isinstance(n, list) and str(n[0]) == "pad" and n[1] == "8")
    poly = sexpr.first(sexpr.first(pad, "primitives"), "gr_poly")
    return [(p[1], p[2]) for p in sexpr.first(poly, "pts")[1:]]


def _copper():
    return {p.number: p for p in _land().pads if p.number}


def test_committed_footprint_is_what_the_generator_writes(tmp_path):
    def text(path):
        return re.sub(r'\(uuid "[^"]+"\)', "", path.read_text())
    assert text(assets.generate_footprint(tmp_path)) == text(assets.FOOTPRINT_FILE)


def test_pads_are_the_symbols_pins_one_for_one():
    pins = parse_pins_from_symbol_block(_block())
    numbers = [p.number for p in _land().pads if p.number]
    assert sorted(numbers, key=int) == [p["number"] for p in pins]
    assert len(numbers) == len(set(numbers)) == 10


def test_signal_lands_match_the_board_layout_page():
    """Page 27: 7X (0.6), 8X (0.25), 5X (0.5) pitch, (1.4), (2.8), 2X (0.93), (0.87).
    The 1-4 column's height is not dimensioned; page 27 draws it centred on PKG."""
    pads = _copper()
    for n, y in zip("1234", (-0.75, -0.25, 0.25, 0.75), strict=True):
        assert (pads[n].position_mm, pads[n].size_mm) == ((-1.4, y), (0.6, 0.25)), n
    for n, at in {"5": (-0.93, 2.8 / 2), "7": (0.87, 2.8 / 2), "10": (-0.93, -2.8 / 2)}.items():
        assert (pads[n].position_mm, pads[n].size_mm) == (at, (0.25, 0.6)), n


def test_power_bars_match_the_board_layout_page():
    """Page 27: pad 6 (0.37), (0.85), 8X (0.25) x (1.7); pads 8 and 9 2X (0.4) x 2X (2.1),
    2X (0.65). Their offsets print as (0.95) and (0.21) there and as 0.945 and 0.205 on
    page 26."""
    assert _box(_copper()["6"]) == (0.245, 0.0, 0.495, 1.7)
    assert _box(_copper()["9"]) == (-0.405, -1.7, -0.005, 0.4)
    left, top, right, bottom = _box(_copper()["8"])
    assert (left, top, bottom) == (0.745, -1.7, 0.4)
    assert right == pytest.approx(1.42 + 0.56 / 2)


def test_vin_has_three_fingers_on_the_rows_of_pads_1_to_3():
    """Page 27: 3X (0.25) x (0.56), middles (1.42) from PKG, 5X (0.5) pitch."""
    x, y = _copper()["8"].position_mm
    tips = sorted(round(y + py, 4) for px, py in _comb() if x + px == pytest.approx(1.70))
    assert tips == [-0.875, -0.625, -0.375, -0.125, 0.125, 0.375]
    roots = {round(x + px, 4) for px, _ in _comb()} - {1.7}
    assert max(roots) == pytest.approx(1.70 - 0.56, abs=0.006)      # the page's rounding


def test_mask_and_paste_match_the_drawing():
    """Page 27: "0.07 MIN ALL AROUND", non solder mask defined. Page 28: pads 6 and 9
    print two windows each, 2X (0.95) spaced (1.15) and 2X (0.75) spaced (0.95), "89%
    PRINTED COVERAGE BY AREA"; the other lands are printed whole."""
    assert all(p.solder_mask_margin_mm == pytest.approx(0.07) for p in _copper().values())
    assert {n for n, p in _copper().items() if "F.Paste" not in p.layers} == {"6", "9"}
    windows = [p for p in _land().pads if not p.number]
    assert all(list(p.layers) == ["F.Paste"] for p in windows)
    for n, height, pitch, ends in (("9", 0.95, 1.15, (-1.7, 0.4)), ("6", 0.75, 0.95, (0.0, 1.7))):
        pad = _copper()[n]
        mine = sorted((p for p in windows if p.position_mm[0] == pad.position_mm[0]),
                      key=lambda p: p.position_mm[1])
        assert [p.size_mm for p in mine] == [(pad.size_mm[0], height)] * 2
        assert mine[1].position_mm[1] - mine[0].position_mm[1] == pytest.approx(pitch)
        assert (_box(mine[0])[1], _box(mine[1])[3]) == ends
        assert 2 * height / pad.size_mm[1] == pytest.approx(0.89, abs=0.02)


def test_body_and_courtyard():
    """Page 26: the body is 2.9 to 3.1 mm square, drawn at 3.0. The courtyard is this
    repository's 0.25 mm around copper and body; no page of the drawing gives one."""
    text = assets.FOOTPRINT_FILE.read_text()

    def extent(layer):
        lines = re.findall(
            r"\(fp_line\s+\(start ([-\d.]+) ([-\d.]+)\)\s+\(end ([-\d.]+) ([-\d.]+)\)"
            r"(?:(?!\(fp_).)*?\(layer \"" + re.escape(layer) + r'"\)', text, re.DOTALL)
        v = [[float(n) for n in line] for line in lines]
        return (min(min(p[0], p[2]) for p in v), min(min(p[1], p[3]) for p in v),
                max(max(p[0], p[2]) for p in v), max(max(p[1], p[3]) for p in v))

    assert extent("F.Fab") == (-1.5, -1.5, 1.5, 1.5)
    boxes = [_box(p) for p in _copper().values()]
    want = (min(b[0] for b in boxes) - 0.25, min(b[1] for b in boxes) - 0.25,
            max(b[2] for b in boxes) + 0.25, max(b[3] for b in boxes) + 0.25)
    assert extent("F.CrtYd") == pytest.approx(want)
    assert want == pytest.approx((-1.95, -1.95, 1.95, 1.95))
