"""SR-2546 — the deterministic layout rulers, as descriptive columns for one board.

usage: layout_rulers.py <board.kicad_pcb> <spec.json> [<workdir>]      (prints the row as JSON)

``measure(pcb, spec)`` runs every layout grader the repo has on one board and returns a
nested row; ``flat(row)`` turns it into dotted scalar columns for a table. ``evaluate.py``
writes the row to ``summary.json["layout"]`` for every arm. Report only: nothing here is a
gate, nothing is weighted, and there is no composite.

The rulers, in the order of the row:

* ``veto``       ``run_drc`` on the refilled copy (errors, unconnected) — the columns the
                 round gate already has, repeated so a back-fill row stands alone
* ``placement``  ``check_placement`` (courtyard overlaps, pad conflicts, parts outside the
                 outline, drilled pads in a courtyard, ratsnest crossings)
* ``craft``      ``report_board_craft`` counts (SR-2545), plus the decoupling distances behind them
* ``recipes``    ``grade_layout_recipe`` / ``grade_layout_considerations`` /
                 ``grade_route_layout`` for every spec part a bundled recipe matches
* ``plane``      ``analyze_reference_plane_continuity`` over every signal net, and
                 ``analyze_reference_plane_crossings``
* ``fab``        ``validate_against_fab`` with the routed board
* ``marks``      ``audit_assembly_marks``
* ``dft``        ``dft_coverage`` (flying probe)
* ``ampacity``   ``check_ampacity`` on the supply rails at ``ASSUMED_RAIL_CURRENT_A``

Three things are this file's own choices and are recorded in ``row["params"]``:

1. The board is measured on a refilled copy with its ``.kicad_pro`` and ``.kicad_dru`` beside
   it, so a stale pour cannot move a ruler and the board's custom rules are in force.
2. Net names are taken from the BOARD: an arm may name its nets anything (the netlist check
   compares pin sets), so each spec net is mapped to the board net its pads carry.
3. The specs carry no currents. Every supply rail is checked at one assumed current. It is
   an assumption, not a load model: read the ampacity columns as "widths at 1 A".

A ruler that raises is recorded as ``{"error": ...}`` and the others still run.
"""
from __future__ import annotations

import collections
import json
import re
import shutil
import statistics
import sys
import tempfile
from pathlib import Path

ASSUMED_RAIL_CURRENT_A = 1.0
GROUND_RE = re.compile(r"^/?(GND|AGND|DGND|PGND|VSS)", re.I)
RAIL_RE = re.compile(r"^/?(\+\d|VBUS|VIN|VCC|VDD|VBAT)", re.I)

# Which way is "better", for the columns where a reviewer would say so. Used only to line a
# ruler up against a judge verdict in the back-fill; a column that is not listed is reported
# and never compared. -1: lower is better, +1: higher is better.
SENSE = {
    "veto.drc_errors": -1, "veto.unconnected": -1,
    "placement.courtyard_overlaps": -1, "placement.pad_conflicts": -1,
    # outside_outline also counts courtyard_over_edge, which check_placement calls right for a
    # connector that overhangs its edge: only the pad-off-board errors have a direction.
    "placement.outside_outline_errors": -1, "placement.pth_in_courtyard": -1,
    "placement.ratsnest_crossings_per_edge": -1, "placement.board_area_mm2": -1,
    "craft.power_pins_without_cap": -1, "craft.decaps_on_other_side": -1,
    "craft.off_angle_segments": -1, "craft.corners_90": -1, "craft.corners_acute": -1,
    "craft.vias": -1, "craft.vias_foreign_under_parts": -1, "craft.pads_not_escaped": -1,
    "craft.signal_segments_on_planes": -1, "craft.copper_without_net": -1,
    "craft.decap_dist_mm_median": -1, "craft.decap_dist_mm_max": -1, "craft.decap_path_none": -1,
    "craft.track_mm": -1,
    "recipes.companions_within_budget": +1, "recipes.pours_present": +1,
    "recipes.considerations_mean": +1, "recipes.considerations_misses": -1,
    "recipes.route_mean_continuity": +1, "recipes.route_worst_continuity": +1,
    "plane.coverage": +1, "plane.nets_continuous_fraction": +1, "plane.worst_coverage": +1,
    "plane.crossings": -1,
    "fab.violations": -1, "fab.warnings": -1,
    "marks.findings": -1,
    "dft.uncovered": -1, "dft.must_cover_uncovered": -1, "dft.violations": -1,
    "ampacity.over_budget_nets": -1, "ampacity.over_budget_segments": -1,
    "ampacity.worst_temp_rise_c": -1, "ampacity.min_width_mm": +1,
}


def _guard(fn):
    try:
        return fn()
    except Exception as exc:  # a ruler must not take the grade down with it
        return {"error": f"{type(exc).__name__}: {exc}"[:300]}


