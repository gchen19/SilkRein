"""The TPS56A37RPAR symbol the ``tps56a37`` corpus fixture builds on (#942).

The fixture used to read a symbol converted from the EasyEDA/LCSC library. That
file is not redistributed (``THIRD_PARTY_NOTICES.md``), so the fixture's rows
skipped wherever it was absent, hosted CI included. This repository ships its own
symbol instead, made the way #445 made the TPS61235P's
(``tests/_tps61235_assets.py``): ``symbols/TPS56A37RPAR.kicad_sym``, written by
:func:`symbol` through the repository's symbol writer.

Where each fact comes from:

* pin numbers, names and types: TI datasheet SLVSHC9 (January 2024, the first
  release), "TPS56A37 4.5V to 28V Input, 10A, Synchronous Buck Converter",
  section 4, Table 4-1 "Pin Functions" (page 3), typed in by hand;
* pin positions, body and text: the repository's own layout code
  (``silkrein.parts.symbols.layout.place_slots``), given the pins in number order
  counter-clockwise from the top left. Nothing is read from the vendor symbol, and
  the result differs from it: a narrower body, with the pin tips on the 2.54 mm grid.

Regenerate the committed file, from ``kicad_mcp/``, with::

    PYTHONPATH=$PWD .venv/bin/python -m tests._tps56a37_assets
"""
from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

import kicad_mcp  # noqa: F401  (puts packages/ on sys.path before silkrein imports)
from tests._tps61235_assets import DEFAULT_PIN_NAMES, AssetError, symbol_findable

DATASET = (Path(__file__).parent / "datasets" / "hand_authored_references" / "tps56a37"
           / "symbols")
NAME = "TPS56A37RPAR"
SYMBOL_FILE = DATASET / f"{NAME}.kicad_sym"

#: SLVSHC9 Table 4-1: (number, name, KiCad electrical type). The table's P and G
#: pins are power pins. As in #445, an "I" or "O" pin that only takes a component
#: is passive.
PIN_TABLE: tuple[tuple[str, str, str], ...] = (
    ("1", "EN", "input"),            # I: enable; high or floating enables
    ("2", "FB", "passive"),          # I: output feedback, takes the divider
    ("3", "AGND", "power_in"),       # G: ground of the internal analog circuitry
    ("4", "PG", "open_collector"),   # O: open-drain power-good indicator
    ("5", "SS", "passive"),          # O: soft-start time, takes a capacitor to AGND
    ("6", "SW", "output"),           # O: switching node terminal, to the inductor
    ("7", "BOOT", "passive"),        # I: gate-drive supply, takes a capacitor to SW
    ("8", "VIN", "power_in"),        # P: input voltage supply
    ("9", "PGND", "power_in"),       # G: power ground, source of the low-side MOSFET
    ("10", "MODE", "passive"),       # I: takes a 52.3k resistor to AGND
)


def symbol():
    """The :class:`Symbol`: pins 1-5 down the left side, 6-10 up the right."""
    from silkrein.parts.extraction.symbol_build import default_properties
    from silkrein.parts.symbols.generators import Symbol
    from silkrein.parts.symbols.layout import SlotPin, place_slots

    pins = [SlotPin(*row) for row in PIN_TABLE]
    half = len(pins) // 2
    layout = place_slots(pins[:half], pins[:half - 1:-1], [], [])
    layout.pins.sort(key=lambda p: int(p.number))
    props = default_properties(
        name=NAME, ref_prefix="U", body_half_height=layout.body_half_height,
        footprint_lib_name="",
        datasheet_url="https://www.ti.com/lit/ds/symlink/tps56a37.pdf",
        description="TPS56A37 4.5 V to 28 V, 10 A synchronous buck, VQFN-HR-10 (RPA)")
    return Symbol(name=NAME, layout=layout, properties=props)


@pytest.fixture(scope="module", autouse=True)
def tps56a37_symbol() -> Iterator[None]:
    """Resolve ``TPS56A37RPAR:TPS56A37RPAR`` from this repository in every test of a
    module that imports this, ahead of a machine's own copy::

        from tests._tps56a37_assets import tps56a37_symbol  # noqa: F401  (autouse)
    """
    with symbol_findable(DATASET):
        yield


def generate(out_dir: Path) -> Path:
    """Write ``TPS56A37RPAR.kicad_sym`` under ``out_dir`` and return its path."""
    from silkrein.parts.symbols.generators import write_symbol_library

    path = write_symbol_library([symbol()], Path(out_dir) / SYMBOL_FILE.name)
    # KiCad leaves a default pin-name offset out of the file; written that way here
    # too, the symbol is the same text before and after ``kicad-cli sym upgrade``.
    text = path.read_text(encoding="utf-8")
    if text.count(DEFAULT_PIN_NAMES) != 1:
        raise AssetError("symbol", "no default pin-name offset to leave out")
    path.write_text(text.replace(DEFAULT_PIN_NAMES, ""), encoding="utf-8")
    return path


def main() -> None:
    """Regenerate the committed file in place."""
    DATASET.mkdir(parents=True, exist_ok=True)
    print(generate(DATASET))


if __name__ == "__main__":
    main()
