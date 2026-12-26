"""Enable and reset pins that nothing drives: which way are they held? (#697)

A pull or a tie keeps the pin at one level, :mod:`control_level` says which level
the part runs at. :func:`assess` compares the two:

* ``held_inactive`` — held at the level that keeps the part off or in reset, and
  nothing on the board can move it. The part never starts: a finding, and no boot
  order exists.
* ``waits_for_driver`` — held inactive, but something that is not a plain output
  pin on the same net can move it (a series resistor to a GPIO, a button, a
  transistor, a connector). ``confirmed`` when that something is an output pin or
  a rail reached through series parts.
* ``undecided`` — neither the name nor the part says which level is active.
* None — held at the level the part runs at, or by a divider: hardware-enabled.
"""
from __future__ import annotations

import re
from collections.abc import Callable

from .annotate import classify_signal_subtype
from .connector_protection import _is_dnp
from .control_level import HIGH, LOW, control_level, marked_control_pins
from .graph import CausalityGraph, NetGraph

#: the lists :func:`assess` sorts pins into, all in the enable tree
BUCKETS = ("held_inactive", "waits_for_driver", "undecided")

_OUTPUT_TYPES = {"output", "tri_state", "open_collector", "open_emitter", "power_out"}
_CANNOT_DRIVE_TYPES = {"input", "power_in", "no_connect"}
_SERIES_REF = re.compile(r"^(R|L|FB)\d")
_INERT_REF = re.compile(r"^(C|TP)\d")
_MAX_SERIES = 3
_LEVEL_OF_KIND = {"power": HIGH, "ground": LOW}


def _node(graph: NetGraph, ref: str, pin: str) -> dict:
    net = graph.net_of(ref, pin)
    return next((n for n in graph.nodes_on(net or "")
                 if n["ref"] == ref and str(n["pin"]) == pin), {})


def _other_nets(graph: NetGraph, ref: str, net: str) -> set[str]:
    return {n for _p, n in graph.pins_of(ref) if n != net}


def _is_debug_connector(graph: NetGraph, ref: str) -> bool:
    return ref.startswith(("J", "P", "CN", "X")) and any(
        classify_signal_subtype(net) == "swd"
        or (_node(graph, ref, pin).get("pinfunction") or "").upper().startswith(
            ("SWDIO", "SWCLK", "TCK", "TMS"))
        for pin, net in graph.pins_of(ref))


def _movers(graph: NetGraph, start: str, held: str, target: tuple[str, str],
            is_driver: Callable[[NetGraph, dict], bool]) -> list[dict]:
    """What could take net ``start`` away from level ``held``, looking through up to
    :data:`_MAX_SERIES` series parts."""
    found: list[dict] = []
    seen, frontier = {start}, [start]
    for hop in range(_MAX_SERIES + 1):
        ahead: list[str] = []
        for net in frontier:
            for node in graph.nodes_on(net):
                ref, pin = node["ref"], str(node["pin"])
                if (ref, pin) == target or _INERT_REF.match(ref) or _is_dnp(
                        graph.components.get(ref, {})):
                    continue
                others = _other_nets(graph, ref, net)
                if _SERIES_REF.match(ref):
                    ahead += sorted(others - seen)
                    seen |= others
                    continue
                if row := _mover(graph, node, others, held, is_driver, reached=hop > 0):
                    found.append({**row, "net": net})
        frontier = []
        for net in ahead:
            level = _LEVEL_OF_KIND.get(graph.net_kind(net) or "")
            if level is None:
                frontier.append(net)
            elif level != held:
                found.append({"ref": None, "net": net, "kind": "rail", "confirmed": True})
    return found


