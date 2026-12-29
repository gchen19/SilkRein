"""An antenna verdict at the ends of the fab's tolerances (#717).

``corners=True`` on the gate writes one board file per corner of the laminate it
grades (:meth:`.gate_stackup.FabLaminate.corners`) and, when the nominal laminate
passed, solves each with the nominal recipe and grades it by the same rules.

A corner is a full gate solve: two where only the thickness has a tolerance, four
with one on the permittivity as well. Without a solver, or with ``rules_only=True``,
the files are written and every corner reads ``not_run``.

**``passed`` stays the nominal verdict** (#893) unless the corners are required. A board that
fails at a corner is one some units of which can fail, and how many of those an order can
bear is not the gate's to say: :func:`notes` names the corner, its figure and the limit in a
warning, on the verdict and again in the fab package. A corner with no verdict of its antenna
(``not_run``, a solve that failed, a run that cannot be trusted) is a warning too.

**Required corners** (#968, the owner's decision: off by default, for a board going to
production). ``board.enforce_antenna_corners`` in the spec, which the build records in the
project file, or ``enforce_corners=True`` on the call. :func:`held` then refuses a verdict
for a corner that failed (``refused_on: "antenna"``), as #830 did, and for one that was
not run or gave no verdict (``refused_on: "corners"``: repeat the run, do not retune). It
is applied when the verdict is made and again when a recorded one is read, so a PASS
recorded before the project asked is held to it too. It starts no solve of its own.

The static rules are not repeated: they compare the board with the laminate its
antenna was drawn for, which a tolerance does not change.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from silkrein.core.authoring.antenna_corners import required_by_project, unreadable

from .gate_bands import band_text, nominal_reads, over_db, worst_miss
from .gate_stackup import FAB, FabLaminate, layer_dicts, write_board

NOT_RUN, SOLVED, FAILED = "not_run", "solved", "failed"
#: The key of a report, a record and a fab row whose corners are required; absent otherwise.
REQUIRED = "corners_required"
#: How each reason of :func:`held` starts, #830's among them.
_MARK = "tolerance corner"
#: The caveat of a verdict that was not asked for them.
NO_CORNERS = ("one laminate, no tolerance corners: the fab's thickness and permittivity spread "
              "is not in this verdict")


def models(pcb_path: Path | str, laminate: FabLaminate | None) -> dict:
    """The ``corners`` block before any solve, its board files written. Raises
    ``ValueError`` where no tolerance is known."""
    if laminate is None:
        msg = ("corners need a fab's tolerances, and the board file states none: pass "
               "stackup=<a list_fab_profiles key>")
        raise ValueError(msg)
    cases = [{"name": name, "board": str(write_board(
                  pcb_path, layers, f"{laminate.entry.name}_{name}")),
              "layers": [d for d in layer_dicts(layers) if "epsilon_r" in d],
              "status": NOT_RUN, "passed": None}
             for name, layers in laminate.corners()]
    return summarised({
        "passed": None, "status": NOT_RUN, "cases": cases,
        "thickness_tolerance_mm": round(laminate.tolerance_mm, 4),
        "epsilon_r_tolerance": laminate.epsilon_r_tolerance,
        "epsilon_r_tolerance_basis": laminate.epsilon_r_basis})


def summarised(block: dict | None, why: str | None = None) -> dict | None:
    """``block`` with ``status`` and ``passed`` over its cases: ``passed`` is ``False``
    when the antenna failed at any, ``True`` only when every corner was graded and held."""
    if block is None:                       # corners were not asked for
        return None
    cases = block["cases"]
    states = {c["status"] for c in cases}
    block["status"] = states.pop() if len(states) == 1 else "partial"
    block["passed"] = (False if any(c.get("refused_on") == "antenna" for c in cases) else
                       True if all(c["passed"] for c in cases) else None)
    if why:
        block["not_run_because"] = why
    return block


def solve(block: dict | None, grade: Callable[[Path, str], dict], *,
          skip: str | None = None, done: Callable[[], None] | None = None) -> dict | None:
    """Every case through ``grade(board file, corner name)``, unless ``skip`` says why not.
    ``done`` is called after each: a run stopped in one keeps what the others found."""
    if skip or block is None:
        return summarised(block, skip)
    for case in block["cases"]:
        case.update(grade(Path(case["board"]), case["name"]))
        summarised(block)
        if done:
            done()
    return block


def case_result(graded: dict, refused_on: str | None, mesh_cell: dict) -> dict:
    """What a solved corner keeps of its verdict."""
    v, reasons, bands = graded["verdict"], graded["reasons"], graded["bands"]
    over = over_db(v["s11"].get("in_band_max_db"), v["thresholds"].get("s11_max_db"))
    miss = worst_miss(bands or [])
    return {"status": SOLVED, "passed": not reasons, "refused_on": refused_on,
            "over_limit_db": over if bands is None else miss and miss["over_db"],
            **({"over_limit_band_hz": miss["band_hz"]} if miss else {}),
            **({"bands": bands} if bands else {}),
            "reasons": reasons, "warnings": graded["warnings"],
            "s11": {k: v["s11"][k] for k in ("in_band_max_db", "at_f0_db", "min_db", "f_min_hz")},
            "resonance": v["resonance"], "cell_mm": mesh_cell["cell_mm"]}


def _corner_text(case: dict, reasons: list[str]) -> str:
    over = case.get("over_limit_db")
    where = f" in {band_text(at)}" if (at := case.get("over_limit_band_hz")) else ""
    return (f"{_MARK} {case['name']} FAILED"
            f"{f', {over:g} dB over the |S11| limit{where}' if over else ''}: "
            f"{'; '.join(reasons)}")


def _failed(case: dict, record: dict) -> str:
    """One corner at which the antenna failed: its figures, the limits they miss, and what
    `passed` is beside them. A record that a corner refused is one of #830's day."""
    nominal = nominal_reads(record)
    beside = ("part of a batch can miss the bar; `passed` is the nominal laminate's"
              f"{f', which reads {nominal}' if nominal else ''}"
              if record.get("passed") else
              "recorded when that refused the board: run openems_antenna_gate again for the "
              "nominal laminate's verdict")
    return f"{_corner_text(case, case['reasons'])} ({beside})"


