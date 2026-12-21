"""The TPS61235P footprint and symbol the phase-17 tests build on (#445).

The tests used to read a vendored UltraLibrarian export. That export is not
redistributed (``THIRD_PARTY_NOTICES.md``), so this repository ships files its
own generators make instead, from TI's datasheet SLVSCK4A (Sep 2015, rev. May
2016):

* ``footprints.pretty/RWL0009A.kicad_mod``: :func:`vqfn_hr9_rwl0009a`, the
  land pattern of drawing 4221609/A (section 13, "EXAMPLE BOARD LAYOUT");
* ``TPS61235PRWLR.kicad_sym``: :func:`build_symbol_from_extraction` on
  :func:`extraction`, the section 6 "Pin Functions" table typed in by hand.
  ``banking="on"``: below its pin-count threshold the builder's default
  layout draws a 9-pin body so small that the pin names overlap.

``test_tps61235_assets_445.py`` checks the committed files are what this
module writes today. Regenerate them, from ``kicad_mcp/``, with::

    PYTHONPATH=$PWD .venv/bin/python -m tests._tps61235_assets
"""
from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

import kicad_mcp  # noqa: F401  (puts packages/ on sys.path before silkroute imports)

DATASET = Path(__file__).parent / "datasets" / "phase17_tps61235"
FOOTPRINT_FILE = DATASET / "footprints.pretty" / "RWL0009A.kicad_mod"
SYMBOL_FILE = DATASET / "TPS61235PRWLR.kicad_sym"

#: SLVSCK4A section 6, "Pin Functions": (number, name, function class).
PIN_TABLE: tuple[tuple[str, str, str], ...] = (
    ("1", "PGND", "ground"),        # PWR: power ground
    ("2", "SW", "power_out"),       # PWR: switch node, drain of the power FETs
    ("3", "VIN", "power_in"),       # I: IC power supply input
    ("4", "CC", "analog_io"),       # I: constant-current programming resistor
    ("5", "AGND", "ground"),        # I/O: analog ground
    ("6", "FB", "analog_io"),       # I: feedback; tie to VOUT on the TPS61235P
    ("7", "EN", "enable"),          # I: enable, must not float
    ("8", "INACT", "digital_io"),   # O: load status, open drain
    ("9", "VOUT", "power_out"),     # PWR: boost converter output
)


class AssetError(RuntimeError):
    """A generator step that did not produce its file."""

    def __init__(self, step: str, why: object) -> None:
        what = {"footprint": "RWL0009A was not upgraded to the current format",
                "symbol": "TPS61235PRWLR symbol build failed"}[step]
        super().__init__(f"{what}: {why}")


def extraction():
    """The datasheet facts as a :class:`FootprintExtraction`: the pin table
    above and the land pattern of :data:`RWL0009A_LANDS`."""
    from silkroute.parts.extraction.models import BodyDimensions, FootprintExtraction, Pad, Pin
    from silkroute.parts.footprints.land_patterns_ti import RWL0009A_LANDS

    return FootprintExtraction(
        part_number="TPS61235PRWLR",
        package_family="VQFN-HR-9",
        pin_count=len(PIN_TABLE),
        body_mm=BodyDimensions(width=2.5, length=2.5, height=1.0),
        pitch_mm=0.5,
        pads=[Pad(number=n, position_mm=[x, y], size_mm=[w, h], shape="rect")
              for n, x, y, w, h in RWL0009A_LANDS],
        pins=[Pin(number=n, name=name, function=fn) for n, name, fn in PIN_TABLE],
        source_page=36,
        notes="TI SLVSCK4A; pins from section 6, lands from drawing 4221609/A.",
    )


def generate(out_dir: Path) -> tuple[Path, Path]:
    """Write ``footprints.pretty/RWL0009A.kicad_mod`` and
    ``TPS61235PRWLR.kicad_sym`` under ``out_dir``; return both paths."""
    from silkroute.parts.extraction.symbol_build import build_symbol_from_extraction
    from silkroute.parts.footprints.land_patterns_ti import vqfn_hr9_rwl0009a
    from silkroute.parts.footprints.library import save_current_format

    out_dir = Path(out_dir)
    fp_path, notes = save_current_format(
        vqfn_hr9_rwl0009a(), out_dir / "footprints.pretty", "RWL0009A")
    if notes:
        raise AssetError("footprint", notes)
    sym_path = out_dir / "TPS61235PRWLR.kicad_sym"
    res = build_symbol_from_extraction(
        extraction(), sym_path, ref_prefix="U", banking="on",
        footprint_lib_name="RWL0009A:RWL0009A",
        datasheet_url="https://www.ti.com/lit/ds/symlink/tps61235p.pdf",
        description="TPS61235P 5.1 V synchronous boost, VQFN-HR-9 (RWL)")
    if not res.ok:
        raise AssetError("symbol", res.error)
    # The builder names a symbol for its footprint ("<part>_<family>"); the
    # tests cite it as TPS61235PRWLR:TPS61235PRWLR, the vendor file's name.
    # The unit blocks ("<name>_1_1") carry the same prefix, so one rename
    # keeps them consistent.
    text = sym_path.read_text(encoding="utf-8")
    sym_path.write_text(
        text.replace(f'"{res.symbol_name}', '"TPS61235PRWLR'), encoding="utf-8")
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
