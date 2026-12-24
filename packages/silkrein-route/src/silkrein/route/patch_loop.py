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

import copy
import json
import os
import time
from collections.abc import Callable
from pathlib import Path

from . import run_record
from .explain import new_problems
from .intent import intent_from_dict, validate_intent
from .intent_route import route_with_intent

SUFFIX = ".kicad_mcp.rounds.json"
SCHEMA = 1
DEFAULT_ROUNDS = 3
MAX_ROUNDS = 10
#: The intent's lists of named items; a patch changes them by name.
NAMED = ("net_classes", "diff_pairs", "length_match", "corridors", "keepouts")


def merge(target, patch):
    """RFC 7396 JSON merge patch: objects merge, ``null`` deletes, anything else replaces."""
    if not isinstance(patch, dict):
        return copy.deepcopy(patch)
    out = dict(target) if isinstance(target, dict) else {}
    for key, value in patch.items():
        if value is None:
            out.pop(key, None)
        else:
            out[key] = merge(out.get(key), value)
    return out


def _merge_named(items: list, patch) -> list:
    """Change a list of named items by name. ``patch`` is ``{name: change or null}``, or a list
    of items: one with a known name changes that item, any other is added."""
    out = [copy.deepcopy(i) for i in items or []]
    changes = patch.items() if isinstance(patch, dict) else [
        (i.get("name") if isinstance(i, dict) else None, i) for i in patch]
    for name, change in changes:
        at = next((k for k, i in enumerate(out)
                   if name and isinstance(i, dict) and i.get("name") == name), None)
        if change is None:
            out = [i for k, i in enumerate(out) if k != at]
        elif at is not None:
            out[at] = merge(out[at], change)
        else:
            out.append(merge({"name": name} if name else {}, change))
    return out


def patch_intent(intent: dict, patch: dict) -> dict:
    """``intent`` with ``patch`` applied (:func:`merge`; named lists by name)."""
    named = {k: v for k, v in patch.items() if k in NAMED and isinstance(v, (dict, list))}
    out = merge(intent, {k: v for k, v in patch.items() if k not in named})
    for key, change in named.items():
        out[key] = _merge_named(out.get(key) or [], change)
    return out


# --- the rounds file -----------------------------------------------------------------

def _refuse(error: str, reason: str, **kw) -> dict:
    return {"ok": False, "stage": "patch_route", "error": error, "reason": reason, **kw}


def _save(path: Path, doc: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, indent=1, default=str) + "\n")
    os.replace(tmp, path)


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


def _open_loop(pcb: Path, record: dict, path: Path, max_rounds: int, cli) -> dict:
    """The rounds file, started with the board in hand as round 0."""
    if path.is_file():
        doc = json.loads(path.read_text())
        if doc.get("schema") == SCHEMA:
            return doc
    facts = record.get("facts") or {}
    return {"schema": SCHEMA, "input_sha256": record["input_sha256"], "max_rounds": max_rounds,
            "rounds": [{"round": 0, "board": pcb.name, "patch": None,
                        "intent": record.get("intent") or {}, "engine": record.get("engine_ran"),
                        "seconds": facts.get("route_secs"),
                        **_graded(pcb, record["input"], cli)}]}


def _state(doc: dict, folder: Path) -> dict:
    rounds = doc["rounds"]
    best = min(rounds, key=_rank)
    left = max(0, doc["max_rounds"] - (len(rounds) - 1))
    why = "clean" if is_clean(best) else "round_cap" if not left else None
    return {"best": {k: best.get(k) for k in ("round", "open", "new_errors", "engine")}
            | {"pcb": str(folder / best["board"])},
            "stopped_because": why, "rounds_left": 0 if why else left,
            "rounds": [{k: r.get(k) for k in ("round", "open", "new_errors", "engine", "seconds")}
                       for r in rounds]}


