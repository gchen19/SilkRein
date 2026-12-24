"""A bounded loop of intent patches (#143).

An agent reads ``explain_route``, sends a small change to the intent, and the ORIGINAL board
is routed again under it. Every round has its own board file, and one file beside the first
routed board, ``<stem>.kicad_mcp.rounds.json``, lists every round: the patch, the whole
intent, the score, and which board is the best so far.

* **The cap is set once**, by the first patch, and holds for the whole loop.
* **The score is taken under the original board's rules.** A patch that lowers a clearance
  gains nothing: KiCad still grades the copper against the rule the board states.
* **Clean means no open net and no new error.** ``drc_clean`` stays false on a board whose
  own pads or outline break a rule, which no route can mend.
"""
from __future__ import annotations

import contextlib
import json
import os
import time
from collections.abc import Callable
from pathlib import Path

from . import run_record
from .explain_board import DrcFailedError, new_problems
from .intent import intent_from_dict, validate_intent
from .intent_patch import patch_intent
from .intent_route import route_with_intent

SUFFIX = ".kicad_mcp.rounds.json"
SCHEMA = 1
DEFAULT_ROUNDS = 3
MAX_ROUNDS = 10


# --- the rounds file -----------------------------------------------------------------

def _refuse(error: str, reason: str, **kw) -> dict:
    return {"ok": False, "stage": "patch_route", "error": error, "reason": reason, **kw}


def _save(path: Path, doc: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, indent=1, default=str) + "\n")
    os.replace(tmp, path)


def _load(path: Path) -> dict | None:
    try:
        doc = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) and doc.get("schema") == SCHEMA else None


@contextlib.contextmanager
def _locked(path: Path):
    """Keep two calls from giving out one round number. Held while a round is entered, not
    while it is routed. A no-op where ``fcntl`` is missing."""
    try:
        import fcntl
    except ImportError:                           # Windows
        yield
        return
    with open(path.with_suffix(".lock"), "a") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def rounds_path(pcb: Path, record: dict) -> Path:
    return pcb.with_name(record["loop"]) if record.get("loop") else pcb.with_name(
        pcb.stem + SUFFIX)


def _rank(row: dict) -> tuple:
    """Smaller is better: a board first, then no new error, as ``engine="best"`` chooses."""
    if row.get("open") is None:
        return (1, 0, 0, 0, 0, 0.0)
    return (0, row["new_errors"] > 0, row["open"], row["new_errors"],
            row.get("vias") or 0, row.get("track_mm") or 0.0)


def is_clean(row: dict) -> bool:
    return row.get("open") == 0 and row.get("new_errors") == 0


def _graded(board: Path, source: Path, cli) -> dict:
    from .autorouter.engines import _count_copper
    record = run_record.read(board)[0]
    if not board.is_file() or not (record and record.get("routed_sha256")):
        return {"vias": None, "track_mm": None, "open": None, "new_errors": None,
                "new_errors_by_type": {}, "drc_errors_by_type": None}
    added, opens, all_types = new_problems(source, board, cli)
    by_type: dict[str, int] = {}
    for v in added:
        by_type[v["type"]] = by_type.get(v["type"], 0) + 1
    vias, track = _count_copper(board)
    return {"vias": vias, "track_mm": track, "open": len(opens), "new_errors": len(added),
            "new_errors_by_type": by_type, "drc_errors_by_type": all_types}


def _record_id(pcb: Path) -> str | None:
    """Which route left ``pcb``: a fresh route to the same path writes another record."""
    path = run_record.record_path(pcb)
    return run_record.sha256(path) if path.is_file() else None