def _reason(case: dict, record: dict) -> str:
    """:func:`_failed` as a reason of the refusal. What the corner's run is refused for as a
    rig is left to the case: the marks of those reasons would void the nominal sweep, which
    is sound."""
    from .antenna_gate import _RIG_REASON_MARKS
    said = [r for r in case["reasons"] if not any(m in r for m in _RIG_REASON_MARKS)]
    nominal = nominal_reads(record)
    return (f"{_corner_text(case, said)}"
            f"{f' (the nominal laminate reads {nominal})' if nominal else ''}"
            f"{'' if len(said) == len(case['reasons']) else '; its run is in doubt as well'}")


def _failing(record: dict) -> list[dict]:
    return [c for c in (record.get("corners") or {}).get("cases") or ()
            if c.get("refused_on") == "antenna"]


def _no_verdict(record: dict) -> list[str]:
    """The required corners nobody has a verdict on, and what to do."""
    block = record.get("corners")
    if not block:
        return [(f"{_MARK}s required and not run: run openems_antenna_gate with corners=True "
                 "and stackup=<a list_fab_profiles key>")]
    idle = [c["name"] for c in block["cases"] if c["status"] == NOT_RUN]
    void = [c["name"] for c in block["cases"] if c["status"] != NOT_RUN
            and (c["passed"] is None or c.get("refused_on") == "rig")]
    why = block.get("not_run_because")
    return [*([f"{_MARK}s required and not run: {', '.join(idle)}{f' ({why})' if why else ''}"]
              if idle else []),
            *([(f"{_MARK}s required, and the run gave no verdict at {', '.join(void)}: read "
                "corners.cases and run the gate again")] if void else [])]


def held(record: Any, required: bool) -> Any:
    """``record`` held to its corners: a copy, refused for each that failed or has no
    verdict. ``record`` itself when they are not ``required``. A verdict without a solve,
    or refused on the nominal laminate, only takes the mark."""
    if not (required and record):
        return record
    out = {**record, REQUIRED: True}
    if record.get("passed") is None or any(
            not r.startswith(_MARK) for r in record.get("reasons") or ()):
        return out
    bad = [_reason(c, record) for c in _failing(record)]
    if said := bad + _no_verdict(record):
        out |= {"passed": False, "refused_on": "antenna" if bad else "corners",
                "passed_on": None, "reasons": said}
    return out


def recorded_verdicts(path: Path) -> dict:
    """``{ref: verdict}`` of a verdict sidecar; empty when it is absent or unreadable."""
    try:
        return json.loads(path.read_text()).get("antennas", {}) or {}
    except (OSError, ValueError, AttributeError):
        return {}