def _tool(res: dict) -> dict:
    """A tool's own refusal ({ok: False, reason}) becomes the same {"error"} a raise does."""
    if isinstance(res, dict) and res.get("ok") is False and ("reason" in res or "error" in res):
        raise RuntimeError(str(res.get("reason") or res.get("error")))
    return res


def refilled_copy(pcb: Path, workdir: Path) -> tuple[Path, dict]:
    """``pcb`` copied into ``workdir`` with its project AND custom-rules files, refilled, then
    graded by ``run_drc`` under those rules. Returns the copy and the DRC census of it.

    The rules files stay beside the copy, because the other rulers read them too. A board
    with no ``.kicad_pro`` is refused (``DetachedBoardError``), as by every DRC surface."""
    from kicad_mcp.drc import SIDECAR_EXTS, run_drc, run_refill_zones, stage_design_rules
    workdir.mkdir(parents=True, exist_ok=True)
    copy = workdir / pcb.name
    shutil.copy(pcb, copy)
    for ext in SIDECAR_EXTS:        # a reused workdir must not lend the board an older rules file
        copy.with_suffix(ext).unlink(missing_ok=True)
    stage_design_rules(copy, rules_from=pcb)
    rep = workdir / "drc_refilled.json"
    rep.unlink(missing_ok=True)
    fill = run_refill_zones(copy, rules_from=pcb)
    if not fill.ok:
        raise RuntimeError(f"zone refill failed for {copy}: {fill.stderr[-300:]}")
    res = run_drc(copy, report_path=rep, schematic_parity=False, rules_from=pcb)
    if res.report is None:
        raise RuntimeError(f"kicad-cli pcb drc wrote no report for {copy}: {res.stderr[-300:]}")
    return copy, {"drc_errors": sum(v["severity"] == "error" for v in res.report["violations"]),
                  "unconnected": len(res.report.get("unconnected_items", [])),
                  "project_rules": bool(res.design_rules["project"]),
                  "custom_rules": bool(res.design_rules["dru"])}


def board_nets(pcb: Path, spec: dict) -> dict:
    """{spec net name: the board net most of its pads carry}. A spec net none of whose pads
    resolves is left out."""
    from kicad_mcp.authoring.pcb.placement_board import read_placed_board
    board = read_placed_board(pcb)
    on = {(p.ref, str(p.num)): p.net for p in board.pads if p.net}
    out = {}
    for n in spec["nets"]:
        got = collections.Counter(on[(r, str(p))] for r, p in n["nodes"] if (r, str(p)) in on)
        if got:
            out[n["name"]] = got.most_common(1)[0][0]
    return out


def matching_recipes(spec: dict) -> list[str]:
    """Stems of the bundled production recipes that match a part of ``spec`` — the same
    selection ``select_library_recipes`` makes (most specific recipe per part), as stems."""
    from kicad_mcp.authoring.recipes import schema as RS
    cands = [(p.stem, RS.load_recipe(p)) for p in sorted(RS._LIBRARY_DIR.glob("*.json"))
             if p.stem not in RS._NON_PRODUCTION_RECIPE_STEMS]
    chosen = set()
    for part in spec["parts"]:
        m = [(s, r) for s, r in cands if r.part_match.matches(str(part.get("value", "")), str(part.get("footprint", "")))]
        if m:
            chosen.add(max(m, key=lambda sr: (len(sr[1].part_match.value_regex or ""), sr[1].name))[0])
    return sorted(chosen)


def _frac(text):
    """'3/7' -> [3, 7]; anything else -> None."""
    m = re.fullmatch(r"(\d+)/(\d+)", str(text))
    return [int(m.group(1)), int(m.group(2))] if m else None


def _placement(pcb, spec):
    from kicad_mcp.tools import placement as PL
    r = _tool(PL.check_placement(str(pcb), spec))
    o = r.get("outline_mm")
    rat = r.get("ratsnest") or {}
    return {"legal": r.get("legal"), **r.get("counts", {}),
            "outside_outline_errors": sum(1 for x in r.get("outside_outline", []) if x.get("finding") != "courtyard_over_edge"),
            "ratsnest_crossings": rat.get("crossings"),
            "ratsnest_crossings_per_edge": (rat.get("advisory") or {}).get("value"),
            "board_area_mm2": round((o[2] - o[0]) * (o[3] - o[1]), 1) if o else None}


def _craft(pcb):
    from kicad_mcp.tools import placement as PL
    r = _tool(PL.report_board_craft(str(pcb)))
    out = dict(r["counts"])
    rows = [x for x in r.get("decoupling", {}).get("rows", []) if x.get("cap")]
    d = [x["dist_mm"] for x in rows if x.get("dist_mm") is not None]
    out["decap_dist_mm_median"] = round(statistics.median(d), 3) if d else None
    out["decap_dist_mm_max"] = round(max(d), 3) if d else None
    out["decap_path_none"] = r.get("decoupling", {}).get("counts", {}).get("path_none")
    out["track_mm"] = r.get("track_angles", {}).get("board", {}).get("length_mm")
    return out


