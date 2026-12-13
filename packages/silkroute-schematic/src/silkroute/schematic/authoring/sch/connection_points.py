"""Connection-point coincidence primitives shared by the in-process netlist and the
scorer (SR-2156).

KiCad connects schematic items by COORDINATE: a wire end, a pin tip, a label anchor
or a power glyph's pin at the same point are one node. Two consumers ask that
question in-process — the netlist-equivalence tier
(:func:`kicad_mcp.authoring.sch_gd.verification.netlist.emitted_netlist_inprocess`)
and the scorer's dangling-wire detector
(:mod:`kicad_mcp.authoring.sch.unconnected_wire_endpoint`) — and they must agree on
what "the same point" means, so the quantizer lives here once. The netlist module
used to own these; it imports them from here (kept importable under the old names).
"""
from __future__ import annotations

#: Connection-point coincidence tolerance (mm) — well under the 1.27 mm grid.
COINCIDENCE_TOL_MM = 0.05


class UnionFind:
    """Path-compressing union-find over hashable nodes (added on first touch)."""

    def __init__(self):
        self.parent: dict = {}

    def add(self, x):
        self.parent.setdefault(x, x)

    def find(self, x):
        self.add(x)
        root = x
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[x] != root:
            self.parent[x], x = root, self.parent[x]
        return root

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra


def quantize_point(pt) -> tuple:
    """Quantize a connection point so coincident points hash-collide.

    Emitted coords are multiples of the 1.27mm grid (≥0.01mm apart) carrying
    only ~1e-12 float noise; rounding to 2 decimals (0.01mm) absorbs the noise
    and never collides genuinely distinct points. A snap-to-grid key (round(x/g))
    is WRONG here: 1.27mm multiples land exactly on the 0.02mm grid boundary, so
    153.67 and 153.67000000000002 straddle it and quantize to 153.66 vs 153.68 —
    the false split that hid the Rf feedback wire on opamp."""
    return (round(pt[0], 2), round(pt[1], 2))
