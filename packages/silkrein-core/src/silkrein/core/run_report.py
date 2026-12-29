"""A kicad-cli run that gave no report is not a clean board (#683).

``kicad-cli pcb drc`` / ``sch erc`` exit non-zero and write nothing when they
cannot load the file, when they time out, or when they crash. A caller that reads
``res.report or {}`` turns that into a report with no violations and no
unconnected items: zero errors, a pass. Every reader goes through one of these
instead:

* :func:`read_report` — the report, or ``None`` when the run gave none. For a
  verdict that has a "not graded" value to return.
* :func:`require_report` — the report, or :class:`NoReportError`. For a reader
  whose caller already handles a check that could not run: the error is one of
  :data:`~silkrein.core.unrun_check.TOOL_FAILURES`, like a kicad-cli timeout.
* :func:`no_report_reason` — why there is none, in one line for the result.

``None`` must not be turned back into ``{}``; a test scans the tree for that.
"""
from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

_STDERR_CHARS = 300

#: How a record names the one error of something KiCad gave no report on.
NO_REPORT = "no_drc_report"


class NoReportError(subprocess.SubprocessError):
    """kicad-cli was run and gave no report to read."""


def read_report(res: Any) -> dict | None:
    """``res.report``, or ``None`` when the run gave none or exited non-zero.

    Violations alone do not make kicad-cli exit non-zero, so a report that comes
    with a failure code is a leftover or a partial write, never the verdict."""
    report = getattr(res, "report", None)
    if not isinstance(report, dict):
        return None
    code = getattr(res, "returncode", 0)
    return None if isinstance(code, int) and code != 0 else report


def no_report_reason(res: Any, what: str = "DRC") -> str | None:
    """Why ``res`` carries no readable report, or ``None`` when it does."""
    if read_report(res) is not None:
        return None
    said = (getattr(res, "stderr", "") or getattr(res, "stdout", "") or "").strip()
    out = f"kicad-cli gave no {what} report (exit {getattr(res, 'returncode', '?')})"
    if len(said) > _STDERR_CHARS:             # a timeout is named first, a load error last
        said = f"{said[:100]} … {said[-200:]}"
    return f"{out}: {said}" if said else out


def timed_out(why: str | None) -> bool:
    """Does the reason ``why`` say KiCad ran out of time, so that the board itself may be fine?"""
    return "kicad-cli timed out" in (why or "")


def require_report(res: Any, what: str = "DRC") -> dict:
    """:func:`read_report`, raising :class:`NoReportError` when there is none."""
    report = read_report(res)
    if report is None:
        raise NoReportError(no_report_reason(res, what))
    return report


def snapshot_error(rep: Any) -> str | None:
    """Why ``rep`` is no report but the ``{"error": …}`` a live board's check gives instead;
    ``None`` for a report."""
    if isinstance(rep, dict) and "error" in rep and "violations" not in rep:
        return f"the DRC did not run: {rep['error']}"[:300]
    return None


def before_count(rep: dict | None) -> dict[str, Any]:
    """``drc_before_count`` of a live board's check: ``None`` when it was not asked for, or
    gave no report (then with ``drc_before_error``)."""
    if (why := snapshot_error(rep)):
        return {"drc_before_count": None, "drc_before_error": why}
    return {"drc_before_count": None if rep is None else
            len(rep.get("violations", [])) + len(rep.get("unconnected_items", []))}


def clear_report(report_path: Path) -> None:
    """Remove the last run's report before a new run: kicad-cli leaves the file
    alone when it fails, and the old verdict would be read as this one's."""
    report_path.unlink(missing_ok=True)


__all__ = ["NO_REPORT", "NoReportError", "before_count", "clear_report", "no_report_reason",
           "read_report", "require_report", "snapshot_error", "timed_out"]
