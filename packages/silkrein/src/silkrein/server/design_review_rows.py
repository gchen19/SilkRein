"""The rows of ``design_review`` that need more than the project's files, and the
checks that had no row: pin voltages, connector protection, isolation and the
spec-against-schematic netlist.

Every function takes a ``Review`` and returns one row. The verdict is the called
check's own. What a check could not judge is counted beside it (``with_gaps``), so a
row that looked at one thing of nine does not say ``pass``.
"""
from __future__ import annotations

import math

from silkrein.server.design_review_table import (
    ITEMS,
    Review,
    crashed,
    items_by_reason,
    na,
    row,
    short,
    with_gaps,
)
from silkrein.server.verify_summary import _error

_NO_PCB, _NO_SCH = "no PCB found", "no schematic found"
_NO_LIMIT = ("no datasheet limit for the pin (inputs.pin_voltage.pin_limits_dir or "
             "overrides)")
_UNDECLARED = ("taken as internal without being declared so "
               "(inputs.connector_protection.external / internal)")
#: a part's own ratings are the derating row's subject, a connector's limits are set
#: by what drives it
_NOT_AN_IC = frozenset(("R", "RN", "C", "L", "FB", "FL", "F", "D", "LED", "Y", "X", "SW",
                        "J", "P", "CN", "TP", "H", "MH"))


# --- the spec's part ratings -------------------------------------------------------

def _at_stated_voltages(r: Review) -> dict:
    """The spec, with the caller's voltage as the ``voltage_v`` of each net given one."""
    nets = r.spec.get("nets")
    if not r.rail_voltages or not nets:
        return r.spec
    # KiCad writes the root sheet's net ``VBAT`` as ``/VBAT``: a caller may give either
    volts = r.voltages_on([s + n["name"] for n in nets for s in ("", "/")])
    given = {n: volts.get(n, volts.get(f"/{n}")) for n in (net["name"] for net in nets)}
    return {**r.spec, "nets": [n if given[n["name"]] is None
                               else {**n, "voltage_v": given[n["name"]]} for n in nets]}


def derating(r: Review) -> dict:
    from silkrein.server.tools.analysis import check_derating_tool
    if not r.spec:
        return na("needs the circuit spec with part ratings (spec)")
    got = check_derating_tool(_at_stated_voltages(r), **r.args("derating"))
    if got.get("ok") is False:
        return crashed(got.get("error"))
    rows = [{k: f.get(k) for k in ("ref", "check", "margin", "severity")}
            for f in got["findings"] if f["severity"] == "error"]
    out = row(got["error_count"], rows, assessed=got["assessed"],
              warnings=got["warning_count"], profile=got["profile"])
    return with_gaps(out, [(u["ref"], f"{u['check']}: {u['detail']}") for u in got["unassessed"]],
                     done=got["assessed"], nothing="the spec has no part to judge")


# --- rows that need a number only the designer has ---------------------------------

def thermal(r: Review) -> dict:
    from silkrein.server.tools.analysis import analyze_thermal_tool
    if not r.pcb:
        return na(_NO_PCB)
    given = r.args("thermal")
    if not given.get("dissipation"):
        return na("needs each hot part's dissipation in watts (inputs.thermal.dissipation)")
    got = analyze_thermal_tool(str(r.pcb), **given)
    parts = got["parts"]
    hottest = {"hottest": {k: parts[0][k] for k in ("ref", "t_junction_c")}} if parts else {}
    if given.get("max_junction_c") is None:
        return {**na("no temperature limit to judge by (inputs.thermal.max_junction_c)"),
                **hottest}
    # a part the model could not assess (#706) has no temperature: a gap, never hot or cool
    unknown = [p for p in parts if p.get("status") == "not_assessed"]
    parts = [p for p in parts if p.get("status") != "not_assessed"]
    hot = [p for p in parts if p["within_budget"] is False]
    gaps = [(n["ref"], n["why"]) for n in got["not_checked"]]
    listed = {ref for ref, _why in gaps}     # analyze_thermal names them there too
    gaps += [(p["ref"], p.get("reason") or "not assessed") for p in unknown
             if p["ref"] not in listed]
    out = row(len(hot), [{k: p[k] for k in ("ref", "t_junction_c", "margin_k")} for p in hot],
              parts=len(parts), ambient_c=given.get("ambient_c", 25.0),
              max_junction_c=given["max_junction_c"], **hottest)
    return with_gaps(out, gaps, done=sum(p["within_budget"] is not None for p in parts),
                     noun="parts", nothing="no part with a dissipation was modelled")


