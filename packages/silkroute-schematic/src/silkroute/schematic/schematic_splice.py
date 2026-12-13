"""Text splicing for a ``.kicad_sch`` the tools did not write (SR-2583).

``schematic_edit`` (move / rotate / mirror) parses a sheet, mutates the tree and
re-serializes ALL of it — fine for a sheet the emitter wrote, whose bytes are
ours. On a hand-drawn (brownfield) sheet that rewrites every line KiCad wrote:
the numbers lose their trailing zeros, the indentation changes, and the user's
next ``git diff`` is the whole file.

This module is the other way to edit: the parsed tree is used only to REASON
(pins, nets, geometry — ``schematic_edit_model``), and the file changes by
splicing text. Each top-level item is located as a byte span; an edit deletes
whole spans and inserts freshly serialized items. Every byte outside those spans
is the user's and stays put, so an untouched symbol, wire or label is
byte-identical after any edit, and "add then remove" returns the original file.
"""
from __future__ import annotations

import itertools
import re
from dataclasses import dataclass, field

from silkroute.core import sexpr
from silkroute.core.sexpr import tag_of

from .schematic_edit_model import Sheet, child, children
from .schematic_edit_verify import dumps_kicad

# Same token classes as ``sexpr._TOKEN``: a paren, a quoted string, a bare atom.
_TOKEN = re.compile(r'([()])|"(?:[^"\\]|\\.)*"|[^\s()"]+')
_TAIL_TAGS = ("sheet_instances", "embedded_fonts")


@dataclass(frozen=True)
class Span:
    tag: str
    start: int          # offset of the opening paren
    end: int            # one past the closing paren


def child_spans(text: str, start: int = 0, end: int | None = None) -> list[Span]:
    """Spans of the LIST children of the node that opens at ``start`` (the file's
    root by default). Quoted strings are skipped whole, so a paren inside a
    property value never counts."""
    end = len(text) if end is None else end
    out: list[Span] = []
    depth, open_at, tag = 0, -1, None
    for m in _TOKEN.finditer(text, start, end):
        tok = m.group(1)
        if tok == "(":
            depth += 1
            if depth == 2:
                open_at, tag = m.start(), None
        elif tok == ")":
            if depth == 2:
                out.append(Span(tag or "", open_at, m.end()))
            depth -= 1
            if depth == 0:
                break
        elif depth == 2 and tag is None:
            tag = m.group(0)
    return out


def line_extent(text: str, start: int, end: int) -> tuple[int, int]:
    """Widen ``[start, end)`` to whole lines when nothing else shares them, so
    deleting an item leaves no blank line and re-inserting it restores the bytes."""
    s = start
    while s > 0 and text[s - 1] in " \t":
        s -= 1
    if s > 0 and text[s - 1] != "\n":
        s = start
    e = end
    while e < len(text) and text[e] in " \t\r":
        e += 1
    if e < len(text) and text[e] == "\n":
        e += 1
    else:
        e = end
    return s, e


def node_text(node: list, depth: int = 1) -> str:
    """One item in KiCad's layout, indented ``depth`` tabs, newline-terminated."""
    pad = "\t" * depth
    return "".join(pad + ln + "\n" for ln in dumps_kicad(node).splitlines())


class SpliceError(ValueError):
    """The file is not shaped the way the splicer needs (never a user error)."""


