"""SR-2551 — the fanout stage: escape area-array balls before a router runs.

Opt-in. ``autoroute`` without ``fanout=`` never imports this module.

What it does, per part:

* **area array** (the detection is ``report_bga_escape``'s) → KRT's
  ``bga_fanout.py``, run on a temp copy at the board's own ``Default`` class
  geometry (``--escalation off``, the project file left alone), with the
  board's poured inner layers forbidden for escape copper and declared as the
  plane plan (``--plane-net-layers``), so supply balls drop to the layers the
  board pours rather than being excluded by name. An inner layer the board's
  layer table declares ``power`` is forbidden too, poured or not (SR-3033).
* **perimeter fine-pitch** (``mode="perimeter"`` / ``"all"``) → the existing
  ``krt_tools/qfp_dogbone_fanout.py`` pre-pass (:func:`fanout_prepass.generate_fanout`),
  restricted to parts that are not area arrays.

**The legality oracle is ``report_bga_escape`` (SR-2550), not the fanout tool.**
Every via KRT places inside a ball field is judged by that report's own site
arithmetic (:func:`bga_escape.via_site_checker`) at the size it would be
stamped at, and the vias kept are checked against each other for hole-to-hole
and copper spacing. A via that does not fit is not stamped, the escape copper
hanging off it goes with it, and the ball's row names the binding rule.

**A supply ball KRT gave no plane drop** (#908). With ``escape_method="auto"``
KRT picks the engine that drops the fewest signal balls, before it lays the
plane drops; since 0.25.0 it can keep the channel result with escape tracks
under supply balls, and leaves those drops to a later plane tap. The stage has
no later tap, so with via-in-pad consent it also runs the under-pad engine and
stamps the result the oracle escapes more balls of. The part's entry says so in
``under_pad_retry``, with the balls only the other result escaped (``given_up``).

An escape track is also judged against every other part's pad on its layer
(SR-2925: a decoupler under the array on the other side).

**Decouplers under the array** (SR-2925, :mod:`.fanout_caps`): after the
fanout, each pad of a two-pad cap on the other side inside the ball field is
connected — through the kept via of its net inside the pad, a stub to one
within reach, or a via of its own — judged by the same arithmetic; the
area-array entry reports it as ``backside_caps``.

**Via-in-pad is a consent item.** A through via on a ball needs a filled and
capped via at the fab. It is stamped only with ``allow_via_in_pad=True`` and
never when the named ``fab_profile`` declares ``supports_via_in_pad: False``;
without consent KRT is told to keep vias off pads
(``--same-net-pad-clearance``) and the balls only a via-in-pad can serve come
back as named refusals.

The escape copper is stamped **locked** on a copy of the caller's board, which
is never written. :func:`route_fanned` routes that copy with the caller's own
route, takes the locks off again on the routed board (SR-2106) and re-grades it
against the caller's board. The verdict is KiCad's DRC in place after a
refill, never KRT's summary.
"""
from __future__ import annotations

import glob
import json
import math
import re
import shutil
import subprocess
import tempfile
import time
from collections import Counter, defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from silkrein.core.authoring.hole_room import pad_hole_need
from silkrein.core.drc import stage_design_rules
from silkrein.core.keepout_zone_flags import shut_areas
from silkrein.core.run_report import timed_out

from . import krt_net_args
from .fanout_caps import _on_layer, _pad_gap, connect_backside_caps, pad_hole_misfit
from .fanout_hole_room import refused_warning
from .fanout_prepass import (
    FanoutCopper,
    _net_id_to_name,
    _parse_segments,
    _parse_vias,
    board_design_rules,
    generate_fanout,
    stamp_fanout,
)
from .routability import _find_krt_dir, _find_krt_python, _resolve_script

MODES = ("bga", "perimeter", "all")
#: ``routed_board`` of a fanout whose copper is on the routed board.
FANNED = "fanned copy"
OPTION_KEYS = ("parts", "allow_via_in_pad", "fab_profile", "escape_method", "timeout_s")
ESCAPE_METHODS = ("auto", "channel", "underpad", "dogbone")
_TOL = 1e-3
#: KRT's ``plane_min_pads``: a net with this many balls on a part is a plane to its fan-out.
PLANE_BALLS = 6
_ROW_KEYS = ("pad", "net", "net_class", "ring", "at", "plane_net")


# ---------------------------------------------------------------------------
# KRT bga_fanout on a temp copy
# ---------------------------------------------------------------------------

def _plane_plan(board, plane_layers: list[str]) -> dict[str, list[str]]:
    plan: dict[str, list[str]] = defaultdict(list)
    for z in board.pours:
        for ly in z["layers"]:
            if z["net"] and ly in plane_layers and ly not in plan[z["net"]]:
                plan[z["net"]].append(ly)
    return {n: lys for n, lys in plan.items() if lys}


def _no_escape_layers(pcb: Path, report: dict) -> list[str]:
    """SR-3033: the inner layers that carry no escape copper, which are the
    report's poured layers plus the ones the board's layer table declares
    ``power``. The routers keep tracks off both (SR-1824, :mod:`.plane_layers`)."""
    from .plane_layers import detect_plane_layers
    planes = list(report["board"]["plane_layers"])
    return planes + [ly for ly, d in detect_plane_layers(pcb)["detail"].items()
                     if d["reason"] == "declared_power" and ly not in planes]


def _krt_cmd(kpy: str, script: Path, src: Path, out: Path, ref: str, rules: dict,
             copper_layers: list[str], plane_layers: list[str], plan: dict,
             method: str, via_in_pad: bool, signals: Sequence[str] = ()) -> list[str]:
    cmd = [kpy, str(script), str(src), "--output", str(out), "--component", ref,
           "--layers", *copper_layers,
           "--layer-costs", *["-1" if c in plane_layers else "1.0" for c in copper_layers],
           "--track-width", str(rules["track_width"]), "--clearance", str(rules["clearance"]),
           "--via-size", str(rules["via_size"]), "--via-drill", str(rules["via_drill"]),
           "--escape-method", method, "--escalation", "off", "--no-fix-drc-settings",
           # -1 = via-in-pad allowed whatever an older project record says;
           # > 0 = KRT plans without a via on any pad (its SR-581).
           "--same-net-pad-clearance", "-1" if via_in_pad else str(rules["clearance"])]
    return [*cmd, *signals] + krt_net_args.plane_net_layers(plan)[0]


