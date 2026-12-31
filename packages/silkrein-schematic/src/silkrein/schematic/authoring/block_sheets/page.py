"""One sheet from its drawn blocks: framed, titled and packed in rows on the smallest paper."""

from __future__ import annotations

import math
import re
import uuid

from silkrein.core.sexpr import escape

from ..sch.rule_bridge import COMPOSED_BY
from .sections import PAPERS

MARGIN, GAP, PAD, HEAD = 15.24, 7.62, 5.08, 7.62  # mm: page, between frames, in a frame, its title
_TITLE_BLOCK = 125, 48  # mm of the lower right corner that stay free; the block is 120 by 44
_XY = re.compile(r"\((at|xy|start|end|mid|center) (-?[\d.]+) (-?[\d.]+)")
_OF_THE_FILE = ("version", "generator", "generator_version", "uuid", "paper", "title_block",
                "sheet_instances")  # fmt: skip


def pack(sizes: list) -> tuple[str, list]:
    """The smallest paper on which the boxes fit in rows, in their order when that works, clear of
    the title block, and where each goes."""
    spots: dict = {}
    for name, w, h in PAPERS:
        for way in ("in order", "tall first", "any row"):
            spots = _rows(sizes, w, way)
            if all(_fits(spots[i], size, w, h) for i, size in enumerate(sizes)):
                return name, [spots[i] for i in range(len(sizes))]
    return "A0", [spots[i] for i in range(len(sizes))]


def _rows(sizes, width, way) -> dict:
    order = range(len(sizes))
    if way != "in order":
        order = sorted(order, key=lambda i: -sizes[i][1])
    rows, spots = [], {}  # a row: [x of the next box, y, height]
    for i in order:
        bw, bh = sizes[i]
        some = rows if way == "any row" else rows[-1:]
        row = next((r for r in some if r[0] + bw <= width - MARGIN), None)
        if row is None:
            rows.append(row := [MARGIN, rows[-1][1] + rows[-1][2] + GAP if rows else MARGIN, 0.0])
        spots[i] = (row[0], row[1])
        row[0], row[2] = row[0] + bw + GAP, max(row[2], bh)
    return spots


def _fits(spot, size, w, h) -> bool:
    right, low = spot[0] + size[0], spot[1] + size[1]
    corner = right > w - _TITLE_BLOCK[0] and low > h - _TITLE_BLOCK[1]
    return right <= w - MARGIN and low <= h - MARGIN and not corner


def box_of(row: dict) -> tuple[float, float]:
    """The size of a drawn block with its frame and title."""
    b = row["ink"]
    wide = max(b[2] - b[0] + 2 * PAD, 1.55 * len(row["block"]) + PAD)
    return math.ceil(wide / 2.54) * 2.54, math.ceil((b[3] - b[1] + 2 * PAD + HEAD) / 2.54) * 2.54


def _items(body: str):
    """The outermost ``(...)`` of a text."""
    depth, start, quoted, k = 0, 0, False, 0
    while k < len(body):
        ch = body[k]
        if quoted:
            if ch == "\\":
                k += 1
            elif ch == '"':
                quoted = False
        elif ch == '"':
            quoted = True
        elif ch == "(":
            if depth == 0:
                start = k
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                yield body[start : k + 1]
        k += 1


def _taken_apart(text: str) -> tuple[dict, list]:
    """``({symbol name: its copy}, [every other item])`` of a sheet file, as text."""
    symbols, rest = {}, []
    for item in _items(text.strip()[len("(kicad_sch") : -1]):
        word = re.match(r"\((\w+)", item)[1]
        if word == "lib_symbols":
            for sym in _items(item[len("(lib_symbols") : -1]):
                symbols[re.match(r'\(symbol\s+"([^"]+)"', sym)[1]] = sym
        elif word not in _OF_THE_FILE:
            rest.append(item)
    return symbols, rest


