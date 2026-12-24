"""Do two listings mean the same package body? The footprint axis of ``find_alternates`` (#694).

Equal names do not settle it: ``SOIC-8`` is sold 3.9 and 5.3 mm wide, and a
``DFN-8`` in many sizes. :func:`compare_packages` takes every package text a
listing publishes, because a distributor often states the body in only one of
them (``8-SOIC`` beside ``8-SOIC (0.154", 3.90mm Width)``), and answers ``same``
only when the name fixes one body or both listings state the same one.
"""
from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from silkrein.parts.footprints.triage_packages import (
    _PACKAGE_OUTLINE,
    _WIDTH_RE,
    _dims_in,
    _lead_spans,
    _near,
    _usual_width,
    contradicts_name,
    normalize_package,
    package_text,
    packages_agree,
)

#: Two stated body widths this close (mm) are one width, rounded differently.
_WIDTH_TOLERANCE = 0.2
#: The same for the sides of a leadless body.
_SIDE_TOLERANCE = 0.05 + 1e-6

# Names with a number of their own fix the body: an outline code (SOT-669, TO-252-3,
# DO-214AC, SOD-123, SC-88) or a chip's size code.
_ONE_BODY_RE = re.compile(r"^((SOT|SC|SOD|TO|DO)-?\d|SM[ABC]$|\d{4,5}$)")
# 5, 6 and 8 leads are the 1.6 mm body only. With 3 it is TO-236's 1.3 mm or that one.
_SOT23_ONE_WIDTH_RE = re.compile(r"^SOT-23-[568]$")
# "TSOT-23-5", "SOT-23-5 Thin", "SOT-23-THIN"
_THIN_SOT_RE = re.compile(r"\bTSOT|\bSOT-?23(-\d+)?[ -]THIN\b", re.IGNORECASE)
# '8-DIP (0.300", 7.62mm)': the distance between the rows
_DIP_ROWS_RE = re.compile(r'"\s*,\s*(\d+(?:\.\d+)?)\s*mm\s*\)', re.IGNORECASE)
_DIP_RE = re.compile(r"^DIP-(\d+)$")
_DIP_USUAL_ROWS_MM, _DIP_ONE_WIDTH_PINS = 7.62, 20     # MS-001; above, 15.24 is as common


def _width_from_dims(name: str, dims: tuple[float, float],
                     spans: dict[float, float]) -> float | None:
    """The body width meant by a size: the outline with leads, or the body alone."""
    row = _PACKAGE_OUTLINE.get(name)
    if row and _near(dims, row):
        return _usual_width(name)
    for widths in ({w: w for w in spans}, spans):
        for body, side in widths.items():
            if any(abs(d - side) <= 0.15 for d in dims):
                return body
    return None


def _leaded_widths(name: str, texts: list[str], spans: dict[float, float]) -> list[float]:
    """Every body width the texts state for a leaded name with several bodies."""
    found = [float(m[1]) for t in texts if (m := _WIDTH_RE.search(t))]
    found += [w for t in texts if (dims := _dims_in(t))
              and (w := _width_from_dims(name, dims, spans)) is not None]
    if not found and any(re.search(r"\bTO-236", t) and "SC-59" not in t for t in texts):
        found = [1.3]
    if not found and _SOT23_ONE_WIDTH_RE.match(name):
        found = [1.6]
    return found


def _dip_rows(name: str, texts: list[str]) -> list[float]:
    found = [float(m[1]) for t in texts if (m := _DIP_ROWS_RE.search(t))]
    if not found and int(_DIP_RE.match(name)[1]) <= _DIP_ONE_WIDTH_PINS:
        found = [_DIP_USUAL_ROWS_MM]
    return found


def _same_sides(a: tuple[float, float], b: tuple[float, float]) -> bool:
    return all(abs(x - y) <= _SIDE_TOLERANCE
               for x, y in zip(sorted(a), sorted(b), strict=True))


def _body(value: float | tuple[float, float]) -> str:
    return (" x ".join(f"{v:g}" for v in value) if isinstance(value, tuple)
            else f"{value:g}") + " mm"


def _verdict(status: str, basis: str, reason: str = "") -> dict:
    return {"status": status, "basis": basis, **({"reason": reason} if reason else {})}


def _compare_stated(name: str, what: str, original: list, candidate: list,
                    same: Callable[[Any, Any], bool]) -> dict:
    """Verdict from the bodies each side states. A listing that states two, as a
    merged one can, decides only where all of them give the same answer."""
    missing = [who for who, found in (("original", original), ("candidate", candidate))
               if not found]
    if missing:
        return _verdict("unknown", "package_name",
                        f"{name} is sold with more than one body and no {what} is "
                        f"stated for the {' or the '.join(missing)}")
    answers = {same(a, b) for a in original for b in candidate}
    if answers == {True}:
        return _verdict("same", "package_dims")
    said = " vs ".join(" or ".join(dict.fromkeys(_body(x) for x in found))
                       for found in (original, candidate))
    return _verdict("unknown" if True in answers else "different", "package_dims",
                    f"{what} {said}")


def _same_width(a: float, b: float) -> bool:
    return abs(a - b) <= _WIDTH_TOLERANCE


def _compare_leaded(name: str, original: list[str], candidate: list[str],
                    spans: dict[float, float]) -> dict:
    """SOIC, SSOP, MSOP and SOT-23: the body width decides, and a thin SOT-23
    (TSOT) is a package of its own."""
    if name.startswith("SOT-23"):
        thin = [any(_THIN_SOT_RE.search(t) for t in texts) for texts in (original, candidate)]
        if thin[0] != thin[1]:
            which = "original" if thin[0] else "candidate"
            return _verdict("different", "package_name",
                            f"only the {which} is the thin (TSOT) body")
    widths = [_leaded_widths(name, texts, spans) for texts in (original, candidate)]
    for texts, found, others in ((original, *widths), (candidate, *widths[::-1])):
        # "SOIC-16 Wide" gives no width, but it is not the usual one
        if (not found and others and contradicts_name(package_text(texts))
                and all(_same_width(w, _usual_width(name)) for w in others)):
            return _verdict("different", "package_name",
                            f"{package_text(texts)} is not the usual "
                            f"{_body(_usual_width(name))} wide body")
    return _compare_stated(name, "body width", *widths, _same_width)


def compare_packages(original: list[str], candidate: list[str]) -> dict:
    """``{"status": same|different|unknown, "basis", "reason"}`` for two listings'
    package texts, each list with the preferred text first and not empty.

    ``unknown`` when the name is used for several bodies and a side states none."""
    name = normalize_package(original[0])
    if name != normalize_package(candidate[0]):
        return _verdict("different", "package_name")
    spans = _lead_spans(name)
    if spans:
        out = _compare_leaded(name, original, candidate, spans)
    elif _DIP_RE.match(name):
        out = _compare_stated(name, "row spacing", _dip_rows(name, original),
                              _dip_rows(name, candidate), _same_width)
    elif name in _PACKAGE_OUTLINE:
        out = _verdict("same", "package_name")
    else:
        sizes = [[d for t in texts if (d := _dims_in(t))] for texts in (original, candidate)]
        if _ONE_BODY_RE.match(name) and not all(sizes):
            out = _verdict("same", "package_name")
        else:
            out = _compare_stated(name, "body size", *sizes, _same_sides)
    if out["status"] == "same" and not packages_agree(
            *(package_text(texts) for texts in (original, candidate))):
        return _verdict("different", "package_dims", "the stated outlines differ in size")
    return out


__all__ = ["compare_packages"]
