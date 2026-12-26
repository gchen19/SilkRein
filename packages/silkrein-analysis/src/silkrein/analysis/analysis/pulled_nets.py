"""Domain comparison of a signal net that has a resistor to a supply rail.

A pull-up sets the high level of a net only while nothing on it drives high.
``check_voltage_mismatch`` used to take any such resistor as proof that every
endpoint sees the rail's level, and skipped the net: a push-pull 5 V output
into a 1.8 V input was hidden by one resistor to either rail.

Here each pin's electrical type says what it can do to the net:

``push_pull``
    ``output``, ``tri_state``, ``open_emitter``. It sets the level itself, so
    the caller compares the endpoints as on a net without a pull-up.
``open_drain``
    ``open_collector``, and an ``output`` that a datasheet table says follows
    no supply. It never drives high.
``maybe_open_drain``
    An ``output`` whose NAME is that of a status flag (``PG``, ``INT_N``,
    ``ALERT``): symbols often type those as plain outputs.
``input``, ``bidirectional``, ``unknown``
    The rest. A pin on an SDA / SCL line is ``bus``: open-drain by protocol.

With no push-pull pin the net's high level is the pull-up's, and that level is
compared with each pin's own domain. It is a voltage at the pin, so the
comparison has a direction: above the pin's supply is a finding, below it is
at most a question about the input threshold. That question is not asked of an
enable pin or of a regulator, charger or load switch, whose logic thresholds
are fixed and do not follow the supply.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from typing import NamedTuple

import numpy as np
from silkrein.analysis.analysis.datasheet_domains import PinDomain
from silkrein.analysis.analysis.graph import NetGraph
from silkrein.analysis.analysis.power_tree import identify_regulators
from silkrein.analysis.analysis.supply_domains import _bare_pin_name
from silkrein.core.component_values import parse_value

#: A gap above this is a crossing, up to it a warning (as for unpulled nets).
_GAP_V = 1.0
_PUSH_PULL = {"output", "tri_state", "open_emitter"}
_SUPPLY_TYPES = {"power_in", "power_out"}
_STATUS_PIN_RE = re.compile(
    r"^[~{!/N_]*(PG|PGOOD|POWER_?GOOD|INT|IRQ|ALERT|ALRT|FAULT|FLT|FLAG|STAT)\d*"
    r"(_?N|_?B|[}#])*$")
_BUS_LINE_RE = re.compile(r"(?:^|_|\d)(SDA|SCL)(?:_|\d|$)")


class Pull(NamedTuple):
    """The resistors that set a net's level. ``levels`` is the voltage each
    member net rests at; ``exact`` is false when a divider's resistor values
    could not be read and the level is only known not to exceed the rail."""

    rails: list[str]
    levels: dict[str, float]
    ends: list[dict]
    divided: bool
    exact: bool


class PulledResult(NamedTuple):
    """``status``: ``ok`` | ``warning`` | ``violation`` | ``undecided``."""

    status: str
    pins: list[dict]
    gap_v: float
    reason: str


def _pintype(node: dict) -> str:
    """The bare type: kicad-cli writes ``output+no_connect`` on a flagged pin."""
    return (node.get("pintype") or "").lower().split("+")[0]


def _pin_name(node: dict) -> str:
    return _bare_pin_name((node.get("pinfunction") or "").upper(), str(node["pin"]))


def _nodes(graph: NetGraph, members: Iterable[str]) -> list[tuple[str, dict]]:
    return [(m, n) for m in members for n in graph.nets.get(m, [])]


def _solve(graph: NetGraph, members: list[str], fixed: dict[str, float],
           ) -> dict[str, float] | None:
    """Rest voltage of each member net of a resistor network, or ``None`` when
    a value in it cannot be read. Inductors and beads count as 1 mOhm."""
    index = {m: i for i, m in enumerate(members)}
    g = np.eye(len(members)) * 1e-12
    b = np.zeros(len(members))
    refs = {n["ref"] for _, n in _nodes(graph, members)
            if n["ref"].startswith(("R", "L", "FB"))}
    for ref in sorted(refs):
        nets = [net for _, net in graph.pins_of(ref)]
        if len(nets) != 2 or not any(net in fixed or net in index for net in nets):
            return None
        ohms = parse_value((graph.components.get(ref) or {}).get("value")) \
            if ref.startswith("R") else 0.0
        if ohms is None:
            return None
        siemens = 1.0 / max(ohms, 1e-3)
        for here, there in (nets, nets[::-1]):
            if here not in index:
                continue
            if there in index:
                g[index[here], index[here]] += siemens
                g[index[here], index[there]] -= siemens
            elif there in fixed:
                g[index[here], index[here]] += siemens
                b[index[here]] += siemens * fixed[there]
    volts = np.linalg.solve(g, b)
    return {m: round(float(volts[i]), 3) for m, i in index.items()}


def pull_of(graph: NetGraph, members: list[str]) -> Pull | None:
    """The pull-up of a logical signal, or ``None`` when it has none, when a
    pull-up goes to a rail of unknown voltage."""
    tags = [t for m in members if (t := graph.net_tags.get(m)) is not None]
    rails = sorted({r for t in tags for r in t.pull_up_rails})
    volts = {r: graph.net_tags[r].voltage_nominal_v for r in rails}
    if not rails or None in volts.values():
        return None
    nodes = _nodes(graph, members)
    grounds = {t.pull_down_rail for t in tags if t.pull_down_rail}
    top = max(volts.values())
    levels, exact = dict.fromkeys(members, top), True
    if grounds or len(set(volts.values())) > 1:
        zero = {n: 0.0 for n in graph.nets if graph.net_kind(n) == "ground"}
        solved = _solve(graph, members, {**volts, **zero})
        levels, exact = solved or levels, solved is not None
    ends = [{"ref": n["ref"], "pin": n["pin"], "rail": rail, "via_net": m,
             "basis": "pull_up"}
            for m, n in nodes if n["ref"].startswith("R")
            for _, rail in graph.pins_of(n["ref"]) if rail in volts]
    return Pull(rails, levels, ends, bool(grounds), exact)


def _role(net: str, node: dict, sheet: PinDomain | None) -> str:
    kind, name = _pintype(node), _pin_name(node)
    if any(_BUS_LINE_RE.search(s) for s in (net.rsplit("/", 1)[-1].upper(), name)):
        return "bus"
    if kind == "open_collector":
        return "open_drain"
    if kind in _PUSH_PULL:
        if sheet is not None and not sheet.rails:
            return "open_drain"
        flag = kind == "output" and _STATUS_PIN_RE.match(name)
        return "maybe_open_drain" if flag else "push_pull"
    return kind if kind in ("input", "bidirectional", "passive") else "unknown"


def _is_active(ref: str) -> bool:
    """A part that can be a push-pull driver. A discrete transistor's emitter
    is typed ``open_emitter`` and is not one."""
    return not ref.startswith(("R", "C", "L", "FB", "J", "Q", "D"))


def _is_supply_net(graph: NetGraph, members: list[str]) -> bool:
    """A supply pin fed through a shunt, bead or 0 R link: no logic level."""
    return any(_pintype(n) in _SUPPLY_TYPES for _, n in _nodes(graph, members))


def _has_push_pull(graph: NetGraph, members: list[str],
                  by_table: dict[tuple[str, str], PinDomain]) -> bool:
    """Does any pin on this logical signal drive it high by itself?"""
    return any(_role(m, n, by_table.get((n["ref"], str(n["pin"])))) == "push_pull"
               for m, n in _nodes(graph, members) if _is_active(n["ref"]))


def _judge(role: str, domain_v: float, level: float, pull: Pull, *,
           fixed_threshold: bool) -> str:
    """One pin against the level: ``ok`` | ``small`` | ``over`` | ``ask_over``
    | ``ask_under``."""
    gap = round(level - domain_v, 3)
    receives = role in ("input", "bidirectional", "bus")
    if gap > _GAP_V:
        return "over" if receives and pull.exact else "ask_over"
    if gap > 0:
        return "small" if receives and pull.exact else "ok"
    if gap >= -_GAP_V or pull.divided or fixed_threshold:
        return "ok"
    return "ok" if role in ("open_drain", "passive") else "ask_under"


_ORDER = ("ok", "small", "ask_under", "ask_over", "over")


def _judge_pin(role: str, cands: dict[float, str], level: float, pull: Pull,
               *, fixed_threshold: bool) -> tuple[str, float]:
    """``(verdict, domain)``. A part with several possible supplies is a
    finding only when none of them fits (the rule for unpulled nets)."""
    got = sorted((_ORDER.index(_judge(role, v, level, pull,
                                      fixed_threshold=fixed_threshold)),
                  abs(level - v), v) for v in cands)
    best, worst = got[0], got[-1]
    if _ORDER[best[0]] in ("ok", "small") and _ORDER[worst[0]] in ("over", "ask_over"):
        return "ask_over", worst[2]
    return _ORDER[best[0]], best[2]


def compare_pulled(graph: NetGraph, members: list[str], pull: Pull,
                   by_table: dict[tuple[str, str], PinDomain],
                   named: Callable[[dict], dict[float, str] | None]) -> PulledResult:
    """Each pin's domain against the pull-up level. ``named(node)`` gives the
    ``{voltage_v: rail}`` read from the part's supply-pin names."""
    found: dict[str, list[dict]] = {}
    for net, node in _nodes(graph, members):
        key = (node["ref"], str(node["pin"]))
        sheet, level = by_table.get(key), pull.levels[net]
        role = _role(net, node, sheet)
        tag = graph.pin_tags.get(key)
        fixed = tag is not None and tag.function == "enable"
        cands, extra = named(node), {}
        if sheet is not None:
            extra = {"basis": "datasheet"}
            fixed = not sheet.rails
            if sheet.v_max is not None:
                # A rating is a limit, not a nominal: no 1 V allowance.
                if level > sheet.v_max + 1e-9:
                    verdict = "over" if pull.exact else "ask_over"
                    found.setdefault(verdict, []).append(
                        {**extra, "ref": node["ref"], "pin": node["pin"],
                         "rail": "(rated maximum)", "via_net": net,
                         "accepts_up_to_v": sheet.v_max, "domain_v": sheet.v_max,
                         "level_v": level})
                continue
            cands = sheet.rails or cands
            role = role if sheet.rails else "unknown"
        if not cands:
            continue
        verdict, volts = _judge_pin(role, cands, level, pull, fixed_threshold=fixed)
        if verdict == "ask_under" and node["ref"] in {
                r.ref for r in identify_regulators(graph)}:
            continue
        if verdict != "ok":
            found.setdefault(verdict, []).append(
                {**extra, "ref": node["ref"], "pin": node["pin"], "rail": cands[volts],
                 "via_net": net, "domain_v": volts, "level_v": level,
                 **({"supply_candidates_v": sorted(cands)} if len(cands) > 1 else {})})
    return _result(found, pull)


