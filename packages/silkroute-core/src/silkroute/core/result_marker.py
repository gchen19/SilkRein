"""The marker a tool result carries when its lists were cut (#165, #208).

A tool with ``max_rows`` returns the first rows of each long list and says so
in ``truncated``: a dict at the top of the result that maps the path of each
cut list to the number of rows it held before the cut. The server writes the
marker (``silkroute.server.result_detail``, and the report tools of the
layout package); anything that counts rows of a result somebody else produced
reads it here, so the length of a cut list is never taken for the count. The
requirements trace is the first reader (``record_trace_check``'s ``.len()``).

A marker path is written ``a.b[0].c``; a trace field is ``a.b.0.c``. They name
the same place, and :func:`cut_total` takes the second form.
"""
from __future__ import annotations

import re
from typing import Any

#: the key of the marker in a tool result
TRUNCATED = "truncated"
#: the block of a kicad-cli report that holds each list's total before the cut
COUNTS = "counts"

_INDEX = re.compile(r"\[(\d+)\]")
_MISSING = object()
_WHOLE = "call the tool with max_rows=0 and record that result"


class MarkerError(ValueError):
    """The result says a list was cut and the count before the cut cannot be
    read from it."""


def as_field(marker_path: str) -> str:
    """A marker path (``a.b[0].c``) as a dotted field path (``a.b.0.c``)."""
    return _INDEX.sub(r".\1", str(marker_path))


def _at(result: Any, field: str) -> Any:
    """``result`` at a dotted field path, or ``_MISSING``."""
    cur = result
    for seg in field.split(".") if field else ():
        if isinstance(cur, dict) and seg in cur:
            cur = cur[seg]
        elif isinstance(cur, list) and seg.isdigit() and int(seg) < len(cur):
            cur = cur[int(seg)]
        else:
            return _MISSING
    return cur


def _reported_total(result: Any, field: str) -> int | None:
    """The ``counts.<list>.total`` beside a list of a DRC / ERC report."""
    parent, _, key = field.rpartition(".")
    counts = _at(result, f"{parent}.{COUNTS}.{key}.total" if parent
                 else f"{COUNTS}.{key}.total")
    return counts if isinstance(counts, int) and not isinstance(counts, bool) else None


def cut_total(result: Any, field: str) -> int | None:
    """The number of rows the list at ``field`` held before the result was cut.

    ``None`` when the result does not say the list was cut: it carries no
    marker, or the marker names other lists. Then the rows in the result are
    all of them.

    Raises :class:`MarkerError` when the list was cut, or may have been, and
    the total cannot be read: the marker's number is not a count of at least
    the rows present, it disagrees with the report's own ``counts``, the thing
    cut is text (the marker counts lines), or a marker key that names no place
    in the result ends in this list's name.
    """
    marked = result.get(TRUNCATED) if isinstance(result, dict) else None
    if not isinstance(marked, dict) or not marked or not field:
        return None
    rows = _at(result, field)
    named = [key for key in marked if as_field(key) == field]
    if not named:
        name = field.rpartition(".")[2]
        loose = sorted(str(key) for key in marked
                       if _at(result, as_field(key)) is _MISSING
                       and as_field(key).rpartition(".")[2] == name)
        if loose and isinstance(rows, (list, str)):
            msg = (f"{field} may have been cut: the result's {TRUNCATED} block names "
                   f"{loose}, which is not a path into the result; {_WHOLE}")
            raise MarkerError(msg)
        return None
    total = marked[named[0]]
    if not isinstance(rows, list):
        msg = (f"{field} was cut and is {type(rows).__name__}, not a list: the "
               f"{TRUNCATED} block's {total!r} does not count what len() counts; {_WHOLE}")
        raise MarkerError(msg)
    if not isinstance(total, int) or isinstance(total, bool) or total < len(rows):
        msg = (f"{field} was cut to {len(rows)} rows and the {TRUNCATED} block's "
               f"{total!r} is not a count of them; {_WHOLE}")
        raise MarkerError(msg)
    reported = _reported_total(result, field)
    if reported is not None and reported != total:
        msg = (f"{field} was cut and its totals disagree: {TRUNCATED} says {total}, "
               f"{COUNTS} says {reported}; {_WHOLE}")
        raise MarkerError(msg)
    return total
