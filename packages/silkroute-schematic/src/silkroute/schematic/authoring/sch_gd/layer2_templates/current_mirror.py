"""Current-mirror symmetry lever (Tier-B, research note motif #6).

When a matched transistor pair is a current mirror — control pads (base/gate)
TIED and the reference leg DIODE-CONNECTED (``_current_mirror_pair``) — the
generic placer draws the two transistors independently, so the shared base rail
zig-zags and a collector wire cuts a body. This lever places them as the
idiomatic MIRRORED PAIR: same Y, the reference on the left FLIPPED so its base
faces the gap, the output on the right facing back, and each collector's feed
resistor (Rref / Rload) tucked directly above its collector. Reuses
``coupled_mirror``'s ``replace(part, mirror="y")`` idiom.

Import direction (no cycle): the STRICT trigger ``_current_mirror_pair`` lives in
layer3_judgment.detectors; geometry helpers resolve to ``sch`` / ``_util``.
Nothing here imports glue.
"""

from __future__ import annotations

from dataclasses import replace

from ...sch.geometry import pin_world_position
from .._util import _snap_grid
from ..layer3_judgment.detectors import _current_mirror_pair

_CM_GAP_MM = 20.32     # x-gap between the two transistors (the shared base rail + labels live here)
_CM_R_ABOVE_MM = 12.7  # how far above a collector to tuck its feed resistor


def _apply_current_mirror(parts, circuit, catalog, *, diag=None) -> set:
    """Place a detected current-mirror pair as a symmetric mirrored twin. Returns
    the set of refs it moved (``{qref, qout, Rref?, Rload?}``) so the caller can
    recompute their half-extents, else ``set()``. Pure geometry over ``parts``."""
    pair = _current_mirror_pair(circuit, parts)
    if pair is None:
        return set()
    qref, qout = pair
    if qref not in parts or qout not in parts:
        return set()
    qr, qo = parts[qref], parts[qout]
    ax, ay = qr.at_mm

    # Reference transistor on the LEFT, mirrored so its base faces RIGHT (into the
    # gap); output transistor on the RIGHT, un-mirrored so its base faces LEFT — the
    # two bases meet on a straight rail in the gap. Both vertical, same Y.
    parts[qref] = replace(qr, at_mm=(_snap_grid(ax), _snap_grid(ay)),
                          rotation_deg=0.0, mirror="y")
    parts[qout] = replace(qo, at_mm=(_snap_grid(ax + _CM_GAP_MM), _snap_grid(ay)),
                          rotation_deg=0.0, mirror=None)
    moved = {qref, qout}

    # Tuck each collector's feed resistor (the 2-pin part sharing that collector's
    # net) directly ABOVE the collector, vertical (rot 90), so +V drops straight in.
    def _collector_net(ref):
        for net in circuit.nets:
            for r, p in net.nodes:
                if r == ref and str(p) in ("C", "D"):
                    return net.name
        return None

    def _feed_r(coll_net, exclude):
        if coll_net is None:
            return None
        for net in circuit.nets:
            if net.name != coll_net:
                continue
            for r, _p in net.nodes:
                if r != exclude and r in parts and r not in moved \
                        and len([1 for n in circuit.nets for rr, _ in n.nodes if rr == r]) == 2:
                    return r
        return None

    for q, is_ref in ((qref, True), (qout, False)):
        try:
            cx, cy = pin_world_position(parts[q], "C", catalog)
        except Exception:
            continue
        rref = _feed_r(_collector_net(q), q)
        if rref is None or rref not in parts:
            continue
        parts[rref] = replace(parts[rref],
                              at_mm=(_snap_grid(cx), _snap_grid(cy - _CM_R_ABOVE_MM)),
                              rotation_deg=0.0, mirror=None)   # vertical: stacks above the collector
        moved.add(rref)

    if diag is not None:
        diag.record(component="grouping", subject=qref, decision="mirrored",
                    rule="current_mirror",
                    rationale=f"current-mirror pair {qref}<->{qout} placed as a "
                              f"symmetric mirrored twin (base rail in the gap)")
    return moved
