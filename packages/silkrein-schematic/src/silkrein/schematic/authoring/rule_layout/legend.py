"""What the author of a circuit says about it, on the sheet (owner, 2026-12-29).

"Annotations are helpful to express what flipping each digital IO would do - consider adding a look
up table" and "add notes - otherwise the viewer is asked why the circuit exists". The layout never
makes up such a text. It draws those of the spec:

- a net with a ``purpose`` and ``show_purpose`` has its line in the table "Signals";
- an ``annotations`` entry without a place on the page stands beside the parts it is ``about``, and
  under the drawing when it names none or there is no room beside them.
"""

from __future__ import annotations

import re
import textwrap

from .grid import G, drawn_width
from .split_nets import real

TITLE = "Signals"
_WIDTH = 80  # characters of a line
_GAP = 6 * G
_BY_PIN = re.compile(r"Net-\((.+?)-(.+)\)$")  # the name KiCad gives a net without one
_LINE = 2.1  # millimetres from line to line, as in `Drawing.note_box`


def remarks_of(d, spec):
    """``([(text, parts)], [text])``: the notes that go beside parts, and those on the whole
    circuit."""
    beside, under = [], []
    for a in spec.get("annotations") or ():
        if a.get("at_mm") is not None or a.get("style", "note") != "note":
            continue  # it has its place on the page, or a frame: `document.remarks`
        about = {str(r) for r in a.get("about") or ()}
        refs = [r for r in d.parts if d.parts[r].ref in about]
        if refs:
            beside.append((str(a["text"]), refs))
        else:
            under.append(str(a["text"]))
    return beside, under


def placed_here(annotation):
    """Is this annotation of the spec one that the layout finds a place for?"""
    return annotation.at_mm is None and annotation.style == "note"


def signals(spec):
    """``[(name, purpose)]`` of the nets whose purpose the spec wants to be seen. A net without a
    name of its own goes by the pin it is called after: the sheet shows that one."""
    out = {_BY_PIN.sub(r"\1 \2", real(n["name"])): " ".join(str(n["purpose"]).split())
           for n in spec["nets"] if n.get("show_purpose") and n.get("purpose")}  # fmt: skip
    return list(out.items())


def legend(d, spec, texts):
    """Write the ``texts`` on the whole circuit and the table of the signals under the drawing,
    from its left edge."""
    x, _y, _x1, y = d.extent()
    y += 4 * G
    for text in texts:
        lines = _wrapped(text)
        d.note("\n".join(lines), (x, y + len(lines) * _LINE / 2))
        y += len(lines) * _LINE + 2 * G
    rows = [(name, _wrapped(what)) for name, what in signals(spec)]
    if not rows:
        return
    d.note(TITLE, (x, y + _LINE / 2))
    y += _LINE + G
    # a line of the one column for each line of the other: they stay level
    names = [t for name, what in rows for t in (name, *[" "] * (len(what) - 1))]
    column = x + max(map(drawn_width, names)) + _GAP
    for at, lines in ((x, names), (column, [t for _name, what in rows for t in what])):
        d.note("\n".join(lines), (at, y + len(lines) * _LINE / 2))


def _wrapped(text):
    return [t for part in text.split("\n") for t in textwrap.wrap(part, _WIDTH) or [" "]]
