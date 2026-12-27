"""An antenna verdict at the ends of the fab's tolerances (#717).

``corners=True`` on the gate writes one board file per corner of the laminate it
grades (:meth:`.gate_stackup.FabLaminate.corners`) and, when the nominal laminate
passed, solves each with the nominal recipe and grades it by the same rules.

A corner is a full gate solve: two where only the thickness has a tolerance, four
with one on the permittivity as well. Without a solver, or with ``rules_only=True``,
the files are written and every corner reads ``not_run``.

**``passed`` stays the nominal verdict** (#893, the owner's decision, in place of #830's
refusal). A board that fails at a corner is one some units of which can fail, and how
many of those an order can bear is not the gate's to say: :func:`notes` names the
corner, its figure and the limit in a warning, on the verdict and again in the fab
package. A corner with no verdict of its antenna (``not_run``, a solve that failed, a
run that cannot be trusted) is a warning too.

The static rules are not repeated: they compare the board with the laminate its
antenna was drawn for, which a tolerance does not change.
"""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from .gate_bands import band_text, nominal_reads, over_db, worst_miss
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


def _failed(case: dict, record: dict) -> str:
    """One corner at which the antenna failed: its figures, the limits they miss, and what
    `passed` is beside them. A record that a corner refused is one of #830's day."""
    over, nominal = case.get("over_limit_db"), nominal_reads(record)
    where = f" in {band_text(at)}" if (at := case.get("over_limit_band_hz")) else ""
    beside = ("part of a batch can miss the bar; `passed` is the nominal laminate's"
              f"{f', which reads {nominal}' if nominal else ''}"
              if record.get("passed") else
              "recorded when that refused the board: run openems_antenna_gate again for the "
              "nominal laminate's verdict")
    return (f"tolerance corner {case['name']} FAILED"
            f"{f', {over:g} dB over the |S11| limit{where}' if over else ''}: "
            f"{'; '.join(case['reasons'])} ({beside})")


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
    block = record.get("corners")
    if not block:
        return out
    out += [_failed(c, record) for c in block["cases"] if c.get("refused_on") == "antenna"]
    void = [c["name"] for c in block["cases"] if c["passed"] is None or
            c.get("refused_on") == "rig"]
    if void:
        why = block.get("not_run_because")
        out.append(f"no verdict at the tolerance corner {', '.join(void)}"
                   f"{f': {why}' if why else ''}")
    return out