def _open_loop(pcb: Path, record: dict, path: Path, max_rounds: int, cli) -> dict | None:
    """The loop ``pcb`` belongs to, or a new one with ``pcb`` as round 0. ``None`` for a round
    of a loop whose file is gone or was replaced."""
    doc, mine = _load(path), _record_id(pcb)
    if record.get("loop"):
        known = doc and any(r["board"] == pcb.name and r.get("record") == mine
                            for r in doc["rounds"])
        return doc if known else None
    if doc and doc["rounds"][0].get("record") == mine:
        return doc
    facts = record.get("facts") or {}
    return {"schema": SCHEMA, "loop": len(_retired(path)) + path.is_file() + 1,
            "input_sha256": record["input_sha256"], "max_rounds": max_rounds,
            "rounds": [{"round": 0, "board": pcb.name, "record": mine, "patch": None,
                        "intent": record.get("intent") or {}, "engine": record.get("engine_ran"),
                        "seconds": facts.get("route_secs"),
                        **_graded(pcb, record["input"], cli)}]}


def _retired(path: Path) -> list[Path]:
    """The rounds files of earlier loops on this board."""
    return [p for p in path.parent.glob("*.json") if p.name.startswith(path.stem + ".")
            and p.name[len(path.stem) + 1:-len(".json")].isdigit()]


def _state(doc: dict, folder: Path) -> dict:
    rounds = doc["rounds"]
    best = min(rounds, key=_rank)
    left = max(0, doc["max_rounds"] - (len(rounds) - 1))
    why = "clean" if is_clean(best) else "round_cap" if not left else None
    return {"best": {k: best.get(k) for k in ("round", "open", "new_errors", "engine")}
            | {"pcb": str(folder / best["board"])},
            "stopped_because": why, "rounds_left": 0 if why else left,
            "rounds": [{k: r.get(k) for k in ("round", "open", "new_errors", "engine", "seconds")}
                       | ({"state": r["state"]} if r.get("state") else {}) for r in rounds]}


def _checked(pcb: Path, patch) -> tuple[dict | None, dict | None]:
    """``(record, refusal)`` of the board the patch starts from."""
    if not isinstance(patch, dict):
        return None, _refuse("invalid_patch", "the patch must be a JSON object")
    if pcb.suffix != ".kicad_pcb":
        return None, _refuse("not_a_board", f"{pcb.name} is not a .kicad_pcb")
    record, notes = run_record.read(pcb)
    if not pcb.is_file() and (record is None or record.get("routed_sha256")):
        return None, _refuse("no_such_board", f"{pcb} is not a file", notes=notes)
    if record is None:
        return None, _refuse("no_route_record", "this board has no route record beside it: route "
                             "it with route_with_intent (an empty intent is fine) first",
                             notes=notes)
    if record["input_changed"]:
        return None, _refuse("input_changed", "the board that was routed, or its rules, are gone "
                             "or have changed, so rounds could not be compared; route it afresh",
                             notes=notes)
    return record, None


def _enter(pcb: Path, record: dict, path: Path, max_rounds: int, cli,
           wanted: dict) -> tuple[dict, dict, dict | None]:
    """Give the patch a round and write its row before the route: ``(row, the row of the
    board it starts from, refusal)``. A route that dies has used its round."""
    with _locked(path):
        try:
            doc = _open_loop(pcb, record, path, max_rounds, cli)
        except DrcFailedError as exc:
            return {}, {}, _refuse("drc_failed", f"{exc}; no round was used")
        if doc is None:
            return {}, {}, _refuse("other_loop", "this board is a round of an earlier loop, whose "
                                   "rounds file is gone or was replaced: patch a board of the "
                                   "current loop, or route it afresh")
        state = _state(doc, pcb.parent)
        if state["stopped_because"]:
            return {}, {}, _refuse(
                "loop_over", f"the loop has ended: {state['stopped_because']}. route_with_intent "
                "on the original board starts a new one", **state)
        same = next((r for r in doc["rounds"]
                     if intent_from_dict(r["intent"]).to_dict() == wanted["intent"]), None)
        if same:
            return {}, {}, _refuse("already_tried", f"round {same['round']} ran this very intent; "
                                   "no round was used", **state)
        before = next((r for r in doc["rounds"] if r["board"] == pcb.name), doc["rounds"][0])
        n, stem = len(doc["rounds"]), path.name.removesuffix(SUFFIX)
        if doc["loop"] > 1:
            stem += f".loop{doc['loop']}"         # the boards of the loop before are kept
        row = {"round": n, "from": pcb.name, "board": f"{stem}.round{n}.kicad_pcb", **wanted,
               "state": "running", "open": None, "new_errors": None}
        if n == 1 and path.is_file():
            os.replace(path, path.with_name(f"{path.stem}.{doc['loop'] - 1}.json"))
        doc["rounds"].append(row)
        _save(path, doc)
    return row, before, None