def _all_but_planes(part) -> list[str]:
    """``--nets`` naming every net but those with ``PLANE_BALLS`` balls or more on ``part``,
    which is what KRT fans out when it is given no ``--nets`` (#1373).

    Said out loud because KRT 0.26 loses it where it lays a crystal's lines before the
    fan-out (``lines_first``): its filter is then "all but those lines", the planes count as
    signals, and no supply ball gets its via to the plane."""
    balls = Counter(p.net for p in part.pads if p.net)
    planes = sorted(n for n, k in balls.items() if k >= PLANE_BALLS)
    return ["--nets", "*", *("!" + glob.escape(n) for n in planes)] if planes else []


def _krt_summary(stdout: str) -> dict:
    m = re.search(r"^JSON_SUMMARY:\s*(\{.*\})\s*$", stdout, re.MULTILINE)
    if not m:
        return {}
    try:
        got = json.loads(m.group(1))
    except ValueError:
        return {}
    return {k: got.get(k) for k in ("requested", "escaped", "failed", "unescaped_nets",
                                    "drc_grazes", "plane_drop") if k in got}


# ---------------------------------------------------------------------------
# judging what KRT placed
# ---------------------------------------------------------------------------

def _key(pt) -> tuple[int, int]:
    # 0.1 um: KRT writes escape copper on a 0.1 um grid, and a coarser key
    # splits a via from its own stub when a coordinate sits on a rounding edge
    return (round(pt[0] * 1e4), round(pt[1] * 1e4))


def _components(segs: list[dict], vias: list[dict]) -> list[dict]:
    """Same-net copper joined at coincident end points: ``[{net, segs, vias}]``."""
    parent: dict = {}

    def find(a):
        while parent.setdefault(a, a) != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for s in segs:
        a, b = (s["net"], _key(s["start"])), (s["net"], _key(s["end"]))
        parent[find(a)] = find(b)
    for v in vias:
        find((v["net"], _key(v["at"])))
    out: dict = {}
    for s in segs:
        out.setdefault(find((s["net"], _key(s["start"]))),
                       {"net": s["net"], "segs": [], "vias": []})["segs"].append(s)
    for v in vias:
        out.setdefault(find((v["net"], _key(v["at"]))),
                       {"net": v["net"], "segs": [], "vias": []})["vias"].append(v)
    return list(out.values())


def _in_field(arr: dict, pitch: float, at) -> bool:
    lx, ly = arr["part"].to_local(*at)
    x0, y0, x1, y1 = arr["box"]
    h = pitch / 2.0
    return x0 - h <= lx <= x1 + h and y0 - h <= ly <= y1 + h


def _judge_vias(ref: str, vias: list[dict], check, arr: dict, pitch: float, *,
                consent: bool, permitted, fab_profile, kept_before: list[dict],
                pads=()) -> None:
    """Set ``v["verdict"]`` on every via: ``None`` = stamp it, else the refusal.
    ``pads`` are the board's: a via anywhere is held to their holes (#896), one in the
    ball field to the rest of the site arithmetic too."""
    floors = check.floors
    for v in vias:
        v["in_field"] = _in_field(arr, pitch, v["at"])
        v["in_pad"], v["verdict"] = False, None
        bad = pad_hole_misfit(pads, floors, v["net"], v["at"], v["size"], v["drill"])
        if bad is not None:
            margin = bad.pop("margin_mm")
            v["verdict"] = {"reason": "does_not_fit", "binding": bad, "margin_mm": margin}
        if not v["in_field"]:
            continue                       # beyond the field: KiCad's DRC judges the rest
        got = check(ref, v["net"], v["at"][0], v["at"][1], v["size"], v["drill"])
        v["in_pad"], v["on_pad"] = bool(got["in_pad"]), got.get("pad")
        if not got["fits"]:
            v["verdict"] = {"reason": "does_not_fit", "binding": got["binding"],
                            "margin_mm": got["margin_mm"]}
        elif v["in_pad"] and permitted is False:
            v["verdict"] = {"reason": "via_in_pad_not_supported_by_fab",
                            "fab_profile": fab_profile}
        elif v["in_pad"] and not consent:
            v["verdict"] = {"reason": "via_in_pad_not_consented"}
    kept = list(kept_before)
    for v in vias:
        if v["verdict"] is not None:
            continue
        for o in kept:
            d = math.hypot(v["at"][0] - o["at"][0], v["at"][1] - o["at"][1])
            hole = d - (v["drill"] + o["drill"]) / 2.0
            if hole < floors["min_hole_to_hole"] - 1e-6:
                v["verdict"] = {"reason": "does_not_fit", "binding": {
                    "rule": "min_hole_to_hole", "need_mm": floors["min_hole_to_hole"],
                    "actual_mm": round(hole, 4), "against_via_at": list(o["at"])}}
                break
            if o["net"] != v["net"]:
                need = max(check.classes["Default"]["clearance"], floors["min_clearance"])
                gap = d - (v["size"] + o["size"]) / 2.0
                if gap < need - 1e-6:
                    v["verdict"] = {"reason": "does_not_fit", "binding": {
                        "rule": "clearance", "need_mm": need, "actual_mm": round(gap, 4),
                        "against_via_at": list(o["at"])}}
                    break
        else:
            kept.append(v)


