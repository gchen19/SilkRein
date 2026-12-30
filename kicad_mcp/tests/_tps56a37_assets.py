"""The TPS56A37 symbol and footprint the ``tps56a37`` corpus fixture builds on (#942).

The fixture used to read files converted from the EasyEDA/LCSC library. Those are
not redistributed (``THIRD_PARTY_NOTICES.md``), so the fixture's rows skipped
wherever they were absent, hosted CI included. This repository ships its own
instead, made the way #445 made the TPS61235P's (``tests/_tps61235_assets.py``):

* ``symbols/TPS56A37RPAR.kicad_sym``, from :func:`symbol` and the symbol writer;
* ``footprints/VQFN-HR-10_TPS56A37.kicad_mod``, from
  ``silkrein.parts.footprints.land_patterns_ti.vqfn_hr10_rpa0010a``.

Where each fact comes from:

* pin numbers, names and types: TI datasheet SLVSHC9 (January 2024, the first
  release), "TPS56A37 4.5V to 28V Input, 10A, Synchronous Buck Converter",
  section 4, Table 4-1 "Pin Functions" (page 3), typed in by hand;
* pin positions, body and text: the repository's own layout code
  (``silkrein.parts.symbols.layout.place_slots``), given the pins in number order
  counter-clockwise from the top left. Nothing is read from the vendor symbol, and
  the result differs from it: a narrower body, with the pin tips on the 2.54 mm grid;
* the lands, mask and paste: SLVSHC9 section 10, drawing 4224047/A 01/2018 (PDF pages
  26 to 28), dimension by dimension in ``land_patterns_ti``. It has not been compared
  with a fabricated board.

Regenerate the committed files, from ``kicad_mcp/``, with::

    PYTHONPATH=$PWD .venv/bin/python -m tests._tps56a37_assets
"""
from __future__ import annotations

import shutil
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest

import kicad_mcp  # noqa: F401  (puts packages/ on sys.path before silkrein imports)
from tests._tps61235_assets import DEFAULT_PIN_NAMES, AssetError, symbol_findable

FIXTURE = Path(__file__).parent / "datasets" / "hand_authored_references" / "tps56a37"
DATASET = FIXTURE / "symbols"
NAME = "TPS56A37RPAR"
SYMBOL_FILE = DATASET / f"{NAME}.kicad_sym"
FOOTPRINT_NAME = "VQFN-HR-10_TPS56A37"
FOOTPRINT_FILE = FIXTURE / "footprints" / f"{FOOTPRINT_NAME}.kicad_mod"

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


def generate_footprint(out_dir: Path) -> Path:
    """Write ``VQFN-HR-10_TPS56A37.kicad_mod`` under ``out_dir`` and return its path."""
    from silkrein.parts.footprints.land_patterns_ti import vqfn_hr10_rpa0010a
    from silkrein.parts.footprints.library import save_current_format

    path, notes = save_current_format(
        vqfn_hr10_rpa0010a(name=FOOTPRINT_NAME), Path(out_dir), FOOTPRINT_NAME)
    if notes:
        raise AssetError("footprint", notes)
    return path


def register_turned_land() -> None:
    """Put the land in the catalog a quarter turn round, as SLVSHC9 Figure 4-1 draws the
    package (pins 1-4 along the bottom); the committed file is turned as the board layout
    page draws it.

    The recipe's side hints (VIN east, SW and BOOT south) fit the board page's view, and
    there the placer's rotation trials find nothing to gain: the seed's hot loop is
    2.69 mm2 and no single rotation beats it. Turned, the hints face the wrong edges and
    a better rotation exists, which is the board the trials' tests need. A caller wraps
    itself in ``conftest.seeded_footprints``."""
    import dataclasses

    from silkrein.parts.authoring.footprint_resolver import footprint_to_catalog_entry
    from silkrein.parts.authoring.pcb.footprint_catalog import FOOTPRINT_CATALOG
    from silkrein.parts.footprints import land_patterns_ti as ti
    from silkrein.parts.footprints.generators import land_pattern
    from silkrein.parts.footprints.parse import parse_kicad_mod

    def turn(x: float, y: float) -> tuple[float, float]:
        return y, -x

    sites = [ti.PadSite(n, x, y, w, h) for n, x, y, w, h in ti.RPA0010A_LANDS]
    turned = []
    for s in [*sites, ti._rpa0010a_vin_site()]:
        x, y = turn(s.x_mm, s.y_mm)
        turned.append(dataclasses.replace(
            s, x_mm=x, y_mm=y, size_x_mm=s.size_y_mm, size_y_mm=s.size_x_mm,
            poly_pts_mm=s.poly_pts_mm and tuple(turn(*p) for p in s.poly_pts_mm)))
    with tempfile.TemporaryDirectory(prefix="tps56a37_turned_") as tmp:
        path = Path(tmp) / f"{FOOTPRINT_NAME}.kicad_mod"
        land_pattern(name=FOOTPRINT_NAME, pad_sites=turned,
                     body_length_mm=3.0, body_width_mm=3.0).write(path)
        FOOTPRINT_CATALOG[FOOTPRINT_NAME], _ = footprint_to_catalog_entry(parse_kicad_mod(path))


def main() -> None:
    """Regenerate the committed files in place."""
    with tempfile.TemporaryDirectory(prefix="tps56a37_assets_") as tmp:
        for made, target in ((generate(Path(tmp)), SYMBOL_FILE),
                             (generate_footprint(Path(tmp)), FOOTPRINT_FILE)):
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(made, target)
            print(target)


if __name__ == "__main__":
    main()
