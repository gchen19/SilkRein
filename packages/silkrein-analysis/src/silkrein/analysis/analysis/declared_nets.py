"""Declared facts about a net on the :class:`~.graph.NetGraph`: they replace what its name says.

``graph.net_constraints`` holds what the spec declared (``{net: {voltage_v, diff_pair_with,
impedance_ohm, max_length_mm, net_class}}``, :mod:`silkrein.core.authoring.net_constraints`),
whether the graph was built from the spec or from a project's netlist. :func:`~.annotate.annotate`
applies it: a ``voltage_v`` takes the path of a caller's ``rail_voltages``
(:mod:`.rail_voltages`), which wins over it, and the rest goes through
:func:`apply_declared`. Everything that wants a rail's voltage asks the tags, or
:func:`declared_voltage` where a voltage read off a name is not good enough.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from silkrein.core.authoring.net_constraints import for_graph_nets, project_net_constraints

if TYPE_CHECKING:
    from pathlib import Path

    from .graph import NetGraph

#: ``NetTags.sources`` values of a voltage somebody stated.
SPEC, CALLER = "spec", "caller"

_COPIED = ("impedance_ohm", "max_length_mm", "net_class")


def spec_voltages(graph: NetGraph) -> dict[str, float]:
    """``{net: volts}`` of the ``voltage_v`` the spec declared."""
    return {net: float(row["voltage_v"]) for net, row in graph.net_constraints.items()
            if net in graph.nets and row.get("voltage_v") is not None}


def _set_partner(graph: NetGraph, net: str, partner: str) -> None:
    for a, b in ((net, partner), (partner, net)):
        tags = graph.net_tags[a]
        if tags.kind in ("power", "ground"):      # ``VIDEO_P`` reads as a supply name
            tags.kind, tags.voltage_nominal_v = "signal", None
            tags.sources.pop("voltage_nominal_v", None)
            tags.sources["kind"] = SPEC
        tags.diff_partner, tags.signal_class = b, "diff_pair"
        tags.sources["diff_partner"] = tags.sources["signal_class"] = SPEC


def apply_declared(graph: NetGraph) -> None:
    """Put the partners, impedances, lengths and classes of ``graph.net_constraints`` on
    the name-derived ``net_tags``. Voltages are not here: ``annotate`` reads them with
    the caller's (:func:`spec_voltages`)."""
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
