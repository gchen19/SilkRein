"""The top page of a composed project: a box for each sheet with the titles of its blocks below, and
where the supplies come from.

:func:`wired_root` joins the boxes by wires; :func:`named_root` writes the name of its net at every
pin instead, for a project whose wires would be a tangle.
"""

from __future__ import annotations

import re
import textwrap
from pathlib import Path

from silkrein.core.sexpr import escape

from ..sch.emit import emit_global_label, emit_wire_segment
from ..sch.hierarchy import _build_root_sch, _emit_root_caption, _emit_root_sheet_block
from ..sch.root_layout import PAPER_SIZES_MM, ROOT_MARGIN, ROW_GAP, box_size_for, order_sub_sheets
from ..sch.rule_bridge import COMPOSED_BY
from ..sch.uuids import deterministic_uuid
from .page import pack
from .wiring import natural

_LETTER = 1.15  # width of one letter, mm, measured generously
_STUB = 2.54


def _grid(v):
    return round(v / 2.54 + 0.499) * 2.54


def _file_name_below(text: str, filename: str, y: float) -> str:
    """The box with its file name below it; the root writer puts it on the edge."""
    return re.sub(rf'("Sheetfile" "{re.escape(filename)}"\s*\(at \S+) \S+', rf"\1 {y:.4f}", text)


def _map_lines(power, at, project) -> list[str]:
    """The power map as comments of the page, a little room below its headline."""
    return [
        _emit_root_caption(
            t.replace("   ", " \u00a0 "), (at[0], at[1] + 2.54 * (k + 1 + (k > 0) * 0.5)),
            project_name=project, sheet_name="power map", line=k,
        )
        for k, t in enumerate(power)
    ]  # fmt: skip


def _title(project: str) -> str:
    return f'\t(title_block\n\t\t(title "{escape(project)}")\n\t)\n'


def _titles(sub: dict) -> list[str]:
    return [f"- {b}" for b in sub["blocks"] if b] or [f"{sub['part_count']} parts"]


def _said(sub: dict, width: float) -> list[str]:
    """The titles of the blocks of a sheet, broken to the width of its box."""
    wide = max(12, int(width / _LETTER))
    return [line for t in _titles(sub) for line in textwrap.wrap(t, wide, subsequent_indent="   ")]


# --- joined by names
def named_root(path: Path, sheets: list, *, root_uuid: str, project: str, power=()) -> dict:
    """Write the root with the inputs of each sheet left and the rest right, and at every pin the
    name of its net as a global label, which is also what gives the net its plain name. Returns
    ``{"paper", "pages": {sheet: its page}}``."""
    boxes = [_named_box(sub) for sub in order_sub_sheets(sheets)]
    sizes = [
        (b["left"] + b["w"] + b["right"], b["h"] + 12.7 + 2.54 * len(b["said"])) for b in boxes
    ]
    if power:
        sizes.append((max(map(len, power)) * _LETTER, 2.54 * len(power) + 5.08))
    paper, spots = pack(sizes)
    lines = _map_lines(power, [_grid(v) for v in spots[-1]], project)
    for page, (box, spot) in enumerate(zip(boxes, spots, strict=False), 2):
        at = _grid(spot[0]) + box["left"], _grid(spot[1]) + 5.08
        lines += _named_sheet(box, at, page, root_uuid, project)
    path.write_text(
        f'(kicad_sch\n\t(version 20250114)\n\t(generator "{COMPOSED_BY}")\n'
        f'\t(generator_version "1.0")\n\t(uuid "{root_uuid}")\n\t(paper "{paper}")\n'
        f"{_title(project)}\t(lib_symbols)\n"
        + "\n".join(lines)
        + '\n\t(sheet_instances\n\t\t(path "/"\n'
        '\t\t\t(page "1")\n\t\t)\n\t)\n\t(embedded_fonts no)\n)\n',
        encoding="utf-8",
    )
    return {"paper": paper, "pages": {b["sub"]["name"]: k for k, b in enumerate(boxes, 2)}}


def _named_box(sub: dict) -> dict:
    """The size of the box of a sheet, and the room its names need on both sides of it."""
    pins = sorted(sub["pins"], key=lambda p: natural(p[0]))
    sides = [p for p in pins if p[1] == "input"], [p for p in pins if p[1] != "input"]
    text = [max((len(n) for n, _s in side), default=0) * _LETTER for side in sides]
    left, right = (_grid(t + _STUB + 5) if t else 0.0 for t in text)
    w = _grid(max(38.1, sum(text) + 10, len(sub["name"]) * 1.3))
    said = _titles(sub)
    return {
        "sub": sub, "sides": sides, "left": left, "w": w, "said": said,
        "right": max(right, _grid(max(map(len, said)) * _LETTER) - w),
        "h": max(2.54 * (max(map(len, sides)) + 2), 15.24),
    }  # fmt: skip


