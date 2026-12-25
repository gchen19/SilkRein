"""Declared facts about a net on the :class:`~.graph.NetGraph`: they replace what its name says.

``graph.net_constraints`` holds what the spec declared (``{net: {voltage_v, diff_pair_with,
impedance_ohm, max_length_mm, net_class}}``, :mod:`silkrein.core.authoring.net_constraints`),
whether the graph was built from the spec or from a project's netlist. :func:`~.annotate.annotate`
applies it through :func:`apply_declared`; a caller's ``rail_voltages`` goes the same way and
wins over the spec's. Everything that wants a rail's voltage asks the tags, or
:func:`declared_voltage` where a voltage read off a name is not good enough.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from silkrein.core.authoring.net_constraints import for_graph_nets, project_net_constraints

if TYPE_CHECKING:
    from pathlib import Path

    from .graph import NetGraph, NetTags

#: ``NetTags.sources`` values of a voltage somebody stated.
SPEC, CALLER = "spec", "rail_voltages"

_COPIED = ("impedance_ohm", "max_length_mm", "net_class")


def _set_voltage(tags: NetTags, volts: float, source: str) -> None:
    """A stated voltage makes the net a power net, except one named as a ground."""
    if tags.kind == "ground":
        return
    if tags.kind != "power":
        tags.kind, tags.signal_class = "power", None
        tags.sources.pop("signal_class", None)
        tags.sources["kind"] = source
    tags.voltage_nominal_v = float(volts)
    tags.sources["voltage_nominal_v"] = source


def _set_partner(graph: NetGraph, net: str, partner: str) -> None:
    for a, b in ((net, partner), (partner, net)):
        tags = graph.net_tags[a]
        if tags.kind in ("power", "ground"):      # ``VIDEO_P`` reads as a supply name
            tags.kind, tags.voltage_nominal_v = "signal", None
            tags.sources.pop("voltage_nominal_v", None)
            tags.sources["kind"] = SPEC
        tags.diff_partner, tags.signal_class = b, "diff_pair"
        tags.sources["diff_partner"] = tags.sources["signal_class"] = SPEC


def apply_declared(graph: NetGraph, rail_voltages: dict[str, float] | None = None) -> None:
    """Put ``graph.net_constraints``, then ``rail_voltages`` (net name to volts), on the
    name-derived ``net_tags``. Runs before the passes that read a neighbour's voltage."""
    for net, row in graph.net_constraints.items():
        tags = graph.net_tags.get(net)
        if tags is None:
            continue
        for key in _COPIED:
            if row.get(key) is not None:
                setattr(tags, key, row[key])
                tags.sources[key] = SPEC
        if row.get("diff_pair_with") in graph.net_tags:
            _set_partner(graph, net, row["diff_pair_with"])
        if row.get("voltage_v") is not None:
            _set_voltage(tags, row["voltage_v"], SPEC)
    given = {net: {"voltage_v": v} for net, v in (rail_voltages or {}).items()}
    for net, row in for_graph_nets(given, graph.net_tags).items():
        _set_voltage(graph.net_tags[net], row["voltage_v"], CALLER)


def declared_voltage(graph: NetGraph, net: str | None) -> float | None:
    """The voltage somebody stated for ``net`` (the spec, or the caller), never one read
    off its name; ``None`` when nobody did. ``graph`` is annotated."""
    tags = graph.net_tags.get(net) if net else None
    if tags is None or tags.sources.get("voltage_nominal_v") not in (SPEC, CALLER):
        return None
    return tags.voltage_nominal_v


def board_rail_voltages(pcb_path: Path | str, nets, given: dict[str, float] | None = None
                        ) -> dict[str, float]:
    """``{net: volts}`` stated for the board's ``nets``: the project file's record beside
    ``pcb_path``, then ``given``, which wins. For the tools that read a board and build
    no graph. Magnitudes: a drop is a share of the rail whichever its sign."""
    rows = for_graph_nets(project_net_constraints(pcb_path), nets)
    out = {net: abs(row["voltage_v"]) for net, row in rows.items()
           if row.get("voltage_v") is not None}
    return {**out, **(given or {})}