def _recipes(pcb, spec):
    from kicad_mcp.tools import placement as PL
    per, tot = {}, collections.defaultdict(list)
    for stem in matching_recipes(spec):
        row = {}
        g = _guard(lambda: _tool(PL.grade_layout_recipe(str(pcb), spec, stem))["grades"])
        if isinstance(g, dict):
            row["recipe_error"] = g["error"]
        else:
            row["ics"] = [x["ic_ref"] for x in g]
            for key in ("companions_within_budget", "pours_present"):
                fr = [f for f in (_frac(x["summary"].get(key)) for x in g) if f]
                row[key] = [sum(f[0] for f in fr), sum(f[1] for f in fr)]
                tot[key].append(row[key])
            row["hot_loop_inductance_nh"] = [x["summary"].get("hot_loop_inductance_nh") for x in g]
        g = _guard(lambda: _tool(PL.grade_layout_considerations(str(pcb), spec, stem))["grades"])
        if isinstance(g, dict):
            row["considerations_error"] = g["error"]
        else:
            row["considerations_mean"] = [x.get("mean") for x in g]
            row["considerations_misses"] = sum(len(x.get("misses", [])) for x in g)
            row["considerations_rules"] = sum(len(x.get("rule_scores", {})) for x in g)
            tot["considerations_mean"] += [x["mean"] for x in g if x.get("mean") is not None]
            tot["considerations_misses"].append(row["considerations_misses"])
        g = _guard(lambda: _tool(PL.grade_route_layout(str(pcb), spec, stem))["grades"])
        if isinstance(g, dict):
            row["route_error"] = g["error"]
        else:
            row["route_mean_continuity"] = [x["summary"].get("mean_continuity") for x in g]
            row["route_worst_continuity"] = [x["summary"].get("worst_continuity") for x in g]
            row["min_keepout_clearance_mm"] = [x["summary"].get("min_keepout_clearance_mm") for x in g]
            tot["route_mean_continuity"] += [v for v in row["route_mean_continuity"] if v is not None]
            tot["route_worst_continuity"] += [v for v in row["route_worst_continuity"] if v is not None]
        per[stem] = row

    def pooled(key):
        a, b = sum(f[0] for f in tot[key]), sum(f[1] for f in tot[key])
        return round(a / b, 4) if b else None
    # Across the board's recipes: fractions are pooled counts, means are plain means over ICs,
    # "worst" is the minimum. No recipe is weighted against another.
    return {"matched": sorted(per), "per_recipe": per,
            "companions_within_budget": pooled("companions_within_budget"),
            "pours_present": pooled("pours_present"),
            "considerations_mean": round(statistics.mean(tot["considerations_mean"]), 4) if tot["considerations_mean"] else None,
            "considerations_misses": sum(tot["considerations_misses"]) if tot["considerations_misses"] else None,
            "route_mean_continuity": round(statistics.mean(tot["route_mean_continuity"]), 4) if tot["route_mean_continuity"] else None,
            "route_worst_continuity": min(tot["route_worst_continuity"]) if tot["route_worst_continuity"] else None}


def _plane(pcb, nets):
    from kicad_mcp.tools import signal_integrity as SI
    ground = sorted({b for s, b in nets.items() if GROUND_RE.match(s)})
    if not ground:
        raise RuntimeError("no ground net among the spec's nets on this board")
    signals = sorted({b for s, b in nets.items() if not GROUND_RE.match(s) and not RAIL_RE.match(s)})
    r = _tool(SI.analyze_reference_plane_continuity_tool(str(pcb), signals, reference_nets=tuple(ground)))
    routed = [n for n in r["nets"] if n.get("coverage") is not None]
    sampled, ref = sum(n["sampled"] for n in routed), sum(n["referenced"] for n in routed)
    worst = min(routed, key=lambda n: n["coverage"]) if routed else None
    out = {"reference_nets": ground, "signal_nets": len(signals), "nets_routed": len(routed),
           "sampled": sampled, "referenced": ref,
           "coverage": round(ref / sampled, 4) if sampled else None,
           "nets_continuous": sum(bool(n.get("continuous")) for n in routed),
           "nets_continuous_fraction": round(sum(bool(n.get("continuous")) for n in routed) / len(routed), 4) if routed else None,
           "worst_net": worst and worst["net"], "worst_coverage": worst and worst["coverage"]}
    x = _guard(lambda: _tool(SI.analyze_reference_plane_crossings_tool(str(pcb), None, reference_nets=tuple(ground))))
    if "error" in x:
        out["crossings_error"] = x["error"]
    else:
        out["crossings"] = len(x.get("crossings", []))
        out["crossings_checked_nets"] = x.get("checked_nets")
    return out


