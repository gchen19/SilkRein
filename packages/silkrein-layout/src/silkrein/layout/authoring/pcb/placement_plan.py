"""#370 — the placement PLAN: where every part goes, and why, before a board exists.

``build_pcb`` parses the spec, places it and writes the ``.kicad_pcb`` in one
call, so a placement could not be read, checked or edited without emitting a
board. :func:`plan_placement` runs the same first half (:func:`board_emit.plan_board`)
and returns it as data::

    {"kind": "silkrein.placement_plan", "version": 1, "project": "<stem>",
     "placed": bool,                      # did the board placer run
     "frame": "...",
     "outline": {"source", "rect_mm", "polygon"?},
     "parts": {ref: {"x_mm", "y_mm", "rotation_deg", "layer", "footprint",
                     "source"}},
     "sources": {source: count},
     "placement": {...},                  # the placer's own verdict, when it ran
     "rules": {...},                      # placement_rules.check_plan_rules
     "ok": bool, "errors": int, "warnings": int, "build_warnings": [...]}

``source`` says who decided a pose: ``constraints`` (a hard anchor in the
``.constraints.json`` sidecar), ``spec`` (``pcb_at_mm`` held while the rest was
placed — or every part, when the placer did not run), ``anchor`` (a recipe or
caller anchor), ``placer`` (auto-placed).

The plan is an OUTPUT of placement. It goes back in through the spec's own
pose fields: :func:`apply_placement_plan` writes each planned pose into a copy
of the spec as ``pcb_at_mm`` / ``pcb_rotation_deg`` / ``layer``, and that spec
built with ``place_board=False`` emits the planned board. For a plan of a
``placement`` block leave ``place_board`` unset: the board is the same, and the
build judges it (#1207), which ``False`` skips. So plan → edit →
check → build round-trips without a second input format.
"""
from __future__ import annotations

import copy
import dataclasses
import json
from collections import Counter
from collections.abc import Sequence
from pathlib import Path

from .emit_geom import _effective_pose
from .placement_rules import check_plan_rules

PLAN_KIND = "silkrein.placement_plan"
#: What plans written before the rename to SilkRein say; still read.
LEGACY_PLAN_KIND = "silkroute.placement_plan"  # legacy-name
PLAN_VERSION = 1
PLAN_SUFFIX = ".placement.json"
_FRAME = "board mm, y down; x_mm / y_mm is the footprint ORIGIN as the board file stores it"
#: the placer-report keys a plan keeps (its verdict, not its diagnostics)
_REPORT_KEYS = ("strategy", "placer", "legal", "courtyard_overlaps", "off_board_parts",
                "locked_overlaps", "locked_collisions", "movable_overlaps", "locked_off_board",
                "hpwl",
                "locked_anchors", "held_explicit_pose", "auto_placed",
                "decouplers_far", "pcb_pose_overridden", "constraints",
                "constraints_not_applied", "options_not_used", "channels", "isolation")


class PlacementPlanError(ValueError):
    """A plan file that cannot be read or does not belong to this spec."""


def plan_path_for(out_path: Path | str) -> Path:
    """``<stem>.placement.json`` beside the board ``out_path``."""
    p = Path(out_path)
    return p.with_name(p.stem + PLAN_SUFFIX)


def _r(v: float) -> float:
    return round(float(v), 4)


def _sidecar(out_path):
    from silkrein.core.constraints import constraints_path_for, load_constraints
    try:
        return load_constraints(constraints_path_for(out_path))
    except Exception:            # an unreadable sidecar already failed the plan
        return None


def _asked(spec, out_path):
    """The constraints the placer had: the sidecar's, and the poses the spec itself gives."""
    from ..pcb_writer import parse_spec
    from .explicit_pose_hold import hold_explicit_poses
    held, _ = hold_explicit_poses(parse_spec(spec, strict=False), place_board=True,
                                  extra_constraints=_sidecar(Path(out_path)), out_path=out_path)
    return held


def _sources(bp, sidecar, anchor_refs=frozenset()) -> dict[str, str]:
    """``{ref: source}`` for the plan's parts. ``anchor_refs`` are the parts a
    caller's anchors (layout recipes, #381) placed."""
    refs = list(dict.fromkeys(p.ref for p in bp.circuit.parts))
    if not bp.place_board or bp.placement_report is None:
        return dict.fromkeys(refs, "spec")
    report = bp.placement_report
    locked = set(report.get("locked_anchors") or ())
    held = report.get("held_explicit_pose") or {}
    kept = set(held.get("held_refs") or ()) - set(held.get("not_kept") or ())
    pinned = {ref for ref, c in (getattr(sidecar, "fixed", None) or {}).items()
              if (c.x_mm is not None and c.y_mm is not None) or c.edge or c.region}
    auto = report.get("auto_placed") or {}
    held_by_guard = set(auto.get("held_refs") or ())
    out = {}
    for ref in refs:
        if ref in pinned:
            out[ref] = "constraints"
        elif ref in kept or ref in held_by_guard:
            out[ref] = "spec"
        elif ref in locked or ref in anchor_refs:
            out[ref] = "anchor"
        else:
            out[ref] = "placer"
    return out