def _mover(graph: NetGraph, node: dict, others: set[str], held: str,
           is_driver: Callable[[NetGraph, dict], bool], *, reached: bool) -> dict | None:
    ref, pin = node["ref"], str(node["pin"])
    row = {"ref": ref, "pin": pin}
    if is_driver(graph, node):
        return {**row, "kind": "output", "confirmed": True}
    kind = (node.get("pintype") or "").lower()
    if kind in _CANNOT_DRIVE_TYPES:
        # A supply pin behind a resistor means that net is a rail by another name.
        if reached and kind == "power_in" and held == LOW:
            return {**row, "kind": "supply", "confirmed": False}
        return None
    # A clamp or a button to the rail the pin is held at; a debug probe, which pulls
    # reset low and does not start a board.
    same_rail = others and all(
        _LEVEL_OF_KIND.get(graph.net_kind(n) or "") == held for n in others)
    if (graph.pin_function(ref, pin) in ("enable", "reset") or same_rail
            or _is_debug_connector(graph, ref)):
        return None
    return {**row, "kind": "possible", "confirmed": False}


def _held_level(graph: NetGraph, net: str, pulls: list[dict]) -> str | None:
    """The level one tie, or pulls that all agree, hold ``net`` at."""
    if tie := _LEVEL_OF_KIND.get(graph.net_kind(net) or ""):
        return tie
    levels = {HIGH if p["direction"] == "up" else LOW for p in pulls
              if not _is_dnp(graph.components.get(p["resistor"], {}))}
    return levels.pop() if len(levels) == 1 else None


def assess(graph: NetGraph, ref: str, pin: str, function: str, pulls: list[dict],
           is_driver: Callable[[NetGraph, dict], bool]) -> tuple[str, dict] | None:
    """``(bucket, row)`` for a pin with no output pin on its net, or None when the
    pull or tie lets the part run (or there is none to judge)."""
    node, comp = _node(graph, ref, pin), graph.components.get(ref, {})
    net = graph.net_of(ref, pin) or ""
    held = _held_level(graph, net, pulls)
    if held is None or _is_dnp(comp) or (node.get("pintype") or "").lower() in _OUTPUT_TYPES:
        return None
    level = control_level(node.get("pinfunction"), comp)
    if level.run == held:
        return None
    tied = graph.net_kind(net) in _LEVEL_OF_KIND
    movers = [] if tied else _movers(graph, net, held, (ref, pin), is_driver)
    row = {
        "target": ref, "target_pin": pin, "function": function,
        "pin_name": node.get("pinfunction") or "", "net": net, "pulls": pulls,
        "held_level": held, "run_level": level.run, "level_basis": level.basis,
        "level_reason": level.why,
        "held_by": f"tied to {net}" if tied else ", ".join(
            f"{p['resistor']} to {p['pulled_to']}" for p in pulls
            if not _is_dnp(graph.components.get(p["resistor"], {}))),
        "blocks_boot": not level.charging_only,
    }
    if movers:
        row["possible_drivers"] = movers
        row["confirmed"] = any(m["confirmed"] for m in movers)
        # Whatever the polarity, an output or a rail sets the level.
        if level.run is not None or row["confirmed"]:
            return "waits_for_driver", row
    return ("undecided" if level.run is None else "held_inactive"), row


def assess_marked_pins(graph: NetGraph, buckets: dict[str, list[dict]],
                       find_pulls: Callable[..., list[dict]],
                       is_driver: Callable[[NetGraph, dict], bool]) -> None:
    """Add the ``~{EN}`` / ``RESET_N`` spellings the pin annotation does not tag.
    Only the pins nothing drives: a driven or floating one stays unreported here."""
    for ref, pin, function in marked_control_pins(graph):
        net = graph.net_of(ref, pin) or ""
        if any(is_driver(graph, n) for n in graph.nodes_on(net)
               if (n["ref"], str(n["pin"])) != (ref, pin)
               and graph.net_kind(net) not in _LEVEL_OF_KIND):
            continue
        tied = graph.net_kind(net) in _LEVEL_OF_KIND
        pulls = [] if tied else find_pulls(graph, net, exclude_refs={ref})
        if got := assess(graph, ref, pin, function, pulls, is_driver):
            buckets[got[0]].append(got[1])