def rails_without_a_load(r: Review, given: set[str]) -> list[str]:
    """Power rails of the schematic that feed something and were given no current."""
    if not r.sch:
        return []
    _g, power = r.graph()
    return sorted(rail["name"] for rail in power["rails"]
                  if rail["consumer_count"] and rail["name"].lstrip("/") not in given)


def _drop_inputs(r: Review) -> dict:
    given = r.args("pdn_drop")
    if r.rail_voltages:     # at its lowest a rail allows the least drop; the row's own wins
        given["rail_voltages"] = {**r.voltages_on(r.board_nets(), lowest=True),
                                  **(given.get("rail_voltages") or {})}
    return given


def power_rails(r: Review) -> dict:
    """``analyze_all_power_rails`` on the review's currents, solved once for the two rows
    that read it (``pdn_drop`` and ``ampacity``)."""
    from silkrein.server.tools.signal_integrity import analyze_all_power_rails_tool
    if r.rails is None:
        r.rails = analyze_all_power_rails_tool(str(r.pcb), **_drop_inputs(r))
    return r.rails


def pdn_drop(r: Review) -> dict:
    if not r.pcb:
        return na(_NO_PCB)
    if not r.routed():
        return na("the board has no routed track")
    given = r.args("pdn_drop")
    if not given.get("currents") and not given.get("discover"):
        return na("needs each rail's load current (inputs.pdn_drop.currents)")
    got = power_rails(r)
    if not got["ok"]:
        return crashed(got.get("error"))
    judged = []
    # a rail_voltages name that is no net; a rail's own rows are read with the rail
    own = [n for rail in got["rails"] for n in rail.get("not_checked") or ()]
    gaps = [(str(n["net"]), str(n["why"])) for n in got.get("not_checked") or ()
            if n not in own]
    for rail in got["rails"]:
        net = rail.get("net")
        if not rail.get("ok"):
            gaps.append((str(net), str(rail.get("error")).split(" (available")[0]))
        elif rail["all_within_budget"] is not None:
            judged.append(rail)
        elif rail.get("rail_voltage_source") == "unknown":
            gaps.append((net, "the rail's voltage is not in its name; give rail_voltages"))
        else:
            gaps += [(net, str(n["why"])) for n in rail["not_checked"]]
    bad = [x for x in judged if not x["all_within_budget"]]
    named = {str(x.get("net")).lstrip("/") for x in got["rails"]}
    gaps += [(n, "no load current given for the rail") for n in rails_without_a_load(r, named)]
    moving = [x["net"] for x in judged if x["all_within_budget"]
              and ((x.get("mesh") or {}).get("convergence") or {}).get("converged") is False]
    gaps += [(n, "the answer still moves with the mesh") for n in moving]
    rows = [{"net": x["net"], **{k: (x["worst"] or {}).get(k)
                                 for k in ("ref", "pad", "voltage_drop_mv")},
             "budget_drop_mv": x["budget_drop_mv"],
             "unreached_sinks": sum(not p.get("reachable") for p in x["paths"])}
            for x in sorted(bad, key=lambda x: -((x["worst"] or {}).get("voltage_drop_mv")
                                                 or math.inf))]
    out = row(len(bad), rows, rails=len(judged), not_included=got.get("not_included", []),
              **({"worst_drop": got["worst"]} if got["worst"] else {}))
    return with_gaps(out, gaps, done=len(judged) - len(moving), noun="rails",
                     nothing="no rail was analysed")


