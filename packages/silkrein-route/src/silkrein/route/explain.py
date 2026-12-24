"""Why a routed board is not clean, one row per net and place (#143).

:func:`explain_route` grades a routed board against the board it was routed from, under that
board's rules, and says of every open net and every new error what caused it
(:data:`~.dials.CAUSES`), what shows it, where, what is in the way, and how far the net is
from the corridor the intent gave it. Nothing is written.

What decides a cause:

* **an error** — the board's own rules and what the router was given
  (:mod:`.explain_errors`). No router run.
* **an open pour connection** — the net owns a zone. No router run.
* **any other open net** — a KRT probe on the finished board, planes as the route had them:

  ======================================  =================
  the net closes, nothing may move        ``unfinished`` (``time`` when the run was cut)
  it closes when other nets may move      ``order``
  … and another net opens instead         ``full_channel``
  only with tracks on the plane layers    ``plane_layer``
  never, and only pads are in the way     ``walled_pad``
  ======================================  =================

The probe is KRT's word: its board is thrown away and no DRC sees it. It says what KRT can do
now, not why another router stopped. A row whose evidence does not decide it says
``unknown``.
"""
from __future__ import annotations

import math
import re
import shutil
import tempfile
from collections import defaultdict
from pathlib import Path

from . import explain_errors as ee
from . import run_record
from .dials import CAUSES, treating
from .intent import RoutingIntent, intent_from_dict

_NET = re.compile(r"\[([^\]]*)\]")
#: Two items closer than this are one place on the board.
REGION_MM = 5.0
#: Positions listed per row; the count is always the full one.
PLACES = 3
_STOPPED = ("timed_out", "partial", "budget_spent", "budget_s", "krt_progress")
#: What finishes a board another router left: the first stage's error nets are ripped too.
_SECOND = {"trouting": "trouting_then_krt", "freerouting": "fr_then_trouting",
           "krt": "krt_then_trouting", "gridless": "gridless_then_trouting"}


def _nets(v: dict) -> list[str]:
    found = [n for i in v.get("items") or [] for n in _NET.findall(str(i.get("description", "")))]
    return sorted({n for n in found if n and n != "<no net>"})


def _points(v: dict) -> list[tuple[float, float]]:
    """Where the items are. A zone's own position is its corner, not the gap: left out."""
    return [(round(float(i["pos"]["x"]), 3), round(float(i["pos"]["y"]), 3))
            for i in v.get("items") or [] if "x" in (i.get("pos") or {})
            and not str(i.get("description", "")).startswith("Zone")]


def _measured(v: dict) -> dict:
    m = re.search(r"([\d.]+) mm; actual (-?[\d.]+) mm", v.get("description", ""))
    return {"required_mm": float(m.group(1)), "actual_mm": float(m.group(2))} if m else {}


# --- regions and corridors ---------------------------------------------------------

def _regions(rows: list[dict]) -> list[dict]:
    """Give each row a ``region`` and list the regions: places closer than REGION_MM join."""
    places = [(p, i) for i, r in enumerate(rows) for p in r["_points"]]
    group = list(range(len(places)))

    def root(i: int) -> int:
        while group[i] != i:
            group[i] = i = group[group[i]]
        return i
    for i, (p, _) in enumerate(places):
        for j in range(i):
            if math.dist(p, places[j][0]) <= REGION_MM:
                group[root(i)] = root(j)
    members: dict[int, list[int]] = defaultdict(list)
    for i in range(len(places)):
        members[root(i)].append(i)
    out = []
    for idx in sorted(members.values(), key=lambda m: -len(m)):
        pts, inside = [places[i][0] for i in idx], {places[i][1] for i in idx}
        rid = f"r{len(out) + 1}"
        for i in inside:
            rows[i].setdefault("regions", []).append(rid)
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        out.append({"region": rid, "box_mm": [min(xs), min(ys), max(xs), max(ys)],
                    "nets": sorted({n for i in inside for n in rows[i]["nets"]}),
                    "open": sum(rows[i]["count"] for i in inside if rows[i]["kind"] == "open"),
                    "errors": sum(rows[i]["count"] for i in inside if rows[i]["kind"] != "open")})
    return out


