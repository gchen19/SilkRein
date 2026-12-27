"""The parts ``check_voltage_mismatch`` leaves out because no supply of theirs has a known
voltage, and the nets that were therefore not compared (#853, SCH-06).

Such a part used to drop out in silence: a 5 V output into a chip on a rail called ``VDD``
read as no finding. A net is listed only when another powered part is on it, as with one
end there is nothing to compare.
"""
from __future__ import annotations

from collections.abc import Collection, Iterable

from .graph import NetGraph
from .supply_domains import _is_powered_part


def _supply_nets(graph: NetGraph, known: Collection[str],
                 left_out: Collection[str]) -> dict[str, list[str]]:
    """``{ref: [nets of its supply pins]}`` of the powered parts that are not in ``known``."""
    out: dict[str, list[str]] = {}
    for (ref, pin), tags in graph.pin_tags.items():
        if tags.function != "power_in" or not _is_powered_part(ref) or ref in known \
                or ref in left_out:
            continue
        net = graph.net_of(ref, pin)
        if net is not None and net not in out.setdefault(ref, []):
            out[ref].append(net)
    return {ref: nets for ref, nets in out.items() if nets}


def not_assessed(graph: NetGraph, known: Collection[str], *, left_out: Collection[str] = (),
                 decided: Iterable[tuple[str, str]] = ()) -> list[dict]:
    """``[{ref, rail, nets, needs}]``: ``known`` are the parts with a supply domain,
    ``left_out`` those that take no part at all (protection parts), ``decided`` the
    ``(ref, pin)`` a datasheet table settled without the rail."""
    supplies = _supply_nets(graph, known, left_out)
    if not supplies:
        return []
    settled = set(decided)
    groups: dict[str, list[tuple[str, dict]]] = {}
    for net, tags in graph.net_tags.items():
        if tags is not None and tags.kind == "signal":
            groups.setdefault(tags.logical_signal_group or net, []).extend(
                (net, node) for node in graph.nodes_on(net))
    nets: dict[str, set[str]] = {}
    for ends in groups.values():
        refs = {node["ref"] for _net, node in ends}
        for net, node in ends:
            ref = node["ref"]
            if ref in supplies and (ref, str(node["pin"])) not in settled \
                    and (refs - {ref}) & (set(known) | set(supplies)):
                nets.setdefault(ref, set()).add(net)
    return [{"ref": ref, "rail": supplies[ref][0], "nets": sorted(on),
             "needs": [f"rail_voltages.{rail}" for rail in supplies[ref]]}
            for ref, on in sorted(nets.items())]


def reason(rows: list[dict]) -> str:
    """The rows in one sentence, with the argument that would settle them."""
    by_rail: dict[str, list[str]] = {}
    for row in rows:
        by_rail.setdefault(row["rail"], []).append(row["ref"])
    rails = "; ".join(f"rail {rail!r} ({', '.join(refs)})" for rail, refs in by_rail.items())
    count = len({net for row in rows for net in row["nets"]})
    asked = ", ".join(f'"{rail}": <volts>' for rail in by_rail)
    return (f"{count} signal net(s) not compared: the voltage of {rails} is not known. "
            f"Pass rail_voltages={{{asked}}}")