def _outline(bp) -> tuple[dict, bool]:
    board = bp.board
    requested = board is not None and (
        board.size_mm is not None or board.outline_polygon is not None)
    out = {"source": "parts", "rect_mm": [_r(v) for v in bp.outline_bbox]}
    if requested:
        out["source"] = "size_mm" if board.size_mm is not None else "outline_polygon"
        if bp.outline_polygon:
            out["polygon"] = [[_r(x), _r(y)] for x, y in bp.outline_polygon]
        if board.cutouts:
            out["cutouts"] = [{"name": c.name, "polygon": [[_r(x), _r(y)] for x, y in c.polygon]}
                              for c in board.cutouts]
    else:
        out["note"] = ("no outline requested: rect_mm is the box Edge.Cuts "
                       "follows at the outline margin: the pads, or a courtyard "
                       "that reaches past the margin")
    return out, requested


def plan_from_board_plan(bp, out_path, *, rules: bool = True, clearance=None,
                         anchor_refs=frozenset(), overridden=()) -> dict:
    """The plan dict for a :class:`board_emit._BoardPlan` (module docstring).
    ``overridden``: parts whose ``.constraints.json`` entry the spec's ``placement``
    block won over, when no placer ran to report them (#162)."""
    out_path = Path(out_path)
    sidecar = _sidecar(out_path)
    lost = (bp.placement_report or {}).get("constraints_overridden") or overridden
    if lost and sidecar is not None:      # #162: the spec's placement block won over these
        sidecar = dataclasses.replace(
            sidecar, fixed={r: c for r, c in sidecar.fixed.items() if r not in lost})
    sources = _sources(bp, sidecar, anchor_refs)
    parts: dict[str, dict] = {}
    for p in bp.circuit.parts:
        if p.ref in parts:
            continue
        x, y, rot = _effective_pose(p)
        parts[p.ref] = {"x_mm": _r(x), "y_mm": _r(y), "rotation_deg": _r(rot),
                        "layer": str(p.layer), "footprint": p.footprint,
                        "source": sources[p.ref]}
    outline, requested = _outline(bp)
    plan: dict = {"kind": PLAN_KIND, "version": PLAN_VERSION, "project": out_path.stem,
                  "placed": bool(bp.place_board and bp.placement_report is not None),
                  "frame": _FRAME, "outline": outline, "parts": parts,
                  "sources": dict(sorted(Counter(sources.values()).items()))}
    if bp.placement_report is not None:
        plan["placement"] = {k: bp.placement_report[k] for k in _REPORT_KEYS
                             if k in bp.placement_report}
    if rules:
        if clearance is None:
            from . import clearance_rules
            clearance = clearance_rules.for_board(out_path, bp.circuit)
        from .floorplan.verdict import by_shape
        verdict = check_plan_rules(
            bp.circuit, outline_bbox=bp.outline_bbox, outline_polygon=bp.outline_polygon,
            outline_requested=requested, constraints=sidecar, clearance=clearance,
            shapes=by_shape(bp.circuit, clearance))
        plan["rules"] = verdict["rules"]
        plan["measured"] = verdict["measured"]
        plan["verdict_basis"] = verdict["verdict_basis"]
        plan["errors"], plan["warnings"] = verdict["errors"], verdict["warnings"]
        plan["ok"] = verdict["ok"]
    plan["build_warnings"] = list(bp.warnings_out)
    if bp.skipped_parts:
        plan["skipped_parts"] = list(bp.skipped_parts)
    return plan


def plan_placement(spec, out_path, *, rules: bool = True, write: bool = False,
                   said: Sequence[str] = (), **build_pcb_kwargs) -> dict:
    """Plan the board ``build_pcb(spec, out_path, **build_pcb_kwargs)`` would emit,
    without emitting it. ``write=True`` also writes ``<stem>.placement.json``
    beside ``out_path`` (``plan["path"]``). Nothing else is written. ``said``: what the caller
    has to say about the spec it hands over, for ``build_warnings``."""
    from .board_emit import plan_board
    bp = plan_board(spec, out_path, **build_pcb_kwargs)
    plan = plan_from_board_plan(bp, out_path, rules=rules)
    plan["build_warnings"] += said
    if write:
        path = plan_path_for(out_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(plan, indent=1) + "\n", encoding="utf-8")
        plan["path"] = str(path)
    return plan


