"""Why a routed board is not clean, one row per net and place (#143).

:func:`explain_route` grades a routed board against the board it was routed from, under that
board's rules, and says of every open net and every new error what caused it
(:data:`~.dials.CAUSES`), what shows it, where, what is in the way, and how far the net is
from the corridor the intent gave it. Nothing is written.

What decides a cause:

* **an error** — the board's own rules and what the router was given
  (:mod:`.explain_errors`). No router run.
* **an open pour connection** — its ends lie in the outline of a zone of the net. No router
  run. An open end outside every such zone is a track's job, and is probed.
* **any other open net** — a KRT probe on the finished board, planes and derived rules as the
  route had them:

  ======================================  =================
  the net closes, nothing may move        ``unfinished`` (``time`` when the run was cut)
  it closes when other nets may move      ``order``
  … and another net opens instead         ``full_channel``
  only with tracks on the plane layers    ``plane_layer``
  never, not even on the unrouted board   ``walled_pad``
  (not probed) drawn copper is on its pad  ``covered_pad``
  ======================================  =================

  A net that closes on the unrouted board, but not when other nets may move, is ``order`` too.

The probe is KRT's word: its board is thrown away and no DRC sees it. It says what KRT can do
now, not why another router stopped. A row whose evidence does not decide it says
``unknown``.
"""
from __future__ import annotations

import json
import math
import re
from collections import Counter, defaultdict
from pathlib import Path

from silkrein.core.covered_pads import covered_pads

from . import explain_errors as ee
from . import run_record
from .dials import CAUSES, TIMEOUT_RANGE_S, treating
from .explain_board import (
    DrcFailedError,
    as_printed,
    in_pour,
    net_table,
    nets_of,
    new_problems,
    outline_sides,
    places_of,
    pour_outlines,
    staged,
    to_polygon,
)
from .intent import RoutingIntent, intent_from_dict, validate_intent
from .intent_patch import changes_nothing, patch_intent, ran_with

#: Two items closer than this are one place on the board.
REGION_MM = 5.0
#: Positions listed per row; the count is always the full one.
PLACES = 3
_CUT = ("timed_out", "partial", "budget_spent")
#: What finishes a board another router left: the first stage's error nets are ripped too.
_SECOND = {"trouting": "trouting_then_krt", "freerouting": "fr_then_trouting",
           "krt": "krt_then_trouting", "gridless": "gridless_then_trouting"}


def _measured(v: dict) -> dict:
    m = re.search(r"([\d.]+) mm; actual (-?[\d.]+) mm", v.get("description", ""))
    return {"required_mm": float(m.group(1)), "actual_mm": float(m.group(2))} if m else {}


# --- regions and corridors ---------------------------------------------------------

def _regions(rows: list[dict]) -> list[dict]:
    """Give each row its ``regions`` and list them: places closer than REGION_MM join. A
    region counts the opens and errors that lie in it, not all those of the rows it touches.
    ``_points`` are ``(place, which open or error)``."""
    places = [(p, i) for i, r in enumerate(rows) for p in r["_points"]]
    group = list(range(len(places)))

    def root(i: int) -> int:
        while group[i] != i:
            group[i] = i = group[group[i]]
        return i
    for i, (p, _) in enumerate(places):
        for j in range(i):
            if math.dist(p[0], places[j][0][0]) <= REGION_MM:
                group[root(i)] = root(j)
    members: dict[int, list[int]] = defaultdict(list)
    for i in range(len(places)):
        members[root(i)].append(i)
    out = []

    def found(idx: list[int], kind: bool) -> int:
        return len({places[i][0][1] for i in idx if (rows[places[i][1]]["kind"] == "open") == kind})
    for idx in sorted(members.values(), key=lambda m: -len(m)):
        pts, inside = [places[i][0][0] for i in idx], {places[i][1] for i in idx}
        rid = f"r{len(out) + 1}"
        for i in inside:
            rows[i].setdefault("regions", []).append(rid)
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        out.append({"region": rid, "box_mm": [min(xs), min(ys), max(xs), max(ys)],
                    "nets": sorted({n for i in inside for n in rows[i]["nets"]}),
                    "open": found(idx, True), "errors": found(idx, False)})
    return out