def _to_polygon(p, ring) -> float:
    """mm from ``p`` to the polygon; 0 inside."""
    from silkrein.core.region_geometry import point_segment_distance, polygon_hits_rect
    if polygon_hits_rect([ring], (p[0], p[1], 0.0, 0.0)):
        return 0.0
    return min(point_segment_distance(p, a, b)
               for a, b in zip(ring, [*ring[1:], ring[0]], strict=True))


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
            away = _to_polygon(mid, c.polygon_mm)
            total += length
            far = max(far, away)
            if away == 0.0 and c.layer in ("*", t["layer"]):
                inside += length
        out.append({"corridor": c.name, "layer": c.layer,
                    "gap_ends_to_it_mm": [round(_to_polygon(p, c.polygon_mm), 2)
                                          for p in points[:2]],
                    "track_mm": round(total, 2), "track_inside_mm": round(inside, 2),
                    "farthest_track_mm": round(far, 2)})
    return out


# --- errors --------------------------------------------------------------------------

def _error_cause(v: dict, rules: dict, pairs: set, facts: dict) -> tuple[str, str]:
    kind = v["type"]
    if kind == "starved_thermal":
        return "pour_gap", "too few spokes reach the pad from its pour"
    if not ee.on_routed_copper(v):
        return "unknown", "no track or via is in it; the pour, a pad or the outline is"
    if kind == "copper_edge_clearance":
        edge = facts.get("edge_keepout")
        if edge and edge.get("applied") is False:
            return "rule_gap", f"the router was not told of the edge: {edge.get('reason')}"
    cause, why = ee.classify(v, rules, pairs)
    if cause == "rule_gap" and kind == "solder_mask_bridge" and facts.get("derived_rules_not_held"):
        why += "; " + facts["derived_rules_not_held"][0]["reason"]
    lowered = sorted(set(_nets(v)) & set(facts.get("sub_rule_rescued") or ()))
    if cause == "router_defect" and lowered:
        why += f"; the router lowered its own rule to close {', '.join(lowered)}"
    return cause, f"the board's {kind} rule is broken" if why == kind else why


def _error_rows(added: list[dict], rules: dict, facts: dict) -> list[dict]:
    pairs = {ee.item_key(v) for v in added if v["type"] in ee.ALSO_CLEARANCE}
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for v in added:
        groups[(tuple(_nets(v)), v["type"], *_error_cause(v, rules, pairs, facts))].append(v)
    rows = []
    for (nets, kind, cause, why), vs in groups.items():
        sized = [(m["actual_mm"] - m["required_mm"], m) for v in vs if (m := _measured(v))]
        rows.append({"nets": list(nets), "kind": kind, "count": len(vs), "cause": cause,
                     "evidence": why, **(min(sized, key=lambda s: s[0])[1] if sized else {}),
                     "_points": [p for v in vs for p in _points(v)[-1:]]})
    return rows


# --- open nets -----------------------------------------------------------------------

def _open_rows(opens: list[dict], poured: set[str]) -> list[dict]:
    by_net: dict[str, list[dict]] = defaultdict(list)
    for v in opens:
        by_net[(_nets(v) or [""])[0]].append(v)
    rows = []
    for net, vs in sorted(by_net.items()):
        gaps = [math.dist(*p[:2]) for v in vs if len(p := _points(v)) >= 2]
        row = {"nets": [net], "kind": "open", "count": len(vs),
               "between": [[str(i.get("description", "")).split(", length")[0]
                            for i in v.get("items") or []] for v in vs[:PLACES]],
               "gap_mm": round(min(gaps), 2) if gaps else None,
               "_points": [p for v in vs for p in _points(v)]}
        if net in poured:
            row.update(cause="pour_gap", evidence="the net has a pour, and these items are "
                       "neither in the filled copper nor joined to it by a track")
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
            "seconds": d.get("elapsed_s")}


def _literal(net: str) -> str:
    """A net name as a KRT pattern that matches only itself."""
    return re.sub(r"([*?\[])", r"[\1]", net)


def _set(row: dict, cause: str, evidence: str) -> None:
    row["cause"], row["evidence"] = cause, evidence


def _probe_opens(rows: list[dict], routed: Path, before: Path, facts: dict,
                 **kw) -> list[dict]:
    """:func:`_probe_staged` on a copy of the routed board under the input board's rules: the
    project beside a routed board may be missing, or hold rules an intent loosened."""
    with tempfile.TemporaryDirectory(prefix="silkrein_explain_") as td:
        pcb = Path(td) / "board.kicad_pcb"
        shutil.copy2(routed, pcb)
        for suffix in (".kicad_pro", ".kicad_dru"):
            if before.with_suffix(suffix).is_file():
                shutil.copy2(before.with_suffix(suffix), pcb.with_suffix(suffix))
        return _probe_staged(rows, pcb, facts, **kw)