def _no_pair(halves: list[str] | None) -> str:
    said = "no differential pair recognised"
    return said if not halves else (
        f"{said}. Nets that look like one half: {', '.join(halves[:_HALVES])}. Pass "
        "inputs.length_match.groups, or name the pair in the spec (diff_pair_with)")


#: half pairs named in the reason of a row; ``half_pairs`` has all of them
_HALVES = 8


def length_match(r: Review) -> dict:
    from silkrein.core.analysis.length_match import analyze_length_match
    if not r.pcb:
        return na(_NO_PCB)
    if not r.routed():
        return na("the board has no routed track")
    given = r.args("length_match")
    limits = {k: given[k] for k in ("tolerance_mm", "tolerance_ps") if given.get(k) is not None}
    got = analyze_length_match(r.pcb, given.get("groups"), **limits)
    groups = got["groups"]
    gaps = [(n["group"], n["why"]) for n in got["not_checked"] if n.get("group")]
    if not groups:
        return na(short("; ".join(why for _g, why in gaps)) if gaps
                  else _no_pair(got.get("half_pairs")))
    halves = {"half_pairs": got["half_pairs"]} if got.get("half_pairs") else {}
    if not limits:
        return {**na(f"{len(groups)} pair(s) found but no skew budget to judge them by "
                     "(inputs.length_match.tolerance_ps)"),
                "pairs": len(groups), "worst_skew_ps": (got["worst"] or {}).get("skew_ps"),
                **halves}
    bad = [g for g in groups if g["matched"] is False]
    out = row(len(bad), [{k: g[k] for k in ("group", "skew_ps", "length_spread_mm")}
                         for g in sorted(bad, key=lambda g: -g["skew_ps"])],
              pairs=len(groups), worst_skew_ps=(got["worst"] or {}).get("skew_ps"), **limits,
              **halves)
    return with_gaps(out, gaps, done=sum(g["matched"] is not None for g in groups),
                     noun="members or pairs", nothing="no pair could be judged")


# --- SPICE --------------------------------------------------------------------------

_LIMIT_KEYS = frozenset({"probe", "figure", "measured", "at_least", "at_most"})
_BENCH_KEYS = frozenset({"source", "analysis", "sources", "probes", "models", "directives",
                         "timeout_s", "step_at_s", "settle_band_pct", "limits"})


def _bench_error(bench: dict) -> str | None:
    if not isinstance(bench, dict) or not bench.get("source") or not bench.get("analysis"):
        return "a bench is {source, analysis, limits, …}: the arguments of spice_simulate"
    if unknown := sorted(set(bench) - _BENCH_KEYS):
        return (f"a bench has unknown {', '.join(unknown)}; "
                f"accepted: {', '.join(sorted(_BENCH_KEYS))}")
    for lim in bench.get("limits") or ():
        if (not isinstance(lim, dict) or set(lim) - _LIMIT_KEYS
                or ("probe" in lim) == ("measured" in lim)
                or not {"at_least", "at_most"} & set(lim)):
            return ("a limit is {probe, figure} or {measured}, with at_least and / or "
                    f"at_most; got {lim}")
    return None


def _figure(got: dict, lim: dict):
    """The number a limit is about: a ``.meas`` result, a node of an operating point, or
    ``figure`` of a probe (``last``, ``max``, ``after_step.overshoot_v``, …). ngspice writes
    names in lower case, so a probe is found in any case (#845)."""
    from silkrein.analysis import spice_probes
    if "measured" in lim:
        value = (got.get("measured") or {}).get(lim["measured"])
    elif got.get("kind") == "op":
        value = spice_probes.find(got.get("data") or {}, lim["probe"])
    else:
        value = spice_probes.find(got.get("metrics") or {}, lim["probe"])
        for key in str(lim.get("figure", "")).split("."):
            value = value.get(key) if isinstance(value, dict) else None
        if isinstance(value, dict):
            value = value.get("value")
    good = isinstance(value, (int, float)) and math.isfinite(value)
    return value if good else None


