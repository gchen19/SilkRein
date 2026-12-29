"""KiCad's quoted strings: how one is read, written, and put in a rule condition.

Part of ``silkrein.core.sexpr``, which gives every name here again. It is its own
module because it needs no parser: the readers of a ``.kicad_dru`` file import it
where ``sexpdata`` is not installed (#106).
"""
from __future__ import annotations

import re
from typing import Any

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


def dru_literal(s: Any) -> str:
    """``str(s)`` between the single quotes of a ``.kicad_dru`` condition (#106).

    A condition is a string in a string. KiCad reads the outer one like any other
    (``unescape``), and then its expression reader takes ``\\'`` for ``'`` and every
    other backslash as it stands. Measured with kicad-cli 10.0.9 DRC: ``P\\"Q``
    matches the net ``P"Q``, and a bare ``"`` there makes KiCad drop the whole rules
    file without a word.
    """
    return escape(s).replace("'", "\\'")


def read_dru_literal(raw: str) -> str:
    """The name ``raw``, the text of a :func:`dru_literal` in the file, stands for."""
    return unescape(raw).replace("\\'", "'")
