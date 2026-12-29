"""#942: the TPS56A37RPAR symbol is generated here and matches TI's pin table.

The ``tps56a37`` corpus fixture cited a symbol the public repository does not
redistribute, so its rows skipped. ``tests/_tps56a37_assets.py`` writes one from TI
SLVSHC9 instead. This module checks that the committed file is what the generator
writes, that its pins are the datasheet's, and that a test which cannot read it fails.
"""
from __future__ import annotations

import shutil
from pathlib import Path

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
