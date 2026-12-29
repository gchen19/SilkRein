"""The note a sheet gets beside a part whose BOOT, COMP or SS pin needs attention (#743).

Two texts per finding: the words, in free space as near to the part as there is any, and
a hidden ``${ERC_WARNING ...}`` with the same words, which KiCad's ERC reports. The marker
draws nothing, so without its twin the sheet would not show what ERC means.

Written after layout, on the emitted file. A sheet without a finding is not touched.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from pathlib import Path

from silkrein.core import sexpr
from silkrein.core.authoring.sch.support_pins import erc_marker, marked_texts

from .cluster_placer import _title_block_rect
from .obstacle_pool import Kind
from .obstacle_pool_parser_build import build_pool_from_sch
from .uuids import deterministic_uuid

Box = tuple[float, float, float, float]

_FONT_MM = 1.27
_GRID_MM = 2.54
_CLEAR_MM = 1.0
_PAGE_MARGIN_MM = 12.7
_A4 = (0.0, 0.0, 297.0, 210.0)

_NOTE = re.compile(
    r'\t\(text "(?P<text>(?:[^"\\]|\\.)*)"\n\t\t\(at [^\n]*\)\n\t\t\(effects [^\n]*\)\n'
    r'\t\t\(uuid "[^"]+"\)\n\t\)\n')


def note_text(finding: dict) -> str:
    """One line. A brace would end the ERC message early."""
    pin = f"{finding['ref']} pin {finding['pin']}"
    name = f" ({finding['name']})" if finding["name"] not in ("", finding["pin"]) else ""
    return re.sub(r"[{}\n]", "", f"CHECK {pin}{name}: {finding['reason']}")


def _block(text: str, at: tuple[float, float], *, hidden: bool) -> str:
    return (f'\t(text "{sexpr.escape(text)}"\n'
            f"\t\t(at {at[0]:.4f} {at[1]:.4f} 0)\n"
            f"\t\t(effects (font (size {_FONT_MM} {_FONT_MM})) (justify left bottom)"
            f"{' (hide yes)' if hidden else ''})\n"
            f'\t\t(uuid "{deterministic_uuid(f"support-pin/{hidden}/{text}")}")\n'
            "\t)\n")


def _without_notes(sheet: str) -> str:
    ours = marked_texts(sexpr.unescape(m["text"]) for m in _NOTE.finditer(sheet))
    return _NOTE.sub(lambda m: "" if sexpr.unescape(m["text"]) in ours else m[0],
                     sheet) if ours else sheet


def _apart(a: Box, b: Box) -> bool:
    return a[2] <= b[0] or a[0] >= b[2] or a[3] <= b[1] or a[1] >= b[3]


def _gap(a: Box, b: Box) -> float:
    dx = max(a[0] - b[2], b[0] - a[2], 0.0)
    dy = max(a[1] - b[3], b[1] - a[3], 0.0)
    return dx + dy


def _across_frame(box: Box, frame: Box) -> bool:
    inside = (box[0] >= frame[0] and box[1] >= frame[1]
              and box[2] <= frame[2] and box[3] <= frame[3])
    return not inside and not _apart(box, frame)


def _free_spot(size: tuple[float, float], near: Box, page: Box, ink: Sequence[Box],
               frames: Sequence[Box]) -> tuple[float, float] | None:
    """The free place for a ``size`` text closest to ``near``: its bottom left corner."""
    w, h = size
    x0, y0, x1, y1 = page
    columns = range(int((x1 - x0 - w) / _GRID_MM) + 1)
    rows = range(int((y1 - y0 - h) / _GRID_MM) + 1)
    boxes = [(x0 + i * _GRID_MM, y0 + j * _GRID_MM, x0 + i * _GRID_MM + w, y0 + j * _GRID_MM + h)
             for j in rows for i in columns]
    title = _title_block_rect((0.0, 0.0), (x1 + _PAGE_MARGIN_MM, y1 + _PAGE_MARGIN_MM))
    for box in sorted(boxes, key=lambda b: (_gap(b, near), b[1], b[0])):
        wide = (box[0] - _CLEAR_MM, box[1] - _CLEAR_MM, box[2] + _CLEAR_MM, box[3] + _CLEAR_MM)
        if (_apart(wide, title) and all(_apart(wide, i) for i in ink)
                and not any(_across_frame(wide, f) for f in frames)):
            return box[0], box[3]
    return None


def _around(boxes: Sequence[Box]) -> Box:
    return (min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes))


def _references(tree: list) -> dict[str, str]:
    """``{symbol uuid: reference}``; the pool names a body by its library symbol."""
    out = {}
    for node in sexpr.find_all(tree, "symbol"):
        ref = next((p[2] for p in sexpr.find_all(node, "property") if p[1] == "Reference"), "")
        out[str(sexpr.value_of(node, "uuid"))] = str(ref)
    return out


def _noted(path: Path, sheet: str, findings: Sequence[dict]) -> tuple[str, set[str]]:
    """``sheet`` with a note for each finding on a part it shows, and those parts."""
    from .boundary_score_sheet import sheet_rect_from_sch
    tree = sexpr.loads(sheet)
    pool = build_pool_from_sch(tree=tree)
    refs = _references(tree)
    bodies: dict[str, list[Box]] = {}
    for o in pool.iter_kind(Kind.BODY):
        bodies.setdefault(refs.get(o.uuid, ""), []).append(o.bbox)
    page = sheet_rect_from_sch(path) or _A4
    page = (page[0] + _PAGE_MARGIN_MM, page[1] + _PAGE_MARGIN_MM,
            page[2] - _PAGE_MARGIN_MM, page[3] - _PAGE_MARGIN_MM)
    frames = [o.bbox for o in pool.iter_kind(Kind.SUBSYSTEM_REGION)]
    ink = [o.bbox for o in pool.iter_obstacles() if o.kind is not Kind.SUBSYSTEM_REGION]
    out, shown = "", set()
    for f in findings:
        if f["ref"] not in bodies:
            continue
        shown.add(f["ref"])
        text, near = note_text(f), _around(bodies[f["ref"]])
        size = (len(text) * _FONT_MM * 0.85, _FONT_MM * 1.5)
        at = _free_spot(size, near, page, ink, frames)
        if at is None:                      # a full page: ERC still says it, at the part
            out += _block(text, (near[0], near[3]), hidden=True)
            continue
        ink.append((at[0], at[1] - size[1], at[0] + size[0], at[1]))
        out += _block(text, at, hidden=False) + _block(erc_marker(text), at, hidden=True)
    if not out:
        return sheet, shown
    head, mark, tail = sheet.rpartition("\t(sheet_instances")
    if not mark:
        head, mark, tail = sheet.rpartition(")")
    return head + out + mark + tail, shown


def write_support_pin_notes(sheet_paths: Iterable[Path | str], findings: Sequence[dict]
                            ) -> list[dict]:
    """Bring the notes of ``sheet_paths`` in line with ``findings``; the findings noted.

    Our earlier notes go, whatever they said. The sheet's reuse record follows, or the
    next build would take the note for an edit."""
    from .sheet_reuse import follow_edit, sheet_sha
    left = list(findings)
    for path in map(Path, sheet_paths):
        before = path.read_text(encoding="utf-8")
        after, shown = _noted(path, _without_notes(before), left)
        left = [f for f in left if f["ref"] not in shown]       # one note, not one per unit
        if after != before:
            sha = sheet_sha(path)
            path.write_text(after, encoding="utf-8")
            follow_edit(path, sha)
    return [f for f in findings if f not in left]


__all__ = ["note_text", "write_support_pin_notes"]
