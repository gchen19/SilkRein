"""The TPS61235P footprint and symbol the phase-17 tests build on (#445).

The tests used to read a vendored UltraLibrarian export. That export is not
redistributed (``THIRD_PARTY_NOTICES.md``), so this repository ships files its
own generators make instead, from TI's datasheet SLVSCK4A (Sep 2015, rev. May
2016):

* ``footprints.pretty/RWL0009A.kicad_mod``: :func:`vqfn_hr9_rwl0009a`, the
  land pattern of drawing 4221609/A (section 13, "EXAMPLE BOARD LAYOUT");
* ``TPS61235PRWLR.kicad_sym``: :func:`symbol` through the repository's
  symbol writer (``silkrein.parts.symbols.generators``), from the section 6
  "Pin Functions" table typed in by hand, in the explicit pin layout of
  :data:`PIN_LAYOUT`.

Why an explicit layout and not ``build_symbol_from_extraction``: the phase-17
schematic gates (``tests/goldens/sch_gd_emit/tps61235.canon.sch``, the
soft/cosmetic floor in ``test_sch_gd_corpus_lethal_floor.py``, the ship
canary in ``test_ship_lethal_guard_2209.py``) were recorded on a symbol with
this pin placement: two columns, pins on a 2.54 mm grid, tips at x = ±20.32.
The builder's banked layout moves the pins and the sheet changes with them
(soft/cosmetic (3, 7) -> (5, 10), measured on #445). Pin positions and pin
types are facts about where a net attaches; the body art, fields and text
here are this repository's own.

``test_tps61235_assets_445.py`` checks the committed files are what this
module writes today. Regenerate them, from ``kicad_mcp/``, with::

    PYTHONPATH=$PWD .venv/bin/python -m tests._tps61235_assets
"""
from __future__ import annotations

import contextlib
import shutil
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest

import kicad_mcp  # noqa: F401  (puts packages/ on sys.path before silkrein imports)

DATASET = Path(__file__).parent / "datasets" / "phase17_tps61235"
FOOTPRINT_FILE = DATASET / "footprints.pretty" / "RWL0009A.kicad_mod"
SYMBOL_FILE = DATASET / "TPS61235PRWLR.kicad_sym"

#: The clause the symbol writer spells out and KiCad does not.
DEFAULT_PIN_NAMES = "\t\t(pin_names\n\t\t\t(offset 0.508)\n\t\t)\n"

#: SLVSCK4A section 6, "Pin Functions": (number, name, KiCad electrical
#: type). The datasheet's PWR class (PGND, SW, VOUT) and AGND are power pins;
#: an "I" pin that only takes a component (CC, FB) is passive; INACT is an
#: open-drain output.
PIN_TABLE: tuple[tuple[str, str, str], ...] = (
    ("1", "PGND", "power_in"),        # PWR: power ground
    ("2", "SW", "power_in"),          # PWR: switch node, drain of the power FETs
    ("3", "VIN", "power_in"),         # I: IC power supply input
    ("4", "CC", "passive"),           # I: constant-current programming resistor
    ("5", "AGND", "power_in"),        # I/O: analog ground
    ("6", "FB", "passive"),           # I: feedback; tie to VOUT on the TPS61235P
    ("7", "EN", "input"),             # I: enable, must not float
    ("8", "INACT", "open_collector"),  # O: load status, open drain
    ("9", "VOUT", "power_in"),        # PWR: boost converter output
)

#: Pin number -> (side, y) in symbol coordinates (mm, +y up). Left column:
#: the input and control pins; right column: the power and ground pins.
PIN_LAYOUT: dict[str, tuple[str, float]] = {
    "3": ("L", 12.7), "7": ("L", 5.08), "4": ("L", -2.54), "8": ("L", -10.16),
    "2": ("R", 12.7), "9": ("R", 5.08), "6": ("R", -2.54), "5": ("R", -10.16),
    "1": ("R", -12.7),
}
PIN_TIP_X = 20.32
PIN_LENGTH_MM = 5.08
BODY_HALF_HEIGHT = 17.78


class AssetError(RuntimeError):
    """A generator step that did not produce its file."""

    def __init__(self, step: str, why: object) -> None:
        what = {"footprint": "RWL0009A was not upgraded to the current format",
                "symbol": "TPS61235PRWLR symbol does not read as the writer writes it"}[step]
        super().__init__(f"{what}: {why}")