def _probe_staged(rows: list[dict], pcb: Path, facts: dict, *, timeout_s: float,
                  backend) -> list[dict]:
    """Decide the open rows that have no cause yet. Returns what each probe said."""
    log: list[dict] = []
    waiting = {r["nets"][0]: r for r in rows if "cause" not in r and r["nets"][0]}
    layers = facts.get("plane_layers") or {}
    planes = bool(layers.get("allow_plane_layer_routing"))

    def ask(name: str, **kw) -> dict:
        out = _probe(pcb, sorted(waiting), timeout_s=timeout_s, backend=backend, **kw)
        log.append({"probe": name, "ok": out["ok"], "seconds": out.get("seconds"),
                    **({"reason": out["reason"]} if not out["ok"] else
                       {"closed": sorted(out["closed"]), "opened_instead": out["opened"]})})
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
    for net in list(waiting):
        if (moved["failed"].get(net) or {}).get("blocker_kind") == "placement":
            _set(waiting.pop(net), "walled_pad", "a KRT probe that may move other nets finds "
                 "none it could move to free the pad")
    return log


# --- treatments ------------------------------------------------------------------------

def _patch(cause: str, rows: list[dict], ctx: dict) -> tuple[dict | None, str]:
    """The intent patch that treats these rows, when one can be worked out."""
    nets = sorted({n for r in rows for n in r["nets"]})
    engine = ctx["engine"]
    if cause == "pour_gap":
        return {"dials": {"confirm_pour": True}}, "a thin track then joins what the pour misses"
    if cause == "time":
        spent = float((ctx["record"].get("facts") or {}).get("budget_s") or 600.0)
        return ({"dials": {"timeout_s": min(14400.0, max(600.0, 2 * spent))}},
                "twice the time it had")
    if cause == "plane_layer":
        return {"dials": {"allow_plane_layer_routing": True}}, "it cuts the planes; look at them"
    if cause == "rule_gap":
        return _rule_patch(rows, ctx)
    patch, why = None, ""
    second = _SECOND.get(engine)
    if cause == "order" and engine == "krt":
        patch, why = {"net_order": nets}, "KRT routes these first"
    elif cause in ("order", "unfinished", "router_defect") and second:
        patch = {"dials": {"engine": second}}
        why = "a second router rips the wrong nets and finishes around the rest"
    return patch, why


def _rule_patch(rows: list[dict], ctx: dict) -> tuple[dict | None, str]:
    patch: dict = {}
    edge = [r for r in rows if r["kind"] == "copper_edge_clearance"]
    if edge:
        rule = max(r.get("required_mm") or 0.0 for r in edge) or 0.5
        own = min((c["clearance"] for c in ctx["rules"]["classes"]), default=0.0)
        strips = ee.edge_strips(ctx["input"], max(rule - own, 0.05) + 0.02, own + 0.2)
        if strips:
            patch["keepouts"] = strips
    nets = {n for r in rows if r["kind"] != "copper_edge_clearance" for n in r["nets"]}
    if nets:
        patch.update({k: v for k, v in ee.rule_fix_intent(ctx["rules"], nets).items() if v})
    return patch or None, "it gives the router the rule it was missing"


def _treatments(rows: list[dict], ctx: dict) -> list[dict]:
    by_cause: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by_cause[r["cause"]].append(r)
    out = []
    for cause, group in sorted(by_cause.items(), key=lambda kv: -sum(r["count"] for r in kv[1])):
        patch, why = _patch(cause, group, ctx)
        out.append({"cause": cause, "means": CAUSES[cause],
                    "count": sum(r["count"] for r in group),
                    "nets": sorted({n for r in group for n in r["nets"]}),
                    "dials": [d.set for d in treating(cause, ctx["engine"])],
                    "patch": patch, **({"patch_note": why} if patch else {})})
    return out


# --- the whole answer --------------------------------------------------------------------

def _refuse(reason: str, **kw) -> dict:
    return {"ok": False, "stage": "explain_route", "reason": reason, **kw}


def _sources(pcb: Path, before: str | None) -> tuple[Path | None, dict, list[str]]:
    record, notes = run_record.read(pcb)
    if before:
        given = Path(before)
        if record and record.get("input") and given.resolve() != record["input"]:
            notes.append("before_pcb is not the board the route record names")
        return (given if given.is_file() else None), record or {}, notes
    if record:
        return record["input"], record, notes
    if pcb.stem.endswith(".routed"):
        beside = pcb.with_name(pcb.stem.removesuffix(".routed") + ".kicad_pcb")
        if beside.is_file():
            return beside, {}, [*notes, f"no route record; compared with {beside.name}"]
    return None, record or {}, notes


