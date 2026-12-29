"""A sheet's text up to the end of ``lib_symbols``, parsed once per distinct text (#910).

The passes over the written sheet score one variant of it after another: 120 per
promotion on a 16-part sheet, two lenses each, one promotion per trial build of the lane
search. A variant moves labels and glyphs; the symbols embedded before them are the same
bytes every time, and parsing those and walking their graphics was half of each score.

:func:`read` keeps the last few heads whole. A sheet whose text starts with one, to the
byte, is that head's parsed nodes and tables plus a parse of what follows, which is what
parsing all of it gives. Everything a head holds is shared between reads: read-only, as
``obstacle_pool_from_geometry._parse_lib``'s tables are.
"""
from __future__ import annotations

from collections import OrderedDict
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from silkrein.core import sexpr
from silkrein.parts.authoring.symbol_lib import lib_symbols_body_style

from .obstacle_pool_parser_libsym import (
    _lib_symbol_body_bbox_local,
    _lib_symbol_body_ink_local,
    _lib_symbol_pins,
    _lib_symbol_unit_geometry,
)

#: Heads kept, least recently used dropped. A search alternates between a sheet's few
#: paper sizes and symbol sets; a hierarchy has one head per sheet.
MAX_HEADS = 8


@dataclass(frozen=True)
class LibTables:
    """What ``build_pool_from_sch`` reads off a ``lib_symbols`` block."""
    body_bboxes: dict
    body_ink: dict
    pins: dict
    unit_bodies: dict
    unit_pins: dict


def lib_tables(lib_symbols: list | None) -> LibTables:
    # SR-1785: only the body style an instance draws (style 1 unless it says so).
    block = lib_symbols_body_style(lib_symbols)
    # The per-unit tables (op-amp gate + V± supply unit) are empty for a single-unit sheet.
    return LibTables(_lib_symbol_body_bbox_local(block), _lib_symbol_body_ink_local(block),
                     _lib_symbol_pins(block), *_lib_symbol_unit_geometry(block))


_HEADS: OrderedDict[str, tuple[list, LibTables]] = OrderedDict()


def _head_end(text: str) -> int | None:
    """Where the root's first ``(lib_symbols …)`` ends in ``text``; None without one."""
    depth, inside = 0, False
    for m in sexpr._TOKEN.finditer(text):
        token = m.group(1)
        if token == "(":
            depth += 1
            if depth == 2 and text.startswith("lib_symbols", m.end()):
                inside = not text[m.end() + 11:m.end() + 12].strip(" \t\r\n()")
        elif token == ")":
            depth -= 1
            if depth == 1 and inside:
                return m.end()
            if depth < 1:
                return None
    return None


def _known_head(text: str) -> str | None:
    head = next((h for h in reversed(_HEADS) if text.startswith(h)), None)
    if head is not None:
        _HEADS.move_to_end(head)
        return head
    end = _head_end(text)
    if end is None:
        return None
    head = text[:end]
    nodes = sexpr._fast_loads(head + ")")
    _HEADS[head] = (nodes, lib_tables(sexpr.first(nodes, "lib_symbols")))
    if len(_HEADS) > MAX_HEADS:
        _HEADS.popitem(last=False)
    return head


def read(path: Path | str) -> tuple[list, LibTables]:
    """``(sexpr.load(path), its lib tables)``. The nodes up to ``lib_symbols`` are shared
    with other reads; the root list and the rest are the caller's own."""
    text = Path(path).read_text()
    with suppress(Exception):      # not text the fast parser takes: ``sexpr.load`` says so
        head = _known_head(text)
        if head is not None:
            nodes, tables = _HEADS[head]
            # The rest of the sheet, its closing parenthesis included, under a stand-in.
            return [*nodes, *sexpr._fast_loads("(rest " + text[len(head):])[1:]], tables
    tree = sexpr.load(path)
    return tree, lib_tables(sexpr.first(tree, "lib_symbols"))