def _moved(item: str, dx: float, dy: float) -> str:
    def to(m):
        x, y = float(m[2]) + dx, float(m[3]) + dy
        return f"({m[1]} {round(x, 4):g} {round(y, 4):g}"

    return _XY.sub(to, item)


def _frame(k, title, spot, size) -> str:
    (x, y), (w, h) = spot, size
    return (
        f"\n\t(rectangle (start {x:g} {y:g}) (end {x + w:g} {y + h:g})\n\t\t(stroke "
        f'(width 0.1524) (type dash)) (fill (type none)) (uuid "box/{k}"))\n\t(text '
        f'"{escape(title)}" (exclude_from_sim no) (at {x + 1.27:g} {y + 2.54:g} 0)\n'
        f'\t\t(effects (font (size 1.8 1.8) bold) (justify left)) (uuid "head/{k}"))'
    )


def page_text(sheet: dict, rows: list, title: str) -> tuple[str, str]:
    """``(the .kicad_sch of one sheet, its paper)`` from its drawn blocks. ``sheet``: ``file_uuid``,
    ``instance_uuid``, ``root_uuid``, ``project`` and the ``function`` it belongs to. A block alone
    on its sheet keeps its page and has no frame."""
    symbols, items = {}, []
    sizes = [box_of(r) for r in rows]
    if len(rows) == 1:
        paper, spots = re.search(r'\(paper "([^"]+)"\)', rows[0]["text"])[1], [None]
    else:
        paper, spots = pack(sizes)
    for k, (row, spot) in enumerate(zip(rows, spots, strict=True)):
        own, rest = _taken_apart(row["text"])
        body = "\n\t".join(rest)
        for lib, block in own.items():
            name, text = lib, block
            if symbols.get(name, text) != text:  # the same symbol, drawn differently here
                name = f"{lib}_{k}"
                short, new = lib.split(":")[-1], name.split(":")[-1]
                text = text.replace(f'"{lib}"', f'"{name}"', 1)
                text = text.replace(f'(symbol "{short}_', f'(symbol "{new}_')
                body = body.replace(f'(lib_id "{lib}")', f'(lib_id "{name}")')
            symbols[name] = text
        if spot:
            ink = row["ink"]
            by = spot[0] + PAD - ink[0], spot[1] + PAD + HEAD - ink[1]
            body = _moved(body, *(round(v / 1.27) * 1.27 for v in by))
            body += _frame(k, row["block"], spot, sizes[k])
        body = re.sub(r'"#PWR_?(\w+)"', rf'"#PWR{k}\1"', body)
        body = body.replace(f'(label "{sheet["function"]}/', '(label "')  # the sheet's own path
        space = uuid.uuid5(uuid.UUID(sheet["instance_uuid"]), str(k))
        items.append(
            re.sub(
                r'\(uuid "([^"]+)"\)', lambda m, s=space: f'(uuid "{uuid.uuid5(s, m[1])}")', body
            )
        )
    path = f"/{sheet['root_uuid']}/{sheet['instance_uuid']}"
    body = re.sub(r'\(path "/[^"]+"', f'(path "{path}"', "\n\t".join(items))
    body = body.replace('(project "block"', f'(project "{escape(sheet["project"])}"')
    used = set(re.findall(r'\(lib_id "([^"]+)"', body))  # not those of the stand-ins for ports
    symbols = {name: text for name, text in symbols.items() if name in used}
    return (
        f'(kicad_sch\n\t(version 20250114)\n\t(generator "{COMPOSED_BY}")\n'
        f'\t(generator_version "1.0")\n\t(uuid "{sheet["file_uuid"]}")\n\t(paper "{paper}")\n'
        f'\t(title_block (title "{escape(title)}"))\n\t(lib_symbols\n\t'
        + "\n\t".join(symbols.values()) + "\n\t)\n\t" + body + "\n)\n"
    ), paper  # fmt: skip
