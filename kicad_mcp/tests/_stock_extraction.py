"""KiCad stock footprints as datasheet extractions, the oracle of the #573 tests.

A stock footprint is a land pattern somebody checked, so its pads written into a
:class:`FootprintExtraction` are what a perfect datasheet reading would return.
Nothing of the library is kept in the repository.
"""
from __future__ import annotations

import random
import re
from pathlib import Path

from silkrein.core.kicad_install import stock_symbol_roots
from silkrein.parts.extraction.models import (
    BodyDimensions,
    ExposedPad,
    FootprintExtraction,
    MechanicalHole,
    Pad,
)
from silkrein.parts.footprints.package_reference import footprint_roots
from silkrein.parts.footprints.parse import parse_kicad_mod

# Where the product finds KiCad's libraries, so the tests run wherever it does: a fixed
# Linux path skipped them on a Mac, or failed (#1068). A folder of the user's own, which
# $KICAD_FOOTPRINT_DIR or $KICAD_SYMBOL_DIR puts first, does not hold KiCad's libraries.
# Without KiCad, a path that is not there, which the tests' own skips look for.
_NONE = Path("/no-kicad-libraries-found")
STOCK = next((r for r in footprint_roots() if (r / "Package_SO.pretty").is_dir()),
             _NONE / "footprints")
STOCK_SYMBOLS = next((r for r in stock_symbol_roots() if any(r.glob("Device.kicad_sym*"))),
                     _NONE / "symbols")
# The package token of a name such as Texas_RTY_WQFN-16-1EP_4x4mm_P0.65mm.
_NAME = re.compile(r"(?:^|_)(?P<family>[A-Za-z][A-Za-z0-9-]*?-(?P<pins>\d+))"
                   r"(?:-(?P<ep>\d+EP))?(?=_|$)")
_BODY = re.compile(r"_(\d+(?:\.\d+)?)x(\d+(?:\.\d+)?)mm")
_PITCH = re.compile(r"_P(\d+(?:\.\d+)?)mm")


def stock_files(library: str, count: int | None = None, seed: int = 573,
                pattern: str = "*") -> list[Path]:
    """``count`` footprints of a stock library, the same ones every time."""
    files = sorted((STOCK / f"{library}.pretty").glob(f"{pattern}.kicad_mod"))
    # A ThermalVias variant is the same land plus vias.
    files = [f for f in files if "ThermalVias" not in f.stem]
    if count is None or len(files) <= count:
        return files
    return sorted(random.Random(seed).sample(files, count))


def stock_extraction(path: Path, *, family: str | None = None) -> FootprintExtraction | None:
    """``path`` as an extraction, or None when its pads are not plain rectangles,
    ovals and circles at right angles, which ``pads[]`` cannot say."""
    fp = parse_kicad_mod(path)
    m = _NAME.search(path.stem)
    has_ep = bool(m and m.group("ep"))
    pads, holes, land = [], [], []
    ep_number = str(int(m.group("pins")) + 1) if has_ep else None
    for p in fp.pads:
        copper = {x for x in p.layers if x.endswith(".Cu")}
        if p.pad_type == "np_thru_hole":
            holes.append(MechanicalHole(position_mm=list(p.position_mm),
                                        drill_mm=list(p.drill_slot_mm or (p.drill_mm,))))
            continue
        if not copper or p.pad_type == "connect" or not p.number:
            continue
        if (p.shape in ("custom", "trapezoid") or p.rotation_deg % 90 or p.drill_slot_mm
                or p.shape_offset_mm != (0.0, 0.0)):
            return None
        size = list(p.size_mm) if p.rotation_deg % 180 == 0 else list(reversed(p.size_mm))
        if p.number == ep_number:
            land.append((size, list(p.position_mm)))
            continue
        pads.append(Pad(number=p.number, position_mm=list(p.position_mm), size_mm=size,
                        shape=p.shape, drill_mm=p.drill_mm))
    if not pads or (has_ep and len(land) != 1):
        return None
    body, pitch = _BODY.search(path.stem), _PITCH.search(path.stem)
    sides = sorted(float(v) for v in body.groups()) if body else None
    name = m.group("family") + (f"-{m.group('ep')}" if has_ep else "") if m else path.stem
    return FootprintExtraction(
        part_number=path.stem, package_family=family or name,
        pin_count=len({p.number for p in pads}),
        body_mm=BodyDimensions(width=sides[0], length=sides[1]) if sides else None,
        pitch_mm=float(pitch.group(1)) if pitch else None, pads=pads, mechanical_holes=holes,
        exposed_pad=ExposedPad(size_mm=land[0][0], position_mm=land[0][1]) if land else None)
