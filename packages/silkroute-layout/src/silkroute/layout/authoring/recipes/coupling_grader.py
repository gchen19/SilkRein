"""Phase 17 C2 / T5a — the ground-coupling grader (DC transfer impedance).

The T5a lever (AGND/PGND split joined at a single-point tie) was DEFERRED for one
reason: its win is **AC noise isolation**, and every grader the repo had scored a
split GND *worse* (less continuous copper, higher spreading R). There was no metric
that rewards isolation — the cardinal-rule blocker
(``design/phase17_t5a_agnd_pgnd_split_deferred.md``). This is that metric.

**What it measures.** The high-di/dt power-return current must not modulate the
quiet analog-ground reference. So: inject the hot-loop return current at the **power
ground (PGND) pad**, ground the board at the **single-point tie / star** (the system
ground reference), and read the voltage induced at the **analog (AGND/FB) pad** — the
DC **transfer impedance** ``Z_t = V_victim / I_aggressor`` (Ω) through the return-net
copper. It reuses the existing :func:`analysis.pdn` resistor-mesh Laplacian
(``_node_voltages``), so it is deterministic and route-free.

A **split + single-point tie** keeps the AGND region a current-free branch hanging
off the grounded tie — the PGND return current flows PGND-region → tie and never
crosses into the analog copper, so ``Z_t → 0``. A **solid plane** lets that return
current spread *under* the analog pad → a finite IR drop → larger ``Z_t``. So **lower
``Z_t`` is better isolation** — the opposite of what ``pour_grader`` (DC spreading)
and C5 (continuity) reward, which is exactly why those can't grade T5a and this can.

This is the gradeable oracle T5a was waiting on; the split-copper ``PourSpec``
modeling (two regions on one net + a tie) + a production fixture are the next slices.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Optional


def coupling_transfer_impedance(
    graph,
    *,
    reference_node,
    aggressor_node,
    victim_node,
    current_a: float = 1.0,
) -> Optional[float]:
    """DC transfer impedance ``V(victim) / I`` (Ω) for current ``I`` injected at
    ``aggressor_node`` and drawn from the grounded ``reference_node`` (the
    single-point tie). ``None`` if the victim is in a different connected component
    than the reference (no DC path — an undefined potential). Pure nodal solve on
    the supplied conductance ``graph`` (edges carry a ``resistance`` attribute)."""
    from silkroute.analysis.analysis.pdn import _node_voltages
    if current_a == 0:
        raise ValueError("current_a must be non-zero")
    volts = _node_voltages(graph, reference_node, {aggressor_node: current_a})
    if victim_node not in volts:
        return None
    return volts[victim_node] / current_a


@dataclass
class CouplingGrade:
    return_net: str
    aggressor: str          # "ref.pad" (PGND-side)
    victim: str             # "ref.pad" (AGND/analog-side)
    reference: str          # "ref.pad" (single-point tie / star ground)
    transfer_impedance_ohm: Optional[float]
    reachable: bool         # victim shares a DC component with the reference
    note: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class CouplingComparison:
    """Split board vs its solid-plane baseline — the anti-Goodhart verdict for
    T5a. ``isolation_improved`` when the split's transfer impedance is *lower*
    (the power-return current couples LESS into the analog reference)."""
    transfer_impedance_ohm: tuple[Optional[float], Optional[float]]   # (split, solid)
    isolation_improved: bool
    reduction_pct: Optional[float]

    def to_dict(self) -> dict:
        return asdict(self)


def _pad_node(pcb, graph, copper_layers, zones, net_id, ref_pad):
    from silkroute.analysis.analysis.pdn import _snap_pad_to_graph
    pad = pcb["pads"].get(ref_pad)
    if pad is None:
        return None
    return _snap_pad_to_graph(pad, graph, copper_layers, zones=zones, net_id=net_id)


def grade_ground_coupling(
    pcb_path: "str | Path",
    *,
    return_net: str,
    aggressor_pad: tuple[str, str],
    victim_pad: tuple[str, str],
    reference_pad: tuple[str, str],
    current_a: float = 1.0,
) -> CouplingGrade:
    """Grade the power→analog ground coupling on an emitted board: the DC transfer
    impedance from the PGND (``aggressor_pad``) return current to the AGND/analog
    (``victim_pad``) reference, grounded at the single-point tie (``reference_pad``).
    Reads the return-net copper (tracks + zones) — deterministic, route-aware."""
    from silkroute.analysis.analysis.pdn import (
        _DEFAULT_ZONE_RESOLUTION_MM,
        DEFAULT_COPPER_THICKNESS_M,
        DEFAULT_VIA_RESISTANCE_OHM,
        _add_pad_barrels,
        _add_zones_to_graph,
        _build_graph,
        _parse_pcb,
    )

    pcb = _parse_pcb(pcb_path)
    name_to_id = {name: nid for nid, name in pcb["net_names"].items()}
    net_id = name_to_id.get(return_net)
    if net_id is None:
        for alt in (f"/{return_net}", return_net.lstrip("/")):
            if alt in name_to_id:
                net_id = name_to_id[alt]
                break
    g = CouplingGrade(
        return_net=return_net,
        aggressor=".".join(aggressor_pad), victim=".".join(victim_pad),
        reference=".".join(reference_pad),
        transfer_impedance_ohm=None, reachable=False)
    if net_id is None:
        g.note = f"return net {return_net!r} not found"
        return g

    graph = _build_graph(pcb["tracks"], pcb["vias"], net_id, pcb["copper_layers"],
                         DEFAULT_COPPER_THICKNESS_M, DEFAULT_VIA_RESISTANCE_OHM)
    zones = pcb.get("zones", [])
    if zones:
        _add_zones_to_graph(graph, zones, net_id,
                            resolution_mm=_DEFAULT_ZONE_RESOLUTION_MM,
                            copper_thickness_m=DEFAULT_COPPER_THICKNESS_M)
    cl = pcb["copper_layers"]
    _add_pad_barrels(graph, pcb["pads"].values(), net_id, cl, zones=zones)
    a = _pad_node(pcb, graph, cl, zones, net_id, aggressor_pad)
    v = _pad_node(pcb, graph, cl, zones, net_id, victim_pad)
    r = _pad_node(pcb, graph, cl, zones, net_id, reference_pad)
    if a is None or v is None or r is None:
        g.note = "aggressor / victim / reference pad not found or unrouted"
        return g
    z = coupling_transfer_impedance(
        graph, reference_node=r, aggressor_node=a, victim_node=v,
        current_a=current_a)
    g.transfer_impedance_ohm = (round(z, 9) if z is not None else None)
    g.reachable = z is not None
    return g


def compare_coupling(split: CouplingGrade, solid: CouplingGrade) -> CouplingComparison:
    """T5a's anti-Goodhart gate: the split board must couple LESS power-return
    current into the analog reference than the solid plane — a *lower* transfer
    impedance — even though it trades away continuous copper."""
    s, b = split.transfer_impedance_ohm, solid.transfer_impedance_ohm
    improved = s is not None and b is not None and s < b
    red = (100.0 * (b - s) / b) if (s is not None and b not in (None, 0)) else None
    return CouplingComparison(
        transfer_impedance_ohm=(s, b),
        isolation_improved=improved,
        reduction_pct=(round(red, 1) if red is not None else None))