def symbol():
    """The TPS61235PRWLR :class:`Symbol`: :data:`PIN_TABLE` laid out per
    :data:`PIN_LAYOUT`. Pins are in number order, as the schematic lists them."""
    from silkrein.parts.extraction.symbol_build import default_properties
    from silkrein.parts.symbols.generators import Symbol
    from silkrein.parts.symbols.layout import LaidOutPin, SymbolLayout

    pins = []
    for number, name, etype in sorted(PIN_TABLE, key=lambda p: int(p[0])):
        side, y = PIN_LAYOUT[number]
        left = side == "L"
        pins.append(LaidOutPin(number, name, etype, side,
                               -PIN_TIP_X if left else PIN_TIP_X, y, 0 if left else 180))
    layout = SymbolLayout(pins=pins, body_half_width=PIN_TIP_X - PIN_LENGTH_MM,
                          body_half_height=BODY_HALF_HEIGHT)
    props = default_properties(
        name="TPS61235PRWLR", ref_prefix="U", body_half_height=BODY_HALF_HEIGHT,
        footprint_lib_name="RWL0009A:RWL0009A",
        datasheet_url="https://www.ti.com/lit/ds/symlink/tps61235p.pdf",
        description="TPS61235P 5.1 V synchronous boost, VQFN-HR-9 (RWL)")
    return Symbol(name="TPS61235PRWLR", layout=layout, properties=props)


@contextlib.contextmanager
def symbol_findable() -> Iterator[None]:
    """Resolve ``TPS61235PRWLR:TPS61235PRWLR`` from this repository for the block.

    A spec that cites the symbol by library id finds it only where something
    copied it into ``~/.local/share/kicad_mcp/symbols``: CI's environment step
    does, a clean machine has no such copy (#621). This puts the dataset folder
    ahead of the other symbol roots, so the committed file is the one read there
    and in CI: CI's copy is of the same file, and no test that uses this reads it."""
    from silkrein.parts.authoring import symbol_lib

    roots = symbol_lib._fixed_stock_library_roots
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(symbol_lib, "_fixed_stock_library_roots", lambda: [DATASET, *roots()])
        yield


@pytest.fixture(scope="module", autouse=True)
def tps61235_symbol() -> Iterator[None]:
    """:func:`symbol_findable` around every test of a module that imports this (#667)::

        from tests._tps61235_assets import tps61235_symbol  # noqa: F401  (autouse)

    For a module that emits the ``tps61235`` corpus spec, whose symbol is cited
    by library id. Importing it is all a module does."""
    with symbol_findable():
        yield


def generate(out_dir: Path) -> tuple[Path, Path]:
    """Write ``footprints.pretty/RWL0009A.kicad_mod`` and
    ``TPS61235PRWLR.kicad_sym`` under ``out_dir``; return both paths."""
    from silkrein.parts.footprints.land_patterns_ti import vqfn_hr9_rwl0009a
    from silkrein.parts.footprints.library import save_current_format
    from silkrein.parts.symbols.generators import write_symbol_library
    from silkrein.parts.symbols.layout import PIN_LENGTH

    out_dir = Path(out_dir)
    fp_path, notes = save_current_format(
        vqfn_hr9_rwl0009a(), out_dir / "footprints.pretty", "RWL0009A")
    if notes:
        raise AssetError("footprint", notes)
    sym_path = write_symbol_library([symbol()], out_dir / "TPS61235PRWLR.kicad_sym")
    # The writer draws every pin PIN_LENGTH long; this layout's tips sit
    # PIN_LENGTH_MM off the body, so its pins are drawn that long.
    text = sym_path.read_text(encoding="utf-8")
    old = f"(length {PIN_LENGTH:g})"
    if text.count(old) != len(PIN_TABLE):
        raise AssetError("symbol", f"{text.count(old)} pins of {old}")
    text = text.replace(old, f"(length {PIN_LENGTH_MM:g})")
    # KiCad leaves a pin-name offset out of the file when it is the default.
    # Written that way here too, the symbol is the same text before and after
    # ``kicad-cli sym upgrade`` (#621: CI provisions the upgraded copy).
    if text.count(DEFAULT_PIN_NAMES) != 1:
        raise AssetError("symbol", "no default pin-name offset to leave out")
    sym_path.write_text(text.replace(DEFAULT_PIN_NAMES, ""), encoding="utf-8")
    return fp_path, sym_path


def main() -> None:
    """Regenerate the committed files in place."""
    with tempfile.TemporaryDirectory(prefix="tps61235_assets_") as tmp:
        fp, sym = generate(Path(tmp))
        FOOTPRINT_FILE.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(fp, FOOTPRINT_FILE)
        shutil.copyfile(sym, SYMBOL_FILE)
    print(FOOTPRINT_FILE)
    print(SYMBOL_FILE)


if __name__ == "__main__":
    main()
