"""What a sheet carries besides the drawing: its identity, page, title block, remarks, fields."""

from __future__ import annotations

import copy
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import Any

from silkrein.schematic.authoring.sch.boundary_score import SHEET_DIMS_MM
from silkrein.schematic.authoring.sch_gd.serialize_emit import _spec_annotation_lines
from silkrein.schematic.authoring.sch_gd.serialize_frame import (
    _PAGE_MARGIN_MM,
    _TITLE_BLOCK_H_MM,
    _TITLE_BLOCK_W_MM,
    _paper_for_content,
)

from .grid import point, snap
from .legend import placed_here
from .sheet import Drawing


@dataclass(frozen=True)
class Document:
    """``sheet_uuid`` and ``project`` tie the symbols to the project file. ``paper`` is a page
    size or ``auto``, the smallest that holds the drawing. ``fields`` are hidden properties,
    ``{ref: {name: value}}``."""

    sheet_uuid: str
    project: str = ""
    paper: str = "auto"
    metadata: Any = None  # the ProjectMetadata of the title block
    annotations: tuple = ()  # the remarks of the spec, at their own place on the page
    fields: Mapping[str, Mapping[str, str]] = field(default_factory=dict)


def ink_boxes(d):
    """Boxes of everything drawn, texts included."""
    boxes = [d.extent()]
    for r in d.parts:
        texts = (r, d.parts[r].value)
        boxes += [d.text_box(s, *c) for s, c in zip(texts, d.captions(r), strict=True)]
        boxes += [(*q.at, *q.at) for q in d.pins(r)]
    boxes += [d.label_box(*lab) for lab in d.labels]
    boxes += [b for p in d.powers for b in d.glyph_boxes(*p)]
    return boxes


def shifted(d: Drawing, dx: float, dy: float) -> Drawing:
    """A copy of the drawing, moved as a whole."""

    def to(p):
        return point((p[0] + dx, p[1] + dy))

    out = copy.copy(d)
    out.parts = {r: replace(p, at_mm=to(p.at_mm)) for r, p in d.parts.items()}
    out.wires = [(n, to(a), to(b)) for n, a, b in d.wires]
    out.labels = [(n, to(at), side) for n, at, side in d.labels]
    out.powers = [(n, to(at), rot) for n, at, rot in d.powers]
    out.text = {r: tuple((*to(c), c[2]) for c in caps) for r, caps in d.text.items()}
    out.notes = [(t, to(at)) for t, at in d.notes]
    out.regions = [(t, (*to(b[:2]), *to(b[2:]))) for t, b in d.regions]
    out.buses = [(ms, tuple(to(p) for p in pts), to(at), s) for ms, pts, at, s in d.buses]
    out.bus_entries = [(to(at), way) for at, way in d.bus_entries]
    out.ends = tuple(to(p) for p in d.ends)
    return out


def on_page(d: Drawing, paper: str = "auto") -> tuple[Drawing, str]:
    """The drawing in the middle of its page and clear of the title block, and the page size."""
    boxes = ink_boxes(d)
    x0, y0 = min(b[0] for b in boxes), min(b[1] for b in boxes)
    w, h = max(b[2] for b in boxes) - x0, max(b[3] for b in boxes) - y0
    if paper == "auto":
        paper = _paper_for_content((w, h))
    page_w, page_h = SHEET_DIMS_MM.get(paper, SHEET_DIMS_MM["A4"])
    x = max(_PAGE_MARGIN_MM, (page_w - w) / 2)
    y = max(_PAGE_MARGIN_MM, (page_h - h) / 2)
    title_x, title_y = page_w - _TITLE_BLOCK_W_MM, page_h - _TITLE_BLOCK_H_MM
    if x + w > title_x and y + h > title_y:
        if title_y - h >= _PAGE_MARGIN_MM:
            y = title_y - h
        elif title_x - w >= _PAGE_MARGIN_MM:
            x = title_x - w
    return shifted(d, snap(x - x0), snap(y - y0)), paper


def remarks(d: Drawing, doc: Document, paper: str) -> list[str]:
    """The spec's own ``annotations``, moved off what is drawn. Those without a place on the page
    are notes of the drawing already (:mod:`.legend`)."""
    return _spec_annotation_lines(
        [a for a in doc.annotations if not placed_here(a)],
        d.parts, d.cat, paper,
        title_bboxes=[*ink_boxes(d)[1:], *(d.note_box(t, at) for t, at in d.notes)],
        wires=[(a, b) for _net, a, b in d.wires],
    )
