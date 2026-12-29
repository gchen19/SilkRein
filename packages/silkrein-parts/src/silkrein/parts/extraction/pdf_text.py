"""The text of a datasheet's pages, each read at most once (#576).

``plain`` is pypdf's reading order, good for "does this page say X".
``lines`` keeps table rows on one line, which the order-code tables need; it is
slow on pages full of graphs, so callers ask for it page by page. When pypdf
finds no text on a page, poppler's ``pdftotext`` is tried if it is installed.
A font without a character map comes out as glyph numbers (``/g51/g76/g81``);
those are turned back into letters where the usual numbering makes words of them.
"""
from __future__ import annotations

import logging
import re
import shutil
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pypdf import PdfReader

_PDFTOTEXT_TIMEOUT_S = 20
_LEADERS = re.compile(r"\.{4,}|(?:\. ){4,}|\u2026{2,}")

#: A page with this many dot-leader lines is a table of contents.
CONTENTS_LEADERS = 5

#: "Pin Functions ........ 4", but not "Maximum Junction Temperature ........ 150°C", a rating
#: that Microchip prints so above its table (#820)
CONTENTS_LINE = re.compile(
    r"(?:\.{6,}|(?:\. ){6,})(?=\s*(?:\d{1,3}(?![\d.]|\s?(?:°|%|[mkµμunp]?(?:[VAWsΩCK]|Hz)\b))|$))",
    re.MULTILINE)

_DIGITS = re.compile(r"\d")
_GLYPH = re.compile(r"/g(\d{1,5})(?!\d)")
#: TrueType fonts number their glyphs from the space, which is glyph 3.
_GLYPH_TO_ASCII = 29
_MIN_GLYPHS = 20
_COMMON_WORDS = re.compile(
    r"\b(the|and|for|with|note|notes|dimensions?|package|lead|pins?|table|figure"
    r"|millimeters?|drawing|voltage|current)\b", re.IGNORECASE)


def readable_glyphs(text: str) -> str:
    """``text`` with glyph numbers turned into the letters they stand for (#680).

    Unchanged unless the result holds ordinary words: a font can number its glyphs
    in an order of its own, and wrong letters are worse than none."""
    if len(_GLYPH.findall(text)) < _MIN_GLYPHS:
        return text

    def letter(match: re.Match[str]) -> str:
        code = int(match[1]) + _GLYPH_TO_ASCII
        return chr(code) if 32 <= code < 127 else "?"

    words = {w.lower() for w in _COMMON_WORDS.findall(
        " ".join(_GLYPH.sub(letter, ln) for ln in text.splitlines() if _GLYPH.search(ln)))}
    return _GLYPH.sub(letter, text) if len(words) >= 3 else text


def looks_like_contents(text: str) -> bool:
    """A table-of-contents page: it names every section and holds none."""
    return len(_LEADERS.findall(text)) >= CONTENTS_LEADERS


class PdfText:
    """Cached page text. ``total`` is 0 when the file cannot be read as a PDF."""

    def __init__(self, pdf_path: Path | str):
        from pypdf import PdfReader     # the ``extract`` extra; the server starts without it
        self.path = Path(pdf_path)
        self._plain: dict[int, str] = {}
        self._lines: dict[int, list[str]] = {}
        try:
            self.reader: PdfReader | None = PdfReader(str(self.path))
            self.total = len(self.reader.pages)
        except Exception:       # pypdf raises many types on a broken or locked file
            self.reader, self.total = None, 0

    def _extract(self, index: int, **kwargs) -> str:
        noisy = logging.getLogger("pypdf")
        level = noisy.level
        noisy.setLevel(logging.ERROR)
        try:
            return readable_glyphs(self.reader.pages[index].extract_text(**kwargs) or "")
        except Exception:       # one malformed page must not lose the others
            return ""
        finally:
            noisy.setLevel(level)

    def _pdftotext(self, index: int) -> str:
        exe = shutil.which("pdftotext")
        if exe is None:
            return ""
        page = str(index + 1)
        try:
            out = subprocess.run(
                [exe, "-layout", "-f", page, "-l", page, str(self.path), "-"],
                capture_output=True, stdin=subprocess.DEVNULL,
                timeout=_PDFTOTEXT_TIMEOUT_S, check=False)
        except (OSError, subprocess.TimeoutExpired):
            return ""
        return out.stdout.decode("utf-8", "replace")

    def plain(self, index: int) -> str:
        """Text of the 0-indexed page, in reading order."""
        if index not in self._plain:
            self._plain[index] = self._extract(index)
        return self._plain[index]

    def lines(self, index: int) -> list[str]:
        """The page's lines with each table row kept on one line."""
        if index not in self._lines:
            text = self._extract(index, extraction_mode="layout")
            if not text.strip():
                text = self.plain(index)
            if not text.strip():
                text = self._pdftotext(index)
            self._lines[index] = [ln.strip() for ln in text.splitlines() if ln.strip()]
        return self._lines[index]

    def columns(self, index: int) -> tuple[str, bool]:
        """The page with its columns kept apart, blank lines and all, as poppler lays it out
        where that is installed, and whether cells may have run together all the same:
        pypdf's own layout joins neighbours of some tables, a typ of 1.6 and a max of 4 to
        1.64 (#821)."""
        text = self._pdftotext(index)
        plain = self.plain(index)
        # a font without a character map gives poppler no digits, and pypdf its glyphs
        joins = 2 * len(_DIGITS.findall(text)) < len(_DIGITS.findall(plain)) or not text.strip()
        if joins:
            text = self._extract(index, extraction_mode="layout")
        return (text if text.strip() else plain), joins

    def has_text(self) -> bool:
        """Whether any page has a text layer (a scan has none)."""
        return any(self.plain(i).strip() for i in range(self.total))


__all__ = ["CONTENTS_LEADERS", "CONTENTS_LINE", "PdfText", "looks_like_contents", "readable_glyphs"]
