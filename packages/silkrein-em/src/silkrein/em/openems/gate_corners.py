"""An antenna verdict at the ends of the fab's tolerances (#717).

``corners=True`` on the gate writes one board file per corner of the laminate it
grades (:meth:`.gate_stackup.FabLaminate.corners`) and, when the nominal laminate
passed, solves each with the nominal recipe and grades it by the same rules.

A corner is a full gate solve: two where only the thickness has a tolerance, four
with one on the permittivity as well. Without a solver, or with ``rules_only=True``,
the files are written and every corner reads ``not_run``.

**A corner that fails refuses the board** (#830, the owner's decision): an order can
come back at that corner and still be within what the fab promises. :func:`refuse`
turns ``passed`` false and names the corner, its figure and the limit in ``reasons``,
so all that reads a nominal refusal reads this one. A corner with no verdict of its
antenna (``not_run``, a solve that failed, a run that cannot be trusted) neither passes
nor refuses: it is a warning.

The static rules are not repeated: they compare the board with the laminate its
antenna was drawn for, which a tolerance does not change.
"""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from .gate_stackup import FAB, FabLaminate, layer_dicts, write_board

NOT_RUN, SOLVED, FAILED = "not_run", "solved", "failed"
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
    v, reasons = graded["verdict"], graded["reasons"]
    return {"status": SOLVED, "passed": not reasons, "refused_on": refused_on,
            "over_limit_db": _over_db(v["s11"], v["thresholds"]),
            "reasons": reasons, "warnings": graded["warnings"],
            "s11": {k: v["s11"][k] for k in ("in_band_max_db", "at_f0_db", "min_db", "f_min_hz")},
            "resonance": v["resonance"], "cell_mm": mesh_cell["cell_mm"]}


def _over_db(s11: dict, thresholds: dict) -> float | None:
    """By how much the worst in-band |S11| misses its bar, dB; ``None`` when it does not."""
    worst, bar = s11.get("in_band_max_db"), thresholds.get("s11_max_db")
    over = None if worst is None or bar is None else round(worst - bar, 2)
    return over if over is not None and over > 0 else None


def failing(record: dict) -> list[dict]:
    """The corners of a verdict at which the antenna failed."""
    return [c for c in (record.get("corners") or {}).get("cases") or ()
            if c.get("refused_on") == "antenna"]


def _reason(case: dict, record: dict) -> str:
    """One failing corner: its figures, the limits they miss, and the nominal beside them.
    What its run is refused for as a rig is left to the case: the marks of those reasons
    would void the nominal sweep, which is sound."""
    from .antenna_gate import _RIG_REASON_MARKS
    said = [r for r in case["reasons"] if not any(m in r for m in _RIG_REASON_MARKS)]
    over = _over_db(case["s11"], record.get("thresholds") or {})
    nominal = (record.get("s11") or {}).get("in_band_max_db")
    return (f"tolerance corner {case['name']} FAILED"
            f"{f', {over:g} dB over the |S11| limit' if over else ''}: {'; '.join(said)}"
            f"{'' if nominal is None else f' (the nominal laminate passed at {nominal:g} dB)'}"
            f"{'' if len(said) == len(case['reasons']) else '; its run is in doubt as well'}")


def refuse(record: dict) -> dict:
    """``record`` refused for its failing corners, in place; unchanged without one. Also
    for a verdict recorded when a failing corner was a warning. Safe to repeat."""
    if bad := [_reason(c, record) for c in failing(record)]:
        kept = [r for r in record.get("reasons") or [] if r not in bad]
        record.update({"passed": False, "refused_on": "antenna", "passed_on": None,
                       "reasons": kept + bad})
    return record


def notes(record: dict) -> list[str]:
    """What the laminate and the corners of a verdict ask a reader to know beside its
    reasons: said by the gate, and again when the record is read for a fab package."""
    out = []
    stack: Any = record.get("stackup") or {}
    if stack.get("source") == FAB and (diff := stack.get("differs_from_board_file")):
        text = ", ".join(f"{d['layer']} {d['field'].removesuffix('_mm')} "
                         f"{'none' if d['board'] is None else format(d['board'], 'g')} -> "
                         f"{d['catalog']:g}" for d in diff)
        out.append(f"graded on {stack['entry']} of {stack['fab_profile']}, not on the laminate "
                   f"the board file declares ({text})")
    block = record.get("corners")
    if not block:
        return out
    void = [c["name"] for c in block["cases"] if c["passed"] is None or
            c.get("refused_on") == "rig"]
    if void:
        why = block.get("not_run_because")
        out.append(f"no verdict at the tolerance corner {', '.join(void)}"
                   f"{f': {why}' if why else ''}")
    return out