def _judge_segments(ref: str, segs: list[dict], vias: list[dict], check, arr: dict,
                    board) -> None:
    """Set ``s["verdict"]`` on every escape track: against the lands of another
    net on the part's own layer (the report's ``channel`` arithmetic, at the
    track as laid) and against the barrels and copper of the kept vias of
    another net (the via hole rule / clearance), and (SR-2925) against every
    other part's pad of another net on the track's layer."""
    floors, classes = check.floors, check.classes
    # SR-2986: a via's barrel against a track is the via-only rule's
    via_hole = floors.get("via_hole_clearance", floors["min_hole_clearance"])
    part = arr["part"]
    part_layer = f"{part.side}.Cu"
    foreign = [v for v in vias if v["verdict"] is None]
    others = _pads_near(board, part.ref, segs)

    def clearance(net_a: str, cls_b: str) -> float:
        ca = str(board.net_class(net_a).get("name", "Default"))
        return max((classes.get(ca) or classes["Default"])["clearance"],
                   (classes.get(cls_b) or classes["Default"])["clearance"],
                   floors["min_clearance"])

    for s in segs:
        s["verdict"] = None
        (x1, y1), (x2, y2) = s["start"], s["end"]
        n = max(1, math.ceil(math.hypot(x2 - x1, y2 - y1) / 0.02))
        pts = [(x1 + (x2 - x1) * i / n, y1 + (y2 - y1) * i / n) for i in range(n + 1)]
        half = s["width"] / 2.0
        worst = None
        if s["layer"] == part_layer:
            local = [part.to_local(*p) for p in pts]
            for b in arr["balls"]:
                if b.net and b.net == s["net"]:
                    continue
                gap = min(b.edge_gap(*p) for p in local) - half
                need = clearance(s["net"], b.cls)
                if gap < need - 1e-6 and (worst is None or gap - need < worst[0]):
                    worst = (gap - need, {"rule": "clearance", "need_mm": round(need, 4),
                                          "actual_mm": round(gap, 4), "against": b.num})
        for pad in others:
            # SR-2925: another part's pad on the track's layer — a decoupler
            # placed under the array on the other side is one
            if (pad.net and pad.net == s["net"]) or not _on_layer(pad.layers, s["layer"]):
                continue
            gap = min(_pad_gap(pad, *p) for p in pts) - half
            need = clearance(s["net"], str(board.net_class(pad.net).get("name", "Default")))
            if gap < need - 1e-6 and (worst is None or gap - need < worst[0]):
                worst = (gap - need, {"rule": "clearance", "need_mm": round(need, 4),
                                      "actual_mm": round(gap, 4), "against": pad.name})
            if not pad.hole:
                continue
            rule, need = pad_hole_need(floors, pad.kind, pad.drill_mm)
            gap = pad.hole.track_gap(s["start"], s["end"]) - half
            if gap < need - 1e-6 and (worst is None or gap - need < worst[0]):
                worst = (gap - need, {"rule": rule, "need_mm": round(need, 4),
                                      "actual_mm": round(gap, 4), "against": pad.name})
        for v in foreign:
            if v["net"] == s["net"]:
                continue
            d = min(math.hypot(p[0] - v["at"][0], p[1] - v["at"][1]) for p in pts) - half
            for rule, need, gap in (
                    ("min_hole_clearance", via_hole, d - v["drill"] / 2.0),
                    ("clearance", clearance(s["net"], "Default"), d - v["size"] / 2.0)):
                if gap < need - 1e-6 and (worst is None or gap - need < worst[0]):
                    worst = (gap - need, {"rule": rule, "need_mm": round(need, 4),
                                          "actual_mm": round(gap, 4),
                                          "against_via_at": list(v["at"])})
        if worst is not None:
            s["verdict"] = {"reason": "does_not_fit", "binding": worst[1],
                            "margin_mm": round(worst[0], 4), "track_layer": s["layer"]}


def _pads_near(board, ref: str, segs: list[dict]) -> list:
    """Pads of parts other than ``ref`` within 2 mm of any of ``segs``."""
    if not segs:
        return []
    xs = [c for s in segs for c in (s["start"][0], s["end"][0])]
    ys = [c for s in segs for c in (s["start"][1], s["end"][1])]
    box = (min(xs) - 2.0, min(ys) - 2.0, max(xs) + 2.0, max(ys) + 2.0)
    return [p for p in board.pads if p.ref != ref
            and box[0] <= p.at[0] <= box[2] and box[1] <= p.at[1] <= box[3]]


def _ball_rows(part: dict, arr: dict, comps: list[dict], *, consent: bool) -> list[dict]:
    """One row per ball the report says must escape: what was stamped for it,
    or why nothing was."""
    balls = {b.num: b for b in arr["balls"]}
    rows = []
    for r in part["rows"]:
        ball = balls[r["pad"]]
        cx, cy = r["at"]
        reach = max(ball.size) / 2.0 + _TOL
        mine = [c for c in comps if c["net"] == r["net"] and any(
            math.hypot(p[0] - cx, p[1] - cy) <= reach
            for p in ([s["start"] for s in c["segs"]] + [s["end"] for s in c["segs"]]
                      + [v["at"] for v in c["vias"]]))]
        row = {k: r[k] for k in _ROW_KEYS if k in r}
        row.update(planned=r["method"], escaped=False, method=None, layers=[], via=None,
                   refused=False, why=None)
        kept = [c for c in mine if c["refusal"] is None]
        if kept:
            c_segs = [s for c in kept for s in c["segs"]]
            c_vias = [v for c in kept for v in c["vias"]]
            vias = sorted(c_vias, key=lambda v: math.hypot(v["at"][0] - cx, v["at"][1] - cy))
            near = vias[0] if vias else None
            row["escaped"] = True
            row["method"] = ("top_layer" if near is None or not near["in_field"] else
                             "via_in_pad" if near["in_pad"] else "dogbone")
            row["layers"] = sorted({s["layer"] for s in c_segs}
                                   | {ly for v in c_vias for ly in v["layers"]})
            if near is not None:
                row["via"] = [round(near["at"][0], 4), round(near["at"][1], 4)]
                row["via_size"] = [near["size"], near["drill"]]
                row["via_on_pad"] = near.get("on_pad") if near["in_pad"] else None
        elif r["method"] == "top_layer":
            # the router reaches it on the part's own layer: not a refusal
            row.update(why={"reason": "left_to_router",
                            "detail": "reachable on the part's own layer; no escape stamped"})
            if mine:
                row["why"]["tool_escape_not_stamped"] = mine[0]["refusal"]
        elif mine:
            row.update(refused=True, why=mine[0]["refusal"])
        elif r["method"] == "blocked":
            row.update(refused=True, why={"reason": "blocked", "binding": r["dogbone"]["binding"]})
        elif r["method"] == "via_in_pad" and not consent:
            row.update(refused=True, why={"reason": "via_in_pad_not_consented",
                                          "dogbone_binding": r["dogbone"]["binding"]})
        else:
            row.update(refused=True, why={
                "reason": "fanout_tool_dropped",
                "detail": f"KRT bga_fanout placed no escape (planned {r['method']})"})
        rows.append(row)
    return rows