def load_placement_plan(path: Path | str) -> dict:
    try:
        plan = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        msg = f"{path}: cannot read placement plan: {exc}"
        raise PlacementPlanError(msg) from exc
    msg = None
    if not isinstance(plan, dict) or plan.get("kind") not in (PLAN_KIND, LEGACY_PLAN_KIND):
        msg = f"{path}: not a {PLAN_KIND} file"
    elif plan.get("version") != PLAN_VERSION:
        msg = (f"{path}: placement plan version {plan.get('version')!r}, "
               f"this build reads {PLAN_VERSION}")
    elif not isinstance(plan.get("parts"), dict):
        msg = f"{path}: 'parts' must be an object"
    if msg:
        raise PlacementPlanError(msg)
    return plan


def apply_placement_plan(spec: dict, plan: dict) -> tuple[dict, dict]:
    """A copy of ``spec`` with every planned pose written into its parts as
    ``pcb_at_mm`` / ``pcb_rotation_deg`` / ``layer``, plus ``{applied,
    not_in_plan, not_in_spec}``. Build the returned spec with
    ``place_board=False`` to emit exactly the planned board; after a ``placement``
    block leave it unset, so that the build judges the plan too. A part the plan
    does not name keeps the pose the spec gave it and is listed — it is not
    placed silently."""
    out = copy.deepcopy(spec)
    by_block = out.pop("placement", None) is not None
    if by_block or (plan.get("placement") or {}).get("strategy") == "floorplan":
        # #162: the plan has the floorplan's poses; they are judged as it placed them
        out["_by_shape"] = True
    planned = plan.get("parts") or {}
    applied, missing = [], []
    for part in out.get("parts") or []:
        ref = part.get("ref")
        pose = planned.get(ref)
        if pose is None:
            if ref not in missing:
                missing.append(ref)
            continue
        try:
            part["pcb_at_mm"] = [float(pose["x_mm"]), float(pose["y_mm"])]
            part["pcb_rotation_deg"] = float(pose.get("rotation_deg", 0.0))
        except (KeyError, TypeError, ValueError) as exc:
            msg = f"placement plan: bad pose for {ref}: {exc}"
            raise PlacementPlanError(msg) from exc
        if pose.get("layer"):
            part["layer"] = pose["layer"]
        if ref not in applied:
            applied.append(ref)
    spec_refs = {p.get("ref") for p in out.get("parts") or []}
    return out, {"applied": applied, "not_in_plan": missing,
                 "not_in_spec": sorted(r for r in planned if r not in spec_refs)}


def check_placement_plan(spec: dict, plan: dict, out_path, **build_pcb_kwargs) -> dict:
    """Re-check a (possibly edited) plan against ``spec``: apply its poses, parse
    and pin-bind as the build would with the placer OFF, and run the rules.
    Returns a plan dict (its ``parts`` are the applied poses, ``source`` kept
    from ``plan``) with ``applied`` added."""
    from .board_emit import plan_board
    posed, applied = apply_placement_plan(spec, plan)
    kw = dict(build_pcb_kwargs, place_board=False)
    bp = plan_board(posed, out_path, **kw)
    rows, overridden, gap = None, (), None
    block, was = spec.get("placement"), plan.get("placement") or {}
    if block is not None or was.get("strategy") == "floorplan":
        # #162: the poses changed, the constraints did not
        from .floorplan.from_circuit import brief_warnings, rows_at
        circuit = dataclasses.replace(bp.circuit, placement=block or {})
        rows, overridden, gap = rows_at(circuit, _asked(spec, out_path))
    out = plan_from_board_plan(bp, out_path, overridden=overridden)
    old = plan.get("parts") or {}
    for ref, row in out["parts"].items():
        if ref in old and old[ref].get("source"):
            row["source"] = old[ref]["source"]
    out["sources"] = dict(sorted(Counter(r["source"] for r in out["parts"].values()).items()))
    out["applied"] = applied
    if rows is not None:
        out["placement"] = {"strategy": "floorplan", "constraints": rows, "isolation": gap}
        if "placer" in was:
            out["placement"]["placer"] = was["placer"]
        out["build_warnings"] += brief_warnings(out["placement"])
    if applied["not_in_plan"]:
        out["build_warnings"].append(
            "placement plan names no pose for: " + ", ".join(applied["not_in_plan"])
            + " — they keep the spec's pose"
            + (", and the default placer places those on one point" if rows is not None else ""))
    return out