def _holds(value: float, lim: dict) -> bool:
    return (value >= lim.get("at_least", -math.inf)) and (value <= lim.get("at_most", math.inf))


def _simulate(bench: dict) -> dict:
    """The bench's result; a refused or crashed run is ``ok: False`` like a failed one, so
    that it does not hide what another bench found."""
    from silkrein.core.path_policy import guard_kwargs
    from silkrein.server.tools.spice import spice_simulate
    args = {k: v for k, v in bench.items() if k != "limits"}
    try:
        guard_kwargs(args, "spice_simulate")
        return spice_simulate(**args)
    except Exception as exc:
        return {"ok": False, "errors": [_error(exc)]}


def spice(r: Review) -> dict:
    benches = r.args("spice").get("benches") or []
    if not benches:
        return na("needs a SPICE testbench with the limits it must meet (inputs.spice.benches)")
    if error := next(filter(None, map(_bench_error, benches)), None):
        return crashed(error)
    rows, gaps, broken, done, fidelity = [], [], [], 0, set()
    for i, given in enumerate(benches):
        got = _simulate(given)
        if not got.get("ok"):
            broken.append(f"bench {i}: " + "; ".join(map(str, got.get("errors") or ["no result"])))
            continue
        fidelity.add((got.get("model_fidelity") or {}).get("overall"))
        if not given.get("limits"):
            gaps.append((f"bench {i}", "the bench ran but states no limits to judge it by"))
        for lim in given.get("limits") or ():
            value = _figure(got, lim)
            if value is None:
                name = lim.get("measured") or f"{lim['probe']} {lim.get('figure', '')}"
                gaps.append((f"bench {i}", f"no value for {name}"))
                continue
            done += 1
            if not _holds(value, lim):
                rows.append({"bench": i, **lim, "value": float(f"{value:.6g}")})
    if broken and not rows:
        return {**crashed(broken[0]), "benches": len(benches), "benches_failed": len(broken)}
    out = row(len(rows), rows, benches=len(benches), limits=done,
              model_fidelity=sorted(filter(None, fidelity)))
    if broken:
        out["benches_failed"] = len(broken)
    return with_gaps(out, gaps, done=done, noun="limits", nothing="no limit was judged")


# --- checks on the net graph ----------------------------------------------------------

#: The check's reasons, in the few words a table row has room for.
_NOT_JUDGED = {
    "limit_from_own_rail": _NO_LIMIT, "no_limit": _NO_LIMIT,
    "no_known_voltage": "the voltage of the pin's net is not known (rail_voltages)",
    "undecided_output": "an output by name only (undecided_outputs)",
}


def _coverage_gaps(got: dict) -> list[tuple[str, str]]:
    """One ``(pin, reason)`` per pin the check itself says it did not judge: a pin
    whose limit is its own rail, whose voltage or limit is unknown, or that is an
    output by its name alone."""
    gaps = [(f"{p['ref']}.{p['pin']}", _NOT_JUDGED.get(p["reason"], p["reason"]))
            for p in got.get("not_assessed") or ()]
    gaps += [(f"{p['ref']}.{p['pin']}", _NOT_JUDGED["undecided_output"])
             for p in got.get("undecided_outputs") or ()]
    return gaps


