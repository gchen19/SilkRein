"""Put dual-row footprint pads in the KiCad frame (SR-3184).

The footprint generator and the phase 10b bench groundtruth both use KiCad's
frame: origin at the body center, +X right, +Y down, seen from the top. A
dual-row package (DIP, SOIC, SOP, TSSOP, DFN) has its two pad rows on -X and
+X, pin 1 at the top of the -X row, numbering down that row and back up the +X
row (counter-clockwise from the top).

The extraction model does not always return that. Before SR-3184 the prompt
itself asked for "X along the length", which puts the rows on ±Y, and a model
that reads +Y as up returns the part mirrored (SN74LVC245 came back that way).
Every pad was right except for its frame, so the bench scored LM358 and SN7400
at 54-57 % geometry for a mistake the generator would then build into the
footprint.

:func:`normalize_extraction_dict` picks the one rotation or mirror of the
square that puts such a package in the KiCad frame and applies it to the pad
and exposed-pad positions. Pad sizes are not rotated with them: the saved
LM358 extraction had its positions in the wrong frame but its sizes already
in the KiCad one, so a size taken from the model's frame cannot be trusted.
Instead every non-square pad of such a package gets its long side along X,
across the rows, which is how a gull-wing, DFN or oval DIP land lies. Pads whose
positions were right already keep their sizes when those leave room between the
lands of a row (#576): 20 stock DFN, SO and SMD-DIP footprints have lands that
are wider than long, and were turned.

The exposed pad of a DFN/SON or SOIC-EP has no such fixed rule (SR-3201): it
usually runs down the body length (Y), but a DFN-8 3x2 mm or a WDFN-8 8x6 mm
has a thermal pad wider than long, correctly, so "long side along Y" would
turn roughly 20 of the ~250 dual-row EP footprints in KiCad 10's library
wrong. What the pads do say is which frame the model gave its sizes in, since
their right orientation is known. So the exposed pad gets the turn its pads
needed. When most non-square pads had to be
turned, the model's sizes are in the other frame and the exposed pad's size is
swapped too; when the pads were already long along X, its size is kept. With
no non-square pad to read (round DIP lands), the size turns with the
positions, i.e. when the transform swaps the axes. A square exposed pad is
never changed.

Geometry alone cannot tell a rotated DIP-6 from a SOT-23-6, whose rows the
bench keeps on ±Y, so only an extraction whose ``package_family`` names a
dual-row family (DIP, SO/SOIC/SOP and their variants, SON/DFN) is touched.
Anything else, or anything that is not plainly DIP-numbered (a 2xN header
numbered across the rows, a SOT, a QFP, a BGA), is not turned.

A QFP, QFN, SOT-23 or SC-70 is only checked for its handedness (#576): seen from
the top its leads count counter-clockwise, so a set that counts clockwise is the
mirror image a +Y-up reading gives. It cannot be soldered whichever way it is
turned, so it is mirrored back. Its rotation is left alone.
"""
from __future__ import annotations

import re
from collections.abc import Callable
from itertools import pairwise
from typing import Any

from silkrein.parts.package_family import family_classes

#: Positions closer than this (mm) count as the same row.
ROW_TOL_MM = 0.05

#: Closest two neighbouring lands of a real footprint come (mm).
MIN_LAND_GAP_MM = 0.15

#: Leading letters of a ``package_family`` that name a dual-row family: DIP and
#: PDIP/CDIP, SO/SOIC/SOP and SSOP/TSSOP/MSOP/VSSOP/HTSSOP, SON and DFN with their
#: W/V/T/U prefixes. SOT, SC-70, TO, QFN, QFP and BGA do not match.
_DUAL_ROW_SUFFIXES = ("DIP", "SOIC", "SOP", "SON", "DFN")
#: The same families under other vendors' names (LFCSP, X2SON, uMAX). An LFCSP may
#: have four sides; :func:`find_kicad_transform` finds no two rows in it then.
_DUAL_ROW_CLASSES = frozenset({"dfn", "msop"})
#: Families whose leads count counter-clockwise around the body.
_COUNTER_CLOCKWISE_CLASSES = frozenset({"qfp", "qfn", "lcc", "sot23", "sc70", "sot5x3"})

_Xform = Callable[[float, float], tuple[float, float]]

# The eight symmetries of the square, identity first, each with a label for
# the note.
_XFORMS: tuple[tuple[str, _Xform], ...] = (
    ("identity", lambda x, y: (x, y)),
    ("mirrored in X", lambda x, y: (-x, y)),
    ("mirrored in Y", lambda x, y: (x, -y)),
    ("rotated 180 degrees", lambda x, y: (-x, -y)),
    ("axes swapped (transposed)", lambda x, y: (y, x)),
    ("rotated 90 degrees", lambda x, y: (-y, x)),
    ("rotated 270 degrees", lambda x, y: (y, -x)),
    ("axes swapped and mirrored", lambda x, y: (-y, -x)),
)


