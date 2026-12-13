"""SR-2550 — ``build_project`` carries the BGA escape verdict of the board it emitted.

``report_bga_escape`` (and its summary on ``check_placement`` /
``describe_placement_context``) told a caller that asked. A caller that only
ran ``build_project`` was never told that the board it was handed has an area
array no dogbone via fits under the board's own rules. This is the build's
copy: the same report, run on the emitted ``.kicad_pcb`` after every stamp,
summarised (no per-ball rows) under ``result["bga_escape"]``, one string per
located warning in ``result["warnings"]``.

It only reads the board: nothing emitted changes. A board with no area array
adds nothing. A report that cannot run is said, never raised — a feasibility
note must not sink an emit.
"""
from __future__ import annotations

from pathlib import Path

from silkroute.core.unrun_check import check_error_warnings, unrun

PREFIX = "bga_escape: "


def build_escape_note(pcb_path: Path | str, fab_profile: str | None) -> dict | None:
    """The escape summary of an emitted board, or ``None`` when it has no area array.

    ``fab_profile`` is the spec's ``board.fab_profile`` (the board file does not
    record it); ``None`` judges the geometry alone and leaves
    ``via_in_pad.permitted`` unknown. ``{"checked": False, "reason"}`` when the
    report could not run."""
    from .bga_escape import report_bga_escape, summarize
    try:
        rep = report_bga_escape(pcb_path, fab_profile=fab_profile)
    except Exception as exc:                    # never sink an emit for a note
        return unrun(exc, expected=(OSError,), what="BGA escape note", limit=None)
    if not rep.get("ok"):
        return {"checked": False, "reason": rep.get("reason", "")}
    if not rep["parts"]:
        return None
    out = summarize(rep)
    out["checked"] = True
    out["counts"] = rep["counts"]
    return out


def note_bga_escape(pcb_result: dict, pcb_path: Path | str, circuit) -> None:
    """Attach :func:`build_escape_note` to ``build_pcb``'s result in place:
    ``pcb_result["bga_escape"]`` and its messages appended to
    ``pcb_result["warnings"]`` (the list every build result shape hoists)."""
    board = getattr(circuit, "board", None)
    note = build_escape_note(pcb_path, getattr(board, "fab_profile", None))
    if note is None:
        return
    pcb_result["bga_escape"] = note
    msgs = ([PREFIX + w["message"] for w in note["warnings"]] if note["checked"]
            else [f"{PREFIX}not checked ({note['reason']})",
                  *check_error_warnings(note, PREFIX.rstrip(": "))])
    pcb_result["warnings"] = [*(pcb_result.get("warnings") or []), *msgs]


def hoist_bga_escape(result: dict, pcb_result: dict) -> None:
    """Carry ``pcb_result["bga_escape"]`` to the project result (absent when the
    board has no area array). The warnings already ride in ``pcb_result``."""
    if "bga_escape" in pcb_result:
        result["bga_escape"] = pcb_result["bga_escape"]