def pin_voltage(r: Review) -> dict:
    from silkrein.analysis.analysis import build_pin_voltage_overlay, check_pin_voltage_tolerance
    from silkrein.analysis.analysis.pin_overrides import override_report, parse_overrides
    if not r.sch:
        return na(_NO_SCH)
    given = r.args("pin_voltage")
    overrides = parse_overrides(given.get("overrides"))
    graph, _power = r.graph()
    tables: dict = {}
    overlay = build_pin_voltage_overlay(graph, overrides=overrides or None, report=tables,
                                        pin_limits_dir=given.get("pin_limits_dir"))
    got = check_pin_voltage_tolerance(graph, overlay)
    done, gaps = got.get("compared", 0), _coverage_gaps(got)
    gaps += [(key, "the override names no pin of the schematic") for key in
             override_report(graph, overrides).get("overrides", {}).get("unmatched", ())]
    gaps += [("pin limit table", str(p)) for p in tables.get("problems") or ()]
    rows = [{k: v[k] for k in ("ref", "pin", "net", "driving_v", "v_max_allowed")}
            for v in sorted(got["violations"], key=lambda v: -v["excess_v"])]
    out = row(got["violation_count"], rows, warnings=got["warning_count"], pins=done)
    if done:        # a misspelt rail left its pins judged at the voltage of the name
        gaps += [(n, "rail_voltages names no net of the board")
                 for n in r.voltage_report().get("rail_voltages", {}).get("unmatched", ())]
    return with_gaps(out, gaps, done=done, noun="pins",
                     nothing="no IC pin with a voltage limit recognised")


def connector_protection(r: Review) -> dict:
    from silkrein.analysis.analysis.connector_protection import (
        WAIVER_PROPERTY,
        check_connector_protection,
    )
    if not r.sch:
        return na(_NO_SCH)
    given = r.args("connector_protection")
    got = check_connector_protection(r.graph()[0], **given)
    if not got["ok"]:
        return crashed(got["error"])
    declared = set(given.get("internal") or ())
    gaps = [(c["ref"], _UNDECLARED)
            for c in got["internal"] if c["ref"] not in declared and c["basis"] != "declared"]
    gaps += [(ref, "declared, but not in the schematic") for ref in got["unknown_refs"]]
    gaps += [(c["ref"], "the clamp's or its line's voltage is not known")
             for c in got["clamp_ratings"] if c["verdict"] == "unchecked"]
    errors = [x for x in (*got["unprotected"], *got["clamp_returns"], *got["clamp_ratings"])
              if x.get("severity") == "error"]
    rows = [{k: x[k] for k in ("ref", "pin", "net", "verdict", "clamp", "return")
             if x.get(k) is not None} for x in errors]
    out = row(got["error_count"], rows, warnings=got["warning_count"],
              external=got["external_count"], waived_pins=got["waived_count"])
    if got["waived"]:
        out[ITEMS] = items_by_reason(
            (f"{w['ref']}.{w['pin']}", w["reason"],
             "inputs.connector_protection.waivers" if w["source"] == "argument"
             else f"{WAIVER_PROPERTY} property of {w['ref']}") for w in got["waived"])
    return with_gaps(out, gaps, done=got["external_count"], noun="connectors or clamps",
                     nothing="no external connector recognised or declared")


# --- isolation ------------------------------------------------------------------------

_NO_DOMAINS = ("declares no isolation domains, so nothing was checked; a board that needs "
               "none takes a waiver saying so")


def isolation_topology(r: Review) -> dict:
    from silkrein.layout.authoring.isolation_rules import check_isolation
    if not r.spec:
        return na("needs the circuit spec with its isolation domains (spec)")
    got = check_isolation(r.circuit())
    if not got["checked"]:
        return na(f"the spec {_NO_DOMAINS}")
    errors = [v for v in got["violations"] if v["severity"] == "error"]
    rows = [{k: v[k] for k in ("type", "part", "net", "domains") if v.get(k)} for v in errors]
    return row(len(errors), rows, domains=len(got["domains"]),
               warnings=len(got["violations"]) - len(errors))