def is_dual_row_family(family: str | None) -> bool:
    """True when ``family`` (e.g. ``"TSSOP-20"``) names a dual-row package."""
    if not family:
        return False
    m = re.match(r"[A-Z]+", family.strip().upper())
    if m is None:
        return False
    token = m.group(0)
    return (token == "SO" or token.endswith(_DUAL_ROW_SUFFIXES)
            or bool(family_classes(family) & _DUAL_ROW_CLASSES))


def _positions(pads: list[dict]) -> dict[int, tuple[float, float]] | None:
    """``{pin number: (x, y)}`` when the pads are exactly 1..N."""
    out: dict[int, tuple[float, float]] = {}
    for pad in pads:
        try:
            num = int(str(pad["number"]).strip())
        except (KeyError, TypeError, ValueError):
            return None
        pos = pad.get("position_mm")
        if num in out or not pos or len(pos) != 2:
            return None
        out[num] = (float(pos[0]), float(pos[1]))
    return out if set(out) == set(range(1, len(out) + 1)) else None


def _numbered(pads: list[dict]) -> dict[int, tuple[float, float]] | None:
    """:func:`_positions` when N is even and at least 4."""
    out = _positions(pads)
    return out if out and len(out) >= 4 and len(out) % 2 == 0 else None


def counts_clockwise(pads: list[dict]) -> bool:
    """Whether pads 1..N run clockwise around their centre, seen from the top."""
    pos = _positions(pads)
    if not pos or len(pos) < 3:
        return False
    points = [pos[i] for i in sorted(pos)]
    cx = sum(x for x, _ in points) / len(points)
    cy = sum(y for _, y in points) / len(points)
    around = [(x - cx, y - cy) for x, y in points]
    # +Y is down, so a positive shoelace sum is clockwise to the eye
    return sum(a[0] * b[1] - b[0] * a[1]
               for a, b in zip(around, around[1:] + around[:1], strict=True)) > ROW_TOL_MM


def _is_kicad_dual_row(pos: dict[int, tuple[float, float]]) -> bool:
    """Pins 1..N/2 down the -X column, N/2+1..N up the +X column."""
    n = len(pos)
    half = n // 2
    left = [pos[i] for i in range(1, half + 1)]
    right = [pos[i] for i in range(half + 1, n + 1)]
    x_left, x_right = left[0][0], right[0][0]
    if not x_left < 0 < x_right:
        return False
    if any(abs(x - x_left) > ROW_TOL_MM for x, _ in left):
        return False
    if any(abs(x - x_right) > ROW_TOL_MM for x, _ in right):
        return False
    down = all(b[1] > a[1] for a, b in pairwise(left))
    up = all(b[1] < a[1] for a, b in pairwise(right))
    return down and up and left[0][1] < 0


def find_kicad_transform(pads: list[dict]) -> tuple[str, _Xform] | None:
    """The transform that puts a DIP-numbered dual-row package in the KiCad
    frame, or ``None`` when the pads are not such a package."""
    pos = _numbered(pads)
    if pos is None:
        return None
    for name, fn in _XFORMS:
        moved = {k: fn(x, y) for k, (x, y) in pos.items()}
        if _is_kicad_dual_row(moved):
            return name, fn
    return None


def _move(item: dict, fn: _Xform) -> dict:
    out = dict(item)
    x, y = fn(*map(float, item["position_mm"]))
    out["position_mm"] = [round(x, 4) + 0.0, round(y, 4) + 0.0]
    return out


def _move_features(extraction: dict[str, Any], fn: _Xform) -> dict[str, Any]:
    """Keepouts and holes, moved with the pads they were drawn around."""
    out: dict[str, Any] = {}
    if keepouts := extraction.get("keepouts"):
        out["keepouts"] = [
            {**k, "polygon_mm": [[round(v, 4) + 0.0 for v in fn(*map(float, corner))]
                                 for corner in k["polygon_mm"]]} for k in keepouts]
    if holes := extraction.get("mechanical_holes"):
        out["mechanical_holes"] = [_move(h, fn) for h in holes]
        if _swaps_axes(fn):
            for hole in out["mechanical_holes"]:
                hole["drill_mm"] = hole["drill_mm"][::-1]
                if hole.get("pad_size_mm"):
                    hole["pad_size_mm"] = hole["pad_size_mm"][::-1]
    return out


def _long_side_along_x(item: dict) -> dict:
    size = item.get("size_mm")
    if not size or len(size) != 2 or size[0] >= size[1]:
        return item
    return {**item, "size_mm": [size[1], size[0]]}