# ---------------------------------------------------------------------------
# the stage
# ---------------------------------------------------------------------------

def _fail(pcb: Path, stage: str, reason: str, **extra) -> dict:
    return {"ok": False, "stage": stage, "reason": reason, "pcb_in": str(pcb),
            "copper": {"vias": 0, "segments": 0, "track_mm": 0.0}, "_copper": FanoutCopper(),
            "_locked_uuids": set(), **extra}


def _row_counts(rows: list[dict]) -> dict:
    return {
        "rows": rows, "balls_to_escape": len(rows), "escaped": sum(r["escaped"] for r in rows),
        "refused": sum(r["refused"] for r in rows),
        "left_to_router": sum(not r["escaped"] and not r["refused"] for r in rows),
        "by_method": dict(Counter(r["method"] for r in rows if r["escaped"])),
        "refused_by_reason": dict(Counter(r["why"]["reason"] for r in rows if r["refused"]))}


def _judge_part(entry: dict, part: dict, arr: dict, out_text: str, in_text: str,
                id2name: dict, check, board, *, consent: bool, permitted, fab_profile,
                kept_vias: list[dict], warnings: list[str]) -> tuple[list[dict], list[dict]]:
    """Judge the copper the fanout tool added between ``in_text`` and
    ``out_text`` for one part, fill ``entry`` (rows and counts) and return the
    ``(segments, vias)`` that may be stamped."""
    ref = part["ref"]
    names = _net_id_to_name(out_text) or id2name
    seen_s = set(_parse_segments(in_text, id2name))
    seen_v = set(_parse_vias(in_text, id2name))
    segs = [s for u, s in _parse_segments(out_text, names).items()
            if u not in seen_s and s["net"]]
    vias = [v for u, v in _parse_vias(out_text, names).items()
            if u not in seen_v and v["net"]]
    _judge_vias(ref, vias, check, arr, part["pitch_mm"], consent=consent,
                permitted=permitted, fab_profile=fab_profile, kept_before=kept_vias,
                pads=board.pads)
    _judge_segments(ref, segs, vias, check, arr, board)
    comps = _components(segs, vias)
    keep_s: list[dict] = []
    keep_v: list[dict] = []
    for c in comps:
        bad = [v for v in c["vias"] if v["verdict"] is not None]
        bad_s = [x for x in c["segs"] if x["verdict"] is not None]
        c["refusal"] = (dict(bad[0]["verdict"], via_at=list(bad[0]["at"])) if bad else
                        dict(bad_s[0]["verdict"], track_from=list(bad_s[0]["start"]),
                             track_to=list(bad_s[0]["end"])) if bad_s else None)
        if c["refusal"] is None:
            keep_s += c["segs"]
            keep_v += c["vias"]
    rows = _ball_rows(part, arr, comps, consent=consent)
    n_bad = sum(v["verdict"] is not None for v in vias)
    n_bad_s = sum(x["verdict"] is not None for x in segs)
    entry.update(
        ok=True, **_row_counts(rows),
        vias_placed_by_tool=len(vias), vias_refused_by_oracle=n_bad,
        tracks_placed_by_tool=len(segs), tracks_refused_by_oracle=n_bad_s,
        via_in_pad={"permitted": permitted, "consented": consent,
                    "stamped": sum(v["verdict"] is None and v["in_pad"] for v in vias),
                    "only_escape_for": part["via_in_pad_only"]})
    if n_bad or n_bad_s:
        warnings.append(
            f"{ref}: {n_bad} via(s) and {n_bad_s} track(s) KRT bga_fanout placed were "
            "NOT stamped — report_bga_escape's site arithmetic or the via-in-pad "
            "consent refused them, and the escape hanging off each went with it "
            "(see parts[].rows[].why)")
    return keep_s, keep_v


_TOOL_COUNTS = ("vias_placed_by_tool", "vias_refused_by_oracle", "tracks_placed_by_tool",
                "tracks_refused_by_oracle")


def _dropped_and_vip(entry: dict, arr: dict) -> tuple[list, list]:
    """``(dropped, escaped)`` balls of a judged part for :mod:`.fanout_repair`:
    the signal balls planned for a via-in-pad that KRT left with no escape, and
    the signal balls that escaped through a via in their pad."""
    balls = {b.num: b for b in arr["balls"]}
    signal = [r for r in entry["rows"] if not r.get("plane_net") and r["planned"] == "via_in_pad"]
    dropped = [balls[r["pad"]] for r in signal
               if r["refused"] and r["why"]["reason"] == "fanout_tool_dropped"]
    vip = [balls[r["pad"]] for r in signal if r["escaped"] and r["method"] == "via_in_pad"]
    return dropped, vip


