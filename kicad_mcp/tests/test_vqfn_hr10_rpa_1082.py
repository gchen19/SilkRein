"""#1082: ``vqfn_hr10_rpa`` is TI's RPA0010A land, by pin, by orientation and in the
placement file.

The builder used to copy an EasyEDA/LCSC conversion: a quarter turn from TI's board
layout page, 0.08 mm off the package centre, and with VIN and PGND swapped in its text.
Every number here is typed from TI SLVSHC9 (January 2024): Table 4-1 on page 3, and
drawing 4224047/A 01/2018, PDF pages 26 (outline) and 27 (example board layout).
"""
from __future__ import annotations

import csv
import shutil

import pytest
from silkrein.core import sexpr
from silkrein.core.pad_copper import file_pad_box
from silkrein.core.pad_rect import parse_at
from silkrein.fab.fab_placement import board_placements, read_pos, vendor_rows
from silkrein.parts.footprints import vqfn_hr10_rpa, vqfn_hr10_rpa0010a

from kicad_mcp.authoring import build_pcb
from kicad_mcp.cli import KiCadCli

#: Table 4-1 (page 3), number -> name, and where page 27 draws that pin's copper:
#: (left, top, right, bottom), mm from the two PKG centre lines, +y down. The offsets
#: of pads 8 and 9 are page 26's 0.945 and 0.205.
LAND = {
    "1": ("EN", (-1.7, -0.875, -1.1, -0.625)),
    "2": ("FB", (-1.7, -0.375, -1.1, -0.125)),
    "3": ("AGND", (-1.7, 0.125, -1.1, 0.375)),
    "4": ("PG", (-1.7, 0.625, -1.1, 0.875)),
    "5": ("SS", (-1.055, 1.1, -0.805, 1.7)),
    "6": ("SW", (0.245, 0.0, 0.495, 1.7)),
    "7": ("BOOT", (0.745, 1.1, 0.995, 1.7)),
    "8": ("VIN", (0.745, -1.7, 1.7, 0.4)),
    "9": ("PGND", (-0.405, -1.7, -0.005, 0.4)),
    "10": ("MODE", (-1.055, -1.7, -0.805, -1.1)),
}


def _boxes(path) -> dict[str, tuple[float, ...]]:
    out = {}
    for pad in sexpr.find_all(sexpr.load(path), "pad"):
        if str(pad[1]):
            assert str(pad[1]) not in out
            out[str(pad[1])] = file_pad_box((0.0, 0.0, 0.0), pad, parse_at(pad)).aabb()
    return out


@pytest.mark.parametrize("make", [vqfn_hr10_rpa, vqfn_hr10_rpa0010a], ids=lambda f: f.__name__)
def test_every_pin_is_where_ti_draws_it(tmp_path, make):
    """Both names, pin by pin. A swap of VIN and PGND, a quarter turn or a shift off the
    package centre moves at least one box."""
    make().write(tmp_path / "x.kicad_mod")
    got = _boxes(tmp_path / "x.kicad_mod")
    assert got.keys() == LAND.keys()
    for number, (name, box) in LAND.items():
        assert got[number] == pytest.approx(box, abs=1e-6), (number, name)


def test_the_earlier_name_is_the_same_land(tmp_path):
    vqfn_hr10_rpa(name="same").write(tmp_path / "a.kicad_mod")
    vqfn_hr10_rpa0010a(name="same").write(tmp_path / "b.kicad_mod")

    def drawn(path):
        """The file without its uuids, which are new on every write."""
        def strip(node):
            if not isinstance(node, list):
                return node
            return [strip(c) for c in node
                    if not (isinstance(c, list) and sexpr.tag_of(c) == "uuid")]
        return strip(sexpr.load(path))
    assert drawn(tmp_path / "a.kicad_mod") == drawn(tmp_path / "b.kicad_mod")
    assert vqfn_hr10_rpa().name == "VQFN-HR-10_RPA"


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not installed")
@pytest.mark.parametrize("rot", [0.0, 90.0])
def test_the_placement_file_turns_it_from_ti_s_view(tmp_path, monkeypatch, rot):
    """Rotation 0 in the placement file is TI's page 27, pin 1 top left (page 26's PIN 1
    INDEX AREA). The JLCPCB file adds no offset, says so, and leaves the middle alone:
    the pads are centred on the package."""
    lib = tmp_path / "libs" / "Ti1082.pretty"
    lib.mkdir(parents=True)
    vqfn_hr10_rpa(name="RPA").write(lib / "RPA.kicad_mod")
    monkeypatch.setenv("KICAD_FOOTPRINT_DIR", str(lib.parent))
    board, pos = tmp_path / "b.kicad_pcb", tmp_path / "pos.csv"
    build_pcb({"parts": [{"ref": "U1", "value": "TPS56A37", "footprint": "Ti1082:RPA",
                          "pcb_at_mm": [100.0, 80.0], "pcb_rotation_deg": rot}],
               "nets": [{"name": name, "nodes": [["U1", n]]} for n, (name, _) in LAND.items()]},
              board, place_board=False, center_on_page=False)
    KiCadCli()._run("pcb", "export", "pos", str(board), "-o", str(pos),
                    "--format", "csv", "--units", "mm")
    with pos.open(newline="") as fh:
        row, = csv.DictReader(fh)
    assert float(row["Rot"]) == rot

    placed = board_placements(sexpr.load(board))
    (ref, x, y, layer, angle), = vendor_rows(read_pos(pos), placed)[0]
    assert (ref, float(x), float(y), layer, float(angle)) == ("U1", 100.0, -80.0, "Top", rot)
    report = vendor_rows(read_pos(pos), placed)[1]
    assert report["corrected"] == report["kept_at_origin"] == report["moved_to_middle"] == []
    assert [(u["reason"], u["refs"]) for u in report["unverified"]] == [("no entry", ["U1"])]
