"""The parts ``check_voltage_mismatch`` leaves out because no supply of theirs has a known
voltage, and the nets that were therefore not compared (#853, SCH-06).

Such a part used to drop out in silence: a 5 V output into a chip on a rail called ``VDD``
read as no finding. A net is listed only when another powered part is on it, as with one
end there is nothing to compare.

A part with one known supply is listed too when its unknown one is named as an I/O supply
(``VDDIO``, ``IOVDD`` ...): its signal pins swing to that one, and were compared by the other.
The owner's decision of 2027-01-01. An unknown supply of any other name is not listed.

A ground net is no rail of unknown voltage, and ``rail_voltages`` takes none (#1354): a supply
pin tied to one is left out, and a part with every supply pin there is named as that.
"""
from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping

from .graph import NetGraph
from .supply_domains import _is_powered_part, is_ground, unknown_io_supplies


def _supply_nets(graph: NetGraph, known: Collection[str],
                 left_out: Collection[str]) -> dict[str, list[str]]:
    """``{ref: [nets of its supply pins]}`` of the powered parts that are not in ``known``,
    the grounds among them only where a part has nothing else."""
    out: dict[str, list[str]] = {}
    for (ref, pin), tags in graph.pin_tags.items():
        if tags.function != "power_in" or not _is_powered_part(ref) or ref in known \
                or ref in left_out:
            continue
        net = graph.net_of(ref, pin)
        if net is not None and net not in out.setdefault(ref, []):
            out[ref].append(net)
    return {ref: [net for net in nets if not is_ground(graph, net)] or nets
            for ref, nets in out.items() if nets}


def not_assessed(graph: NetGraph, known: Mapping[str, dict], *, left_out: Collection[str] = (),
                 decided: Iterable[tuple[str, str]] = ()) -> list[dict]:
    """``[{ref, rail, nets, needs}]``: ``known`` are the parts with a supply domain
    (:func:`.supply_domains.io_domains`), ``left_out`` those that take no part at all
    (protection parts), ``decided`` the ``(ref, pin)`` a datasheet table settled without the
    rail. The row of a part whose I/O supply alone is unknown also has ``io_supply_pins`` and
    ``compared_by``, ``{rail: volts}`` of the supply it was compared by instead. ``needs`` is
    empty for a part whose supply pins are all on a ground net: no voltage settles that."""
    io = {ref: pins for ref, pins in unknown_io_supplies(graph).items() if ref in known}
    supplies = {**_supply_nets(graph, known, left_out),
                **{ref: list(dict.fromkeys(pins.values())) for ref, pins in io.items()}}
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
             "needs": [f"rail_voltages.{rail}" for rail in supplies[ref]
                       if not is_ground(graph, rail)],
             **({"io_supply_pins": list(io[ref]),
                 "compared_by": {rail: v for v, rail in known[ref]["rails"].items()}}
                if ref in io else {})}
            for ref, on in sorted(nets.items())]


def _by_rail(rows: list[dict]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for row in rows:
        out.setdefault(row["rail"], []).append(row["ref"])
    return out


def _named(rows: list[dict], what: str) -> str:
    return "; ".join(f"{what} {rail!r} ({', '.join(refs)})"
                     for rail, refs in _by_rail(rows).items())


def _net_count(rows: list[dict]) -> int:
    return len({net for row in rows for net in row["nets"]})


def reason(rows: list[dict]) -> str:
    """The rows in a sentence each, with the argument that would settle them."""
    grounded = [r for r in rows if not r["needs"]]
    asked = [r for r in rows if r["needs"]]
    by_other = [r for r in asked if "compared_by" in r]
    left_out = [r for r in asked if "compared_by" not in r]
    said = []
    if grounded:
        said.append(f"{_net_count(grounded)} signal net(s) not compared: every supply pin of the "
                    f"part is tied to ground, {_named(grounded, 'net')}.")
    if left_out:
        said.append(f"{_net_count(left_out)} signal net(s) not compared: the voltage of "
                    f"{_named(left_out, 'rail')} is not known.")
    if by_other:
        said.append(f"{_net_count(by_other)} signal net(s) compared by another supply of the "
                    f"part: the voltage of {_named(by_other, 'I/O supply')} is not known.")
    if asked:
        volts = ", ".join(f'"{rail}": <volts>' for rail in _by_rail(asked))
        said.append(f"Pass rail_voltages={{{volts}}}")
    return " ".join(said)
