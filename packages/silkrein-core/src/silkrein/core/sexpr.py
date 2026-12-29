"""Minimal S-expression helpers for .kicad_sch / .kicad_pcb files.

For authoritative connectivity we prefer the netlist export (see schematic.py).
These helpers are for pulling metadata straight from the project files without
launching kicad-cli, e.g. sheet structure, board title block, layer stack.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import sexpdata

# --- fast parser -------------------------------------------------------------
# sexpdata is a pure-Python parser and the schematic-writer's #1 hot spot: the
# legibility-refine score loop parses one serialized sheet PER candidate nudge
# (800+ per _run_once). This is a 2-3× faster drop-in that produces a tree
# BYTE-IDENTICAL to ``sexpdata.loads`` for KiCad text (validated by equality
# against sexpdata on the whole golden + solar_charger .kicad_pcb corpus).
#
# It matches sexpdata's classification exactly — atom = ``int(tok)`` else
# ``float(tok)`` else ``Symbol(tok)``; strings are read as KiCad reads them
# (``unescape`` below — for KiCad-written text, which escapes only ``\\ \" \n
# \r``, the same as sexpdata) — with two speedups: a C-level regex tokenizer, and a
# branch-first atomizer that avoids the ValueError-per-float-coord exception
# storm (measured 3.3ms→0.4ms on a mid sheet). Symbols are interned (KiCad tags
# repeat thousands of times/sheet; value-equal to sexpdata's fresh instances).
# Any unexpected shape falls back to sexpdata, so correctness never regresses.
_TOKEN = re.compile(r'([()])|"((?:[^"\\]|\\.)*)"|([^\s()"]+)')
_NUMSTART = frozenset("-+.0123456789")
_SYMCACHE: dict[str, Any] = {}


def _atomize(tok: str) -> Any:
    if tok[0] in _NUMSTART:
        if "." in tok or "e" in tok or "E" in tok:
            try:
                return float(tok)
            except ValueError:
                pass
        else:
            try:
                return int(tok)
            except ValueError:
                try:
                    return float(tok)
                except ValueError:
                    pass
    s = _SYMCACHE.get(tok)
    if s is None:
        s = sexpdata.Symbol(tok)
        _SYMCACHE[tok] = s
    return s


# --- string reader -----------------------------------------------------------
# The one way a quoted KiCad string is read back (SR-3585, SR-3599): what KiCad 10's
# own lexer makes of the text between the quotes, measured by loading a board
# holding each escape and saving it through ``kicad-cli pcb upgrade --force``:
#
# * ``\\`` ``\"`` and the C escapes ``\a \b \f \n \r \t \v`` are that character;
# * ``\x`` takes one or two hex digits and ``\`` one to three octal digits, as a
#   BYTE (``\1234`` is ``S4``, ``\x4142`` is ``A42``, ``\400`` wraps to 0), and
#   the bytes are UTF-8 (``\xc3\xa9`` is ``é``); ``\x`` with no hex digit is ``x``;
# * any other escaped character keeps its backslash (``\q`` stays ``\q``, and so
#   do ``\8`` and ``A``);
# * a NUL ends the string (``z1\0X`` is ``z1``), and bytes that are not UTF-8 make
#   the whole string empty (``o5\777X`` is ``""``).
#
# It is the inverse of ``escape`` / ``quote`` below. A hand-written reader that
# undoes only ``\\`` and ``\"`` (``re.sub(r"\\(.)", r"\1", s)``) reads the
# writer's ``A\nB`` back as ``AnB``; every reader calls this one instead.
_KICAD_ESCAPE = re.compile(r"\\(x[0-9A-Fa-f]{1,2}|[0-7]{1,3}|.)", re.DOTALL)
_KICAD_CHAR_ESCAPES = {
    "\\": "\\", '"': '"', "a": "\a", "b": "\b", "f": "\f", "n": "\n",
    "r": "\r", "t": "\t", "v": "\v", "x": "x",
}


def _escape_bytes(code: str) -> bytes:
    if code[0] == "x" and len(code) > 1:
        return bytes([int(code[1:], 16)])
    if code[0] in "01234567":
        return bytes([int(code, 8) & 0xFF])
    char = _KICAD_CHAR_ESCAPES.get(code)
    return (char if char is not None else "\\" + code).encode("utf-8")


def unescape(s: str) -> str:
    """The text between the quotes of a KiCad S-expression string, as KiCad reads it.

    The inverse of ``escape``: ``unescape(escape(s)) == s`` for any ``s`` with no
    NUL in it. The measured rules are in the block comment above.
    """
    if "\\" not in s:
        return s
    out = bytearray()
    pos = 0
    for m in _KICAD_ESCAPE.finditer(s):
        out += s[pos:m.start()].encode("utf-8")
        out += _escape_bytes(m.group(1))
        pos = m.end()
    out += s[pos:].encode("utf-8")
    nul = out.find(0)
    if nul >= 0:
        del out[nul:]
    try:
        return out.decode("utf-8")
    except UnicodeDecodeError:
        return ""


_unescape = unescape    # the fast parser's name for it


# --- string writer -----------------------------------------------------------
# The one way a string goes into a KiCad S-expression file (SR-3518). These are
# the four characters KiCad's own writer escapes, measured on 10.0 by saving a
# board through ``kicad-cli pcb upgrade --force``: a tab and every other control
# character are written raw, so a file written here and then saved by KiCad
# keeps its strings byte for byte. A raw line break inside a quoted string is a
# file KiCad cannot load (``Failed to load board``), and the reader above takes
# one without complaint: a writer that leaves it out is found by KiCad, not here.
_STRING_ESCAPES = str.maketrans({"\\": "\\\\", '"': '\\"', "\n": "\\n", "\r": "\\r"})


def escape(s: Any) -> str:
    """``str(s)`` as the inside of a quoted S-expression string (no quotes)."""
    return str(s).translate(_STRING_ESCAPES)


def quote(s: Any) -> str:
    """``str(s)`` as a quoted S-expression string KiCad reads back as ``s``."""
    return '"' + str(s).translate(_STRING_ESCAPES) + '"'


def _fast_loads(text: str) -> list:
    stack: list[list] = []
    cur: list | None = None
    root: list | None = None
    append = None
    atomize = _atomize
    for m in _TOKEN.finditer(text):
        g = m.lastindex
        if g == 3:            # bare atom (the common case)
            append(atomize(m.group(3)))
        elif g == 2:          # quoted string
            append(_unescape(m.group(2)))
        elif m.group(1) == "(":
            new: list = []
            if cur is not None:
                cur.append(new)
            else:
                root = new
            stack.append(new)
            cur = new
            append = cur.append
        else:                 # ')'
            stack.pop()
            cur = stack[-1] if stack else None
            append = cur.append if cur is not None else None
    if root is None or stack:
        raise ValueError("unbalanced / empty s-expr")  # let the caller fall back
    return root


def load(path: Path | str) -> list:
    """Parse a KiCad S-expression file into nested Python lists. A file that does not
    parse raises :class:`silkrein.core.kicad_files.KiCadFileError`, which names it (#844)."""
    text = Path(path).read_text()
    try:
        return loads(text)
    except Exception as exc:  # the parser's own types, AssertionError among them
        from silkrein.core.kicad_files import unparsed
        raise unparsed(path, exc) from exc


def loads(text: str) -> list:
    """Parse a KiCad S-expression STRING into nested Python lists.

    Identical to ``load`` on a file whose contents are ``text`` — lets a caller
    that already holds the serialized text (e.g. the legibility-refine score
    loop) parse it once in memory instead of round-tripping through a temp file.

    Uses the fast parser above, falling back to ``sexpdata`` on any unexpected
    shape so correctness is never worse than the reference parser.
    """
    try:
        return _fast_loads(text)
    except Exception:
        return sexpdata.loads(text)


def _sym(node: Any) -> str | None:
    if isinstance(node, sexpdata.Symbol):
        return node.value()
    return None


def tag_of(node: Any) -> str | None:
    """Return the leading symbol of an S-expr node, or None."""
    if isinstance(node, list) and node:
        return _sym(node[0])
    return None


def find_all(node: Any, tag: str) -> list[list]:
    """Recursively collect all sub-lists whose head symbol == tag."""
    out: list[list] = []
    if isinstance(node, list):
        if tag_of(node) == tag:
            out.append(node)
        for child in node:
            if isinstance(child, list):
                out.extend(find_all(child, tag))
    return out


def first(node: list, tag: str) -> list | None:
    """First direct child with the given head symbol."""
    for child in node:
        if isinstance(child, list) and tag_of(child) == tag:
            return child
    return None


def value_of(node: list, tag: str, default: Any = None) -> Any:
    """Return the second element of the first direct child matching tag.

    e.g. given (title "Foo"), value_of(parent, "title") -> "Foo".
    """
    child = first(node, tag)
    if child is None or len(child) < 2:
        return default
    return child[1]


# --- text splicing -------------------------------------------------------------
def child_spans(block: str) -> list[tuple[str, int, int]]:
    """``(tag, start, end)`` of every direct list child of the one form ``block``
    holds: ``block[start:end]`` is the child's own text, parentheses included.

    For an edit that must leave the rest of a file byte for byte. It goes by the
    tokens, so line breaks and a parenthesis inside a quoted name do not matter
    (#1060)."""
    out: list[tuple[str, int, int]] = []
    depth, start, tag = 0, 0, None
    for m in _TOKEN.finditer(block):
        if m.group(1) == "(":
            depth += 1
            if depth == 2:
                start, tag = m.start(), None
        elif m.group(1) == ")":
            if depth == 2:
                out.append((tag or "", start, m.end()))
            depth -= 1
            if depth == 0:
                break
        elif depth == 2 and tag is None:
            tag = m.group(0)
    return out


def insert_before_final_paren(text: str, blocks: list[str]) -> str:
    """Splice ``blocks`` in just before the file's last top-level ``)``.

    Moved from ``authoring.return_path`` (SR-3092) so fab's copper thieving can
    use it without importing authoring.

    The emitter (and KiCad) closes the board with a lone ``)`` on the final
    non-empty line; pours / stitching append the same way. We find the last ``)``
    in the text and insert before the line that carries it, preserving the
    trailing newline shape."""
    idx = text.rstrip().rfind(")")
    if idx == -1:
        # Not a recognizable board — append defensively (caller already parsed,
        # so this path is unreachable in practice).
        return text + "\n" + "\n".join(blocks) + "\n"
    head = text[:idx]
    tail = text[idx:]
    # Drop trailing whitespace/newlines on head, re-add one newline so the new
    # blocks sit on their own lines above the closing paren.
    head = head.rstrip("\n")
    return head + "\n" + "\n".join(blocks) + "\n" + tail