def _repair_part(entry: dict, part: dict, arr: dict, kept: tuple, in_text: str,
                 id2name: dict, check, board, rules: dict, copper_layers: list[str],
                 plane_layers: list[str], *, permitted, fab_profile, kept_vias: list[dict]
                 ) -> tuple[list[dict], list[dict]]:
    """SR-3013: re-plan the balls KRT dropped (:mod:`.fanout_repair`) and keep
    the plan only when the stage's own judge escapes more balls with it and
    loses none. Returns the part's ``(segments, vias)`` to stamp."""
    from .fanout_repair import Planner, ball_via, repair
    dropped, vip = _dropped_and_vip(entry, arr)
    side = f"{arr['part'].side}.Cu"
    layers = [ly for ly in copper_layers if ly not in plane_layers and ly != side]
    if not dropped or not layers:
        return kept
    segs, vias = kept
    one_ball = Counter(b.net for b in arr["balls"] if b.net)
    vip = [b for b in vip if one_ball[b.net] == 1]
    prior_s = list(_parse_segments(in_text, id2name).values())
    prior_v = list(_parse_vias(in_text, id2name).values())
    pitch = part["pitch_mm"]
    by_num = {b.num: b for b in vip}

    def make_planner(ripped: set[str]) -> Planner:
        gone = {by_num[n].net for n in ripped}
        return Planner(arr, pitch, layers, rules, check, board,
                       prior_s + [s for s in segs if s["net"] not in gone], prior_v + vias)

    vias_at = {tuple(round(c, 3) for c in arr["part"].to_local(*v["at"])): v["net"]
               for v in vias + prior_v}
    vias_at.update({tuple(round(c, 3) for c in b.local_at): b.net for b in dropped})
    got, ripped = repair(make_planner, dropped, vip, vias_at)
    if not got:
        return kept
    gone = {by_num[n].net for n in ripped}
    new_s = [s for s in segs if s["net"] not in gone] + [s for v in got.values() for s in v]
    new_v = vias + [ball_via(arr, b, rules) for b in dropped if b.num in got]
    trial: dict = {k: v for k, v in entry.items() if k != "rows"}
    out_text = stamp_fanout(in_text, FanoutCopper(segments=new_s, vias=new_v))
    j = _judge_part(trial, part, arr, out_text, in_text, id2name, check, board,
                    consent=True, permitted=permitted, fab_profile=fab_profile,
                    kept_vias=kept_vias, warnings=[])
    before = {r["pad"] for r in entry["rows"] if r["escaped"]}
    after = {r["pad"] for r in trial["rows"] if r["escaped"]}
    if (trial["vias_refused_by_oracle"] or trial["tracks_refused_by_oracle"]
            or not after > before):
        entry["repair"] = {"tried": sorted(b.num for b in dropped), "kept": False,
                           "ripped": ripped, "escaped_by_plan": sorted(got)}
        return kept
    trial.update({k: entry[k] for k in _TOOL_COUNTS})
    # a ball the plan did not reach keeps the row the tool's copper gave it
    # (the oracle's refusal, say), not the re-judge's "nothing placed"
    orig = {r["pad"]: r for r in entry["rows"]}
    rows = [r if r["escaped"] else orig[r["pad"]] for r in trial["rows"]]
    for r in rows:
        if r["pad"] in got:
            r["escaped_by"] = "fanout_repair"
    trial.update(_row_counts(rows))
    trial["repair"] = {"tried": sorted(b.num for b in dropped), "kept": True,
                       "ripped": ripped, "escaped": sorted(after - before)}
    entry.clear()
    entry.update(trial)
    return j


@dataclass
class _KrtFan:
    """What every ``bga_fanout`` run of one stage call shares."""

    kpy: str
    script: Path
    rules: dict
    copper_layers: list[str]
    plane_layers: list[str]
    plan: dict
    id2name: dict
    check: object
    board: object
    consent: bool
    fab_profile: object

    def run(self, base: dict, part: dict, arr: dict, work: Path, method: str,
            timeout_s: float, kept_vias: list[dict]) -> tuple[dict, tuple, list[str]]:
        """Run KRT on ``work`` with ``method``, judge and repair its copper:
        ``(entry, (segments, vias) to stamp, warnings)``. ``base`` holds the
        entry's fields known before the run; a run that failed has
        ``ok: False`` and no copper."""
        ref, entry = part["ref"], dict(base, escape_method=method)
        permitted = part["nominal"][next(iter(part["nominal"]))]["via_in_pad"]["permitted"]
        in_pad_ok = self.consent and permitted is not False
        warnings: list[str] = []
        with tempfile.TemporaryDirectory(prefix="step_", dir=work.parent) as td:
            out = Path(td) / work.name
            cmd = _krt_cmd(self.kpy, self.script, work, out, ref, self.rules,
                           self.copper_layers, self.plane_layers, self.plan, method, in_pad_ok,
                           _all_but_planes(arr["part"]))
            try:
                proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True,
                                      text=True, timeout=timeout_s, check=False)
            except subprocess.TimeoutExpired:
                entry.update(ok=False, reason=f"bga_fanout timed out after {timeout_s:g} s",
                             rows=[])
                return entry, ([], []), warnings
            if proc.returncode != 0 or not out.exists():
                entry.update(ok=False, reason=f"bga_fanout exited {proc.returncode}",
                             stderr=proc.stderr[-1500:], rows=[])
                return entry, ([], []), warnings
            out_text = out.read_text()
        in_text = work.read_text()
        kept = _judge_part(entry, part, arr, out_text, in_text, self.id2name, self.check,
                           self.board, consent=self.consent, permitted=permitted,
                           fab_profile=self.fab_profile, kept_vias=kept_vias,
                           warnings=warnings)
        if in_pad_ok:
            kept = _repair_part(entry, part, arr, kept, in_text, self.id2name, self.check,
                                self.board, self.rules, self.copper_layers, self.plane_layers,
                                permitted=permitted, fab_profile=self.fab_profile,
                                kept_vias=kept_vias)
        entry["krt"] = _krt_summary(proc.stdout)
        return entry, kept, warnings

    def fan(self, base: dict, part: dict, arr: dict, work: Path, method: str,
            timeout_s: float, kept_vias: list[dict]) -> tuple[dict, tuple, list[str]]:
        """:meth:`run`, and once more with the under-pad engine when KRT's own
        choice left supply balls without a drop (module docstring). Both runs
        together get ``timeout_s``."""
        t0 = time.monotonic()
        first = self.run(base, part, arr, work, method, timeout_s, kept_vias)
        entry = first[0]
        failed = ((entry.get("krt") or {}).get("plane_drop") or {}).get("failed") or 0
        if (method != "auto" or not failed or not entry["ok"]
                or not entry["via_in_pad"]["consented"]
                or entry["via_in_pad"]["permitted"] is False
                or entry["escaped"] == entry["balls_to_escape"]):
            return first
        left = timeout_s - (time.monotonic() - t0)
        retry = {"plane_drops_failed": failed, "escaped_before": entry["escaped"]}
        if left <= 0:
            entry["under_pad_retry"] = dict(retry, kept=False, reason="no time left")
            return first
        second = self.run(base, part, arr, work, "underpad", left, kept_vias)
        other = second[0]
        retry["escaped"] = other.get("escaped")
        if not other["ok"]:
            retry["reason"] = other["reason"]
        best = second if other["ok"] and other["escaped"] > entry["escaped"] else first
        if best is second:       # more balls in all, but it can give one up
            now = {r["pad"] for r in other["rows"] if r["escaped"]}
            retry["given_up"] = [r["pad"] for r in entry["rows"]
                                 if r["escaped"] and r["pad"] not in now]
        best[0]["under_pad_retry"] = dict(retry, kept=best is second)
        return best