def _corridor(net: str, points, geometry, intent: RoutingIntent) -> list[dict]:
    """How the net lies to each corridor the intent gave it."""
    out = []
    for c in intent.corridors:
        if net not in c.nets:
            continue
        tracks = [t for t in (geometry.tracks if geometry else [])
                  if t["net"] == net and t["origin"] == "probe_laid"]
        inside = total = 0.0
        far = 0.0
        for t in tracks:
            length = math.dist(t["a"], t["b"])
            mid = ((t["a"][0] + t["b"][0]) / 2, (t["a"][1] + t["b"][1]) / 2)
            away = to_polygon(mid, c.polygon_mm)
            total += length
            far = max(far, away)
            if away == 0.0 and c.layer in ("*", t["layer"]):
                inside += length
        out.append({"corridor": c.name, "layer": c.layer,
                    "gap_ends_to_it_mm": [round(to_polygon(p, c.polygon_mm), 2)
                                          for p in points[:2]],
                    "track_mm": round(total, 2), "track_inside_mm": round(inside, 2),
                    "farthest_track_mm": round(far, 2)})
    return out


# --- errors --------------------------------------------------------------------------

def _error_cause(v: dict, rules: dict, pairs: set, facts: dict,
                 held: list[dict]) -> tuple[str, str]:
    kind = v["type"]
    if kind == "starved_thermal":
        return "pour_gap", "too few spokes reach the pad from its pour"
    if not ee.on_routed_copper(v) and not ee.at_drawn_opening(v):
        return "unknown", "no track or via is in it; the pour, a pad or the outline is"
    if kind == "copper_edge_clearance":
        if facts.get("no_record"):
            return "unknown", ("no route record, so it is not known whether the router was given "
                               "the edge rule")
        edge = facts.get("edge_keepout")
        if edge and edge.get("applied") is False:
            return "rule_gap", f"the router was not told of the edge: {edge.get('reason')}"
    if said := ee.intent_rule(v, rules, held, _measured(v)):
        return "rule_gap", said
    cause, why = ee.classify(v, rules, pairs)
    if (kind == "solder_mask_bridge" and cause == "rule_gap" and why != ee.DRAWN_MASK
            and facts.get("derived_rules_not_held")):
        why += "; " + facts["derived_rules_not_held"][0]["reason"]
    lowered = sorted(set(v["nets"]) & set(facts.get("sub_rule_rescued") or ()))
    if cause == "router_defect" and lowered:
        why += f"; the router lowered its own rule to close {', '.join(lowered)}"
    return cause, (f"the board's {kind} rule is broken" if why == kind else why) + _untold(
        kind, facts)


def _untold(kind: str, facts: dict) -> str:
    """What the router was not told of the rule ``kind``, though not of which place."""
    if kind == "copper_edge_clearance" and (
            loops := (facts.get("edge_keepout") or {}).get("unwalled_loops")):
        return f"; the router was given no wall along {loops} edge loop(s) of the board"
    if kind == "hole_clearance" and (holes := facts.get("hole_clearance_not_told")):
        return (f"; {sum(holes.values())} unplated hole(s) state a clearance the router was "
                "not given")
    return ""


def _error_rows(added: list[dict], rules: dict, facts: dict, held: list[dict]) -> list[dict]:
    pairs = {ee.item_key(v) for v in added if v["type"] in ee.ALSO_CLEARANCE}
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for v in added:
        groups[(tuple(v["nets"]), v["type"], *_error_cause(v, rules, pairs, facts, held))].append(v)
    rows = []
    for (nets, kind, cause, why), vs in groups.items():
        sized = [(m["actual_mm"] - m["required_mm"], m) for v in vs if (m := _measured(v))]
        rows.append({"nets": list(nets), "kind": kind, "count": len(vs), "cause": cause,
                     "evidence": why, **(min(sized, key=lambda s: s[0])[1] if sized else {}),
                     "_points": [(p, id(v)) for v in vs for p in v["places"][-1:]]})
    return rows


