"""``height_mm`` and ``area_mm2``: a part's size, as fields that a spec can limit and rank (#595).

Every class has the two, read the same way for each:

* ``height_mm`` is the height above the board. It comes, in this order, from the record's own
  ``height_mm`` (the caller's figure), a datasheet table, or what the listings state: a
  parameter named for the height, or the third of three sizes. Where vendors differ the
  tallest counts. A figure that nobody calls a maximum (a nominal, a typical) can fail a
  limit but not pass it.
* ``area_mm2`` is the nominal outline with its leads, by the rules of ``triage_packages``
  (#583), or the record's own ``area_mm2``. Where the package's name gives no size, it is
  the body that the listing's "Size / Dimension" gives: leads may stick out of it, so it
  can fail a limit but not pass it. (An inductor's class reads that parameter as its
  package, #591, and takes it for the whole outline.) It is not the courtyard, which is larger; the
  courtyards of a whole solution are what ``compare_solutions`` adds up.

Nothing is taken from the look of a name: a package that fixes no size (``Module``), or for
which only a usual body is known (``QFN-16``), has no area here, is marginal under a limit
and ranks last.
"""
from __future__ import annotations

import math
from collections.abc import Collection
from typing import NamedTuple

from silkroute.parts.extraction import electrical_characteristics as EC
from silkroute.parts.footprints.triage_attributes import _height, _raw_rows
from silkroute.parts.footprints.triage_checks import _check_constraint
from silkroute.parts.footprints.triage_directions import SIZE_FIELDS
from silkroute.parts.footprints.triage_model import PartRequirement
from silkroute.parts.footprints.triage_packages import PackageSize, _dims_in, package_size
from silkroute.parts.footprints.triage_units import Quantity, tidy

#: Parameters that state a height, and those that may hold one as the third size of three.
_HEIGHT_NAMES = ("Height - Seated (Max)", "Height (Max)", "Thickness (Max)", "Height",
                 "Size / Dimension", "Supplier Device Package", "Package / Case")


class Size(NamedTuple):
    """One size of a part. ``value`` is ``None`` where it is unknown; ``at_most`` says that
    the source gives it as a maximum; ``note`` says where it is from, or why it is unknown."""

    value: float | None
    source: str                 # "caller", "datasheet", "listing", "package" or "unknown"
    at_most: bool
    note: str
    vendor: str | None = None   # whose listing, where one says so


def _own(candidate: dict, key: str) -> Size | None:
    """The figure the caller put into the record, if any."""
    if candidate.get(key) is None:
        return None
    v = candidate[key]
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 < v < math.inf:
        return Size(None, "unknown", False, f"the record's {key} is no positive number")
    return Size(float(v), "caller", True, f"the record's own {key}")


def _of_tables(source: dict | None) -> Size | None:
    """The height a datasheet table states, as ``triage_datasheet`` chose it."""
    if not source or source.get("source") != "datasheet":
        return None
    read = [q.value for b in source.get("bounds", ())
            if (q := EC.row_quantity(b["value"], b["unit"])).unit == "mm"]
    if not read:
        return None
    kind = "maximum" if source["guaranteed"] else "typical value, no maximum,"
    who = "reviewed" if source.get("reviewed") else "unreviewed extraction"
    return Size(max(read), "datasheet", bool(source["guaranteed"]),
                f"{kind} from the datasheet of {source.get('mpn')} ({who})")


def listed_height(candidate: dict) -> Size:
    """The tallest that the listings give, each vendor by the first parameter that says one."""
    said: dict[str | None, Size] = {}
    for name in _HEIGHT_NAMES:
        for vendor, raw in _raw_rows(candidate, name):
            q = _height(raw, "Height" if name.startswith(("Height", "Thickness")) else name)
            if q is not None and q.value > 0 and vendor not in said:
                most = "(Max)" in name
                said[vendor] = Size(
                    q.value, "listing", most, f"{name}: {raw}" + (f" ({vendor})" if vendor else "")
                    + ("" if most else "; not said to be a maximum"), vendor)
    if not said:
        return Size(None, "unknown", False, "no source gives the height")
    top = max(said.values(), key=lambda s: (s.value, not s.at_most, s.note))
    heights = sorted({s.value for s in said.values()})
    if len(heights) > 1:
        several = ", ".join(f"{v:g}" for v in heights)
        top = top._replace(note=f"{top.note}; the tallest of the {several} mm that the vendors "
                                f"give")
    return top


def height_of(candidate: dict, table: dict | None = None) -> Size:
    """A part's height in mm. ``table`` is the source of its ``height`` field."""
    return _own(candidate, "height_mm") or _of_tables(table) or listed_height(candidate)


def _listed_body(candidate: dict) -> Size | None:
    """The body by the listings' "Size / Dimension", the largest where vendors differ."""
    said = [(tidy(dims[0] * dims[1]), raw, vendor)
            for vendor, raw in _raw_rows(candidate, "Size / Dimension") if (dims := _dims_in(raw))]
    if not said:
        return None
    area, raw, vendor = max(said, key=lambda s: (s[0], s[1], str(s[2])))
    return Size(area, "listing", False, f"the body, {raw}" + (f" ({vendor})" if vendor else "")
                + "; leads may stick out of it", vendor)


def outline_of(candidate: dict, package: object) -> Size:
    """A part's outline area in mm², leads included. ``package`` is its package's text."""
    own = _own(candidate, "area_mm2")
    if own is not None:
        return own
    size: PackageSize = package_size(package)
    if size.source not in ("table", "string") and (body := _listed_body(candidate)):
        return body
    if size.area is None:
        return Size(None, "unknown", False, "no package is given" if not package else
                    f"the package {package} does not say its size")
    if size.source == "typical":
        return Size(None, "unknown", False,
                    f"{package} gives a number of leads and no size; a usual body for it takes "
                    f"{size.area:g} mm²")
    how = "the size in" if size.source == "string" else "the usual outline of"
    return Size(size.area, "package", True, f"{how} {package}; leads included, courtyard not")


def add_sizes(req: PartRequirement, entry: dict, asked: Collection[str]) -> None:
    """Add the size fields that are ``asked`` for to one triage entry, and judge the
    constraints on them."""
    fields, sources = entry["fields"], entry["field_sources"]
    found = {}
    if "height_mm" in asked:
        found["height_mm"] = height_of(entry["candidate"], sources.get("height"))
    if "area_mm2" in asked:
        found["area_mm2"] = outline_of(
            entry["candidate"], fields.get("package_raw") or fields.get("package"))
    if not found:
        return
    for name, size in found.items():
        if size.value is not None:
            fields[name] = Quantity(tidy(size.value), SIZE_FIELDS[name])
        sources[name] = {"source": size.source, "at_most": size.at_most, "note": size.note}
    for con, chk in zip(req.constraints, entry["evaluation"].checks, strict=False):
        if con.field not in found:
            continue
        size, judged = found[con.field], _check_constraint(con, fields)
        chk.status, chk.actual = judged.status, judged.actual
        if chk.status == "meets" and not size.at_most:
            chk.status = "marginal"
        chk.note = "; ".join(t for t in (judged.note if size.value is not None else "",
                                         size.note) if t)
    entry["evaluation"].rejudge()


__all__ = ["Size", "add_sizes", "height_of", "listed_height", "outline_of"]