def _fan_area_arrays(pcb: Path, report: dict, check, arrays: dict, board, *, refs,
                     consent: bool, fab_profile, method: str, timeout_s: float,
                     warnings: list[str]) -> tuple[list[dict], list[dict], list[dict]]:
    """Run KRT per area array (chained on one temp board) and judge its copper.
    Returns ``(part entries, kept segments, kept vias)``."""
    kdir = _find_krt_dir()
    script = _resolve_script(kdir, "bga_fanout.py")
    kpy = _find_krt_python(kdir) if script else None
    rules = board_design_rules(pcb)
    copper_layers = list(report["board"]["copper_layers"])
    plane_layers = _no_escape_layers(pcb, report)
    plan = _plane_plan(board, plane_layers)
    if undeclared := krt_net_args.plane_net_layers(plan)[1]:
        plan = {n: lys for n, lys in plan.items() if n not in undeclared}
        warnings.append(
            f"poured net(s) {', '.join(undeclared)} not declared to KRT's bga_fanout: it cannot "
            "take a name that starts with '-' beside other nets. Their balls are fanned out as "
            "if the pour were not planned, so one the pour would reach may get its own drop via")
    text = pcb.read_text()
    id2name = _net_id_to_name(text)
    entries, keep_s, keep_v = [], [], []
    with tempfile.TemporaryDirectory(prefix="kicad_mcp_bga_fanout_") as td:
        work = Path(td) / pcb.name
        shutil.copy(pcb, work)
        stage_design_rules(work, rules_from=pcb, exts=(".kicad_pro",))
        shut_areas(work, rules_from=pcb)               # only the escape copper comes back
        text = work.read_text()                        # every part's board starts from it shut
        for part in (p for p in report["parts"] if p["ref"] in refs):
            ref, arr = part["ref"], arrays[part["ref"]]
            base = {"ref": ref, "footprint": part["footprint"], "kind": "area_array",
                    "tool": "krt bga_fanout", "escape_method": method,
                    "pitch_mm": part["pitch_mm"], "pad_mm": part["pad_mm"],
                    "planned_by_method": part["by_method"], "plane_net_layers": plan,
                    "no_escape_layers": plane_layers, "rules": rules}
            if script is None or kpy is None:
                entries.append(dict(
                    base, ok=False, rows=[],
                    reason=f"KRT checkout {kdir} has no bga_fanout.py or "
                    "no venv python (run .github/provision_krt.py)"))
                continue
            krt = _KrtFan(kpy, script, rules, copper_layers, plane_layers, plan, id2name,
                          check, board, consent, fab_profile)
            entry, kept, warned = krt.fan(base, part, arr, work, method, timeout_s, keep_v)
            entries.append(entry)
            warnings += warned
            if not entry["ok"]:
                continue
            keep_s += kept[0]
            keep_v += kept[1]
            # the next part fans a board that carries only what was kept
            keep = FanoutCopper(segments=list(keep_s), vias=list(keep_v))
            work.write_text(stamp_fanout(text, keep))
    return entries, keep_s, keep_v


def _connect_caps(pcb: Path, board, arrays: dict, check, entries: list[dict],
                  segs: list[dict], vias: list[dict], *, consent: bool,
                  warnings: list[str]) -> tuple[list[dict], list[dict]]:
    """SR-2925: connect the decouplers under each fanned array
    (:mod:`.fanout_caps`) and add their copper to what is stamped."""
    text = pcb.read_text()
    id2name = _net_id_to_name(text)
    existing = (list(_parse_segments(text, id2name).values()),
                list(_parse_vias(text, id2name).values()))
    c_segs, c_vias, warn = connect_backside_caps(
        board, arrays, check, entries, rules=board_design_rules(pcb), segs=segs, vias=vias,
        consent=consent, existing=existing)
    warnings.extend(warn)
    return segs + c_segs, vias + c_vias


def _fan_perimeter(pcb: Path, board, array_refs: set[str], refs, timeout_s: float
                   ) -> tuple[dict, list[dict], list[dict]]:
    """The #K1 dogbone pre-pass, for the fine-pitch parts that are not area arrays."""
    exclude = tuple(sorted(board.poured_nets())) or ("GND",)
    kw = {"exclude_nets": exclude, "timeout_s": timeout_s}
    wanted = [r for r in (refs or []) if r not in array_refs] or None
    fo = generate_fanout(pcb, components=wanted, **kw)
    if fo.ok and wanted is None and set(fo.components) & array_refs:
        rest = [c for c in fo.components if c not in array_refs]
        if not rest:
            return ({"kind": "perimeter", "tool": "krt qfp_dogbone_fanout", "ok": True,
                     "components": [], "n_dogbones": 0}, [], [])
        fo = generate_fanout(pcb, components=rest, **kw)
    entry = dict(fo.to_dict(), kind="perimeter", tool="krt qfp_dogbone_fanout",
                 excluded_nets=list(exclude))
    return entry, list(fo.copper.segments), list(fo.copper.vias)