def record(causality: CausalityGraph | None, buckets: dict[str, list[dict]]) -> None:
    """Hand the verdicts to the boot-order derivation, which sees only ``causality``.

    A pin held inactive gives its part no way to start, so its pull is no entry. An
    undecided pull still orders the part after its rail. A pin only output pins can
    move depends on them, as a directly driven one does."""
    if causality is None:
        return
    causality.control_pins = {k: list(buckets[k]) for k in BUCKETS}
    for row in buckets["held_inactive"]:
        causality.graph.add_node(row["target"])
    for row in buckets["undecided"]:
        for p in row["pulls"]:
            causality.add_external_entry(
                p["pulled_to"], row["target"],
                note=f"pull via {p['resistor']}, active level undecided")
        if not row["pulls"] and row["held_level"] == HIGH:
            causality.add_power_edge(row["net"], row["target"])
    for row in buckets["waits_for_driver"]:
        if all(m["kind"] == "output" for m in row["possible_drivers"]):
            for m in row["possible_drivers"]:
                causality.add_enable_edge(m["ref"], row["target"], via_net=m["net"])


# --- what the checks report -------------------------------------------------------

_BRIEF = ("function", "pin_name", "net", "held_by", "held_level", "run_level", "level_reason")


def _brief(row: dict, *extra: str) -> dict:
    return {"ref": row["target"], "pin": row["target_pin"],
            **{k: row[k] for k in (*_BRIEF, *extra) if k in row}}


def _sentence(row: dict) -> str:
    what = "in reset" if row["function"] == "reset" else (
        "off" if row["blocks_boot"] else "from charging")
    return (f"{row['target']} pin {row['target_pin']} ({row['pin_name']}) is held "
            f"{row['held_level']} ({row['held_by']}) with no driver, which keeps the part "
            f"{what}: {row['level_reason']}")


def add_findings(report: dict, enable_tree: dict, graph: NetGraph) -> dict:
    """The floating-pin ``report`` with the held-inactive pins as violations, and the
    pins it could not decide beside them."""
    held = [{
        **_brief(row), "kind": "held_inactive",
        "component_value": graph.components.get(row["target"], {}).get("value", ""),
        "severity": "error" if row["blocks_boot"] else "warning",
        "reason": _sentence(row),
        "suggested_fix": (f"Hold the pin {row['run_level']} instead, or drive it from an "
                          "output. If another board or sheet drives it, this is only "
                          "its default."),
    } for row in enable_tree.get("held_inactive", ())]
    violations = [{"kind": "floating", **v} for v in report["violations"]] + held
    undecided = [_brief(r, "possible_drivers") for r in enable_tree.get("undecided", ())]
    waiting = [_brief(r, "possible_drivers", "confirmed")
               for r in enable_tree.get("waits_for_driver", ())]
    return {**report, "violation_count": len(violations), "violations": violations,
            "undecided_count": len(undecided), "undecided": undecided,
            "waits_for_driver": waiting}


def boot_blockers(causality: CausalityGraph) -> list[dict]:
    """The pins that make a boot order impossible."""
    return [{**_brief(r), "reason": _sentence(r)}
            for r in causality.control_pins.get("held_inactive", ()) if r["blocks_boot"]]


def boot_conditions(causality: CausalityGraph) -> dict[str, list[dict]]:
    """What a derived order takes for granted: pins of undecided polarity, and pins
    something else has to move first."""
    pins = causality.control_pins
    return {"undecided": [_brief(r) for r in pins.get("undecided", ())],
            "waits_for_driver": [_brief(r, "possible_drivers", "confirmed")
                                 for r in pins.get("waits_for_driver", ())]}


def open_question(undecided: list[dict], waiting: list[dict]) -> str | None:
    """One line on the pins nobody could judge, None when there are none."""
    unsure = [r for r in waiting if not r["confirmed"]]
    said = []
    if undecided:
        said.append(f"{len(undecided)} control pin(s) whose active level neither the name "
                    "nor the part says: check the pull against the datasheet")
    if unsure:
        said.append(f"{len(unsure)} control pin(s) held inactive until something off the "
                    "net's output pins moves them: check what does")
    return "; ".join(said) or None
