"""#597 — the comparison as CSV, one line per part and row.

A spreadsheet runs a cell that starts with ``=``, ``+``, ``-`` or ``@`` as a formula, and
the texts here come from distributors and datasheets. Such a cell gets an apostrophe in
front, which a spreadsheet takes for "this is text"; a plain number keeps its sign.
"""
from __future__ import annotations

import csv
import io
import re

HEADER = ("part", "status", "group", "row", "asked", "value", "number", "unit", "state",
          "verdict", "kind", "conditions", "source", "page", "reviewed", "same_row", "notes")
_RISKY = ("=", "+", "-", "@", "\t", "\r", "\n")
_NUMBER = re.compile(r"-?\d+(?:\.\d+)?(?:e[+-]?\d+)?")
_FULL = str.maketrans({"\uff1d": "=", "\uff0b": "+", "\uff0d": "-", "\uff20": "@"})


def safe(value: object) -> str:
    """``value`` as a cell no spreadsheet runs."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    text = str(value)
    start = text.translate(_FULL).lstrip(" \u00a0\ufeff\u200b")
    return "'" + text if start.startswith(_RISKY) and not _NUMBER.fullmatch(text) else text


def render_csv(model: dict) -> str:
    out = io.StringIO()
    write = csv.writer(out, lineterminator="\r\n").writerow
    write(HEADER)
    for i, part in enumerate(model["candidates"]):
        for text, note in (("rank", part["rank"] or "not ranked"),
                           ("why not first", " ".join(part["why"])),
                           ("what would change it", " ".join(part["change"]))):
            write(map(safe, (part["mpn"], part["status"], "Order", text, "", note or "",
                             *[""] * (len(HEADER) - 6))))
        for row in model["rows"]:
            c = row["cells"][i]
            write(map(safe, (
                part["mpn"], part["status"], row["group"], row["label"], row.get("asked"),
                c["text"], c.get("number"), c.get("unit"), c["state"], c.get("status"),
                c.get("kind"), c.get("at"), c.get("from"), c.get("page"), c.get("reviewed"),
                c.get("row"), "; ".join(c["notes"]))))
    return "\ufeff" + out.getvalue()        # else Excel reads µ and Ω as something else


__all__ = ["HEADER", "render_csv", "safe"]
