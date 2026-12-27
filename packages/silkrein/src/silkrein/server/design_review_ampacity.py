"""The ``ampacity`` row of ``design_review`` (#860): is the copper of each rail wide
enough for the current the review was given.

It takes no current of its own. The loads are those of ``inputs.pdn_drop``, and the
source of each rail is the one the drop analysis used, so the two rows judge the same
rail. The verdict is ``check_ampacity``'s.
"""
from __future__ import annotations

from silkrein.server.design_review_table import Review, crashed, na, row, with_gaps

_IN_A_POUR = ("tracks and vias are within budget; part of the current runs in a pour, "
              "which is not passed (look for necks)")


def _loads(r: Review, rails: list[dict]) -> tuple[dict, dict, list[tuple[str, str]]]:
    """``(loads, net_currents, gaps)`` for ``check_ampacity``. A rail whose source is known
    has its currents solved; one without, or whose "source" is one of its own sinks, is
    judged with its whole current in every track, the upper bound."""
    stated = r.args("pdn_drop").get("currents") or {}
    loads, whole, gaps = {}, {}, []
    for rail in rails:
        net = rail.get("net")
        sinks = stated.get(net) or [
            {**p["sink"], "current_a": p["current_a"]} for p in rail.get("paths") or ()]
        if not net or not sinks:
            gaps.append((str(net), str(rail.get("error") or "no load current given for the rail")))
            continue
        source = {k: (rail.get("source") or {}).get(k) for k in ("ref", "pad")}
        at = (source["ref"], str(source["pad"]))
        if rail.get("ok") and source["ref"] and at not in {
                (s["ref"], str(s["pad"])) for s in sinks}:
            loads[net] = {"source": source, "sinks": sinks}
        else:
            whole[net] = sum(s["current_a"] for s in sinks)
    return loads, whole, gaps


def _hottest(got: dict) -> dict[str, dict]:
    """The hottest over-budget copper of each net that has any."""
    found = [{"net": n["net"], "copper": "track", **n["worst"]} for n in got["nets"]
             if not n["worst"]["within_budget"]]
    found += [{"copper": "via", **v} for v in got["vias"].get("hot_vias", ())]
    found += [{"copper": "pour", **n} for n in got["pour"]["hot_necks"]]
    out: dict[str, dict] = {}
    for f in sorted(found, key=lambda f: -f["temp_rise_c"]):
        out.setdefault(f["net"], {k: f[k] for k in (
            "net", "copper", "layer", "width_mm", "drill_mm", "at_mm", "temp_rise_c",
            "min_width_mm") if f.get(k) is not None})
    return out


def ampacity(r: Review) -> dict:
    from silkrein.server.design_review_rows import power_rails, rails_without_a_load
    from silkrein.server.tools.signal_integrity import check_ampacity_tool
    if not r.pcb:
        return na("no PCB found")
    if not r.routed():
        return na("the board has no routed track")
    drop = r.args("pdn_drop")
    if not drop.get("currents") and not drop.get("discover"):
        return na("no load current given (inputs.pdn_drop)")
    rails = power_rails(r)
    if not rails["ok"]:
        return crashed(rails.get("error"))
    loads, whole, gaps = _loads(r, rails["rails"])
    given = r.args("ampacity")
    if drop.get("copper_thickness_m") is not None:
        given.setdefault("copper_thickness_m", drop["copper_thickness_m"])
    got = check_ampacity_tool(str(r.pcb), net_currents=whole, loads=loads, **given)
    if not got["ok"]:
        return crashed(got.get("error"))
    hot = _hottest(got)
    poured = {p["net"] for p in got["pour"]["nets"]}
    graded = {n["net"]: n for n in got["nets"]}
    why: dict[str, str] = {}
    for n in got["not_checked"]:
        if n["net"] and n["net"] not in hot:
            why.setdefault(n["net"], n["why"])
    for net in why:
        rep = graded.get(net)
        if net in poured and rep and rep["traces_within_budget"] and (
                rep["vias"].get("all_within_budget")):
            why[net] = _IN_A_POUR
    gaps += why.items()
    named = {str(x.get("net")).lstrip("/") for x in rails["rails"]}
    gaps += [(n, "no load current given for the rail") for n in rails_without_a_load(r, named)]
    asked = {*loads, *whole}
    out = row(len(hot), list(hot.values()), rails=len(asked - set(why)),
              allowed_temp_rise_c=got["allowed_temp_rise_c"],
              **({"whole_current_in_every_track": sorted(whole)} if whole else {}))
    return with_gaps(out, gaps, done=len(asked - set(why)), noun="rails",
                     nothing="no rail was analysed")
