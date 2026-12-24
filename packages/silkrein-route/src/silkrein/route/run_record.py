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
from pathlib import Path

from silkrein.core.workspace import confine

SUFFIX = ".kicad_mcp.route.json"
SCHEMA = 1
#: What a later question needs from a route result, copied as it is.
_FACTS = ("ok", "stage", "reason", "error", "timed_out", "partial", "budget_spent", "budget_s",
          "route_secs", "krt_progress", "sub_rule_rescued", "unconnected_after",
          "drc_errors_by_type", "drc_errors_added_by_type", "vias", "track_mm")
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
    under. Of the project only the rules count: KiCad rewrites the rest when it is opened."""
    board = Path(board)
    try:
        pro = json.loads(board.with_suffix(".kicad_pro").read_text())
    except (OSError, ValueError):
        pro = {}
    rules = [(pro.get("board") or {}).get("design_settings"), pro.get("net_settings")]
    dru = board.with_suffix(".kicad_dru")
    text = json.dumps(rules, sort_keys=True).encode() + (dru.read_bytes() if dru.is_file() else b"")
    return {"input_sha256": sha256(board), "input_rules_sha256": hashlib.sha256(text).hexdigest()}


def _facts(result: dict) -> dict:
    out = {k: result[k] for k in _FACTS if result.get(k) is not None}
    edge = result.get("edge_keepout") or {}
    if edge:
        out["edge_keepout"] = {k: edge.get(k) for k in
                               ("applied", "reason", "clearance_mm", "path")}
    planes = result.get("plane_layers") or {}
    if planes:
        out["plane_layers"] = {k: planes.get(k) for k in
                               ("layers", "allow_plane_layer_routing", "restricted")}
    if (result.get("derived_rules") or {}).get("not_held"):
        out["derived_rules_not_held"] = result["derived_rules"]["not_held"]
    if result.get("engines"):
        out["arms"] = [{"engine": arm, **{k: row[k] for k in
                        ("ok", "stage", "unconnected", "drc_errors", "route_secs") if k in row}}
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
    ran = result.get("engine_chosen") or result.get("engine") or tried or engine
    doc = {
        "schema": SCHEMA,
        "input_pcb": Path(os.path.relpath(source.resolve(), path.resolve().parent)).as_posix(),
        **(was or fingerprint(source)),
        "routed_sha256": sha256(routed) if made and routed.is_file() else None,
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
    source = confine((path.parent / str(doc.get("input_pcb"))).resolve())
    in_place = source == Path(pcb).resolve()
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
    if doc.get("routed_sha256") and Path(pcb).is_file() and sha256(pcb) != doc["routed_sha256"]:
        notes.append("the routed board has changed since the route; the router's own facts "
                     "may not describe it")
    return doc, notes