def _result(found: dict[str, list[dict]], pull: Pull) -> PulledResult:
    worst = max(found, key=_ORDER.index, default="ok")
    pins = found.get(worst, [])
    gap = max((abs(p["level_v"] - p["domain_v"]) for p in pins), default=0.0)
    who = ", ".join(sorted({f"{p['ref']}.{p['pin']}" for p in pins}))
    rails = ", ".join(pull.rails)
    if worst in ("over", "small"):
        return PulledResult("violation" if worst == "over" else "warning", pins, gap, (
            f"no pin on the net is known to drive it high, so the pull-up to {rails} sets its "
            f"level: {gap:.2f} V above the supply or rating of {who}"))
    if worst == "ask_over":
        at_most = "" if pull.exact else (
            " at most (a resistor value in the network could not be read)")
        return PulledResult("undecided", pins, gap, (
            f"the pull-up to {rails} is {gap:.2f} V{at_most} above a supply of {who}: "
            "fits only if that pin is rated for the pull-up level"))
    if worst == "ask_under":
        return PulledResult("undecided", pins, gap, (
            f"the pull-up to {rails} is {gap:.2f} V below the supply of {who}: fits if "
            "that pin never drives high by itself and its input threshold is below "
            "the pull-up level"))
    return PulledResult("ok", [], 0.0, "")