def isolation_spacing(r: Review) -> dict:
    from silkrein.fab.authoring.spacing_evidence import build_spacing_evidence
    if not r.pcb:
        return na(_NO_PCB)
    got = build_spacing_evidence(r.pcb, isolation=(r.spec or {}).get("isolation"))
    if got is None:
        return na(f"the board {_NO_DOMAINS}")
    rep = got.as_dict()
    found = [(p, m) for p in rep["pairs"] for m in p["measurements"]]
    bad = [(p, m) for p, m in found if m["status"] == "violation"]
    if rep["errors"] and not bad:
        return crashed("; ".join(rep["errors"]))
    if not rep["pairs"]:
        return na(short("; ".join(rep["warnings"]) or "no isolation pair is gated on this board"))
    # nothing nearer than the probe distance is a compliant pair; no probe is no answer
    gaps = [(" <-> ".join(p["domains"]), f"{m['constraint']} not measured") for p, m in found
            if m["status"] == "unmeasured" and m["probe_mm"] is None]
    gaps += [(" <-> ".join(p["domains"]), "the board has no rule for this pair")
             for p in rep["pairs"] if not p["enforced"]]
    out = row(len(bad), [{"domains": p["domains"], **{k: m[k] for k in (
        "constraint", "required_mm", "measured_mm")}} for p, m in bad],
        pairs=len(rep["pairs"]), **({"errors": len(rep["errors"])} if rep["errors"] else {}))
    done = sum(p["enforced"] and not any(q is p and m["status"] == "unmeasured"
                                         and m["probe_mm"] is None for q, m in found)
               for p in rep["pairs"])
    return with_gaps(out, gaps, done=done, noun="pairs",
                     nothing="no isolation pair could be judged")


# --- the spec against the schematic -----------------------------------------------------

def netlist_partition(r: Review) -> dict:
    """Shorts and opens between the spec and the schematic KiCad reads. The net NAMES,
    and the board against the schematic, are the ``drc`` row's parity errors."""
    from silkrein.core.authoring.netlist_partition import check_netlist_partition
    if not r.spec:
        return na("needs the circuit spec to compare the schematic with (spec)")
    if not r.sch:
        return na(_NO_SCH)
    got = check_netlist_partition(r.sch, [(n.name, n.nodes) for n in r.circuit().nets])
    if not got["checked"]:
        return crashed(got["reason"])
    rows = [{"short": m["spec_nets"], "net": m["emitted_net"]} for m in got["merged"]]
    rows += [{"open": s["spec_net"], "pieces": len(s["groups"])} for s in got["split"]]
    pins = sum(len(n.nodes) for n in r.circuit().nets)
    gaps = [("", "the schematic's netlist does not have the pin")] * got["unverified_pins"]
    out = row(len(rows), rows, nets=got["spec_nets"])
    return with_gaps(out, gaps, done=max(pins - len(gaps), 0), noun="spec pins",
                     nothing="the spec has no net with a pin to compare")


# --- can the pads be soldered ------------------------------------------------------

def solder_openings(r: Review) -> dict:
    """The errors of the stencil review: pads under the solder mask, pads with no paste.
    Its warnings are about how well the paste prints; they stay in the tool's own report."""
    from silkrein.analysis.analysis.stencil import review_stencil_paste
    from silkrein.core.authoring.board_spec import get_fab_profile
    if not r.pcb:
        return na(_NO_PCB)
    got = review_stencil_paste(r.pcb, profile=get_fab_profile(r.fab_profile))
    if got["nets_unreadable"]:
        return na(short(got["nets_unreadable"]))
    bad = [f for f in got["findings"] if f["severity"] == "error"]
    out = row(len(bad), [{"ref": f["ref"], "check": f["kind"], "pads": len(f["pads"])}
                         for f in bad])
    parts = got["footprints"] - len(got["skipped_unplaced"])
    return with_gaps(out, (), done=parts, nothing="no placed part on the board")
