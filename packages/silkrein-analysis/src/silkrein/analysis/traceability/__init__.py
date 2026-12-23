"""Requirements traceability (SR-2591): one JSON trace, exports from it.

``requirement -> check -> evidence`` with stable ids, in one JSON file whose
shape is ``schema/requirements_trace-1.2.schema.json``. See :mod:`.model` for
the file and the two rules it enforces, :mod:`.verdicts` for the passes it
refuses, :mod:`.report` for coverage, :mod:`.exports` / :mod:`.reqif` for the
CSV, HTML and ReqIF renderings, and :mod:`.suggest` for the requirement-kind
table and the mapping from the ``synthesize_design`` intake. SR-2674 adds
:mod:`.junit` (JUnit XML of the evidence), :mod:`.xlsx` (the matrix as a
workbook) and :mod:`.doorstop_import` (a Doorstop tree as requirement input).
"""
from __future__ import annotations

from pathlib import Path

from silkrein.analysis.traceability import design_inputs, display_only, model
from silkrein.analysis.traceability.doorstop_import import import_doorstop
from silkrein.analysis.traceability.exports import to_csv, to_html
from silkrein.analysis.traceability.junit import to_junit
from silkrein.analysis.traceability.model import (
    SCHEMA_NAME,
    SCHEMA_PATH,
    SCHEMA_VERSION,
    TraceError,
    load,
    new_trace,
    record_check,
    save,
    upsert_requirements,
    validate,
)
from silkrein.analysis.traceability.report import evaluate
from silkrein.analysis.traceability.reqif import parse_reqif, to_reqif, to_reqifz
from silkrein.analysis.traceability.reqif_import import import_reqif
from silkrein.analysis.traceability.suggest import (
    KIND_CHECKS,
    requirements_from_design_intake,
    suggest_checks,
)
from silkrein.analysis.traceability.xlsx import to_xlsx

# Written when no ``formats`` are named (unchanged since SR-2644) ...
DEFAULT_FORMATS = ("csv", "html", "reqif", "reqifz")
# ... and every format that can be asked for (SR-2674 adds junit, xlsx).
EXPORT_FORMATS = (*DEFAULT_FORMATS, "junit", "xlsx")
# File suffix per format where it is not the format's name.
_SUFFIX = {"junit": "junit.xml"}

__all__ = [
    "DEFAULT_FORMATS",
    "EXPORT_FORMATS",
    "KIND_CHECKS",
    "SCHEMA_NAME",
    "SCHEMA_PATH",
    "SCHEMA_VERSION",
    "TraceError",
    "design_inputs",
    "display_only",
    "evaluate",
    "import_doorstop",
    "import_reqif",
    "load",
    "new_trace",
    "parse_reqif",
    "record_check",
    "requirements_from_design_intake",
    "save",
    "suggest_checks",
    "to_csv",
    "to_html",
    "to_junit",
    "to_reqif",
    "to_reqifz",
    "to_xlsx",
    "upsert_requirements",
    "validate",
    "write_exports",
]


def write_exports(trace: dict, evaluation: dict, out_dir: Path | str, stem: str,
                  formats=DEFAULT_FORMATS) -> list[dict]:
    """Write the requested renderings into ``out_dir`` as ``<stem>.<format>``
    (``<stem>.junit.xml`` for junit). Returns one ``{format, path, size_bytes,
    sha256}`` row per file."""
    unknown = [f for f in formats if f not in EXPORT_FORMATS]
    if unknown:
        msg = (f"unknown export format(s) {unknown}; choose from "
               f"{list(EXPORT_FORMATS)}")
        raise TraceError(msg)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    render = {
        "csv": lambda: to_csv(trace, evaluation),
        "html": lambda: to_html(trace, evaluation, generated_at=model.now()),
        "reqif": lambda: to_reqif(trace, evaluation),
        "reqifz": lambda: to_reqifz(trace, evaluation, f"{stem}.reqif"),
        "junit": lambda: to_junit(trace, evaluation),
        "xlsx": lambda: to_xlsx(trace, evaluation),
    }
    rows = []
    for fmt in dict.fromkeys(formats):
        path = out / f"{stem}.{_SUFFIX.get(fmt, fmt)}"
        body = render[fmt]()
        if isinstance(body, bytes):
            path.write_bytes(body)
        else:
            path.write_text(body, encoding="utf-8")
        rows.append({"format": fmt, "path": str(path), "size_bytes": path.stat().st_size,
                     "sha256": model.sha256_file(path)})
    return rows
