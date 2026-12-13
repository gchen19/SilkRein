"""SR-2674 — the requirement × check matrix as an ``.xlsx`` workbook.

No spreadsheet library is a dependency, and the matrix needs none: an
``.xlsx`` is a ZIP of a handful of SpreadsheetML (ECMA-376) parts. This
writes one sheet, ``Trace``: a bold, frozen header row with an autofilter,
then the rows of :func:`.exports.matrix_rows` — the same cells the CSV
export has, every one an inline TEXT cell (a hash or an id must never be
read as a number or a date).

Two things Excel enforces that CSV does not: a cell holds at most 32,767
characters (a longer value is cut and ends in ``…[truncated]``), and XML 1.0
cannot carry most C0 control characters (each becomes U+FFFD). Members carry
a fixed timestamp, so the bytes are deterministic, like ``.reqifz``.
"""
from __future__ import annotations

import io
import re
import zipfile
from xml.sax.saxutils import escape

from silkroute.analysis.traceability.exports import CSV_COLUMNS, matrix_rows

__all__ = ["CELL_LIMIT", "SHEET_NAME", "to_xlsx", "xlsx_bytes"]

CELL_LIMIT = 32767
SHEET_NAME = "Trace"
_TRUNCATED = "…[truncated]"
_BAD_XML = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f￾￿]")

_CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.'
    'relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-'
    'officedocument.spreadsheetml.sheet.main+xml"/>'
    '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.'
    'openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
    '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-'
    'officedocument.spreadsheetml.styles+xml"/>'
    "</Types>")
_ROOT_RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
    'relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>')
_WORKBOOK = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
    '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
    f'<sheets><sheet name="{SHEET_NAME}" sheetId="1" r:id="rId1"/></sheets>'
    '<definedNames><definedName name="_xlnm._FilterDatabase" localSheetId="0" hidden="1">'
    "{filter}</definedName></definedNames></workbook>")
_WORKBOOK_RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
    'relationships/worksheet" Target="worksheets/sheet1.xml"/>'
    '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
    'relationships/styles" Target="styles.xml"/></Relationships>')
# Style 0 = plain, 1 = bold (header), both with the text number format "@".
_STYLES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
    '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
    '<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font>'
    '<font><b/><sz val="11"/><name val="Calibri"/></font></fonts>'
    '<fills count="2"><fill><patternFill patternType="none"/></fill>'
    '<fill><patternFill patternType="gray125"/></fill></fills>'
    '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
    '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/>'
    "</cellStyleXfs>"
    '<cellXfs count="2"><xf numFmtId="49" fontId="0" fillId="0" borderId="0" xfId="0" '
    'applyNumberFormat="1"/><xf numFmtId="49" fontId="1" fillId="0" borderId="0" xfId="0" '
    'applyFont="1" applyNumberFormat="1"/></cellXfs>'
    '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
    "</styleSheet>")


def _column(n: int) -> str:
    """0 -> A, 25 -> Z, 26 -> AA."""
    out = ""
    n += 1
    while n:
        n, rem = divmod(n - 1, 26)
        out = chr(65 + rem) + out
    return out


def _cell_text(value) -> str:
    text = _BAD_XML.sub("�", str(value))
    if len(text) > CELL_LIMIT:
        text = text[:CELL_LIMIT - len(_TRUNCATED)] + _TRUNCATED
    return text


def _row(index: int, values, style: int) -> str:
    cells = []
    for col, value in enumerate(values):
        if value == "":
            continue
        ref = f"{_column(col)}{index}"
        cells.append(f'<c r="{ref}" s="{style}" t="inlineStr"><is><t xml:space="preserve">'
                     f"{escape(_cell_text(value))}</t></is></c>")
    return f'<row r="{index}">{"".join(cells)}</row>'


def xlsx_bytes(header, rows) -> bytes:
    """A one-sheet workbook: ``header`` (bold, frozen, filtered) then ``rows``
    (sequences of the same length), every cell text."""
    header = list(header)
    last = _column(len(header) - 1)
    body = [_row(1, header, 1)]
    body += [_row(i, row, 0) for i, row in enumerate(rows, start=2)]
    span = f"A1:{last}{len(body)}"
    sheet = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'<dimension ref="{span}"/>'
        '<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" '
        'activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>'
        '<sheetFormatPr defaultRowHeight="15"/>'
        f'<sheetData>{"".join(body)}</sheetData>'
        f'<autoFilter ref="{span}"/></worksheet>')
    parts = (("[Content_Types].xml", _CONTENT_TYPES), ("_rels/.rels", _ROOT_RELS),
             ("xl/workbook.xml",
              _WORKBOOK.format(filter=f"{SHEET_NAME}!$A$1:${last}${len(body)}")),
             ("xl/_rels/workbook.xml.rels", _WORKBOOK_RELS),
             ("xl/styles.xml", _STYLES), ("xl/worksheets/sheet1.xml", sheet))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, text in parts:
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, text.encode("utf-8"))
    return buf.getvalue()


def to_xlsx(trace: dict, evaluation: dict) -> bytes:
    """The CSV matrix (:data:`.exports.CSV_COLUMNS`) as an ``.xlsx``."""
    return xlsx_bytes(CSV_COLUMNS, ([line[c] for c in CSV_COLUMNS]
                                    for line in matrix_rows(trace, evaluation)))
