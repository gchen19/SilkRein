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

**A routed track narrower than its net's class** (:func:`narrow_class_tracks`,
#246). The check above reads the class DEFINITIONS, so a legal class whose net
the router laid narrower went unreported: Freerouting 2.5's neck retry
(``--router.neck_width_um``, SR-2117) re-routes a connection that failed at class
width at the board's minimum width over its whole length, and its fanout stage's
micro-neckdown (SR-2332) necks to 3/4, 3/5 or 1/2 of the class width. KiCad's DRC
flags neither — a class ``track_width`` is a default, not a constraint. So the
routed board is scanned too: :func:`stamp_routed_track_widths` adds one
``below_floor`` record per (net, width) with ``field: "routed_track_width"``,
the run's total ``length_mm`` and segment count, and a warning.
"""
from __future__ import annotations

import copy
import json
import math
import re
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any

from silkrein.core.run_report import no_report_reason, read_report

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


#: Stages a route stops at with its board on disk, and what is missing or wrong there.
STOPPED_WITH_BOARD = {"isolation_unchecked": "no isolation verdict",
                      "isolation_gate": "isolation violations on the routed board"}


def why_not_ok(result: dict) -> str | None:
    """The reason a route failed. Freerouting's is only in its ``backend_result``."""
    return result.get("reason") or (result.get("backend_result") or {}).get("reason")


def came_with_board(result: dict) -> bool:
    """Did this route bring a board back? A file at its ``out_pcb`` does not say so: KRT copies
    its input there before it starts, and an earlier route may have left one. A route that is
    not ok still has a board when it was refused, or graded and found wanting."""
    return bool(result.get("ok") or result.get("stage") in STOPPED_WITH_BOARD
                or result.get("unconnected_after") is not None or result.get("drc_unrun"))


def _stop_reason(result: dict) -> str:
    stage, why = result.get("stage"), why_not_ok(result)
    return (STOPPED_WITH_BOARD.get(stage, "no routed board")
            + (f" (stage {stage})" if stage else "") + (f": {str(why)[:200]}" if why else ""))


def stopped_with_board(result: dict, out_pcb: Path | str) -> bool:
    """Was this route refused with its board written to ``out_pcb``? A pipeline has to pass
    such a ``stage`` on: under a stage of its own the refusal is lost."""
    return result.get("stage") in STOPPED_WITH_BOARD and Path(out_pcb).exists()


def stamp_clean_verdict(result: Any) -> Any:
    """Make ``drc_clean`` + ``not_clean_reasons`` present on ``result``.

    * graded (``drc_errors_by_type`` / ``unconnected_after`` present):
      ``drc_clean`` is recomputed from them and the reasons listed. A board the
      isolation check refused is not clean, and one it could not check is unknown;
    * routed, but the DRC gave no report (``drc_unrun``, #683): ``drc_clean:
      None`` with that reason;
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
        result.pop("drc_unrun", None)        # an earlier grade failed, this one did not
        if result.get("stage") in STOPPED_WITH_BOARD:
            if not reasons:
                result["drc_clean"] = None if result["stage"] == "isolation_unchecked" else False
            reasons = [*reasons, _stop_reason(result)]
        result["not_clean_reasons"] = reasons
    elif result.get("drc_unrun"):
        result["drc_clean"] = None
        result["not_clean_reasons"] = [result["drc_unrun"]]
    elif not result.get("ok"):
        result["drc_clean"] = False
        result["not_clean_reasons"] = [_stop_reason(result)]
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
        doc = json.loads(pro.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return out
    if not isinstance(doc, dict):
        return out
    from silkrein.core.netclass_floors import (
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


#: KiCad writes widths at 0.1 µm; a track this close under its class is at it.
_WIDTH_TOL_MM = 1e-4
_TRACK_HEAD = re.compile(r"^[ \t]*\((segment|arc)(?![\w])", re.MULTILINE)
_NET_TABLE = re.compile(r'^[ \t]*\(net\s+(\d+)\s+"((?:[^"\\]|\\.)*)"\s*\)', re.MULTILINE)
_PT = re.compile(r"\((start|mid|end)\s+([-\d.eE+]+)\s+([-\d.eE+]+)\)")
_W = re.compile(r"\(width\s+([-\d.eE+]+)\)")
_LAYER = re.compile(r'\(layer\s+"?([^\s()"]+)"?\)')
_NET = re.compile(r'\(net\s+(?:"((?:[^"\\]|\\.)*)"|(\d+))\s*\)')


def _blocks(text: str):
    """Every top-level ``(segment …)`` / ``(arc …)`` block's text."""
    for m in _TRACK_HEAD.finditer(text):
        depth, i, in_str = 0, m.start(1) - 1, False
        while i < len(text):
            ch = text[i]
            if ch == '"':
                in_str = not in_str
            elif not in_str and ch in "()":
                depth += 1 if ch == "(" else -1
                if depth == 0:
                    break
            i += 1
        yield text[m.start(1) - 1:i + 1]


