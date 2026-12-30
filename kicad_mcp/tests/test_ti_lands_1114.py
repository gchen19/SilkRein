"""#1114: TI lands made from TI's drawings, held to the datasheet by pin number, name and
position.

Every number here is typed from the datasheet named beside it, not from the builder. The
paste coverage TI prints is checked too: it ties the stencil page's windows to the land
page's openings, so a misread size on either shows.
"""
from __future__ import annotations

import json
import re
import shutil
from collections import defaultdict

import pytest
from silkrein.core import sexpr
from silkrein.core.pad_copper import file_pad_box
from silkrein.core.pad_rect import parse_at
from silkrein.parts.footprints import (
    vqfn20_rhl0020a,
    vqfn_rhl0020a,
    wqfn_fcrlf33,
    wqfn_fcrlf33_vbd0033a,
)
from silkrein.parts.footprints.writer import Pad

from kicad_mcp.authoring import build_pcb
from kicad_mcp.cli import KiCadCli
from tests import _ti_lands_1114_assets as assets

Box = tuple[float, float, float, float]

#: SLVSH95A Table 4-1 (pages 4 and 5): name -> pins.
TPS546C25_PINS = {
    "AGND": (26, 31), "BOOT": (20,), "CNTL": (21,), "GOSNS": (25,), "ISHARE": (1,),
    "MSEL1": (30,), "MSEL2": (4,), "PG": (2,), "PGND": (8, 9, 16, 17, 33), "PHASE": (19,),
    "PMB_ADDR/VORST#": (23,), "PMB_CLK": (27,), "PMB_DATA": (28,), "PVIN": (7, 18, 32),
    "SMB_ALERT_#": (29,), "SW": (10, 11, 12, 13, 14, 15), "TRIGGER": (3,), "VCC": (5,),
    "VDRV": (6,), "VOSNS": (24,), "VSEL/FB": (22,),
}

#: Drawing 4229673/A, page 162: (left, top, right, bottom), mm from the two PKG centre
#: lines, +y down. One pin of every kind, and both ends of every row.
VBD0033A = {
    "1": (-2.2005, -2.125, -1.6255, -1.875),
    "2": (-2.2005, -1.625, -1.6255, -1.375),
    "5": (-2.2005, -0.125, -1.6255, 0.125),
    "9": (-2.2005, 1.875, -1.6255, 2.125),
    "16": (1.6255, 1.875, 2.2005, 2.125),
    "17": (1.6255, 1.375, 2.2005, 1.625),
    "24": (1.6255, -2.125, 2.2005, -1.875),
    "25": (1.125, -2.7005, 1.375, -2.1255),
    "26": (0.625, -2.7005, 0.875, -2.1255),
    "30": (-1.375, -2.7005, -1.125, -2.1255),
    "31": (-1.125, -1.7255, 1.125, -0.2505),
    "32": (-1.125, 0.15, 1.125, 0.85),
    "33": (-1.125, 1.15, 1.125, 1.85),
    "10": (-1.425, 2.075, -1.0, 2.75),
    "11": (-1.0, 2.075, -0.5, 2.75),
    "15": (1.0, 2.075, 1.425, 2.75),
}


#: SLVSE52A "Pin Functions" (page 4): name -> pins.
TPS61088_PINS = {
    "VCC": (1,), "EN": (2,), "FSW": (3,), "SW": (4, 5, 6, 7), "BOOT": (8,), "VIN": (9,),
    "SS": (10,), "NC": (11, 12), "MODE": (13,), "VOUT": (14, 15, 16), "FB": (17,),
    "COMP": (18,), "ILIM": (19,), "AGND": (20,), "PGND": (21,),
}

#: Drawing 4219071/A, page 33, as above. Pad 21 is the box around its fingers, whose tips
#: are level with the ends of pads 1, 10, 11 and 20, and the 0.07 mm of metal under the mask.
RHL0020A = {
    "1": (-0.87, -2.45, -0.63, -1.85),
    "2": (-1.95, -1.87, -1.35, -1.63),
    "3": (-1.95, -1.37, -1.35, -1.13),
    "9": (-1.95, 1.63, -1.35, 1.87),
    "10": (-0.87, 1.85, -0.63, 2.45),
    "11": (0.63, 1.85, 0.87, 2.45),
    "12": (1.35, 1.63, 1.95, 1.87),
    "19": (1.35, -1.87, 1.95, -1.63),
    "20": (0.63, -2.45, 0.87, -1.85),
    "21": (-1.095, -2.52, 1.095, 2.52),
}