def _sizes_fit_as_given(pads: list[dict]) -> bool:
    """Whether surface-mount pads long along Y still clear their neighbours.

    A size in the wrong frame makes the lands of a row touch. When they do not,
    the drawing means it: a DFN-8 6x5 mm has lands wider than long."""
    if any(p.get("drill_mm") for p in pads):
        return False
    ys = sorted({round(float(p["position_mm"][1]), 3) for p in pads})
    pitch = min((b - a for a, b in pairwise(ys)), default=0.0)
    return all(p["size_mm"][1] <= pitch - MIN_LAND_GAP_MM + 1e-6 for p in pads
               if p.get("size_mm") and len(p["size_mm"]) == 2)


def _swaps_axes(fn: _Xform) -> bool:
    return fn(1.0, 0.0)[1] != 0.0


def _ep_size_turned(pads: list[dict], fn: _Xform) -> bool:
    """Whether the exposed pad's size must be swapped along with its pads.

    The non-square pads vote: one that is long along Y had its size given in
    the frame the transform leaves, one long along X was already in KiCad's.
    A tie (or no non-square pad) falls back to the transform itself.
    """
    turned = kept = 0
    for pad in pads:
        size = pad.get("size_mm")
        if not size or len(size) != 2 or size[0] == size[1]:
            continue
        if size[0] < size[1]:
            turned += 1
        else:
            kept += 1
    if turned != kept:
        return turned > kept
    return _swaps_axes(fn)


def _turn_exposed_pad(ep: dict, pads: list[dict], fn: _Xform) -> dict:
    turned = {k: [v[1], v[0]] for k in ("size_mm", "mask_opening_mm")
              if (v := ep.get(k)) and len(v) == 2 and v[0] != v[1]}
    return {**ep, **turned} if turned and _ep_size_turned(pads, fn) else ep


def _mirrored_back(extraction: dict[str, Any], family: str | None,
                   pads: list[dict]) -> tuple[dict[str, Any], str | None]:
    """A quad or SOT package whose leads count the wrong way round, mirrored."""
    if not (family_classes(family) & _COUNTER_CLOCKWISE_CLASSES and counts_clockwise(pads)):
        return extraction, None
    name, fn = "mirrored in Y", _XFORMS[2][1]
    out = {**extraction, "pads": [_move(p, fn) for p in pads], **_move_features(extraction, fn)}
    ep = extraction.get("exposed_pad")
    if ep and ep.get("position_mm"):
        out["exposed_pad"] = _move(ep, fn)
    note = (f"pads {name}: they counted clockwise seen from the top, which is the "
            "part's mirror image")
    prior = extraction.get("notes")
    out["notes"] = f"{prior} | {note}" if prior else note
    return out, note


def normalize_extraction_dict(extraction: dict[str, Any]) -> tuple[dict[str, Any], str | None]:
    """Return ``(extraction in the KiCad frame, note)``.

    ``note`` says what was changed, or is ``None`` when the extraction was
    already in the KiCad frame or is of a family this module does not know.
    """
    family, pads = extraction.get("package_family"), extraction.get("pads") or []
    if not is_dual_row_family(family):
        return _mirrored_back(extraction, family, pads)
    found = find_kicad_transform(pads)
    if found is None:
        return extraction, None
    name, fn = found
    moved = [_move(p, fn) for p in pads]
    if name != "identity" or not _sizes_fit_as_given(pads):
        moved = [_long_side_along_x(p) for p in moved]
    changes = []
    if name != "identity":
        changes.append(f"pads {name} into the KiCad frame (rows on +/-X, pin 1 "
                       "top left, +Y down)")
    if any(a.get("size_mm") != b.get("size_mm") for a, b in zip(pads, moved, strict=True)):
        changes.append("pad sizes turned so the long side runs along X")
    ep = extraction.get("exposed_pad")
    new_ep = ep
    if ep:
        if ep.get("position_mm") and name != "identity":
            new_ep = _move(ep, fn)
        new_ep = _turn_exposed_pad(new_ep, pads, fn)
        if new_ep.get("size_mm") != ep.get("size_mm"):
            changes.append("exposed pad size turned with its pads to "
                           f"{new_ep['size_mm'][0]:g} x {new_ep['size_mm'][1]:g} mm "
                           "(X x Y)")
    if not changes:
        return extraction, None
    out = dict(extraction)
    out["pads"] = moved
    if name != "identity":
        out.update(_move_features(extraction, fn))
    if new_ep is not ep:
        out["exposed_pad"] = new_ep
    note = "; ".join(changes)
    prior = extraction.get("notes")
    out["notes"] = f"{prior} | {note}" if prior else note
    return out, note


def normalize_extraction(parsed: Any) -> Any:
    """:func:`normalize_extraction_dict` for a pydantic ``FootprintExtraction``."""
    data = parsed.model_dump()
    fixed, note = normalize_extraction_dict(data)
    if note is None:
        return parsed
    return type(parsed).model_validate(fixed)


__all__ = ["ROW_TOL_MM", "counts_clockwise", "find_kicad_transform", "is_dual_row_family",
           "normalize_extraction", "normalize_extraction_dict"]
