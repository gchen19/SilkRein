"""A bounded loop of intent patches (#143).

An agent reads ``explain_route``, sends a small change to the intent, and the ORIGINAL board
is routed again under it. Every round has its own board file, and one file beside the first
routed board, ``<stem>.kicad_mcp.rounds.json``, lists every round: the patch, the whole
intent, the score, and which board is the best so far.

* **The cap is set once**, by the first patch, and holds for the whole loop.
* **The score is taken under the original board's rules.** A patch that lowers a clearance
  gains nothing: KiCad still grades the copper against the rule the board states.
* **Clean means no open net and no new error.** ``drc_clean`` stays false on a board whose
  own pads or outline break a rule, which no route can mend. A board the isolation check
  refused is never clean, though the rows it breaks may be there before the route.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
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
#: What a loop's scores hold for: the board that is routed, and the rules it is graded under.
_INPUT = ("input_sha256", "input_rules_sha256")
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
        return (1, 0, 0, 0, 0, 0, 0.0)
    return (0, _refused(row), row["new_errors"] > 0, row["open"], row["new_errors"],
            row.get("vias") or 0, row.get("track_mm") or 0.0)


def _refused(row: dict) -> bool:
    """The route wrote a board and an isolation check would not pass it."""
    from .autorouter.route_verdict import STOPPED_WITH_BOARD
    return row.get("stage") in STOPPED_WITH_BOARD


def is_clean(row: dict) -> bool:
    return row.get("open") == 0 and row.get("new_errors") == 0 and not _refused(row)


def _graded(board: Path, source: Path, cli) -> dict:
    from .autorouter.engines import _count_copper
    record = run_record.read(board)[0]
    if not board.is_file() or not (record and record.get("routed_sha256")):
        return {"vias": None, "track_mm": None, "open": None, "new_errors": None,
                "new_errors_by_type": {}, "drc_errors_by_type": None}
    added, opens, all_types = new_problems(
        source, board, cli, refill=not run_record.fill_is_current(board, record))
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
    return {"schema": SCHEMA, "loop": _last_loop(path) + 1,
            **{k: record.get(k) for k in _INPUT}, "max_rounds": max_rounds,
            "rounds": [{"round": 0, "board": pcb.name, "record": mine, "patch": None,
                        "intent": record.get("intent") or {}, "engine": record.get("engine_ran"),
                        "seconds": facts.get("route_secs"),
                        **({k: facts.get(k) for k in ("stage", "reason")}
                           if _refused(facts) else {}),
                        **_graded(pcb, record["input"], cli)}]}


def _last_loop(path: Path) -> int:
    """The highest loop number with a rounds file or a board here. Counting the files would give
    a number out again after somebody deletes one, and write over the boards of that loop."""
    stem = re.escape(path.name.removesuffix(SUFFIX))
    boards = (re.fullmatch(rf"{stem}(?:\.loop(\d+))?\.round\d+\.kicad_pcb", p.name)
              for p in path.parent.glob("*.kicad_pcb"))
    last = max([0, *(int(p.stem.rpartition(".")[2]) for p in _retired(path)),
                *(int(m[1] or 1) for m in boards if m)])
    doc = _load(path)
    return max(last, int(doc["loop"])) if doc else last + path.is_file()   # one not readable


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


def _no_verdict(row: dict) -> bool:
    """The round says nothing about its intent, so the intent may be tried again: the route
    crashed, KiCad could not check the board, or the rules changed under it."""
    crashed = "record" not in row and not row.get("state")
    return crashed or (row.get("open") is None and row.get("stage") in ("drc", "input_changed"))


def _enter(pcb: Path, record: dict, path: Path, max_rounds: int, cli,
           wanted: dict) -> tuple[dict, dict, dict | None]:
    """Give the patch a round and write its row before the route: ``(row, the rounds file as
    written, refusal)``. A route that dies has used its round."""
    with _locked(path):
        try:
            doc = _open_loop(pcb, record, path, max_rounds, cli)
        except DrcFailedError as exc:
            return {}, {}, _refuse("drc_failed", f"{exc}; no round was used")
        if doc is None:
            return {}, {}, _refuse("other_loop", "this board is a round of an earlier loop, whose "
                                   "rounds file is gone or was replaced: patch a board of the "
                                   "current loop, or route it afresh")
        if any(doc.get(k) != record.get(k) for k in _INPUT):
            return {}, {}, _refuse("input_changed", "this board was routed from another version "
                                   "of the original board or its rules than the loop's first "
                                   "round, so they cannot be compared; route it afresh")
        state = _state(doc, pcb.parent)
        if state["stopped_because"]:
            return {}, {}, _refuse(
                "loop_over", f"the loop has ended: {state['stopped_because']}. route_with_intent "
                "on the original board starts a new one", **state)
        same = next((r for r in doc["rounds"] if not _no_verdict(r)
                     and intent_from_dict(r["intent"]).to_dict() == wanted["intent"]), None)
        if same:
            said = ("has this very intent and is still running, or its process was killed"
                    if same.get("state") else "ran this very intent")
            return {}, {}, _refuse("already_tried", f"round {same['round']} {said}; "
                                   "no round was used", **state)
        n, stem = len(doc["rounds"]), path.name.removesuffix(SUFFIX)
        if doc["loop"] > 1:
            stem += f".loop{doc['loop']}"         # the boards of the loop before are kept
        row = {"round": n, "from": pcb.name, "board": f"{stem}.round{n}.kicad_pcb", **wanted,
               "state": "running", "open": None, "new_errors": None}
        if n == 1 and path.is_file():
            mine = (_load(path) or {"loop": doc["loop"] - 1})["loop"]
            os.replace(path, path.with_name(f"{path.stem}.{mine}.json"))
        doc["rounds"].append(row)
        _save(path, doc)
    return row, doc, None


def _leave(path: Path, row: dict, entered: dict, result: dict) -> dict:
    """Write what came of the round into the file that holds it, and return that file. A
    fresh route may have started another loop meanwhile, and put this one's file aside. When
    no file holds the round any more, ``entered`` answers and nothing is written."""
    def fill(doc: dict) -> bool:
        mine = [r for r in doc["rounds"] if r["board"] == row["board"]]
        for r in mine:
            r.pop("state", None)
            r.update(result)
        return bool(mine)
    with _locked(path):
        for file in (path, *_retired(path)):
            doc = _load(file)
            if doc and fill(doc):
                _save(file, doc)
                return doc
    fill(entered)
    return entered


def _grade_round(out: Path, record: dict, cli) -> dict:
    """:func:`_graded`. A board KiCad could not check, or one graded under rules that changed
    while it was routed, is kept and is never clean. ``record`` is the one the round started
    from, so a change at any time since counts."""
    none = {"vias": None, "track_mm": None, "open": None, "new_errors": None,
            "new_errors_by_type": {}, "drc_errors_by_type": None}
    source = record["input"]
    try:
        graded = _graded(out, source, cli)
    except (DrcFailedError, OSError) as exc:      # OSError: one of the boards is gone
        graded = {**none, "stage": "drc", "reason": str(exc)}
    now = run_record.fingerprint(source) if source.is_file() else {}
    if any(now.get(k) != record.get(k) for k in _INPUT):
        return {**none, "stage": "input_changed", "reason": "the original board or its rules "
                "changed during the round, so it cannot be compared; route it afresh"}
    return graded


def _notes(folder: Path, rows: list[dict]) -> list[str]:
    """What no longer matches the score of ``rows``: a board that was changed since."""
    return [f"round {r['round']}: {n}" for r in {r["round"]: r for r in rows}.values()
            for n in run_record.read(folder / r["board"])[1]]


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
    row, entered, refusal = _enter(pcb, record, path, min(max(1, int(max_rounds)), MAX_ROUNDS),
                                   cli, {"patch": patch, "intent": intent, "engine": engine})
    if refusal:
        return refusal
    from .autorouter.route_verdict import stamp_clean_verdict, why_not_ok
    out, start = path.with_name(row["board"]), time.monotonic()
    try:
        result = route_with_intent(
            str(record["input"]), intent, route_fn=route_fn, engine=record["engine"],
            best_arms=record.get("best_arms"), out_pcb=str(out), loop=path.name,
            **(record.get("route_args") or {}))
    except Exception as exc:
        _leave(path, row, entered, {"stage": "route", "reason": f"{type(exc).__name__}: {exc}",
                                    "seconds": round(time.monotonic() - start, 1)})
        raise
    row |= {"engine": result.get("engine_chosen") or result.get("engine") or engine,
            "record": _record_id(out), "seconds": round(time.monotonic() - start, 1),
            **({"stage": result.get("stage"), "reason": why_not_ok(result)}
               if not result.get("ok") else {}),
            **_grade_round(out, record, cli),
            "dials_used": result.get("dials_used"), "intent_ignored": result.get("intent_ignored")}
    row.pop("state")
    doc = _leave(path, row, entered, row)
    before = next((r for r in doc["rounds"] if r["board"] == pcb.name), doc["rounds"][0])
    left = run_record.read(out)[0] or {}
    came = out.is_file() and bool(left.get("routed_sha256"))
    return stamp_clean_verdict({
        "ok": came, "clean": is_clean(row), "round": row["round"],
        "pcb_out": str(out) if came else None,
        **{k: row[k] for k in ("open", "new_errors", "new_errors_by_type", "engine", "vias",
                               "track_mm", "seconds", "dials_used", "intent_ignored")},
        **{k: row[k] for k in ("stage", "reason") if k in row},
        # the names every graded route uses; the design records read them
        "unconnected_after": row["open"], "drc_errors_by_type": row["drc_errors_by_type"],
        **({"drc_unrun": row["reason"]} if came and row["open"] is None else {}),
        "arms": (left.get("facts") or {}).get("arms"),
        "better": _rank(row) < _rank(before),
        "before": {k: before.get(k) for k in ("round", "open", "new_errors", "engine")},
        **_state(doc, pcb.parent), "rounds_file": str(path),
        "notes": _notes(pcb.parent, [before, min(doc["rounds"], key=_rank)]),
    })