def _track_length(pts: dict) -> float:
    a, b = pts.get("start"), pts.get("end")
    if a is None or b is None:
        return 0.0
    if (c := pts.get("mid")) is not None:           # arc: two chords, close enough
        return math.dist(a, c) + math.dist(c, b)
    return math.dist(a, b)


def _class_widths(doc: dict) -> tuple[dict[str, float], list[tuple[str, str]], dict]:
    ns = doc.get("net_settings") or {}
    widths = {}
    for c in ns.get("classes") or []:
        if isinstance(c, dict) and c.get("name") and isinstance(c.get("track_width"), int | float):
            widths[str(c["name"])] = float(c["track_width"])
    pats = [(str(p.get("pattern")), str(p.get("netclass")))
            for p in ns.get("netclass_patterns") or []
            if isinstance(p, dict) and p.get("pattern") and p.get("netclass")]
    assigned = ns.get("netclass_assignments")
    return widths, pats, assigned if isinstance(assigned, dict) else {}


def _class_of(net: str, pats: list[tuple[str, str]], assigned: dict) -> str:
    if isinstance(assigned.get(net), str):
        return assigned[net]
    if isinstance(assigned.get(net), list) and assigned[net]:
        return str(assigned[net][0])
    for pat, cls in pats:
        if pat == net or fnmatchcase(net, pat):
            return cls
    return "Default"


def narrow_class_tracks(routed_pcb: Path | str, project_pcb: Path | str) -> list[dict]:
    """Tracks on ``routed_pcb`` narrower than the ``track_width`` of their net's
    class in ``project_pcb``'s sibling ``.kicad_pro`` (#246).

    One record per (net, width): ``{netclass, net, field: "routed_track_width",
    value, floor, rule, length_mm, segments, layers}`` — ``value`` the laid width,
    ``floor`` the class width, ``length_mm`` the total length at that width.
    ``[]`` when either file is unreadable. Read-only."""
    try:
        pro = Path(project_pcb).with_suffix(".kicad_pro")
        doc = json.loads(pro.read_text(encoding="utf-8-sig"))
        text = Path(routed_pcb).read_text()
    except (OSError, ValueError):
        return []
    if not isinstance(doc, dict):
        return []
    widths, pats, assigned = _class_widths(doc)
    names = {m.group(1): m.group(2) for m in _NET_TABLE.finditer(text)}
    runs: dict[tuple[str, float], dict] = {}
    for body in _blocks(text):
        w, net = _W.search(body), _NET.search(body)
        if w is None or net is None:
            continue
        name = net.group(1) if net.group(1) is not None else names.get(net.group(2), "")
        cls = _class_of(name, pats, assigned) if name else None
        floor = widths.get(cls) if cls else None
        width = float(w.group(1))
        if floor is None or width >= floor - _WIDTH_TOL_MM:
            continue
        r = runs.setdefault((name, round(width, 4)), {
            "netclass": cls, "net": name, "field": "routed_track_width",
            "value": round(width, 4), "floor": floor,
            "length_mm": 0.0, "segments": 0, "layers": []})
        r["length_mm"] += _track_length({t: (float(x), float(y))
                                         for t, x, y in _PT.findall(body)})
        r["segments"] += 1
        if (lay := _LAYER.search(body)) and lay.group(1) not in r["layers"]:
            r["layers"].append(lay.group(1))
    out = sorted(runs.values(), key=lambda r: (r["net"], r["value"]))
    for r in out:
        r["length_mm"] = round(r["length_mm"], 3)
    return out


