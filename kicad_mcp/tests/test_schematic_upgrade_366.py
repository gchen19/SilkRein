"""The symbols of a sheet saved by KiCad 6 or 7 are read like any other's (#366).

Their embedded library is laid out with spaces, which the text scan did not read: every
custom symbol of such a sheet was missing from the spec.
"""
from __future__ import annotations

import shutil

import pytest
from silkrein.core.schematic_upgrade import current_format_text
from silkrein.schematic.authoring.sch_extractor import extract_spec
from silkrein.schematic.authoring.sch_to_spec import sch_to_spec

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None,
                               reason="kicad-cli not on PATH")

_ROOT = "11111111-0000-4000-8000-000000000001"


def _pin(number: str, name: str, at: str) -> str:
    font = "(effects (font (size 1.27 1.27)))"
    return (f'        (pin passive line (at {at}) (length 2.54)\n'
            f'          (name "{name}" {font})\n          (number "{number}" {font})\n        )\n')


def _placed(ref: str, x: float, uuid: str) -> str:
    return (f'  (symbol (lib_id "mine:Part") (at {x} 50 0) (unit 1)\n'
            '    (in_bom yes) (on_board yes)\n'
            f'    (uuid {uuid})\n'
            f'    (property "Reference" "{ref}" (id 0) (at {x} 45 0))\n'
            f'    (property "Value" "Part" (id 1) (at {x} 55 0))\n'
            f'    (property "Footprint" "" (id 2) (at {x} 50 0))\n'
            f'    (pin "1" (uuid {uuid[:-2]}a1))\n    (pin "2" (uuid {uuid[:-2]}a2))\n  )\n')


def _kicad6_sheet() -> str:
    """Two parts of a project's own library, pin 2 of the one wired to pin 1 of the other."""
    ids = ("22222222-0000-4000-8000-000000000011", "22222222-0000-4000-8000-000000000022")
    paths = "".join(f'    (path "/{u}" (reference "{r}") (unit 1) (value "Part") (footprint ""))\n'
                    for u, r in zip(ids, ("X1", "X2"), strict=True))
    return ('(kicad_sch (version 20211123) (generator eeschema)\n\n'
            f'  (uuid {_ROOT})\n\n  (paper "A4")\n\n  (lib_symbols\n'
            '    (symbol "mine:Part" (in_bom yes) (on_board yes)\n'
            '      (property "Reference" "X" (id 0) (at 0 5 0))\n'
            '      (property "Value" "Part" (id 1) (at 0 -5 0))\n'
            '      (symbol "Part_1_1"\n'
            + _pin("1", "IN", "-5.08 0 0") + _pin("2", "OUT", "5.08 0 180") +
            '      )\n    )\n  )\n\n'
            '  (wire (pts (xy 55.08 50) (xy 94.92 50))\n    (stroke (width 0) (type default))\n'
            '    (uuid 33333333-0000-4000-8000-000000000001)\n  )\n\n'
            + _placed("X1", 50, ids[0]) + _placed("X2", 100, ids[1]) +
            '\n  (sheet_instances\n    (path "/" (page "1"))\n  )\n\n'
            f'  (symbol_instances\n{paths}  )\n)\n')


@pytest.fixture
def old_sheet(tmp_path):
    path = tmp_path / "old.kicad_sch"
    path.write_text(_kicad6_sheet())
    return path


@needs_cli
def test_the_spec_of_an_old_sheet_carries_its_symbols(old_sheet):
    before = old_sheet.read_bytes()
    got = sch_to_spec(old_sheet)
    assert got["ok"] and got["netlist_check"]["exact"]
    assert got["spec"]["_meta"]["missing_symbols"] == []
    block = got["spec"]["_lib_symbols"]["mine:Part"]
    assert block.startswith('\t(symbol "mine:Part"') and '(name "OUT"' in block
    assert [n["nodes"] for n in got["spec"]["nets"]] == [[["X1", "2"], ["X2", "1"]]]
    assert old_sheet.read_bytes() == before, "the reader never writes to the user's file"
    assert [p.name for p in old_sheet.parent.iterdir()] == [old_sheet.name]


@needs_cli
def test_a_variant_named_with_its_library_keeps_one_library_in_its_id(old_sheet):
    """KiCad 5.99 wrote ``(lib_name "mine:Part_1")``; KiCad cannot load ``mine:mine:Part_1``."""
    text = old_sheet.read_text()
    start, end = text.index('    (symbol "mine:Part" '), text.index("  )\n\n  (wire")
    block = text[start:end]
    variant = block.replace('"mine:Part"', '"mine:Part_1"').replace('"Part_1_1"', '"Part_1_1_1"')
    head, placed = text.replace(block, block + variant).rsplit('(symbol (lib_id "mine:Part")', 1)
    old_sheet.write_text(f'{head}(symbol (lib_name "mine:Part_1") (lib_id "mine:Part"){placed}')
    spec = sch_to_spec(old_sheet)["spec"]
    assert {p["ref"]: p["symbol"] for p in spec["parts"]} == {
        "X1": "mine:Part", "X2": "mine:Part_1"}
    assert set(spec["_lib_symbols"]) == {"mine:Part", "mine:Part_1"}


@needs_cli
def test_the_drawing_reader_reads_them_too(old_sheet):
    assert set(extract_spec(old_sheet)["_lib_symbols"]) == {"mine:Part"}


def test_a_current_sheet_and_a_missing_kicad_leave_the_text_alone(old_sheet, monkeypatch):
    def gone():
        raise FileNotFoundError("kicad-cli")
    monkeypatch.setattr("silkrein.core.cli.find_kicad_cli", gone)
    assert current_format_text(old_sheet) == _kicad6_sheet()
    current = old_sheet.with_name("new.kicad_sch")
    current.write_text("(kicad_sch\n\t(version 20250114)\n\t(lib_symbols\n\t)\n)\n")
    assert current_format_text(current) == current.read_text()


@needs_cli
def test_a_sheet_kicad_cannot_read_comes_back_as_it_is(tmp_path):
    path = tmp_path / "broken.kicad_sch"
    path.write_text("(kicad_sch (version 20211123)\n  (lib_symbols\n")
    assert current_format_text(path) == path.read_text()