def _via_in_pad_warnings(entries: list[dict], consent: bool, warnings: list[str]
                         ) -> tuple[int, dict]:
    """Append the consent / did-not-run warnings; ``(via-in-pad vias stamped,
    {ref: balls only a via-in-pad can serve})``."""
    arr_entries = [e for e in entries if e.get("kind") == "area_array" and e.get("ok")]
    stamped_vip = sum(e["via_in_pad"]["stamped"] for e in arr_entries)
    needing = {e["ref"]: e["via_in_pad"]["only_escape_for"] for e in arr_entries
               if e["via_in_pad"]["only_escape_for"]}
    if stamped_vip:
        warnings.append(
            f"{stamped_vip} via-in-pad via(s) stamped at the caller's consent "
            "(allow_via_in_pad=True): each needs a filled and capped via at the fab — "
            "see via_in_pad.cost")
    elif needing and not consent:
        n = sum(len(v) for v in needing.values())
        warnings.append(
            f"{n} ball(s) can only be escaped by a via in the pad at this board's rules "
            f"({', '.join(f'{r}: {len(p)}' for r, p in needing.items())}); none was stamped. "
            "Pass allow_via_in_pad=True to consent to the filled-via process, or change the "
            "rules (report_bga_escape names the fix)")
    warnings.extend(f"fanout of {e.get('ref') or e['kind']} did not run: {e['reason']}"
                    for e in entries if e.get("ok") is False)
    return stamped_vip, needing


def fanout_board(
    pcb: Path | str,
    out_pcb: Path | str,
    *,
    mode: str = "bga",
    parts: list[str] | None = None,
    allow_via_in_pad: bool = False,
    fab_profile: str | None = None,
    escape_method: str = "auto",
    timeout_s: float = 180.0,
    verify: bool = True,
    cli=None,
    planner=None,
) -> dict:
    """Stamp locked escape copper on a copy of ``pcb`` at ``out_pcb`` (module
    docstring). ``planner`` is the escape plan to read (core's
    ``escape_plan.EscapePlanner``, which layout implements); ``None`` takes the
    registered one. ``pcb`` is never written. Returns ``{ok, pcb_in, pcb_out, mode,
    parts[], via_in_pad, copper, warnings}`` plus, with ``verify``, ``drc_delta``
    / ``drc_errors_by_type`` / ``drc_errors_added_by_type`` / ``unconnected_after``
    from KiCad's DRC on the refilled fanned board against ``pcb``'s own rules.
    ``parts[]`` rows for an area array are per ball: ``escaped``, ``method``
    (``top_layer`` | ``dogbone`` | ``via_in_pad``), ``layers``, ``via``,
    ``refused`` and ``why``; ``planned`` is ``report_bga_escape``'s method.
    Keys starting ``_`` are for :func:`route_fanned`, not for a caller."""
    from silkrein.core.escape_plan import BoardUnreadable
    from silkrein.core.escape_plan import planner as registered_planner

    from .residual_route import locked_copper_uuids

    pcb, out_pcb = Path(pcb).resolve(), Path(out_pcb).resolve()
    if mode not in MODES:
        return _fail(pcb, "options", f"fanout mode {mode!r} not known (accepted: {list(MODES)})")
    if escape_method not in ESCAPE_METHODS:
        return _fail(pcb, "options", f"escape_method {escape_method!r} not known "
                     f"(accepted: {list(ESCAPE_METHODS)})")
    if out_pcb == pcb:
        return _fail(pcb, "options", "out_pcb is the input board; the input is never written")
    plan = planner if planner is not None else registered_planner()
    try:
        board = plan.read_placed_board(pcb)
    except BoardUnreadable as exc:
        return _fail(pcb, "read_board", str(exc))
    report = plan.report_bga_escape(pcb, fab_profile=fab_profile, board=board)
    if not report.get("ok"):
        return _fail(pcb, "escape_report", str(report.get("reason")))
    check, arrays = plan.via_site_checker(pcb, board=board)
    array_refs = set(arrays)
    refs = [r for r in (parts or sorted(array_refs)) if r in array_refs]
    warnings: list[str] = []
    entries: list[dict] = []
    segs: list[dict] = []
    vias: list[dict] = []
    if mode in ("bga", "all") and refs:
        entries, segs, vias = _fan_area_arrays(
            pcb, report, check, arrays, board, refs=refs, consent=bool(allow_via_in_pad),
            fab_profile=fab_profile, method=escape_method, timeout_s=timeout_s,
            warnings=warnings)
        segs, vias = _connect_caps(pcb, board, arrays, check, entries, segs, vias,
                                   consent=bool(allow_via_in_pad), warnings=warnings)
    if mode in ("perimeter", "all"):
        entry, p_segs, p_vias = _fan_perimeter(pcb, board, array_refs, parts, timeout_s)
        entries.append(entry)
        warnings += refused_warning(entry.get("refused_for_hole_room"))
        segs += p_segs
        vias += p_vias
    copper = FanoutCopper(segments=segs, vias=vias)
    text = pcb.read_text()
    fanned = stamp_fanout(text, copper)
    out_pcb.parent.mkdir(parents=True, exist_ok=True)
    out_pcb.write_text(fanned)
    stage_design_rules(out_pcb, rules_from=pcb)

    stamped_vip, needing = _via_in_pad_warnings(entries, bool(allow_via_in_pad), warnings)
    result = {
        "ok": True, "pcb_in": str(pcb), "pcb_out": str(out_pcb), "mode": mode,
        "area_arrays": sorted(array_refs), "parts": entries,
        "via_in_pad": {"consented": bool(allow_via_in_pad), "fab_profile": report["fab_profile"],
                       "stamped": stamped_vip, "only_escape_for": needing,
                       "cost": report["via_in_pad_cost"]},
        "copper": {"vias": len(vias), "segments": len(segs), "locked": True,
                   "track_mm": round(sum(math.hypot(s["end"][0] - s["start"][0],
                                                    s["end"][1] - s["start"][1])
                                         for s in segs), 2)},
        "warnings": warnings,
        "_copper": copper,
        "_locked_uuids": locked_copper_uuids(fanned) - locked_copper_uuids(text),
    }
    if not array_refs and mode == "bga":
        warnings.append("no area-array part on this board: nothing to fan out (mode='bga')")
    if verify and copper:
        from silkrein.core.cli import KiCadCli

        from .engines import grade_routed
        with tempfile.TemporaryDirectory(prefix="kicad_mcp_fanout_grade_") as td:
            # graded on a copy: the refill rewrites the file it grades, and the
            # board handed on is the caller's bytes plus the stamped blocks
            graded = Path(td) / pcb.name
            shutil.copy(out_pcb, graded)
            stage_design_rules(graded, rules_from=pcb)
            g = grade_routed(pcb, graded, cli or KiCadCli(), workdir=Path(td))
        result.update({k: g.get(k) for k in (
            "drc_delta", "drc_errors_by_type", "drc_errors_added_by_type",
            "unconnected_after", "drc_unrun") if k in g})
    return result