def _drawn(make, tmp_path) -> dict[str, dict[str, list[Box]]]:
    """Layer -> pad number -> the copper boxes a built file has there."""
    path = tmp_path / "x.kicad_mod"
    make().write(path)
    out: dict[str, dict[str, list[Box]]] = defaultdict(lambda: defaultdict(list))
    for pad in sexpr.find_all(sexpr.load(path), "pad"):
        extent = file_pad_box((0.0, 0.0, 0.0), pad, parse_at(pad)).aabb()
        layers, = sexpr.find_all(pad, "layers")
        for layer in layers[1:]:
            out[str(layer)][str(pad[1])].append(extent)
    return out


def _area(boxes: list[Box]) -> float:
    return sum((r - left) * (b - t) for left, t, r, b in boxes)


def _inside(inner: Box, outer: Box, slack: float = 0.0) -> bool:
    return (outer[0] - slack <= inner[0] and outer[1] - slack <= inner[1]
            and inner[2] <= outer[2] + slack and inner[3] <= outer[3] + slack)


def _numbers(pins: dict[str, tuple[int, ...]]) -> list[str]:
    return sorted(str(n) for numbers in pins.values() for n in numbers)


def test_vbd0033a_is_where_ti_draws_it(tmp_path):
    copper = _drawn(wqfn_fcrlf33_vbd0033a, tmp_path)["F.Cu"]
    assert sorted(copper) == _numbers(TPS546C25_PINS) == sorted(map(str, range(1, 34)))
    for number, want in VBD0033A.items():
        assert copper[number] == [pytest.approx(want, abs=1e-6)], number


def test_vbd0033a_comb_is_one_piece_of_sw_metal(tmp_path):
    """Pins 10-15 cut one rectangle between them with nothing left over, and it lies
    0.05 mm outside the mask opening all around."""
    drawn = _drawn(wqfn_fcrlf33_vbd0033a, tmp_path)
    slices = [drawn["F.Cu"][str(n)][0] for n in TPS546C25_PINS["SW"]]
    assert [s[2] for s in slices[:-1]] == pytest.approx([s[0] for s in slices[1:]])
    opening = drawn["F.Mask"][""]
    assert (min(b[0] for b in opening), min(b[1] for b in opening),
            max(b[2] for b in opening), max(b[3] for b in opening)) == pytest.approx(
                (-1.375, 2.125, 1.375, 2.7))
    assert _area(slices) == pytest.approx((2.75 + 0.1) * (0.575 + 0.1))


def test_vbd0033a_paste_has_the_printed_coverage(tmp_path):
    """Page 163: pads 10-15 89 %, pad 31 81 %, pads 32 and 33 84 %."""
    drawn = _drawn(wqfn_fcrlf33_vbd0033a, tmp_path)
    windows = drawn["F.Paste"][""]
    for number, percent in (("31", 81), ("32", 84), ("33", 84)):
        land = drawn["F.Cu"][number][0]
        inside = [w for w in windows if _inside(w, land)]
        assert len(inside) == 2
        assert round(100 * _area(inside) / _area([land])) == percent
    comb = [w for w in windows if w[1] > 2.0]
    assert round(100 * _area(comb) / _area(drawn["F.Mask"][""])) == 89


def test_rhl0020a_is_where_ti_draws_it(tmp_path):
    copper = _drawn(vqfn20_rhl0020a, tmp_path)["F.Cu"]
    assert sorted(copper) == _numbers(TPS61088_PINS) == sorted(map(str, range(1, 22)))
    for number, want in RHL0020A.items():
        assert copper[number] == [pytest.approx(want, abs=1e-6)], number


def test_rhl0020a_thermal_pad_opens_as_drawn(tmp_path):
    """Pad 21's metal is the page's opening and 0.07 mm more all around, and the stencil
    page's windows lie in that opening and print 75 % of it."""
    pad, = (p for p in vqfn20_rhl0020a().of(Pad) if p.number == "21")
    assert pad.solder_mask_margin == -0.07
    outline = [(p[0], p[1]) for p in pad.primitives[0].nodes]
    quarter = ((1.025 + 0.07, 1.525 + 0.07), (0.375 + 0.07, 1.525 + 0.07),
               (0.375 + 0.07, 2.45 + 0.07), (0.175 - 0.07, 2.45 + 0.07),
               (0.175 - 0.07, 1.925 + 0.07))
    assert {(round(x, 6), round(y, 6)) for x, y in outline} == {
        (round(i * x, 6), round(j * y, 6)) for x, y in quarter for i in (-1, 1) for j in (-1, 1)}
    enclosed = sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1)
                   in zip(outline, [*outline[1:], outline[0]], strict=True)) / 2
    assert abs(enclosed) == pytest.approx(2.19 * 3.19 + 2 * (0.89 * 0.4 + 2 * 0.34 * 0.525))

    opening = [(-1.025, -1.525, 1.025, 1.525), (-0.375, -1.925, 0.375, 1.925)]
    opening += [(x - 0.1, -2.45, x + 0.1, 2.45) for x in (-0.275, 0.275)]
    windows = _drawn(vqfn20_rhl0020a, tmp_path)["F.Paste"][""]
    assert all(any(_inside(w, o, slack=1e-6) for o in opening) for w in windows)
    whole = 2.05 * 3.05 + 2 * (0.75 * 0.4 + 2 * 0.2 * 0.525)
    assert round(100 * _area(windows) / whole) == 75


