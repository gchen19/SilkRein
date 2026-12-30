"""What one routed board came from: ``<routed stem>.kicad_mcp.route.json`` (#143).

``route_with_intent`` writes it beside every board it returns, and where the board would
have been when none came back; ``explain_route`` and
``patch_route`` read it. A route result is some 160 KB and is gone when the call ends. This
file keeps what the later questions need: the board that was routed, the intent, what each
router was told, and whether it was stopped. The paths of the boards are relative to the
file, so a moved folder still works.
"""
from __future__ import annotations

import hashlib
import json
import os
import uuid
from pathlib import Path

from silkrein.core.workspace import confine

from .rule_view import rules_view

SUFFIX = ".kicad_mcp.route.json"
SCHEMA = 1
#: What a later question needs from a route result, copied as it is.
_FACTS = ("ok", "stage", "reason", "error", "timed_out", "partial", "budget_spent", "budget_s",
          "route_secs", "krt_progress", "sub_rule_rescued", "unconnected_after",
          "drc_errors_by_type", "drc_errors_added_by_type", "drc_unrun", "refill_failed", "vias",
          "track_mm", "hole_clearance_not_told")
#: Arguments of the route a re-route must repeat.
REPLAY = ("timeout_s", "allow_plane_layer_routing", "route_nets", "cooperative",
          "placement_preflight", "fanout", "fanout_options", "confirm_pour",
          "confirm_width_mm", "derived_rules")


def record_path(pcb: Path | str) -> Path:
    pcb = Path(pcb)
    return pcb.with_name(pcb.stem + SUFFIX)


def sha256(path: Path | str) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def fingerprint(board: Path | str) -> dict:
    """What a route's input is known by: the board file, and the rules KiCad would grade it
    under. Of the project only the rules count (:func:`~.rule_view.rules_view`): KiCad
    rewrites the rest, and fills in its defaults, when somebody saves it."""
    board = Path(board)
    try:
        pro = json.loads(board.with_suffix(".kicad_pro").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        pro = {}
    dru = board.with_suffix(".kicad_dru")
    text = json.dumps(rules_view(pro if isinstance(pro, dict) else {}), sort_keys=True).encode()
    text += dru.read_bytes() if dru.is_file() else b""
    return {"input_sha256": sha256(board), "input_rules_sha256": hashlib.sha256(text).hexdigest()}


def _facts(result: dict) -> dict:
    from .autorouter.route_verdict import why_not_ok
    out = {k: result[k] for k in _FACTS if result.get(k) is not None}
    if not result.get("ok") and (why := why_not_ok(result)):
        out["reason"] = str(why)[:300]
    edge = result.get("edge_keepout") or {}
    if edge:
        out["edge_keepout"] = {k: edge.get(k) for k in
                               ("applied", "reason", "clearance_mm", "path", "unwalled_loops")}
    planes = result.get("plane_layers") or {}
    if planes:
        out["plane_layers"] = {k: planes.get(k) for k in
                               ("layers", "allow_plane_layer_routing", "restricted")}
    if (result.get("derived_rules") or {}).get("not_held"):
        out["derived_rules_not_held"] = result["derived_rules"]["not_held"]
    if result.get("engines"):
        out["arms"] = [{"engine": arm, **{k: row[k] for k in
                        ("ok", "stage", "unconnected", "drc_errors", "route_secs") if k in row},
                        **({"reason": str(row["reason"])[:300]} if row.get("reason") else {})}
                       for arm, row in result["engines"].items()]
    return out


def write(routed: Path | str, *, source: Path | str, engine: str, best_arms, intent: dict,
          result: dict, route_kw: dict, loop: str | None = None, made: bool = True,
          was: dict | None = None, tried: str | None = None) -> Path:
    """Write the record of ``routed``. ``engine``, ``best_arms`` and ``route_kw`` are the
    caller's own arguments, before the intent's dials: a re-route applies the dials again, so
    a patch can take one out. ``tried`` is the engine that was asked for in the end.

    ``was`` is the input's :func:`fingerprint` from before the route, which can take long
    enough for somebody to save the board. ``made``: this route wrote ``routed``; a file an
    earlier route left there is not this route's board."""
    routed, source = Path(routed), Path(source)
    path = record_path(routed)
    lies = sha256(routed) if routed.is_file() else None
    ran = result.get("engine_chosen") or result.get("engine") or tried or engine
    doc = {
        "schema": SCHEMA,
        "route_id": uuid.uuid4().hex,         # two routes that failed alike are still two
        "input_pcb": Path(os.path.relpath(source.resolve(), path.resolve().parent)).as_posix(),
        **(was or fingerprint(source)),
        "routed_sha256": lies if made else None,
        "left_sha256": None if made else lies,       # what lies there is not a routed board
        "engine": engine,
        "engine_ran": ran,
        "best_arms": list(best_arms) if best_arms else None,
        "intent": intent,
        "route_args": {k: route_kw[k] for k in REPLAY if route_kw.get(k) is not None},
        "dials_used": result.get("dials_used") or [],
        "intent_ignored": result.get("intent_ignored") or [],
        "facts": _facts(result),
        **({"loop": loop} if loop else {}),
    }
    path.write_text(json.dumps(doc, indent=1, default=str) + "\n")
    return path


def fill_is_current(pcb: Path | str, record: dict | None) -> bool:
    """Do the pours stored in ``pcb`` belong to its copper? The route that wrote it filled them
    when it had KiCad check the board, and only its record says so."""
    facts = (record or {}).get("facts") or {}
    return bool(facts.get("unconnected_after") is not None and not facts.get("refill_failed")
                and record.get("routed_sha256") == sha256(pcb))


def read(pcb: Path | str) -> tuple[dict | None, list[str]]:
    """``(record, notes)`` of a routed board. ``record["input"]`` is the resolved input
    board, or ``None`` when it is gone, and ``record["input_changed"]`` says whether it or its
    rules are still those of the route. A note says what no longer matches. Raises
    ``ValueError`` when the record leads out of the configured workspace."""
    path, notes = record_path(pcb), []
    try:
        doc = json.loads(path.read_text())
    except FileNotFoundError:
        return None, []
    except (OSError, ValueError) as exc:
        return None, [f"the route record cannot be read: {exc}"]
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA:
        return None, ["the route record has another format"]
    given = doc.get("route_args")                # a file anyone can write: only what a route kept
    doc["route_args"] = {k: given[k] for k in REPLAY if k in given} if isinstance(
        given, dict) else {}
    source = confine((path.parent / str(doc.get("input_pcb"))).resolve())
    here = sha256(pcb) if Path(pcb).is_file() else None
    if not doc.get("routed_sha256") and here and here != doc.get("left_sha256"):
        notes.append("the route its record describes returned no board, so the board that is "
                     "here now came from something else")
        return None, notes
    in_place = source == Path(pcb).resolve() and bool(doc.get("routed_sha256"))
    doc["input"] = source if source.is_file() and not in_place else None
    doc["input_changed"] = True
    if in_place:
        notes.append("the route wrote over the board it was given, so nothing is left to "
                     "compare it with")
    elif doc["input"] is None:
        notes.append("the board that was routed is no longer where the record says")
    else:
        now = fingerprint(source)
        doc["input_changed"] = any(doc.get(k) != v for k, v in now.items())
        if doc["input_changed"]:
            notes.append("the board that was routed, or its rules, have changed since")
    if doc.get("routed_sha256") and here and here != doc["routed_sha256"]:
        notes.append("the routed board has changed since the route; the router's own facts "
                     "may not describe it")
    return doc, notes
