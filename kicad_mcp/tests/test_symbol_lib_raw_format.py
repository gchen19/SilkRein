"""SR-267: symbol_lib reads RAW (pre-`sym upgrade`) vendor exports.

The shared ``~/.local/share/kicad_mcp/symbols`` cache was provisioned by CI
(until #667) from the committed KiCad-6-era vendor exports (2-space indents, CRLF).
Provisioning is atomic since setup-env's flock+stage fix, but the READER is
the durable guarantee: ``_extract_symbol_text`` must parse both the
tab-indented KiCad-10 form and the raw form, so a leftover raw file (killed
pre-fix job, or a user-supplied vendor export) degrades to *working* instead
of ``SymbolNotFound``. Fixtures are the real committed raw exports — no
synthetic mock can drift from what SnapEDA/UltraLibrarian actually emit.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.authoring.symbol_lib import (
    SymbolNotFound,
    extract_symbol_block,
    parse_pins_from_symbol_block,
)

_DATASETS = Path(__file__).resolve().parent / "datasets"
# Real raw vendor exports (space-indented; bq25622 is CRLF). Both are withheld
# from the public repository. TPS61235PRWLR left this list in #445: its file is
# now one this repository generates, in the tab-indented KiCad-10 form.
_RAW_LIBS = {
    "BQ25622RYKR": _DATASETS / "phase17_bq25622",
    "TPS56A37RPAR": _DATASETS / "hand_authored_references" / "tps56a37" / "symbols",
}


@pytest.mark.parametrize("name", sorted(_RAW_LIBS))
def test_raw_vendor_export_extracts(name):
    root = _RAW_LIBS[name]
    raw = (root / f"{name}.kicad_sym").read_text()
    assert "\t(symbol" not in raw, \
        f"{name} fixture got normalized — this test needs the RAW form"

    block = extract_symbol_block(f"{name}:{name}", stock_library_root=root)
    # renamed to the library-qualified header, on the opening line
    first_line = block.lstrip().splitlines()[0]
    assert f'(symbol "{name}:{name}"' in first_line
    # LF-normalized: the block splices into emitted .kicad_sch (always LF)
    assert "\r" not in block


@pytest.mark.parametrize("name", sorted(_RAW_LIBS))
def test_raw_vendor_export_pins_parse(name):
    block = extract_symbol_block(f"{name}:{name}",
                                 stock_library_root=_RAW_LIBS[name])
    pins = parse_pins_from_symbol_block(block)
    numbers = {p["number"] for p in pins}
    assert len(pins) >= 8, f"{name}: raw block parsed only {len(pins)} pins"
    assert "1" in numbers


def test_tab_indented_stock_form_unchanged():
    """Regression: the KiCad-10 tab form extracts exactly as before (the
    lenient matcher must not shift the block start or drop the indent)."""
    block = extract_symbol_block("Device:R")
    assert block.startswith('\t(symbol "Device:R"')
    assert parse_pins_from_symbol_block(block), "stock Device:R lost its pins"


def test_missing_symbol_still_raises():
    """Leniency must not turn a genuine miss into a false hit."""
    root = _RAW_LIBS["BQ25622RYKR"]
    with pytest.raises(SymbolNotFound):
        extract_symbol_block("BQ25622RYKR:NOT_A_SYMBOL", stock_library_root=root)