def _fab(pcb, spec):
    from kicad_mcp.tools import fab as F
    r = F.validate_against_fab(spec, routed_pcb=str(pcb))
    if "violations" not in r:
        _tool(r)

    def kinds(items):
        return dict(collections.Counter(str(v.get("rule") or v.get("kind") or v.get("type") or v.get("check") or "?")
                                        if isinstance(v, dict) else "?" for v in items))
    return {"profile": r.get("profile"), "violations": len(r["violations"]), "warnings": len(r.get("warnings", [])),
            "violation_kinds": kinds(r["violations"]), "warning_kinds": kinds(r.get("warnings", []))}


def _marks(pcb, spec):
    from kicad_mcp.tools import fab as F
    r = _tool(F.audit_assembly_marks(str(pcb), spec))
    return {"checked": r.get("checked_count"), "findings": r.get("finding_count"), "by_status": r.get("by_status", {})}


def _dft(pcb):
    from kicad_mcp.tools import fab as F
    c = _tool(F.dft_coverage(str(pcb)))["counts"]
    return {k: c.get(k) for k in ("nets", "covered", "uncovered", "must_cover", "must_cover_uncovered",
                                  "probe_points", "violations", "warnings")}


def _ampacity(pcb, nets):
    from kicad_mcp.tools import signal_integrity as SI
    rails = sorted({b for s, b in nets.items() if RAIL_RE.match(s)})
    if not rails:
        raise RuntimeError("no supply rail among the spec's nets on this board")
    r = _tool(SI.check_ampacity_tool(str(pcb), net_currents={n: ASSUMED_RAIL_CURRENT_A for n in rails}))
    widths = [w for n in r["nets"] for w in n.get("widths", [])]
    return {"rails": rails, "assumed_current_a": ASSUMED_RAIL_CURRENT_A,
            "rails_with_tracks": sum(1 for n in r["nets"] if n.get("widths")),
            # Trace-only, as before SR-3225 folded vias into the verdict (an older
            # tree has no `traces_within_budget` key and no vias in it).
            "over_budget_nets": sum(1 for n in r["nets"]
                                    if n.get("traces_within_budget", n.get("all_within_budget")) is False),
            "segments": sum(w.get("count", 0) for w in widths),
            "over_budget_segments": sum(w.get("count", 0) for w in widths if w.get("within_budget") is False),
            "worst_temp_rise_c": max((w["temp_rise_c"] for w in widths), default=None),
            "min_width_mm": min((w["width_mm"] for w in widths), default=None)}


def measure(pcb, spec: dict, workdir=None) -> dict:
    """Every ruler on ``pcb`` (see the module docstring). ``workdir`` keeps the refilled copy;
    without one a temporary directory is used and removed."""
    pcb = Path(pcb).resolve()
    tmp = None if workdir else tempfile.mkdtemp(prefix="rulers_")
    row = {"params": {"assumed_rail_current_a": ASSUMED_RAIL_CURRENT_A, "refilled_copy": True,
                      "net_names": "from the board's pads"}}
    try:
        try:
            copy, row["veto"] = refilled_copy(pcb, Path(workdir or tmp))
        except Exception as exc:
            row["veto"] = {"error": f"{type(exc).__name__}: {exc}"[:300]}
            row["params"]["refilled_copy"] = False
            copy = pcb
        try:
            nets = board_nets(copy, spec)
        except Exception as exc:
            row["nets_error"], nets = f"{type(exc).__name__}: {exc}"[:300], {}
        row["placement"] = _guard(lambda: _placement(copy, spec))
        row["craft"] = _guard(lambda: _craft(copy))
        row["recipes"] = _guard(lambda: _recipes(copy, spec))
        row["plane"] = _guard(lambda: _plane(copy, nets))
        row["fab"] = _guard(lambda: _fab(copy, spec))
        row["marks"] = _guard(lambda: _marks(copy, spec))
        row["dft"] = _guard(lambda: _dft(copy))
        row["ampacity"] = _guard(lambda: _ampacity(copy, nets))
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)
    return row


def flat(row: dict) -> dict:
    """``{"section.column": scalar}`` for every scalar one level down; nested detail
    (``per_recipe``, ``by_status``, kinds, lists) stays in the row only."""
    out = {}
    for sec, cols in row.items():
        if sec == "params" or not isinstance(cols, dict):
            continue
        for k, v in cols.items():
            if isinstance(v, (int, float, bool, str)) or v is None:
                out[f"{sec}.{k}"] = v
    return out


if __name__ == "__main__":
    print(json.dumps(measure(sys.argv[1], json.load(open(sys.argv[2])), sys.argv[3] if len(sys.argv) > 3 else None),
                     indent=1, default=str))
