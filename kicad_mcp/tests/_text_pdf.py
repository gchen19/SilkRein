"""Write small PDFs with a real text layer, for the datasheet tests (#576, #592).

reportlab is not a dependency, so the few objects a text page needs are written
by hand. Text is drawn in Courier: columns typed with spaces stay columns.
"""
from __future__ import annotations

from pathlib import Path

from pypdf import PdfReader, PdfWriter


def _escape(line: str) -> bytes:
    raw = line.encode("cp1252", "replace")
    for ch in (b"\\", b"(", b")"):
        raw = raw.replace(ch, b"\\" + ch)
    return raw


def write_text_pdf(path: Path, pages: list[str],
                   outline: list[tuple] | None = None) -> Path:
    """One PDF page per string, one text line per ``\\n``.

    ``outline`` is ``[(title, page index, children)]``; children are the same
    shape and may be left out."""
    objects: list[bytes] = [b"", b"", (b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier "
                                     b"/Encoding /WinAnsiEncoding >>")]
    kids = []
    for text in pages:
        body = b"BT /F1 8 Tf 12 TL 30 760 Td " + b" ".join(
            b"(" + _escape(line) + b") Tj T*" for line in text.split("\n")) + b" ET"
        objects.append(b"<< /Length %d >>\nstream\n" % len(body) + body + b"\nendstream")
        objects.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents %d 0 R "
                       b"/Resources << /Font << /F1 3 0 R >> >> >>" % len(objects))
        kids.append(b"%d 0 R" % len(objects))
    objects[0] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objects[1] = b"<< /Type /Pages /Count %d /Kids [" % len(kids) + b" ".join(kids) + b"] >>"
    out, offsets = b"%PDF-1.4\n", []
    for i, obj in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + obj + b"\nendobj\n"
    start = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer << /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1, start)
    path.write_bytes(out)
    if outline:
        writer = PdfWriter(clone_from=PdfReader(str(path)))

        def add(entries, parent=None):
            for title, page, *children in entries:
                node = writer.add_outline_item(title=title, page_number=page, parent=parent)
                add(children[0] if children else [], node)

        add(outline)
        with path.open("wb") as f:
            writer.write(f)
    return path


def make_pdf(path: Path, *pages: list[str]) -> Path:
    """:func:`write_text_pdf` from one list of lines per page."""
    return write_text_pdf(path, ["\n".join(lines) for lines in pages])