def public(result: dict) -> dict:
    """``result`` without the keys only :func:`route_fanned` uses."""
    return {k: v for k, v in result.items() if not k.startswith("_")}


# ---------------------------------------------------------------------------
# fanout, then the caller's route
# ---------------------------------------------------------------------------

def route_fanned(
    route: Callable[[str, str], dict],
    pcb_path: Path | str,
    target: Path | str,
    *,
    fanout: str,
    fanout_options: dict | None = None,
    verify: bool = True,
    engine: str = "freerouting",
    fr_version: str | None = None,
    planner=None,
) -> dict:
    """``autoroute(fanout=…)``: fan ``pcb_path`` out on a temp copy, hand that
    copy to ``route(pcb_in, out_pcb)`` (the caller's whole route, any engine),
    take the fanout's locks off the routed board, and grade it against
    ``pcb_path`` — the caller's board is the honest "before", not the fanned
    copy. ``result["fanout"]`` is :func:`fanout_board`'s report plus
    ``copper_survived`` and ``unlocked``. A fanout that stamped nothing routes
    the caller's board as it is and says so. ``planner`` goes to :func:`fanout_board`."""
    from .engines import fr_fit_for_locked_copper, grade_routed
    from .residual_route import unlock_copper
    from .route_verdict import stamp_clean_verdict

    pcb = Path(pcb_path).resolve()
    opts = dict(fanout_options or {})
    mode = "bga" if fanout is True else str(fanout)
    unknown = sorted(set(opts) - set(OPTION_KEYS))
    if mode not in MODES or unknown:
        why = (f"fanout {fanout!r} not known (accepted: {list(MODES)})" if mode not in MODES
               else f"fanout_options {unknown} not known (accepted: {list(OPTION_KEYS)})")
        return stamp_clean_verdict({"ok": False, "stage": "fanout_options",
                                    "error": "bad_fanout_option", "reason": why,
                                    "pcb_in": str(pcb)})
    if engine not in ("krt", "krt_guarded"):
        fit, why = fr_fit_for_locked_copper(fr_version)
        if not fit:
            return stamp_clean_verdict({
                "ok": False, "stage": "fr_unfit_for_locked_copper", "pcb_in": str(pcb),
                "fr_version": fr_version, "reason": "the fanout copper is locked and " + why})
    with tempfile.TemporaryDirectory(prefix="kicad_mcp_fanout_stage_") as td:
        fanned = Path(td) / "fanned" / pcb.name
        fo = fanout_board(pcb, fanned, mode=mode, verify=verify, planner=planner, **opts)
        summary = public(fo)
        summary["pcb_out"] = None            # the fanned copy is a temp file, gone on return
        # a copy KiCad had no time to check is routed all the same: the routed board is graded
        lost = fo.get("drc_unrun")
        unread = bool(lost) and not timed_out(lost)
        if not fo["ok"] or not fo["_copper"] or unread:
            bare, why = not fo.get("_copper"), fo.get("reason") or lost
            result = route(str(pcb), str(target))
            if isinstance(result, dict):
                summary["routed_board"] = (
                    f"input (the fanout {'stamped nothing' if bare else 'was not used'})")
                result["fanout"] = summary
                result.setdefault("warnings", [])
                result["warnings"] = [
                    *(result["warnings"] or []),
                    f"fanout {'stamped no copper' if bare else 'was not used'}"
                    + (f" ({why})" if why else "")
                    + "; the board was routed as it is",
                    # those of a copy that was thrown away are not about this board
                    *((summary.get("warnings") or []) if bare else [])]
            return result
        result = route(str(fanned), str(target))
        if not isinstance(result, dict):
            return result
        result["pcb_in"] = str(pcb)
        out = Path(result.get("pcb_out") or target)
        if out.exists():
            uuids = fo["_locked_uuids"]
            routed_text = out.read_text()
            summary["copper_survived"] = sum(f'"{u}"' in routed_text for u in uuids)
            summary["copper_stamped"] = len(uuids)
            summary["unlocked"] = unlock_copper(out, uuids)
            if verify and result.get("ok"):
                from silkrein.core.cli import KiCadCli
                result.update(grade_routed(pcb, out, KiCadCli(), workdir=Path(td)))
        summary["routed_board"] = FANNED
        result["fanout"] = summary
        result["warnings"] = list(result.get("warnings") or []) + list(summary["warnings"])
    return stamp_clean_verdict(result)