def _leave(path: Path, row: dict, **result) -> dict:
    """Write what came of the round. Returns the rounds file as it now stands."""
    with _locked(path):
        doc = _load(path)
        for r in doc["rounds"]:
            if r["round"] == row["round"]:
                r.pop("state", None)
                r.update(result)
        _save(path, doc)
    return doc


def _grade_round(out: Path, source: Path, cli) -> dict:
    """:func:`_graded`; a board KiCad could not check is kept, and is never clean."""
    try:
        return _graded(out, source, cli)
    except DrcFailedError as exc:
        return {"vias": None, "track_mm": None, "open": None, "new_errors": None,
                "new_errors_by_type": {}, "drc_errors_by_type": None,
                "stage": "drc", "reason": str(exc)}


def patch_route(pcb_path: str, patch: dict, *, route_fn: Callable[..., dict],
                max_rounds: int = DEFAULT_ROUNDS, cli=None) -> dict:
    """Apply ``patch`` to the intent ``pcb_path`` was routed with, route the original board
    again, grade it and record the round. See the module docstring."""
    pcb = Path(pcb_path)
    record, refusal = _checked(pcb, patch)
    if refusal:
        return refusal
    parsed, errors = validate_intent(patch_intent(record.get("intent") or {}, patch))
    if parsed is None:
        return _refuse("invalid_intent", "the patched intent is not valid; no round was used",
                       errors=errors)
    if cli is None:
        from silkrein.core.cli import KiCadCli
        cli = KiCadCli()
    path, intent = rounds_path(pcb, record), parsed.to_dict()
    engine = (parsed.dials and parsed.dials.engine) or record["engine"]
    row, before, refusal = _enter(pcb, record, path, min(max(1, int(max_rounds)), MAX_ROUNDS),
                                  cli, {"patch": patch, "intent": intent, "engine": engine})
    if refusal:
        return refusal
    out, start = path.with_name(row["board"]), time.monotonic()
    try:
        result = route_with_intent(
            str(record["input"]), intent, route_fn=route_fn, engine=record["engine"],
            best_arms=record.get("best_arms"), out_pcb=str(out), loop=path.name,
            **(record.get("route_args") or {}))
    except Exception as exc:
        _leave(path, row, stage="route", reason=f"{type(exc).__name__}: {exc}",
               seconds=round(time.monotonic() - start, 1))
        raise
    row |= {"engine": result.get("engine_chosen") or result.get("engine") or engine,
            "record": _record_id(out), "seconds": round(time.monotonic() - start, 1),
            **({"stage": result.get("stage"), "reason": result.get("reason")}
               if not result.get("ok") else {}),
            **_grade_round(out, record["input"], cli),
            "dials_used": result.get("dials_used"), "intent_ignored": result.get("intent_ignored")}
    row.pop("state")
    doc = _leave(path, row, **row)
    return {"ok": row["open"] is not None, "clean": is_clean(row), "round": row["round"],
            "pcb_out": str(out) if out.is_file() else None,
            **{k: row[k] for k in ("open", "new_errors", "new_errors_by_type", "engine", "vias",
                                   "track_mm", "seconds", "dials_used", "intent_ignored")},
            **{k: row[k] for k in ("stage", "reason") if k in row},
            # the names every graded route uses; the design records read them
            "unconnected_after": row["open"], "drc_errors_by_type": row["drc_errors_by_type"],
            "better": _rank(row) < _rank(before),
            "before": {k: before.get(k) for k in ("round", "open", "new_errors", "engine")},
            **_state(doc, pcb.parent), "rounds_file": str(path)}