def _checked(pcb: Path, patch) -> tuple[dict | None, dict | None]:
    """``(record, refusal)`` of the board the patch starts from."""
    if not isinstance(patch, dict):
        return None, _refuse("invalid_patch", "the patch must be a JSON object")
    record, notes = run_record.read(pcb)
    if not pcb.is_file() and (record is None or record.get("routed_sha256")):
        return None, _refuse("no_such_board", f"{pcb} is not a file", notes=notes)
    if record is None:
        return None, _refuse("no_route_record", "this board has no route record beside it: route "
                             "it with route_with_intent (an empty intent is fine) first",
                             notes=notes)
    if record["input"] is None or run_record.sha256(record["input"]) != record["input_sha256"]:
        return None, _refuse("input_changed", "the board that was routed is gone or has changed, "
                             "so rounds could not be compared; route it afresh", notes=notes)
    return record, None


def patch_route(pcb_path: str, patch: dict, *, route_fn: Callable[..., dict],
                max_rounds: int = DEFAULT_ROUNDS, cli=None) -> dict:
    """Apply ``patch`` to the intent ``pcb_path`` was routed with, route the original board
    again, grade it and record the round. See the module docstring."""
    pcb = Path(pcb_path)
    record, refusal = _checked(pcb, patch)
    if refusal:
        return refusal
    wanted = patch_intent(record.get("intent") or {}, patch)
    parsed, errors = validate_intent(wanted)
    if parsed is None:
        return _refuse("invalid_intent", "the patched intent is not valid; no round was used",
                       errors=errors)
    if cli is None:
        from silkrein.core.cli import KiCadCli
        cli = KiCadCli()
    path = rounds_path(pcb, record)
    doc = _open_loop(pcb, record, path, min(max(1, int(max_rounds)), MAX_ROUNDS), cli)
    state = _state(doc, pcb.parent)
    if state["stopped_because"]:
        return _refuse("loop_over", f"the loop has ended: {state['stopped_because']}", **state)
    intent = parsed.to_dict()
    same = next((r for r in doc["rounds"]
                 if intent_from_dict(r["intent"]).to_dict() == intent), None)
    if same:
        return _refuse("already_tried", f"round {same['round']} ran this very intent; no round "
                       "was used", **state)
    n = len(doc["rounds"])
    stem = path.name.removesuffix(SUFFIX)
    out = path.with_name(f"{stem}.round{n}.kicad_pcb")
    start = time.monotonic()
    result = route_with_intent(str(record["input"]), intent, route_fn=route_fn,
                               engine=record["engine"], best_arms=record.get("best_arms"),
                               out_pcb=str(out), loop=path.name, **(record.get("route_args") or {}))
    row = {"round": n, "from": pcb.name, "board": out.name, "patch": patch, "intent": intent,
           "engine": result.get("engine_chosen") or result.get("engine")
           or (parsed.dials and parsed.dials.engine) or record["engine"],
           "seconds": round(time.monotonic() - start, 1),
           **_graded(out, record["input"], cli),
           "dials_used": result.get("dials_used"), "intent_ignored": result.get("intent_ignored"),
           **({"stage": result.get("stage"), "reason": result.get("reason")}
              if not result.get("ok") else {})}
    before = next((r for r in doc["rounds"] if r["board"] == pcb.name), doc["rounds"][0])
    doc["rounds"].append(row)
    _save(path, doc)
    return {"ok": row["open"] is not None, "clean": is_clean(row), "round": n,
            "pcb_out": str(out) if out.is_file() else None,
            **{k: row[k] for k in ("open", "new_errors", "new_errors_by_type", "engine", "vias",
                                   "track_mm", "seconds", "dials_used", "intent_ignored")},
            **{k: row[k] for k in ("stage", "reason") if k in row},
            # the names every graded route uses; the design records read them
            "unconnected_after": row["open"], "drc_errors_by_type": row["drc_errors_by_type"],
            "better": _rank(row) < _rank(before),
            "before": {k: before.get(k) for k in ("round", "open", "new_errors", "engine")},
            **_state(doc, pcb.parent), "rounds_file": str(path)}
