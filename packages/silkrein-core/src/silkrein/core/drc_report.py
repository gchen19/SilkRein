"""A DRC run that gave no report is not a clean board (#143).

``kicad-cli`` writes no report when it cannot open the board (tracks on the layer ``*.Cu``), when
it times out or when it crashes. Code that read ``result.report or {}`` then counted 0 open and 0
errors, the best score there is: comparisons kept such a board over real ones and gates passed it.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

#: The type of the one error of a board without a report.
NO_REPORT = "no_drc_report"


class NoDrcReportError(RuntimeError):
    """KiCad gave no DRC report on a board whose counts were asked for."""


def why_no_report(res: Any) -> str | None:
    """What ``kicad-cli`` said instead of a report; ``None`` when there is one."""
    if getattr(res, "report", None) is not None:
        return None
    said = getattr(res, "stderr", "") or getattr(res, "stdout", "") or "no DRC report"
    said = " ".join(str(said).split())           # a timeout is named first, a load error last
    return said if len(said) <= 300 else f"{said[:100]} … {said[-200:]}"


def timed_out(why: str | None) -> bool:
    """Did KiCad run out of time, so that the board itself may be fine?"""
    return "kicad-cli timed out" in (why or "")


def judged_report(res: Any) -> dict:
    """The report of ``res`` for a judge that compares error counts. Without one, a report
    whose only entry is an error of its own type: no baseline has it, so every "adds no
    error" rule refuses the board. ``no_report`` holds the reason."""
    why = why_no_report(res)
    if why is None:
        return res.report
    return {"no_report": why, "unconnected_items": [], "violations": [
        {"type": NO_REPORT, "severity": "error", "items": [],
         "description": f"KiCad could not check the board: {why}"}]}


def counted_report(res: Any, board: Path | str) -> dict:
    """The report of ``res``, or :class:`NoDrcReportError`, for a caller that ranks by counts."""
    why = why_no_report(res)
    if why is None:
        return res.report
    msg = f"KiCad could not check {Path(board).name}: {why}"
    raise NoDrcReportError(msg)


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


__all__ = ["NO_REPORT", "NoDrcReportError", "before_count", "counted_report", "judged_report",
           "snapshot_error", "timed_out", "why_no_report"]
