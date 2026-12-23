"""The text of a datasheet's pages, each read at most once (#576).

``plain`` is pypdf's reading order, good for "does this page say X".
``lines`` keeps table rows on one line, which the order-code tables need; it is
slow on pages full of graphs, so callers ask for it page by page. When pypdf
finds no text on a page, poppler's ``pdftotext`` is tried if it is installed.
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
            return self.reader.pages[index].extract_text(**kwargs) or ""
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

    def has_text(self) -> bool:
        """Whether any page has a text layer (a scan has none)."""
        return any(self.plain(i).strip() for i in range(self.total))


__all__ = ["CONTENTS_LEADERS", "PdfText", "looks_like_contents"]