def new_problems(before: Path, pcb: Path, cli) -> tuple[list[dict], list[dict], dict]:
    """``(new errors, opens, all errors by type)`` of ``pcb`` under ``before``'s rules, the
    same errors ``autoroute``'s verdict counts. ``before`` is graded with its pours filled in
    memory: what the pour breaks by itself (a starved thermal) is not the route's error."""
    from silkrein.core.drc_delta import match_violations

    from .autorouter.route_verdict import is_routing_error
    with tempfile.TemporaryDirectory(prefix="silkrein_explain_") as td:
        reports = [cli.drc(p, report_path=Path(td) / f"{i}.json", schematic_parity=False,
                           rules_from=before, refill_zones=p == before).report or {}
                   for i, p in enumerate((before, pcb))]
    errors = [[v for v in r.get("violations") or [] if is_routing_error(v)] for r in reports]
    by_type: dict[str, int] = defaultdict(int)
    for v in errors[1]:
        by_type[v["type"]] += 1
    return (match_violations(*errors).added, list(reports[1].get("unconnected_items") or []),
            dict(by_type))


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
        "stopped": {"stage": facts.get("stage"), **{k: facts[k] for k in _STOPPED if facts.get(k)}},
        "causes": {cause: 1}, "regions": [], "rows": [], "rows_left_out": 0, "probes": [],
        "treatments": [{"cause": cause, "means": CAUSES[cause], "count": 1, "nets": [],
                        "dials": [d.set for d in treating(cause, record["engine_ran"])],
                        "patch": patch, **({"patch_note": note} if patch else {})}],
        "notes": [*notes, f"no board came back: {said}"],
    }


def explain_route(pcb_path: str, before_pcb: str | None = None, *, probe: bool = True,
                  probe_timeout_s: float = 120.0, max_rows: int = 40, cli=None,
                  backend=None) -> dict:
    """Explain what is left on ``pcb_path``. See the module docstring."""
    from .autorouter.pour_confirm import zone_nets
    from .autorouter.routability_locate import BoardGeometry
    pcb = Path(pcb_path)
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
    facts, rules = record.get("facts") or {}, ee.board_rules(before)
    added, opens, by_type = new_problems(before, pcb, cli)
    geometry = BoardGeometry.load(before, pcb)
    rows = _open_rows(opens, zone_nets(pcb.read_text(errors="replace")))
    probes = (_probe_opens(rows, pcb, before, facts, timeout_s=probe_timeout_s, backend=backend)
              if probe else [])
    cut = facts.get("timed_out") or facts.get("partial")
    for r in rows:
        if "cause" not in r:
            _set(r, "time" if cut and not probes else "unknown",
                 "the run was stopped before it finished; no probe looked further"
                 if cut and not probes else
                 "no probe decided it" if probes else "not probed (probe=False)")
    rows += _error_rows(added, rules, facts)
    regions = _regions(rows)
    ctx = {"engine": record.get("engine_ran") or "", "record": record, "rules": rules,
           "input": before}
    treatments = _treatments(rows, ctx)
    rows.sort(key=lambda r: (r["kind"] != "open", -r["count"]))
    for r in rows:
        points = r.pop("_points")
        r["at_mm"] = points[:PLACES]
        if len(r["nets"]) == 1 and geometry and r["kind"] == "open":
            net = r["nets"][0]
            r["laid"] = {
                "track_mm": round(sum(math.dist(t["a"], t["b"]) for t in geometry.tracks
                                      if t["net"] == net and t["origin"] == "probe_laid"), 2),
                "vias": sum(v["net"] == net and v["origin"] == "probe_laid"
                            for v in geometry.vias)}
        r["corridor"] = [c for n in r["nets"] for c in _corridor(n, points, geometry, intent)]
    return {
        "ok": True, "pcb": str(pcb), "before_pcb": str(before),
        "clean": not opens and not added,
        "open": len(opens), "new_errors": len(added), "errors_by_type": by_type,
        "engine": record.get("engine_ran"),
        "stopped": {k: facts[k] for k in _STOPPED if facts.get(k)},
        "causes": {t["cause"]: t["count"] for t in treatments},
        "treatments": treatments, "regions": regions[:max_rows],
        "rows": rows[:max_rows], "rows_left_out": max(0, len(rows) - max_rows),
        "probes": probes, "notes": notes,
    }