def pulled_record(net: str, signal_class: str | None, members: list[str],
                  pull: Pull, got: PulledResult) -> dict:
    """The finding, with the keys of an unpulled net's record. The pull-up
    resistors are listed as the endpoints of the level they set."""
    domains: dict[float, list[dict]] = {}
    for p in got.pins:
        end = {k: v for k, v in p.items() if k not in ("domain_v", "level_v")}
        domains.setdefault(p["domain_v"], []).append(end)
        level = domains.setdefault(p["level_v"], [])
        level.extend(e for e in pull.ends if e not in level)
    below = any(p["level_v"] < p["domain_v"] for p in got.pins)
    gap_key = "worst_gap_v" if got.status == "undecided" else "gap_v"
    rec = {
        "net": net, "signal_class": signal_class,
        "severity": "error" if got.status == "violation" else got.status,
        "voltage_domains": [{"voltage_v": v, "endpoints": domains[v]}
                            for v in sorted(domains)],
        gap_key: round(got.gap_v, 2), "pull_up_rails": pull.rails,
        "logical_signal_members": sorted(members) if len(members) > 1 else None,
        "reason": got.reason,
        "suggested_fix": (
            "Compare the pin's input-high threshold (VIH) with the pull-up level, and "
            "check that firmware never drives the pin high. A pin_limits table entry "
            "for the pin records the answer." if below else
            "Pull the net up to the lowest supply on it, add a level shifter, or "
            "verify in the datasheet that the pin accepts the pull-up level."),
    }
    if got.status == "undecided":
        rec["unresolved_parts"] = sorted({p["ref"] for p in got.pins})
    return rec


def assess_pulled(graph: NetGraph, net: str, signal_class: str | None,
                  members: list[str], by_table: dict[tuple[str, str], PinDomain],
                  named: Callable[[dict], dict[float, str] | None],
                  ) -> tuple[bool, dict | None]:
    """``(decides, record)`` for one logical signal.

    ``decides`` is true when the pull-up settles the comparison: ``record`` is
    then the finding, or ``None`` when every pin fits. When it is false the
    caller compares the endpoints; a ``record`` that comes with it says the
    pull-up is above some pin while the push-pull driver is off, and is for a
    net on which that comparison finds nothing."""
    pull = pull_of(graph, members)
    if pull is None:
        return False, None
    if _is_supply_net(graph, members):
        return True, None
    got = compare_pulled(graph, members, pull, by_table, named)
    decides = not _has_push_pull(graph, members, by_table)
    if not decides and got.status == "violation":
        got = got._replace(status="undecided", reason=(
            f"a push-pull output drives this net, but its pull-up to "
            f"{', '.join(pull.rails)} is {got.gap_v:.2f} V above a supply or rating on it: "
            "check the time the output is off or unpowered"))
    elif not decides:
        return False, None
    if got.status == "ok":
        return True, None
    return decides, pulled_record(net, signal_class, members, pull, got)
