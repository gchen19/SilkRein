"""Read a part's pin table out of the vendor PDF's text (stdlib only; run
under ``python -I``).

Two table styles, the two the proof of concept needs:

* ``ti``: TI's "Pin Functions" table, one row per pin, the package's pin
  column first: ``1   1,11   PGND   G   Power ground ...``. A ``THERMAL PAD``
  row is the exposed pad (no number in the package column).
* ``adi``: ADI / Linear's "PIN FUNCTIONS" prose, one entry per name:
  ``BIAS (Pin 1):``, ``GND1 (6, 7):``, ``SW (Exposed Pad Pins 21, 22):``.

The result is ``[{"name", "numbers": [...], "type", "exposed_pad"}]``. It is
read from text, so it is cross-checked against the figure and the fixture by
the caller, never trusted alone.

    python -I pin_table.py <pdf> <ti|adi> <first page> <last page> [column]
"""
from __future__ import annotations

import json
import re
import subprocess
import sys


def _text(pdf: str, first: int, last: int) -> str:
    return subprocess.run(["pdftotext", "-layout", "-f", str(first), "-l", str(last), pdf, "-"],
                          check=True, capture_output=True, text=True).stdout


def ti_table(pdf: str, first: int, last: int, column: int = 0) -> list[dict]:
    """Rows of a TI pin table. ``column`` picks the package column (0 = first)."""
    text = _text(pdf, first, last)
    start = text.find("Pin Functions")
    body = text[start:]
    rows = []
    row = re.compile(r"^\s*(\d+(?:,\s*\d+)*)\s+(\d+(?:,\s*\d+)*)\s+([A-Z][A-Z0-9_/]*)\s+([GPAIO])\b",
                     re.MULTILINE)
    for m in row.finditer(body):
        cols = [m.group(1), m.group(2)]
        nums = [n.strip() for n in cols[column].split(",")]
        rows.append({"name": m.group(3), "numbers": nums, "type": m.group(4),
                     "exposed_pad": False})
    # the thermal pad row: "THERMAL ... <vqfn n> AGND G" (its package cell is the words)
    m = re.search(r"^\s*THERMAL\b[^\n]*\n(?:[^\n]*\n)??\s*(\d+)\s+([A-Z][A-Z0-9_]*)\s+([GPA])\b",
                  body, re.MULTILINE)
    if m and column == 0:
        rows.append({"name": m.group(2), "numbers": ["EP"], "type": m.group(3),
                     "exposed_pad": True})
    # a pin the first package lacks ("—  3  NC  —") is not a pin of that package
    return rows


def adi_table(pdf: str, first: int, last: int) -> list[dict]:
    """Entries of an ADI / Linear "PIN FUNCTIONS" section."""
    text = _text(pdf, first, last)
    start = text.find("PIN FUNCTIONS")
    stop = text.find("BLOCK DIAGRAM", start)
    body = text[start:stop if stop > 0 else None]
    seen: dict[str, dict] = {}
    for m in re.finditer(r"(?<![A-Za-z0-9])([A-Z][A-Z0-9/]*(?:/[A-Z]+)?)\s+\(([^)]*)\):", body):
        name, inner = m.group(1), m.group(2)
        inner_l = inner.replace("Exposed Pad", "").replace("Pins", "").replace("Pin", "")
        nums = []
        for tok in re.split(r"[,\s]+", inner_l.strip()):
            if re.fullmatch(r"\d+", tok):
                nums.append(tok)
            elif tok:
                break  # "Pin 17, LT8640 Only": stop at the first word
        if not nums:
            continue
        entry = seen.setdefault(name, {"name": name, "numbers": [], "type": "",
                                       "exposed_pad": "Exposed Pad" in inner})
        for n in nums:
            if n not in entry["numbers"]:
                entry["numbers"].append(n)
    return list(seen.values())


if __name__ == "__main__":
    pdf, style, first, last = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
    col = int(sys.argv[5]) if len(sys.argv) > 5 else 0
    rows = ti_table(pdf, first, last, col) if style == "ti" else adi_table(pdf, first, last)
    print(json.dumps(rows, indent=1))