def _named_sheet(box, at, page, root_uuid, project) -> list[str]:
    sub, (x, y), lines, placed = box["sub"], at, [], []
    ways = ("left", x, -1), ("right", x + box["w"], 1)
    for pins, (side, px, way) in zip(box["sides"], ways, strict=True):
        for k, (net, shape) in enumerate(pins, 1):
            pin, end = (px, y + 2.54 * k), (px + way * _STUB, y + 2.54 * k)
            key = f"{project}/{sub['name']}/{net}"
            placed.append((net, shape, side, pin))
            lines.append(emit_wire_segment(pin, end, deterministic_uuid(f"rootstub/{key}")))
            lines.append(emit_global_label(
                net, end, deterministic_uuid(f"rootname/{key}"),
                rotation_deg=0 if way > 0 else 180, justify="left" if way > 0 else "right",
            ))  # fmt: skip
    low = y + box["h"]
    block = _emit_root_sheet_block(
        sub["name"], sub["filename"], at=at, size=(box["w"], box["h"]), pins=placed, page=page,
        instance_uuid=sub["instance_uuid"], project_name=project, root_uuid=root_uuid,
    )  # fmt: skip
    lines.append(_file_name_below(block, sub["filename"], low + 1.27))
    for k, t in enumerate(box["said"]):
        spot = x, low + 5.08 + 2.54 * k
        lines.append(
            _emit_root_caption(t, spot, project_name=project, sheet_name=sub["name"], line=k)
        )
    return lines


# --- joined by wires
def wired_root(path: Path, sheets: list, *, root_uuid: str, project: str, power=()) -> dict:
    """The wired root of the hierarchy writer, with the titles of the blocks below each box in place
    of its list of parts and nets (the owner, 2026-12-26: the drawing says the nets already)."""
    boxes = []

    def dress(layout) -> list[str]:
        boxes[:] = layout["boxes"]
        for b in boxes:
            (x, y), low = b["at"], b["box_h"] + 5.08
            b["caption"] = _said(b, b["box_w"])
            b["caption_at"] = [(x, round(y + low + 2.54 * k, 4)) for k in range(len(b["caption"]))]
        layout["paper"] = _paper(boxes, power)
        return _map_lines(power, _map_at(boxes), project) if power and boxes else []

    lines = max(len(_said(s, box_size_for(s)[0])) for s in sheets)
    got = _build_root_sch(
        path, root_uuid=root_uuid, project_name=project, sub_sheets=sheets, dress=dress,
        row_gap=max(ROW_GAP, 10.16 + 2.54 * lines),
    )  # fmt: skip
    text = path.read_text(encoding="utf-8")
    for b in boxes:
        text = _file_name_below(text, b["filename"], b["at"][1] + b["box_h"] + 1.27)
    text = re.sub(r'(\(paper "[^"]*"\)\n)', lambda m: m[1] + _title(project), text, count=1)
    text = re.sub(r'(\(generator) "[^"]*"', rf'\1 "{COMPOSED_BY}"', text, count=1)
    path.write_text(text, encoding="utf-8")
    return got


def _map_at(boxes: list) -> tuple:
    return min(b["at"][0] for b in boxes), max(b["caption_at"][-1][1] for b in boxes) + 7.62


def _paper(boxes: list, power=()) -> str:
    """The smallest paper that holds the boxes and what stands below them. Only the title block in
    the corner is kept free, not the whole strip beside it: a long list on the left may stand
    there."""
    ends = []
    for b in boxes:
        wide = max(b["box_w"], *(_LETTER * len(t) for t in b["caption"]))
        ends.append((b["at"][0] + wide, b["caption_at"][-1][1] + 2.54))
    if power:
        x, y = _map_at(boxes)
        ends.append((x + _LETTER * max(map(len, power)), y + 2.54 * (len(power) + 1.5)))
    for name, w, h in PAPER_SIZES_MM:
        if all(x <= w - ROOT_MARGIN and y <= h - 15 and (x < w - 125 or y < h - 48)
               for x, y in ends):  # fmt: skip
            return name
    return PAPER_SIZES_MM[-1][0]
