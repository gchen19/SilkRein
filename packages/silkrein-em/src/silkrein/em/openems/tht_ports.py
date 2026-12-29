"""Ports at through-hole pads (#659): the pad's barrel joins its layers, so a vertical port
in it is a short. One given there is refused; one placed by :func:`.run_nets.auto_ports` is
moved out along its track."""
from __future__ import annotations

import math
from typing import Any

from .export_geometry import _DEFAULT_ANTIPAD_CLEARANCE_MM, _point_in_polygon, netted_pours
from .tht_pads import _drawable, land_of

_XY = tuple[float, float]
#: How finely a track is walked, and how close two of its ends are one joint (mm).
_STEP_MM, _JOINT_MM = 0.05, 1e-3


def port_in_pad(port: dict, sites: list) -> str | None:
    """Why a vertical port (as :func:`.run_ports._resolve_port` gives it) cannot stand where
    it is, or ``None``."""
    if port.get("gap_mm") is not None:
        return None
    x, y = port["at"]
    name = next((s.name for s in sites if s.shorts(x, y, port["z_bottom"], port["z_top"])), None)
    return name and (f"the port at ({x:g}, {y:g}) stands in through-hole pad {name}, whose "
                     "barrel joins the signal and the reference layer and shorts it: put the "
                     "port on the track outside the pad")


def refuse_ports_in_pads(ports: list[dict], sites: list) -> None:
    """``ValueError`` naming every port that :func:`port_in_pad` says cannot stand."""
    if blocked := [why for p in ports if (why := port_in_pad(p, sites))]:
        raise ValueError("; ".join(blocked))


def ports_beside_pads(pcb: dict, net_id: Any, ports: list[dict], ref_layer: str) -> list[dict]:
    """``ports``, each that stands in a through-hole pad of the net moved along its track to
    where it is past the land and the gap the reference plane has round it (``moved_from``
    on the port). Left where it is, for :func:`port_in_pad` to refuse, when the track
    branches or ends first, or when another port of the net, where it was or where it is
    now, would be nearer to the new place than the old one is: two of them would share one
    bit of track."""
    gap = max((z.clearance_mm or _DEFAULT_ANTIPAD_CLEARANCE_MM for z in netted_pours(pcb)
               if ref_layer in z.layers and z.net_id != net_id),
              default=_DEFAULT_ANTIPAD_CLEARANCE_MM)
    layers = dict.fromkeys(pcb["copper_layers"])
    lands = [land_of(pad, ly) for pad, on in _drawable(pcb, layers, None)
             if pad.net_id == net_id for ly in on]
    solid = [o for s in lands for o in s.outlines()]
    wide = [o for s in lands for part in s.grown(gap) for o in part.outlines()]

    def within(rings: list, at: _XY) -> bool:
        return any(_point_in_polygon(*at, o) for o in rings)

    out = []
    for port in ports:
        start = (port["at"][0], port["at"][1])
        moved = port
        if within(solid, start):
            others = [tuple(q["at"]) for q in (*ports, *out) if q is not port]
            for at, seg in _walk(pcb, net_id, port["signal_layer"], start):
                if within(solid, at) or within(wide, at):
                    continue
                if all(math.dist(at, q) >= math.dist(at, start) for q in others):
                    dx, dy = seg.end[0] - seg.start[0], seg.end[1] - seg.start[1]
                    moved = {**port, "at": [round(at[0], 4), round(at[1], 4)],
                             "width_mm": seg.width_mm, "axis": "y" if abs(dx) >= abs(dy) else "x",
                             "moved_from": list(start)}
                break
        out.append(moved)
    return out


def _walk(pcb: dict, net_id: Any, layer: str, start: _XY):
    """``(point, segment)`` along the track that ends at ``start``, over its joints, up to
    where it ends or branches."""
    left = [t for t in pcb["tracks"] if t.net_id == net_id and t.layer == layer]
    here = start
    while True:
        on = [t for t in left if min(math.dist(t.start, here), math.dist(t.end, here)) < _JOINT_MM]
        if len(on) != 1:
            return
        [seg] = on
        left.remove(seg)
        far = seg.end if math.dist(seg.start, here) < _JOINT_MM else seg.start
        n = max(1, math.ceil(math.dist(here, far) / _STEP_MM))
        for k in range(1, n + 1):
            yield (here[0] + (far[0] - here[0]) * k / n, here[1] + (far[1] - here[1]) * k / n), seg
        here = far