# --- open nets -----------------------------------------------------------------------

def _pour_evidence(vs: list[dict]) -> str:
    """What an open pour connection is, from the kinds of its two ends."""
    said = set()
    for v in vs:
        zones = sum(str(i.get("description", "")).startswith("Zone") for i in v.get("items") or [])
        said.add("the pour is in pieces that nothing joins" if zones > 1 else
                 "a pad, via or track of the net is cut off from the pour" if zones else
                 "both ends lie where the net has a pour, but the filled copper does not join them")
    return "; ".join(sorted(said))


def _open_row(net: str, vs: list[dict]) -> dict:
    gaps = [math.dist(*v["places"]) for v in vs if len(v["places"]) == 2]
    return {"nets": [net], "kind": "open", "count": len(vs),
            "between": [[str(i.get("description", "")).split(", length")[0]
                         for i in v.get("items") or []] for v in vs[:PLACES]],
            "gap_mm": round(min(gaps), 2) if gaps else None,
            "_points": [(p, id(v)) for v in vs for p in v["places"]]}


_UUID = re.compile(r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")


def _covered_at(v: dict, covered: list[dict]) -> dict | None:
    """The covered pad (:mod:`silkrein.core.covered_pads`) that ``v`` ends on. By its uuid:
    two pads may share a number, and two footprints a reference. A pad without a
    real uuid gets a new one from KiCad each time, and is matched by what DRC prints."""
    for i in v.get("items") or []:
        said = " ".join(str(i.get("description", "")).split())
        for pad in covered:
            name = " ".join(as_printed(pad["pad"]).split())
            if (str(i.get("uuid")).lower() == pad["uuid"].lower() if _UUID.fullmatch(pad["uuid"])
                    else said == name or said.startswith(f"{name} ")):
                return pad
    return None


def _covered(row: dict, pads: list[dict]) -> None:
    said = {f"copper of no net runs over the middle of {as_printed(p['pad'])} to "
            f"{', '.join(map(as_printed, p['joined_to']))}, and the pad stands out of it by "
            f"{p['free_mm']} mm at most" for p in pads}
    _set(row, "covered_pad", f"{'; '.join(sorted(said))}. If the joint is meant, the footprint "
         "has to name the pads as a net tie; if not, its drawing is on the wrong layer")


def _open_rows(opens: list[dict], pours: dict[str, list], covered: list[dict]) -> list[dict]:
    """One row per open net; more when a pour should connect some of its ends, a track the
    others, and a third ends on a covered pad."""
    by_net: dict[tuple[str, bool, bool], list[tuple[dict, dict | None]]] = defaultdict(list)
    for v in opens:
        net, under = (v["nets"] or [""])[0], _covered_at(v, covered)
        poured = under is None and in_pour(v["places"], pours.get(net) or [])
        by_net[net, under is not None, poured].append((v, under))
    rows = []
    for (net, under, poured), found in sorted(by_net.items(), key=lambda kv: kv[0]):
        vs = [v for v, _ in found]
        row = _open_row(net, vs)
        if under:
            _covered(row, [pad for _, pad in found])
        elif poured:
            _set(row, "pour_gap", _pour_evidence(vs))
        rows.append(row)
    return rows


def _blockers(row: dict) -> list[dict]:
    keep = ("kind", "net", "ref", "pad", "pos_mm", "layer", "distance_mm")
    return [{k: b[k] for k in keep if b.get(k) not in (None, "")}
            for b in (row.get("blocking_objects") or [])[:6]]


def _probe(pcb: Path, nets: list[str], *, planes: bool, ripup: int, timeout_s: float,
           backend) -> dict:
    """One KRT probe: ``closed``, ``failed`` rows by net, ``opened`` nets nobody asked for."""
    from .autorouter.routability_diagnose import diagnose_routability
    d = diagnose_routability(pcb, route_nets=[_literal(n) for n in nets], max_ripup=ripup,
                             allow_plane_layer_routing=planes, timeout_s=timeout_s,
                             backend=backend)
    failed = {f["net"]: f for f in d.get("failed") or []}
    if not d.get("ok") and not failed and not d.get("routed_nets"):
        return {"ok": False, "reason": d.get("reason") or "the probe gave no verdict"}
    narrowed = set(d.get("sub_rule_rescued") or ())
    return {"ok": True, "failed": failed, "opened": sorted(set(failed) - set(nets)),
            "closed": {n for n in nets if n in set(d.get("routed_nets") or ())
                       and n not in failed and n not in narrowed},
            # a partial answer: KRT said nothing of these
            "silent": set(nets) - set(failed) - set(d.get("routed_nets") or ()) - narrowed,
            "narrowed": narrowed & set(nets),
            "seconds": d.get("elapsed_s")}


def _literal(net: str) -> str:
    """A net name as a KRT pattern that matches only itself, and that its command line does not
    take for an option (``-VDC``)."""
    return re.sub(r"^-|[*?\[]", lambda m: f"[{m[0]}]", net)


def _set(row: dict, cause: str, evidence: str) -> None:
    row["cause"], row["evidence"] = cause, evidence


def _with_classes(board: Path, intent) -> None:
    """Write the net classes of ``intent`` into the project of ``board``, a throw-away copy."""
    from silkrein.core.netclass_patterns import board_nets

    from .intent_kicad_pro import compile_intent_kicad_pro
    try:
        pro = json.loads(board.with_suffix(".kicad_pro").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return
    pro = compile_intent_kicad_pro(intent, pro, reader="krt",
                                   board_nets=sorted(board_nets(board)))[0].pro
    board.with_suffix(".kicad_pro").write_text(json.dumps(pro))


def _derived(board: Path) -> None:
    """Give ``board``, a throw-away copy, the rules ``autoroute`` derives before it routes."""
    from silkrein.core.drc import UnreadableProjectError

    from .autorouter.derived_rules import stage
    done = board.with_name("derived.kicad_pcb")
    try:
        stage(board, done)
    except (ValueError, UnreadableProjectError):    # no board text, or no project to read
        return
    for suffix in (".kicad_pcb", ".kicad_pro"):
        if done.with_suffix(suffix).is_file():
            done.with_suffix(suffix).replace(board.with_suffix(suffix))


def _probe_opens(rows: list[dict], routed: Path, before: Path, facts: dict, *,
                 derived: bool = True, intent=None, **kw) -> list[dict]:
    """:func:`_probe_staged` on copies of both boards, under the rules the route had: the input
    board's, the net classes of its intent, with ``derived`` what ``autoroute`` makes of
    them, and the hole clearance as KRT holds it (#1018). Under the input's alone KRT closes
    nets with copper the route may not lay."""
    from .autorouter.krt_hole_rule import held
    if all("cause" in r for r in rows):
        return []
    if not facts.get("plane_layers"):         # no record, or none that names them
        from .autorouter.plane_layers import detect_plane_layers
        facts = {**facts, "plane_layers": {"layers": detect_plane_layers(before)["layers"]}}
    with staged(routed, before) as pcb, staged(before, before) as bare:
        for board in (pcb, bare):
            if intent is not None:
                _with_classes(board, intent)
            if derived:
                _derived(board)
        with held(pcb, pcb), held(bare, bare):
            return _probe_staged(rows, pcb, bare, facts, **kw)


def _probe_staged(rows: list[dict], pcb: Path, bare: Path, facts: dict, *, timeout_s: float,
                  backend) -> list[dict]:
    """Decide the open rows that have no cause yet. Returns what each probe said."""
    log: list[dict] = []
    thin: set[str] = set()                    # reached, and only with copper under the rules
    waiting = {r["nets"][0]: r for r in rows if "cause" not in r and r["nets"][0]}
    layers = facts.get("plane_layers") or {}
    planes = bool(layers.get("allow_plane_layer_routing"))

    def ask(name: str, board: Path = pcb, only: list[str] | None = None, **kw) -> dict:
        out = _probe(board, only or sorted(waiting), timeout_s=timeout_s, backend=backend, **kw)
        thin.update(out.get("narrowed") or ())
        log.append({"probe": name, "ok": out["ok"], "seconds": out.get("seconds"),
                    **({"reason": out["reason"]} if not out["ok"] else
                       {"closed": sorted(out["closed"]), "opened_instead": out["opened"],
                        **({"no_verdict": sorted(out["silent"])} if out["silent"] else {}),
                        **({"below_the_rules": sorted(out["narrowed"])}
                           if out["narrowed"] else {})})})
        return out
    if not waiting:
        return log
    still = ask("nothing may move", planes=planes, ripup=0)
    if not still["ok"]:
        return log
    cut = facts.get("timed_out") or facts.get("partial")
    for net, row in list(waiting.items()):
        fail = still["failed"].get(net) or {}
        row["blockers"] = _blockers(fail)
        row["stopped_at"] = [{k: s.get(k) for k in ("side", "pos_mm", "layer", "component", "pad")
                              if s.get(k) not in (None, "")}
                             for s in (fail.get("stuck_at") or [])[:2]]
        if net in still["closed"]:
            _set(waiting.pop(net), "time" if cut else "unfinished",
                 "a KRT probe closes it with every other net left where it is"
                 + ("; the run was stopped before it finished" if cut else ""))
    moved = ask("other nets may move", planes=planes, ripup=8) if waiting else None
    if not moved or not moved["ok"]:
        return log
    for net in moved["closed"] & set(waiting):
        if moved["opened"]:
            _set(waiting.pop(net), "full_channel", "a KRT probe that may move other nets closes "
                 f"it and leaves {', '.join(moved['opened'][:6])} open instead")
        else:
            _set(waiting.pop(net), "order",
                 "a KRT probe that may move other nets closes it and opens none")
    if waiting and layers.get("layers") and not planes:
        free = ask("tracks may use the plane layers", planes=True, ripup=8)
        for net in (free.get("closed") or set()) & set(waiting):
            _set(waiting.pop(net), "plane_layer",
                 f"a KRT probe closes it only with tracks on {', '.join(layers['layers'])}")
    if walled := [n for n in sorted(waiting)
                  if (moved["failed"].get(n) or {}).get("blocker_kind") == "placement"]:
        # "nothing may be moved" is also what KRT says of a pad shut in by finished copper
        alone = ask("no other net is routed", bare, walled, planes=planes, ripup=8)
        for net in walled if alone["ok"] else ():
            if net in alone["closed"]:
                _set(waiting.pop(net), "order", "KRT closes it on the unrouted board, and finds "
                     "no way to it past the copper laid since")
            elif net not in alone["silent"] | alone["narrowed"]:
                _set(waiting.pop(net), "walled_pad", "KRT finds no way to it even with no other "
                     "net routed; another router may")
    for net in thin & set(waiting):
        _set(waiting.pop(net), "unknown", "KRT finds a way to it only with a track or a gap "
             "smaller than the rules allow: move parts or use a finer rule where the fab has one")
    return log


# --- treatments ------------------------------------------------------------------------

def _time_given(record: dict) -> float:
    """The time of the whole route. ``facts.budget_s`` may be one stage's share of it."""
    return float(((record.get("intent") or {}).get("dials") or {}).get("timeout_s")
                 or (record.get("route_args") or {}).get("timeout_s")
                 or (record.get("facts") or {}).get("budget_s") or 600.0)


def _patch(cause: str, rows: list[dict], ctx: dict) -> tuple[dict | None, str]:
    """The intent patch that treats these rows, when one can be worked out."""
    nets = sorted({n for r in rows for n in r["nets"]})
    engine = ctx["engine"]
    if cause == "pour_gap":
        had, dials = ran_with(ctx["record"]), {}
        if any(r["kind"] == "open" for r in rows) and not had.get("confirm_pour"):
            dials["confirm_pour"] = True
        # the thin tracks of confirm_pour cut spokes elsewhere, so pad_spokes goes with it
        if (dials or any(r["kind"] != "open" for r in rows)) and not had.get("pad_spokes"):
            dials["pad_spokes"] = True
        return (({"dials": dials}, "a step after the route joins what the pour misses with tracks")
                if dials else (None, "this route already ran with the steps that treat it"))
    if cause == "time":
        had = _time_given(ctx["record"])
        more = min(TIMEOUT_RANGE_S[1], max(600.0, 2 * had))
        return (({"dials": {"timeout_s": more}}, f"it had {had:g} s") if more > had
                else (None, "it already had the longest time that can be set"))
    if cause == "plane_layer":
        held_off = any(d.set == "dials.allow_plane_layer_routing" for d in treating(cause, engine))
        return (({"dials": {"allow_plane_layer_routing": True}},
                 "it cuts the planes; look at them") if held_off else
                (None, f"nothing keeps {engine} off the plane layers, so no setting opens them"))
    if cause == "rule_gap":
        return _rule_patch(rows, ctx)
    if cause == "covered_pad":
        return None, ("no router reached such a pad without an error on the boards measured: "
                      "correct the footprint, or check by hand whether a track to its edge fits")
    patch, why = None, ""
    second = _SECOND.get(engine)
    if cause == "order" and engine == "krt":
        had = (ctx["record"].get("intent") or {}).get("net_order") or []
        patch = {"net_order": nets + [n for n in had if n not in nets]}
        why = "KRT routes these first"
    elif cause in ("order", "unfinished", "router_defect") and second:
        arms = (ctx["record"].get("facts") or {}).get("arms") or ()
        if any(a.get("engine") == second and a.get("unconnected") is not None for a in arms):
            why = f"{second} ran as an arm of this route too, and its board was no better"
        else:
            patch = {"dials": {"engine": second}}
            why = "a second router rips the wrong nets and finishes around the rest"
    return patch, why


def _rule_patch(rows: list[dict], ctx: dict) -> tuple[dict | None, str]:
    patch: dict = {}
    edge = [r for r in rows if r["kind"] == "copper_edge_clearance"]
    if edge:
        rule = max(r.get("required_mm") or 0.0 for r in edge) or 0.5
        own = min((c["clearance"] for c in ctx["rules"]["classes"]
                   if c["clearance"] is not None), default=0.0)
        strips = ee.edge_strips(ctx["input"], max(rule - own, 0.05) + 0.02, own + 0.2)
        if strips:
            patch["keepouts"] = strips
    intent = ctx["record"].get("intent") or {}
    held, asked = intent.get("net_classes") or [], ("clearance", "track_width", "annular_width")
    # an error of these kinds that the board's own classes cause has no class of the intent
    low = [r for r in rows if r["kind"] in asked and "the intent's class" in r["evidence"]]
    nets = {n for r in rows if r["kind"] != "copper_edge_clearance" and r not in low
            and r["evidence"] != ee.DRAWN_MASK for n in r["nets"]}
    for p in intent.get("diff_pairs") or ():        # the class of a pair is that of both nets
        nets |= {p["p"], p["n"]} if {p["p"], p["n"]} & nets else set()
    fixes = ee.rule_fix_intent(ctx["rules"], nets, held)["net_classes"] if nets else []
    if fixes := ee.joined([*fixes, *ee.raised_classes(low, held)]):
        patch["net_classes"] = fixes
    return patch or None, "it gives the router the rule it was missing" if patch else ""


def _treatments(rows: list[dict], ctx: dict) -> list[dict]:
    by_cause: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by_cause[r["cause"]].append(r)
    out = []
    for cause, group in sorted(by_cause.items(), key=lambda kv: -sum(r["count"] for r in kv[1])):
        patch, why = _patch(cause, group, ctx)
        errors = patch and validate_intent(patch_intent(ctx["record"].get("intent") or {},
                                                        patch))[1]
        if errors:
            patch, why = None, f"no patch fits the intent there is: {errors[0]['message']}"
        elif patch and changes_nothing(ctx["record"], patch):
            patch, why = None, f"this route already ran with {json.dumps(patch)[:80]}"
        out.append({"cause": cause, "means": CAUSES[cause],
                    "count": sum(r["count"] for r in group),
                    "nets": sorted({n for r in group for n in r["nets"]}),
                    "dials": [d.set for d in treating(cause, ctx["engine"])],
                    "patch": patch, **({"patch_note": why} if why else {})})
    return out


# --- the whole answer --------------------------------------------------------------------

def _refuse(reason: str, **kw) -> dict:
    return {"ok": False, "stage": "explain_route", "reason": reason, **kw}


def _stopped(facts: dict) -> dict:
    """How the route was cut short; empty for one that finished."""
    if not any(facts.get(k) for k in _CUT):
        return {}
    return {k: facts[k] for k in (*_CUT, "budget_s", "krt_progress") if facts.get(k)}


def _sources(pcb: Path, before: str | None) -> tuple[Path | None, dict, list[str]]:
    record, notes = run_record.read(pcb)
    if not record and not notes:
        notes.append("no route record beside this board, so what the router was told is not "
                     "known; route_with_intent writes one")
    if before:
        given = Path(before)
        if record and record.get("input") and given.resolve() != record["input"]:
            notes.append("before_pcb is not the board the route record names")
        return given, record or {}, notes
    if record:
        return record["input"], record, notes
    if pcb.stem.endswith(".routed"):
        beside = pcb.with_name(pcb.stem.removesuffix(".routed") + ".kicad_pcb")
        if beside.is_file():
            return beside, {}, [*notes, f"compared with {beside.name}"]
    return None, record or {}, notes


def _no_board(pcb: Path, before: Path | None, record: dict, notes: list[str]) -> dict:
    """The answer for a route that returned no board: what its record says."""
    if not record or record.get("routed_sha256"):
        return _refuse(f"{pcb} is not a file", error="no_such_board", notes=notes)
    facts = record.get("facts") or {}
    cut = facts.get("timed_out") or "timed_out" in str(facts.get("stage"))
    cause = "time" if cut else "unknown"
    patch, note = _patch(cause, [], {"engine": record["engine_ran"], "record": record})
    said = facts.get("reason") or facts.get("error") or facts.get("stage") or "it gave no reason"
    return {
        "ok": True, "pcb": None, "before_pcb": str(before) if before else None, "clean": False,
        "open": None, "new_errors": None, "errors_by_type": {}, "engine": record["engine_ran"],
        "stopped": {"stage": facts.get("stage"), **_stopped(facts)},
        "causes": {cause: 1}, "regions": [], "rows": [], "rows_left_out": 0, "probes": [],
        "treatments": [{"cause": cause, "means": CAUSES[cause], "count": 1, "nets": [],
                        "dials": [d.set for d in treating(cause, record["engine_ran"])],
                        "patch": patch, **({"patch_note": note} if note else {})}],
        "notes": [*notes, f"no board came back: {said}"],
    }


def _rows(before: Path, pcb: Path, facts: dict, cli, probe: dict | None, *, refill: bool,
          held: list[dict]):
    """``(rows, probes, geometry, new_problems' answer)``. ``held``: the intent's net classes."""
    from .autorouter.routability_locate import BoardGeometry
    rules = ee.board_rules(before)
    added, opens, by_type = new_problems(before, pcb, cli, refill=refill)
    geometry, table = BoardGeometry.load(before, pcb), net_table(rules["nets"])
    at_edge = any(v["type"] == "copper_edge_clearance" for v in added)
    sides = outline_sides(before) if at_edge else []
    for v in [*added, *opens]:
        v["nets"], v["places"] = nets_of(v, table), places_of(v, table, geometry, sides)
    least = min((c["clearance"] for c in rules["classes"] if c["clearance"] is not None),
                default=0.0)
    rows = _open_rows(opens, pour_outlines(pcb), covered_pads(pcb, least)) if opens else []
    probes = _probe_opens(rows, pcb, before, facts, **probe) if probe else []
    cut = facts.get("timed_out") or facts.get("partial")
    looked = any(p["ok"] for p in probes)
    for r in rows:
        if "cause" not in r:
            _set(r, "time" if cut and not looked else "unknown",
                 "the run was stopped before it finished; no probe looked further"
                 if cut and not looked else
                 "no probe decided it" if probes else "not probed (probe=False)")
    return rows + _error_rows(added, rules, facts, held), probes, geometry, (added, opens, by_type)


def _reservations(pcb: Path, record: dict, notes: list[str]) -> tuple[bool, bool]:
    """``(KiCad must fill the pours again to grade this board, its route was refused)``, each
    said in ``notes``."""
    from .autorouter.route_verdict import STOPPED_WITH_BOARD
    refill = not run_record.fill_is_current(pcb, record)
    if refill and pour_outlines(pcb):
        notes.append("no route record says the pours stored in this board are current, so it is "
                     "graded with its pours filled again; the file itself is unchanged")
    facts = record.get("facts") or {}
    if held := facts.get("stage") in STOPPED_WITH_BOARD:
        notes.append(f"the route was refused: {facts.get('reason') or facts['stage']}")
    return refill, held


def explain_route(pcb_path: str, before_pcb: str | None = None, *, probe: bool = True,
                  probe_timeout_s: float = 120.0, max_rows: int = 0, cli=None,
                  backend=None) -> dict:
    """Explain what is left on ``pcb_path``. See the module docstring. ``max_rows`` caps
    ``rows`` and ``regions``; 0 leaves both whole."""
    pcb = Path(pcb_path)
    if pcb.suffix != ".kicad_pcb":
        return _refuse(f"{pcb.name} is not a .kicad_pcb", error="not_a_board")
    if before_pcb and not Path(before_pcb).is_file():
        return _refuse(f"before_pcb {before_pcb} is not a file", error="no_such_board")
    before, record, notes = _sources(pcb, before_pcb)
    if not pcb.is_file() or (record and not record.get("routed_sha256")):
        return _no_board(pcb, before, record, notes)
    if before is None:
        return _refuse("the board that was routed is not known: pass before_pcb",
                       error="no_input_board", notes=notes)
    if cli is None:
        from silkrein.core.cli import KiCadCli
        cli = KiCadCli()
    intent = intent_from_dict(record.get("intent") or {})
    facts = record.get("facts") or {} if record else {"no_record": True}
    refill, held = _reservations(pcb, record, notes)
    try:
        rows, probes, geometry, (added, opens, by_type) = _rows(
            before, pcb, facts, cli,
            {"timeout_s": probe_timeout_s, "backend": backend, "derived":
             (record.get("route_args") or {}).get("derived_rules") is not False,
             "intent": intent}
            if probe else None, refill=refill,
            held=(record.get("intent") or {}).get("net_classes") or [])
    except DrcFailedError as exc:
        return _refuse(str(exc), error="drc_failed", notes=notes)
    regions = _regions(rows)
    ctx = {"engine": record.get("engine_ran") or "", "record": record,
           "rules": ee.board_rules(before), "input": before}
    treatments = _treatments(rows, ctx)
    rows.sort(key=lambda r: (r["kind"] != "open", -r["count"]))
    for r in rows:
        points = [p for p, _ in r.pop("_points")]
        r["at_mm"] = points[:PLACES]
        if len(r["nets"]) == 1 and geometry and r["kind"] == "open":
            net = r["nets"][0]
            r["laid"] = {
                "track_mm": round(sum(math.dist(t["a"], t["b"]) for t in geometry.tracks
                                      if t["net"] == net and t["origin"] == "probe_laid"), 2),
                "vias": sum(v["net"] == net and v["origin"] == "probe_laid"
                            for v in geometry.vias)}
        r["corridor"] = [c for n in r["nets"] for c in _corridor(n, points, geometry, intent)]
    cap = max_rows if max_rows > 0 else None
    return {
        "ok": True, "pcb": str(pcb), "before_pcb": str(before),
        "clean": not (opens or added or held),
        "open": len(opens), "new_errors": len(added),
        "new_errors_by_type": dict(Counter(v["type"] for v in added)),
        "errors_by_type": by_type,
        "engine": record.get("engine_ran"), "stopped": _stopped(facts),
        "causes": {t["cause"]: t["count"] for t in treatments},
        "treatments": treatments, "regions": regions[:cap],
        "regions_left_out": len(regions) - len(regions[:cap]),
        "rows": rows[:cap], "rows_left_out": len(rows) - len(rows[:cap]),
        "probes": probes, "notes": notes,
    }
