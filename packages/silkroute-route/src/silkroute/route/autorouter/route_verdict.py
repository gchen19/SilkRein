"""What a route result SAYS about the board it produced (SR-1903).

Two things an agent reads off a route, kept beside the routers rather than in
any one of them:

**The verdict field is ``drc_clean``.** ``ok`` has always meant "the router ran
and produced a board" — every engine arm sets it from the backend's return, and
the only things that flip it afterwards are refusals (the SR-751 isolation gate,
and before SR-1864 a cooperative finish adopted with violations). A board with 18
unconnected items and 14 DRC errors is ``ok: True`` (SR-1898). ``drc_clean``
(SR-1229) is the manufacturability verdict: zero unconnected items AND zero DRC
errors on the routed board, graded by ``kicad-cli pcb drc`` after a refill.
:func:`not_clean_reasons` says why it is False, and :func:`stamp_clean_verdict`
puts both keys on a result that has neither (a route that failed before
grading, or ``verify=False``), so every result an MCP routing tool returns
answers the question in the same two keys.

**A net class below the project's own minimums** (:func:`netclass_floor_check`,
SR-1895's route-side gap). ``build_project`` and ``apply_layout_rules_tool`` clamp
the classes they write, but a hand-made or older ``.kicad_pro`` can still carry
a class whose via or track is under ``board.design_settings.rules`` — and both
routers lay class geometry verbatim. Detection only: the clamp of PR SR-1908 run
on a COPY of each class; the user's project file is never written.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

#: #186: item kinds a router lays. ``items[*].description`` starts with one of
#: these ("Track [GND] on F.Cu, …", "Via [RX] on F.Cu - B.Cu"); pads read
#: "Pad 1 […] of U2", "PTH pad 12 […] of J1", "NPTH pad of J4".
ROUTED_COPPER_ITEMS = ("Track", "Arc", "Via")


def is_pad_only_mask_bridge(v: dict) -> bool:
    """#186: a ``solder_mask_bridge`` whose shared opening holds only pads.

    That is a footprint / mask-margin property no router causes or can fix, so
    routing verdicts read it as a WARNING. A bridge that exposes routed copper
    (a track, arc or via of another net in a pad's opening) stays an ERROR:
    solder can short it at assembly. Classified on ``items[*].description`` —
    the top-level ``description`` is the rule's message and never names an item
    kind."""
    if v.get("type") != "solder_mask_bridge":
        return False
    return not any(str(it.get("description", "")).startswith(ROUTED_COPPER_ITEMS)
                   for it in v.get("items") or [])


def is_routing_error(v: dict) -> bool:
    """Whether a kicad-cli DRC violation counts as an ERROR in a routing verdict:
    ``severity`` error (the default when absent), minus pad-only mask bridges."""
    return str(v.get("severity", "error")) == "error" and not is_pad_only_mask_bridge(v)


def pad_only_mask_bridges(report: dict | None) -> int:
    """How many ERROR-severity pad-only mask bridges :func:`is_routing_error`
    demoted in ``report`` — reported beside the verdict, never dropped."""
    return sum(1 for v in ((report or {}).get("violations") or [])
               if str(v.get("severity", "error")) == "error" and is_pad_only_mask_bridge(v))


def not_clean_reasons(errors_by_type: dict | None, unconnected: int | None) -> list[str]:
    """Why a graded board is not ``drc_clean`` — ``[]`` exactly when it is."""
    out: list[str] = []
    if unconnected:
        out.append(f"{int(unconnected)} unconnected item(s)")
    errs = {t: n for t, n in (errors_by_type or {}).items() if n}
    if errs:
        out.append(f"{sum(errs.values())} DRC error(s): "
                   + ", ".join(f"{t} x{n}" for t, n in sorted(errs.items())))
    return out


def stamp_clean_verdict(result: Any) -> Any:
    """Make ``drc_clean`` + ``not_clean_reasons`` present on ``result``.

    * graded (``drc_errors_by_type`` / ``unconnected_after`` present):
      ``drc_clean`` is recomputed from them and the reasons listed;
    * no board (``ok`` falsy, never graded): ``drc_clean: False`` with the
      stage / reason the route stopped at;
    * produced but not graded (``verify=False``): ``drc_clean: None`` — unknown
      is not clean, and it is not a measured failure either.

    Idempotent; a non-dict is returned untouched."""
    if not isinstance(result, dict):
        return result
    if result.get("drc_errors_by_type") is not None or result.get("unconnected_after") is not None:
        reasons = not_clean_reasons(result.get("drc_errors_by_type"),
                                    result.get("unconnected_after"))
        result["drc_clean"] = not reasons
        result["not_clean_reasons"] = reasons
    elif not result.get("ok"):
        why = result.get("reason") or (result.get("backend_result") or {}).get("reason")
        stage = result.get("stage")
        result["drc_clean"] = False
        result["not_clean_reasons"] = [
            "no routed board" + (f" (stage {stage})" if stage else "")
            + (f": {str(why)[:200]}" if why else "")]
    else:
        result["drc_clean"] = None
        result["not_clean_reasons"] = [
            "not graded — no DRC was run on the routed board (verify=False)"]
    return result


def netclass_floor_check(pcb: Path | str) -> dict:
    """Net classes in ``pcb``'s sibling ``.kicad_pro`` that sit below the
    project's own design-rule minimums.

    Returns ``{checked, below_floor, warnings}``: ``below_floor`` is one record
    per offending field (``{netclass, field, value, floor, rule}``) and
    ``warnings`` one line per class naming the values. ``checked`` is False
    when there is no readable project file (nothing to compare — not a pass).
    Read-only."""
    out: dict[str, Any] = {"checked": False, "below_floor": [], "warnings": []}
    pro = Path(pcb).with_suffix(".kicad_pro")
    try:
        doc = json.loads(pro.read_text())
    except (OSError, ValueError):
        return out
    if not isinstance(doc, dict):
        return out
    from silkroute.core.netclass_floors import (
        clamp_netclass_to_floors,
        project_netclass_floors,
    )
    floors = project_netclass_floors(doc)
    out["checked"] = True
    by_class: dict[str, list[str]] = {}
    for cls in ((doc.get("net_settings") or {}).get("classes") or []):
        if not isinstance(cls, dict):
            continue
        try:
            recs = clamp_netclass_to_floors(copy.deepcopy(cls), floors)
        except (TypeError, ValueError):
            continue
        for r in recs:
            out["below_floor"].append({
                "netclass": r["netclass"], "field": r["field"], "value": r["requested"],
                "floor": r["floor"], "rule": r["rule"]})
            by_class.setdefault(str(r["netclass"]), []).append(
                f"{r['field']} {r['requested']:g} mm < {r['floor']:g} mm ({r['rule']})")
    out["warnings"] = [
        f"net class {name!r} in {pro.name} is below the project's own design-rule "
        f"minimums: {'; '.join(fields)} — the router lays class geometry as written, so "
        "this board routes sub-fab. Fix the class (apply_layout_rules_tool clamps "
        "it) or rebuild the project; the project file was NOT changed."
        for name, fields in by_class.items()]
    return out


def stamp_netclass_floor_check(result: Any, check: dict) -> Any:
    """Put a :func:`netclass_floor_check` on ``result``: the records under
    ``netclass_floor_check`` and each warning (once) in ``warnings``."""
    if not isinstance(result, dict) or not check.get("checked"):
        return result
    result["netclass_floor_check"] = {"below_floor": check["below_floor"]}
    for w in check["warnings"]:
        if w not in (result.get("warnings") or []):
            result.setdefault("warnings", []).append(w)
    return result


def simple_drc_delta(before: dict, after: dict) -> dict:
    """Per-kind before/after counts. Matches the shape used in ipc.move_footprint."""
    out: dict[str, Any] = {"by_kind": {}, "totals": {}}
    for kind in ("violations", "unconnected_items"):
        b = before.get(kind, []) if isinstance(before, dict) else []
        a = after.get(kind, []) if isinstance(after, dict) else []
        out["by_kind"][kind] = {
            "before_count": len(b),
            "after_count": len(a),
            "net": len(a) - len(b),
        }
    out["totals"] = {
        "before": sum(d["before_count"] for d in out["by_kind"].values()),
        "after": sum(d["after_count"] for d in out["by_kind"].values()),
    }
    out["totals"]["net"] = out["totals"]["after"] - out["totals"]["before"]
    return out