@dataclass
class Doc:
    """A sheet's text, its parsed tree, and the span of every top-level item."""
    text: str
    tree: list = field(default_factory=list)
    sheet: Sheet | None = None
    _span: dict = field(default_factory=dict)        # id(top-level node) -> Span
    _edits: list = field(default_factory=list)       # (start, end, replacement)
    _gone: set = field(default_factory=set)

    @classmethod
    def parse(cls, text: str) -> Doc:
        doc = cls(text=text, tree=sexpr.loads(text))
        nodes = [c for c in doc.tree if isinstance(c, list)]
        spans = child_spans(text)
        if len(nodes) != len(spans) or any(
                tag_of(n) != s.tag for n, s in zip(nodes, spans, strict=False)):
            msg = (f"span scan found {len(spans)} top-level items, the parser "
                   f"{len(nodes)}; refusing to splice a file the two read differently")
            raise SpliceError(msg)
        doc._span = {id(n): s for n, s in zip(nodes, spans, strict=True)}
        doc.sheet = Sheet.from_tree(doc.tree)
        return doc

    # --- reading ---------------------------------------------------------------
    @property
    def version(self) -> int:
        v = child(self.tree, "version")
        try:
            return int(v[1]) if v is not None else 0
        except (TypeError, ValueError):
            return 0

    @property
    def newline(self) -> str:
        """The file's own line ending (a Windows checkout keeps its CRLF)."""
        return "\r\n" if "\r\n" in self.text else "\n"

    def span_of(self, node: list) -> Span:
        return self._span[id(node)]

    def sheet_blocks(self) -> list[list]:
        """The hierarchical ``(sheet …)`` symbols drawn on this sheet."""
        return children(self.tree, "sheet")

    # --- editing ---------------------------------------------------------------
    def remove(self, node: list) -> bool:
        """Delete one existing top-level item; False when it was already going."""
        if id(node) in self._gone:
            return False
        self._gone.add(id(node))
        sp = self.span_of(node)
        s, e = line_extent(self.text, sp.start, sp.end)
        self._edits.append((s, e, ""))
        return True

    def _tail_offset(self) -> int:
        """Where new top-level items go: before ``sheet_instances`` /
        ``embedded_fonts`` (KiCad's own section order), else before the root's
        closing paren."""
        for c in self.tree:
            if isinstance(c, list) and tag_of(c) in _TAIL_TAGS:
                sp = self.span_of(c)
                return line_extent(self.text, sp.start, sp.end)[0]
        close = self.text.rstrip().rfind(")")
        if close < 0:
            msg = "no closing paren on the root node"
            raise SpliceError(msg)
        return line_extent(self.text, close, close + 1)[0]

    def insert(self, nodes: list[list]) -> None:
        """Append new top-level items (serialized now, in KiCad's layout)."""
        if not nodes:
            return
        at = self._tail_offset()
        body = "".join(node_text(n, 1) for n in nodes)
        if at > 0 and self.text[at - 1] != "\n":
            body = "\n" + body
        body = body.replace("\n", self.newline)
        self._edits.append((at, at, body))

    def lib_span(self) -> Span:
        ls = child(self.tree, "lib_symbols")
        if ls is None:
            msg = "the sheet has no (lib_symbols) section"
            raise SpliceError(msg)
        return self.span_of(ls)

    def insert_lib_symbol(self, block: list) -> None:
        """Add one ``(symbol "Lib:Name" …)`` entry at the end of ``lib_symbols``."""
        sp = self.lib_span()
        close = sp.end - 1
        body = node_text(block, 2).replace("\n", self.newline)
        s, _e = line_extent(self.text, close, close + 1)
        if s == close and self.text[close - 1] != "\n":
            # ``(lib_symbols)`` on one line (an empty section): open it up.
            self._edits.append((close, close, self.newline + body + "\t"))
        else:
            self._edits.append((s, s, body))

    def remove_lib_symbol(self, lib_id: str) -> bool:
        sp = self.lib_span()
        hits = []
        for c in child_spans(self.text, sp.start, sp.end):
            if c.tag != "symbol":
                continue
            m = _TOKEN.search(self.text, c.start + 1 + len("symbol"), c.end)
            if m and m.group(0) == sexpr_quote(lib_id):
                hits.append(c)
        for c in hits:
            s, e = line_extent(self.text, c.start, c.end)
            self._edits.append((s, e, ""))
        return bool(hits)

    def replace(self, start: int, end: int, text: str) -> None:
        """Swap the bytes ``[start, end)`` — one token, for a rename (SR-2603)."""
        self._edits.append((start, end, text))

    def result(self) -> str:
        out, edits = self.text, sorted(self._edits, key=lambda t: (t[0], t[1]))
        for (_s0, e0, _r0), (s1, _e1, _r1) in itertools.pairwise(edits):
            if s1 < e0:
                msg = "overlapping splices"
                raise SpliceError(msg)
        for s, e, rep in reversed(edits):
            out = out[:s] + rep + out[e:]
        return out


sexpr_quote = sexpr.quote       # the shared KiCad string writer (SR-3518)


def name_token(text: str, start: int, end: int) -> tuple[int, int]:
    """``[s, e)`` of the first atom after the tag of the node spanning
    ``[start, end)`` — the name of a ``(label "X" …)`` or ``(pin "X" …)``."""
    toks = _TOKEN.finditer(text, start + 1, end)
    next(toks, None)                                  # the tag
    m = next(toks, None)
    if m is None or m.group(1):
        msg = f"no name token in the node at offset {start}"
        raise SpliceError(msg)
    return m.start(), m.end()


__all__ = ["Doc", "Span", "SpliceError", "child_spans", "line_extent", "name_token",
           "node_text", "sexpr_quote"]
