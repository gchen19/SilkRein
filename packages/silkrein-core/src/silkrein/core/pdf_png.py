"""PDF pages to PNG files without poppler (#950).

``rendering`` calls ``pdftoppm``. An install made from a desktop app has none, and its
user has no terminal to add one, so no schematic could be looked at. PDFium, the PDF
engine of Chrome, comes as a plain wheel for macOS, Windows and Linux. This module takes
the ``pdftoppm`` arguments ``rendering`` uses and writes files with the same names, so
the caller keeps one code path, its time limit included::

    python -P pdf_png.py -r DPI -png FILE.pdf PREFIX     # PREFIX-1.png, ...

``pdftoppm`` stays the first choice: every recorded picture was made with it, and the two
draw edges a little differently.
"""
from __future__ import annotations

import argparse
import importlib.util
import shutil
import struct
import sys
import zlib
from pathlib import Path

import numpy as np


def command() -> list[str] | None:
    """What to run in front of the ``pdftoppm`` arguments; None when there is nothing."""
    poppler = shutil.which("pdftoppm")
    if poppler:
        return [poppler]
    if importlib.util.find_spec("pypdfium2"):
        # -P and the file, not -m: the working folder may be somebody else's board, and a
        # numpy.py in it would be imported in place of the real one.
        return [sys.executable, "-P", __file__]
    return None


def engine(run: list[str]) -> str:
    """The name of what ``command()`` chose, for results and messages."""
    return "pypdfium2" if __file__ in run else "pdftoppm"


def png_bytes(rgb: np.ndarray, dpi: int) -> bytes:
    """An 8-bit RGB PNG of a ``(height, width, 3)`` array, its resolution noted."""
    height, width, _ = rgb.shape

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data)))

    # Each row starts with its filter number; 0 is "none".
    rows = np.zeros((height, 1 + 3 * width), np.uint8)
    rows[:, 1:] = rgb.reshape(height, 3 * width)
    per_metre = round(dpi / 0.0254)
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"pHYs", struct.pack(">IIB", per_metre, per_metre, 1))
            + chunk(b"IDAT", zlib.compress(rows.tobytes(), 6))
            + chunk(b"IEND", b""))


def convert(pdf: Path, prefix: str, dpi: int) -> int:
    """Write every page of ``pdf`` to ``<prefix>-<page>.png``; the number of pages."""
    import pypdfium2 as pdfium

    document = pdfium.PdfDocument(pdf)
    try:
        for number, page in enumerate(document, start=1):
            bitmap = page.render(scale=dpi / 72, rev_byteorder=True)
            # Its rows can be padded and can have a fourth byte per pixel.
            rgb = np.ascontiguousarray(bitmap.to_numpy()[:, :, :3])
            Path(f"{prefix}-{number}.png").write_bytes(png_bytes(rgb, dpi))
        return len(document)
    finally:
        document.close()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="pdf_png", description=__doc__.splitlines()[0])
    ap.add_argument("-r", dest="dpi", type=int, default=150)
    ap.add_argument("-png", action="store_true", help="the only format; accepted as pdftoppm's")
    ap.add_argument("pdf", type=Path)
    ap.add_argument("prefix")
    a = ap.parse_args(argv)
    convert(a.pdf, a.prefix, a.dpi)
    return 0


if __name__ == "__main__":
    sys.exit(main())
