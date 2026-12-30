"""A place for the notes of the spec that name none (#1006): under the parts they are about, else
under the whole drawing, and never on something drawn or on one another. Where the page ends before
that, it is the nearest free place on the page."""
from __future__ import annotations

from dataclasses import replace

from ..sch.text_layout import CHAR_WIDTH_RATIO, wrapped
from .serialize_frame import _PAGE_MARGIN_MM, _TITLE_BLOCK_H_MM, _TITLE_BLOCK_W_MM

_GAP = 2.54  # between a note and what stands above it
_LINE = 1.65  # line pitch of KiCad's font, as a multiple of its size
_NOWHERE = (20.0, 20.0)  # on a sheet with nothing on it
_WIDTH = 80  # characters of a line, on a page that has room for them
_STEP = 5.08  # from one place looked at to the next


def _size(note) -> tuple[float, float]:
    """Width and height of a note as KiCad draws it."""
    if note.style != "note":
        return float(note.size_mm[0]), float(note.size_mm[1])
    lines = note.text.split("\n")
    size = (max(map(len, lines)) * note.font_size_mm * CHAR_WIDTH_RATIO,
            len(lines) * note.font_size_mm * _LINE)
    return size[::-1] if note.rotation_deg % 180 == 90 else size


def in_lines(note, page):
    """A plain note without a place, its lines broken so that they fit the page ``(w, h)``."""
    if note.at_mm is not None or note.style != "note":
        return note
    room = page[note.rotation_deg % 180 == 90] - 2 * _PAGE_MARGIN_MM
    most = max(1, min(_WIDTH, int(room / (note.font_size_mm * CHAR_WIDTH_RATIO))))
    return replace(note, text="\n".join(wrapped(note.text, most)))


def off_page(note, at, page) -> bool:
    """Does a part of the note, not only its ``at``, lie outside the page?"""
    x0, y0, x1, y1 = _box(note, at)
    return x0 < 0 or y0 < 0 or x1 > page[0] or y1 > page[1]


def _hits(a, b) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _box(note, at) -> tuple[float, float, float, float]:
    """The box of a note at its ``at``: the middle of a plain text, the corner of a framed one."""
    w, h = _size(note)
    x, y = at if note.style != "note" else (at[0] - w / 2, at[1] - h / 2)
    return x, y, x + w, y + h


def places(annotations, bodies, drawn, placed: dict, page) -> dict[int, tuple[float, float]]:
    """``{index: at}`` for each annotation without an ``at_mm``. ``bodies``: ``[(reference, box)]``,
    one for each unit of a part; ``drawn``: the boxes of all there is on the sheet; ``placed``:
    ``{index: at}`` of the annotations that have their place; ``page``: ``(width, height)``."""
    title = (page[0] - _TITLE_BLOCK_W_MM, page[1] - _TITLE_BLOCK_H_MM, *page)
    taken = [title, *drawn, *(_box(annotations[i], at) for i, at in placed.items())]
    out = {}
    for i, note in enumerate(annotations):
        if i in placed:
            continue
        about = [b for r, b in bodies if r in note.about]
        w, h = _size(note)
        x, y = _NOWHERE
        if over := about or taken[1:]:
            x, y = min(b[0] for b in over), max(b[3] for b in over) + _GAP
        right, low = page[0] - _PAGE_MARGIN_MM - w, page[1] - _PAGE_MARGIN_MM - h
        x = max(min(x, right), 0.0)
        start = x, y
        while hit := [b for b in taken if _hits((x, y, x + w, y + h), b)]:
            y = max(b[3] for b in hit) + _GAP  # always further down, so it comes to an end
        if y > low:
            x, y = _nearest(start, (w, h), taken, (right, low)) or (x, y)
        taken.append((x, y, x + w, y + h))
        out[i] = (x + w / 2, y + h / 2) if note.style == "note" else (x, y)
    return out


def _nearest(start, size, taken, last) -> tuple[float, float] | None:
    """The free place on the page nearest to ``start``: ``last`` is the one furthest right and
    down."""
    (w, h), (right, low) = size, last
    spots = [(_PAGE_MARGIN_MM + i * _STEP, _PAGE_MARGIN_MM + j * _STEP)
             for i in range(int((right - _PAGE_MARGIN_MM) / _STEP) + 1)
             for j in range(int((low - _PAGE_MARGIN_MM) / _STEP) + 1)]
    spots.sort(key=lambda p: (abs(p[0] - start[0]) + abs(p[1] - start[1]), p))
    return next(((x, y) for x, y in spots
                 if not any(_hits((x, y, x + w, y + h), b) for b in taken)), None)
