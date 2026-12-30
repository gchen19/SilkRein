"""A place for the notes of the spec that name none (#1006): under the parts they are about, else
under the whole drawing, and never on something drawn or on one another."""
from __future__ import annotations

from ..sch.text_layout import CHAR_WIDTH_RATIO

_GAP = 2.54  # between a note and what stands above it
_LINE = 1.65  # line pitch of KiCad's font, as a multiple of its size
_NOWHERE = (20.0, 20.0)  # on a sheet with nothing on it


def _size(note) -> tuple[float, float]:
    """Width and height of a note as KiCad draws it."""
    if note.style != "note":
        return float(note.size_mm[0]), float(note.size_mm[1])
    lines = note.text.split("\n")
    size = (max(map(len, lines)) * note.font_size_mm * CHAR_WIDTH_RATIO,
            len(lines) * note.font_size_mm * _LINE)
    return size[::-1] if note.rotation_deg % 180 == 90 else size


def _hits(a, b) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _box(note, at) -> tuple[float, float, float, float]:
    """The box of a note at its ``at``: the middle of a plain text, the corner of a framed one."""
    w, h = _size(note)
    x, y = at if note.style != "note" else (at[0] - w / 2, at[1] - h / 2)
    return x, y, x + w, y + h


def places(annotations, bodies, drawn, placed: dict) -> dict[int, tuple[float, float]]:
    """``{index: at}`` for each annotation without an ``at_mm``. ``bodies``: ``[(reference, box)]``,
    one for each unit of a part; ``drawn``: the boxes of all there is on the sheet; ``placed``:
    ``{index: at}`` of the annotations that have their place."""
    taken = [*drawn, *(_box(annotations[i], at) for i, at in placed.items())]
    out = {}
    for i, note in enumerate(annotations):
        if i in placed:
            continue
        about = [b for r, b in bodies if r in note.about]
        w, h = _size(note)
        x, y = _NOWHERE
        if over := about or taken:
            x, y = min(b[0] for b in over), max(b[3] for b in over) + _GAP
        while hit := [b for b in taken if _hits((x, y, x + w, y + h), b)]:
            y = max(b[3] for b in hit) + _GAP  # always further down, so it comes to an end
        taken.append((x, y, x + w, y + h))
        out[i] = (x + w / 2, y + h / 2) if note.style == "note" else (x, y)
    return out