#: Prefix of the one warning :func:`stamp_routed_track_widths` adds.
_NARROW_WARNING = "routed track width:"


def stamp_routed_track_widths(result: Any, project_pcb: Path | str | None) -> Any:
    """Add :func:`narrow_class_tracks` of the board in ``result["pcb_out"]`` to
    ``result["netclass_floor_check"]["below_floor"]`` (replacing any earlier
    ``routed_track_width`` records, so it is idempotent) and add one warning
    that counts them and names the worst (length × shortfall).
    A result with no routed board on disk, or no project file, is untouched."""
    if not isinstance(result, dict) or project_pcb is None:
        return result
    routed = result.get("pcb_out") or result.get("out_pcb")
    if not routed or not Path(routed).is_file():
        return result
    if not Path(project_pcb).with_suffix(".kicad_pro").is_file():
        return result
    recs = narrow_class_tracks(routed, project_pcb)
    chk = result.setdefault("netclass_floor_check", {"below_floor": []})
    chk["below_floor"] = [r for r in chk.get("below_floor") or []
                          if r.get("field") != "routed_track_width"] + recs
    warnings = [w for w in result.get("warnings") or []
                if not w.startswith(_NARROW_WARNING)]
    if recs:
        worst = max(recs, key=lambda r: r["length_mm"] * (r["floor"] - r["value"]))
        nets = len({r["net"] for r in recs})
        warnings.append(
            f"{_NARROW_WARNING} {len(recs)} run(s) on {nets} net(s) are narrower than "
            f"their net class (worst: {worst['net']!r}, {worst['length_mm']:g} mm at "
            f"{worst['value']:g} mm, class {worst['floor']:g} mm); see "
            "netclass_floor_check.below_floor. KiCad's DRC checks the board minimum, "
            "not the class width.")
    if warnings or "warnings" in result:
        result["warnings"] = warnings
    return result


def graded_result(before: Any, after: Any, cooperative: dict | None = None,
                  ) -> tuple[dict[str, Any], dict[str, Any]]:
    """``(result keys, drc_verdict)`` of a route from its before / after DRC runs.

    The keys are ``drc_delta``, ``drc_before``, ``drc_after``, the
    :func:`orchestrator.drc_verdict` ones and ``not_clean_reasons``. When the after
    run gave no report the board was not graded (#683): ``drc_clean``,
    ``unconnected_after`` and the error counts are ``None`` and ``drc_unrun`` says
    why, so nothing downstream reads zero errors off a DRC that did not run."""
    from .orchestrator import drc_verdict
    b, a = read_report(before), read_report(after)
    verdict = drc_verdict(b, a, cooperative)
    keys = {"drc_delta": simple_drc_delta(b, a), "drc_before": b, "drc_after": a,
            **verdict["result"]}
    why = no_report_reason(after)
    if why:
        keys["drc_unrun"] = f"not graded: {why}"
        verdict["warning"] = f"the routed board was {keys['drc_unrun']}"
        keys["not_clean_reasons"] = [keys["drc_unrun"]]
    else:
        keys["not_clean_reasons"] = not_clean_reasons(keys["drc_errors_by_type"],
                                                      keys["unconnected_after"])
    return keys, verdict


def simple_drc_delta(before: dict | None, after: dict | None) -> dict:
    """Per-kind before/after counts. Matches the shape used in ipc.move_footprint.
    ``{"checked": False, "reason": …}`` when a side has no report, as there."""
    for side, rep in (("before", before), ("after", after)):
        if rep is None:
            return {"checked": False, "reason": f"the {side} DRC gave no report"}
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