def as_declared(recorded: dict) -> list[dict]:
    """The antennas with a recorded verdict, as a spec would declare them: what the fab check
    of a project that requires the corners reads when the export names none."""
    return [{"ref": ref, "f0_hz": v.get("f0_hz"), "band_hz": v.get("band_hz")}
            for ref, v in sorted(recorded.items()) if isinstance(v, dict)]


def to_check(antennas: list[dict] | None, recorded: dict, required: bool) -> list[dict]:
    """The antennas a fab check answers for. In a project that requires the corners, the
    ones with a recorded verdict are checked whether or not the export names them: naming
    one antenna does not excuse another whose corner failed."""
    named = list(antennas or ())
    if not required:
        return named
    refs = {a.get("ref") for a in named}
    return named + [a for a in as_declared(recorded) if a["ref"] not in refs]


def asked(pcb_path: Path | str, by_call: bool = False) -> tuple[bool, str | None]:
    """``(are the corners required, why that could not be read)``: by the call, which
    settles it, or by the project beside the board."""
    unread = None if by_call else unreadable(pcb_path)
    return by_call or (unread is None and required_by_project(pcb_path)), unread


def unread_stop(report: dict, reasons: list[str], unread: str) -> dict:
    """``report`` of a gate that stops at a project file it cannot read (#981), before a
    solve of many minutes rather than after it."""
    summarised(report["corners"], "the project file could not be read")
    return {**report, "ok": False, "stage": "rules", "passed": None, "reasons": reasons,
            "error": f"{unread}. Repair the project file, or pass enforce_corners=True to "
                     "hold this verdict to them. Nothing was solved"}


def unread_says(rows: list[dict], unread: str | None) -> tuple[list[str], list[str]]:
    """``(errors, warnings)`` of a fab check whose project file could not be read (#981).
    Its antennas were held to the corners. When every one of them passed, the answer is the
    same whatever the file asks for, and it is only a warning."""
    if not unread:
        return [], []
    if rows and all(r["status"] == "passed" for r in rows if r.get(REQUIRED)):
        return [], [unread]
    return [(f"{unread}. A PASS on the nominal laminate alone does not count until it can: "
             "repair the project file and export again")], []


def unanswered(rows: list[dict], required: bool, unread: str | None = None) -> list[str]:
    """The errors of a fab check whose project requires the corners: an antenna with no
    current verdict has none at its corners either. A warning in any other project."""
    if required and not rows:
        if unread:                          # it may ask for nothing: unread_says is enough
            return []
        return [("the project requires the antenna's tolerance corners "
                 "(board.enforce_antenna_corners), and no antenna was named or has a recorded "
                 "verdict: run openems_antenna_gate and pass antennas=")]
    return [(f"antenna {r['ref']}: {r['status']} — {r['detail']} (an error: the project "
             f"{'may require' if unread else 'requires'} a verdict at the {_MARK}s)") for r in rows
            if r.get(REQUIRED) and r["status"] not in ("passed", "refused")]


def notes(record: dict) -> list[str]:
    """What the laminate and the corners of a verdict ask a reader to know: said by the
    gate, and again when the recorded verdict is read for a fab package."""
    out = []
    stack: Any = record.get("stackup") or {}
    if stack.get("source") == FAB and (diff := stack.get("differs_from_board_file")):
        text = ", ".join(f"{d['layer']} {d['field'].removesuffix('_mm')} "
                         f"{'none' if d['board'] is None else format(d['board'], 'g')} -> "
                         f"{d['catalog']:g}" for d in diff)
        out.append(f"graded on {stack['entry']} of {stack['fab_profile']}, not on the laminate "
                   f"the board file declares ({text})")
    if record.get(REQUIRED):
        if record.get("passed") is None:
            return out + _no_verdict(record)
        if any(r.startswith(_MARK) for r in record["reasons"]):
            return out                      # refused for them: the reasons say it
    block = record.get("corners")
    if not block:
        return out
    out += [_failed(c, record) for c in _failing(record)]
    void = [c["name"] for c in block["cases"] if c["passed"] is None or
            c.get("refused_on") == "rig"]
    if void:
        why = block.get("not_run_because")
        out.append(f"no verdict at the tolerance corner {', '.join(void)}"
                   f"{f': {why}' if why else ''}")
    return out