def _without_uuids(text: str) -> str:
    return re.sub(r'\(uuid "[^"]+"\)', "", text)


@pytest.mark.parametrize(("earlier", "name", "drawn"), [
    (wqfn_fcrlf33, "WQFN-FCRLF-33", wqfn_fcrlf33_vbd0033a),
    (vqfn_rhl0020a, "RHL0020A", vqfn20_rhl0020a)], ids=lambda v: getattr(v, "__name__", ""))
def test_the_earlier_names_give_the_same_land(tmp_path, earlier, name, drawn):
    """``wqfn_fcrlf33`` and ``vqfn_rhl0020a`` had lands of their own, up to 0.51 and 0.15 mm
    from TI's. They keep their footprint names, so one name still means one land."""
    assert earlier().name == name
    earlier(name="same").write(tmp_path / "a.kicad_mod")
    drawn(name="same").write(tmp_path / "b.kicad_mod")
    a, b = ((tmp_path / f"{x}.kicad_mod").read_text(encoding="utf-8") for x in "ab")
    assert _without_uuids(a) == _without_uuids(b)


@pytest.mark.parametrize("asset", assets.ASSETS, ids=lambda a: a.design)
def test_the_reference_files_are_what_our_writer_makes(tmp_path, asset):
    """The committed footprint, and U1 on both scaffold boards, come from the builder;
    ``python -m tests._ti_lands_1114_assets`` writes them again."""
    made = assets.generate_footprint(asset, tmp_path)
    assert _without_uuids(made.read_text(encoding="utf-8")) == _without_uuids(
        asset.file.read_text(encoding="utf-8"))
    for board in asset.boards:
        assert assets.restamp(asset, board, asset.file) == board.read_text(encoding="utf-8"), board


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not installed")
@pytest.mark.parametrize(("make", "pins", "joined", "close"), [
    (wqfn_fcrlf33_vbd0033a, TPS546C25_PINS, {"SW"}, set()),
    (vqfn20_rhl0020a, TPS61088_PINS, set(), {"1", "10", "11", "20"}),
], ids=lambda v: getattr(v, "__name__", ""))
def test_kicad_finds_nothing_wrong_with_the_part_alone(
        tmp_path, monkeypatch, make, pins, joined, close):
    """A board with the part on it, its nets named by the pin table: no short, no mask
    bridge, and the only open nets are the pins nobody has routed; ``joined`` names the nets
    the land itself must connect. ``close`` names the pads TI draws nearer to RHL0020A's pad
    21 than the 0.2 mm a new board asks for: 0.63 - (0.375 + 0.07) = 0.185 mm."""
    lib = tmp_path / "libs" / "Ti1114.pretty"
    lib.mkdir(parents=True)
    make(name="U").write(lib / "U.kicad_mod")
    monkeypatch.setenv("KICAD_FOOTPRINT_DIR", str(lib.parent))
    board, report = tmp_path / "b.kicad_pcb", tmp_path / "drc.json"
    build_pcb({"parts": [{"ref": "U1", "value": "U", "footprint": "Ti1114:U",
                          "pcb_at_mm": [100.0, 80.0]}],
               "nets": [{"name": name, "nodes": [["U1", str(n)] for n in numbers]}
                        for name, numbers in pins.items()]},
              board, place_board=False, center_on_page=False)
    KiCadCli()._run("pcb", "drc", str(board), "--format", "json", "-o", str(report))
    found = json.loads(report.read_text(encoding="utf-8"))
    assert all(v["type"] == "clearance" and "actual 0.1850 mm" in v["description"]
               for v in found["violations"]), found["violations"]
    near = [{i["description"].split()[1] for i in v["items"]} for v in found["violations"]]
    assert sorted(near, key=sorted) == sorted(({"21", n} for n in close), key=sorted)
    opens = " ".join(i["description"] for u in found["unconnected_items"] for i in u["items"])
    split = {name for name, numbers in pins.items() if len(numbers) > 1}
    assert {name for name in split if f"[{name}]" in opens} == split - joined
