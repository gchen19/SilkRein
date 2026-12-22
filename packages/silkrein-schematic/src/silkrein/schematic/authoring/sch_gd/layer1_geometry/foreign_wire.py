"""Foreign-net wire-contact predicate (shared by the port-label + power-stub passes).

Two distinct producers each emit a NEW stub/anchor into a finished geometry and
each lacks a keep-out against the routed signal WIRES already present:

  * ``port_label.place_port_labels`` (opamp ``V-`` stub) — body/pin/port-aware but
    foreign-WIRE-blind, so the ``V-`` boundary anchor can land on the interior of
    the ``NINV`` bus → a T-junction short KiCad's geometric connectivity bonds.
  * ``glue._place_power_keepout`` (bq ``+3V3`` stub) — sees foreign wires but only
    as a SOFT tiebreaker, and its thin-rect cross test misses a point-touch at a
    shared corner, so the ``+3V3`` L-bend vertex can coincide with the ``SDA``
    wire's corner → the rail merges into ``SDA``.

Both are the SAME bug CLASS: an emitted point/segment of net N lands ON the
interior of, or coincides with a non-endpoint CORNER of (a point-touch / collinear
overlap — NOT just the perpendicular crossing the existing detectors handle), a
wire of a DIFFERENT net. ERC and endpoint-only union-find both miss it; only
kicad-cli's geometric connectivity catches it.

``is_foreign_wire_contact`` is the narrow reusable predicate. "Different net" is
resolved by the spec net each wire's endpoints resolve to (``WireSeg.net`` carries
template-internal names that differ for the same physical net), via a
:class:`WireNetResolver` built once per call — anchoring wire components on pin
tips / labels / power symbols exactly like the netlist harness's in-process tier.

⚠ Determinism: the resolver iterates wires in a STABLE order (sorted by
quantized endpoints), never over an ``id()``-hashed set, so the added geometry
iteration cannot reintroduce the cross-process drift Phase 0a removed.
"""

from __future__ import annotations

from typing import Iterable, Optional

from ..ir import Geometry

_XY = tuple[float, float]
_TOL = 0.05  # mm — connection-point coincidence tolerance (well under 1.27mm grid)


def _q(pt: _XY) -> tuple:
    """Quantize to 0.01mm so coincident grid points hash-collide (matches the
    netlist harness's ``_q`` — see verification/netlist.py for why a snap-to-grid
    key would straddle the 1.27mm multiples)."""
    return (round(pt[0], 2), round(pt[1], 2))


class _UF:
    def __init__(self) -> None:
        self.parent: dict = {}

    def find(self, x):
        self.parent.setdefault(x, x)
        root = x
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[x] != root:
            self.parent[x], x = root, self.parent[x]
        return root

    def union(self, a, b) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra


def _wire_sort_key(w) -> tuple:
    """A stable order key over wires: endpoints sorted then the template net name.
    Independent of allocation order / set hashing."""
    a, b = _q(w.a), _q(w.b)
    lo, hi = (a, b) if a <= b else (b, a)
    return (lo, hi, str(getattr(w, "net", "")))


class WireNetResolver:
    """Resolves each emitted WIRE to a canonical spec-net identity.

    Built once over a finished :class:`Geometry`. Connectivity comes from
    COINCIDENCE (never ``WireSeg.net``): wire endpoints, pin tips, label anchors
    and power-symbol pins that share a quantized coordinate are one component; the
    net NAME of a component is taken from a pin/label/power anchor it touches.

    ``net_of_wire(w)`` / ``net_of_point(pt)`` return a hashable identity: the spec
    net name when known, else a synthetic per-component token. Two wires compare
    equal iff they are physically the same net — which is what "foreign net" needs.
    """

    def __init__(
        self,
        geometry: Geometry,
        *,
        pin_net: Optional[dict] = None,     # (ref,pad) -> spec net name
        pin_tips: Optional[dict] = None,    # (ref,pad) -> world xy
    ) -> None:
        self._uf = _UF()
        self._name: dict = {}               # root -> spec net name (if anchored)
        pin_net = pin_net or {}
        pin_tips = pin_tips or {}

        def coord_node(qp):
            return ("xy", qp)

        # 1. wires — union endpoints (stable order).
        for w in sorted(geometry.wires, key=_wire_sort_key):
            na, nb = coord_node(_q(w.a)), coord_node(_q(w.b))
            self._uf.union(na, nb)

        # 2. pin tips — anchor a coordinate to its spec net name.
        for (ref, pad), xy in sorted(pin_tips.items()):
            qp = _q(xy)
            node = coord_node(qp)
            name = pin_net.get((ref, pad))
            if name is not None:
                self._name[self._uf.find(node)] = name

        # 3. labels — same-name labels are one net; anchor names too.
        label_group: dict = {}
        for lg in sorted(geometry.labels, key=lambda l: (str(l.net), _q(l.at))):
            grp = ("label", lg.net)
            label_group.setdefault(lg.net, grp)
            node = coord_node(_q(lg.at))
            self._uf.union(grp, node)
            self._name.setdefault(self._uf.find(grp), lg.net)

        # 4. power symbols — same-name symbols are one net.
        power_group: dict = {}
        for ps in sorted(geometry.power_symbols,
                         key=lambda p: (str(p.net), _q(p.at))):
            grp = ("power", ps.net)
            power_group.setdefault(ps.net, grp)
            node = coord_node(_q(ps.at))
            self._uf.union(grp, node)
            self._name.setdefault(self._uf.find(grp), ps.net)

        # re-anchor names onto roots after all unions (a name set before a later
        # union may now live under a merged root).
        for (ref, pad), xy in sorted(pin_tips.items()):
            name = pin_net.get((ref, pad))
            if name is not None:
                self._name.setdefault(self._uf.find(coord_node(_q(xy))), name)
        for net, grp in sorted(label_group.items()):
            self._name.setdefault(self._uf.find(grp), net)
        for net, grp in sorted(power_group.items()):
            self._name.setdefault(self._uf.find(grp), net)

    def net_of_point(self, pt: _XY):
        root = self._uf.find(("xy", _q(pt)))
        return self._name.get(root, ("_comp", root))

    def net_of_wire(self, w):
        # both endpoints share a root; pick the named one if either is anchored.
        ra = self._uf.find(("xy", _q(w.a)))
        rb = self._uf.find(("xy", _q(w.b)))
        na = self._name.get(ra)
        nb = self._name.get(rb)
        if na is not None:
            return na
        if nb is not None:
            return nb
        return ("_comp", ra)


# ---------------------------------------------------------------------------
# geometry primitives — point/segment vs a wire
# ---------------------------------------------------------------------------
def _on_seg_interior_or_corner(p: _XY, a: _XY, b: _XY, tol: float) -> bool:
    """True if point ``p`` lies ON segment ``a→b`` — interior OR at an endpoint.

    Caller decides whether the endpoint case matters (a stub legitimately *ends*
    at a shared connection point, but a stub VERTEX or anchor landing on another
    net's wire — interior or its corner — is the short)."""
    if not (min(a[0], b[0]) - tol <= p[0] <= max(a[0], b[0]) + tol
            and min(a[1], b[1]) - tol <= p[1] <= max(a[1], b[1]) + tol):
        return False
    length = ((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** 0.5 or 1e-9
    dist = abs((b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])) / length
    return dist <= tol


def _near(a: _XY, b: _XY, tol: float) -> bool:
    return abs(a[0] - b[0]) <= tol and abs(a[1] - b[1]) <= tol


def _segs_collinear_overlap(p1: _XY, p2: _XY, q1: _XY, q2: _XY, tol: float) -> bool:
    """True if axis-aligned segments p1-p2 and q1-q2 are collinear and overlap on
    more than a point (one running ON TOP of the other — the collinear-overlap
    case the perpendicular cross test misses)."""
    # horizontal pair
    if (abs(p1[1] - p2[1]) <= tol and abs(q1[1] - q2[1]) <= tol
            and abs(p1[1] - q1[1]) <= tol):
        lo = max(min(p1[0], p2[0]), min(q1[0], q2[0]))
        hi = min(max(p1[0], p2[0]), max(q1[0], q2[0]))
        return hi - lo > tol
    # vertical pair
    if (abs(p1[0] - p2[0]) <= tol and abs(q1[0] - q2[0]) <= tol
            and abs(p1[0] - q1[0]) <= tol):
        lo = max(min(p1[1], p2[1]), min(q1[1], q2[1]))
        hi = min(max(p1[1], p2[1]), max(q1[1], q2[1]))
        return hi - lo > tol
    return False


def _seg_interior_cross(p1: _XY, p2: _XY, q1: _XY, q2: _XY) -> bool:
    """Proper interior crossing (strict orientation signs; a shared endpoint is
    NOT a crossing). Mirrors glue._segs_cross — included so the predicate is a
    complete superset of the T-junction class, not only the corner-touch case."""
    def ccw(a, b, c):
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
    d1, d2 = ccw(q1, q2, p1), ccw(q1, q2, p2)
    d3, d4 = ccw(p1, p2, q1), ccw(p1, p2, q2)
    return ((d1 > 0) != (d2 > 0)) and ((d3 > 0) != (d4 > 0))


# ---------------------------------------------------------------------------
# the predicate
# ---------------------------------------------------------------------------
def point_is_foreign_wire_contact(
    pt: _XY, net, resolver: WireNetResolver, wires: Iterable, *, tol: float = _TOL,
) -> bool:
    """True if ``pt`` (a stub anchor / vertex on net ``net``) lands on the INTERIOR
    of, or coincides with a NON-ENDPOINT corner of, any wire of a DIFFERENT net.

    A point coinciding with a foreign wire's true ENDPOINT is NOT flagged here —
    that is a legitimate connection node (KiCad bonds them by design, and the
    emitter only routes to its own net's endpoints). The short is the point landing
    in a foreign wire's SPAN (interior) or at a mid-polyline corner (which is one
    wire's endpoint but the joint of two collinear same-net segments — handled by
    the interior test on the OTHER collinear segment)."""
    for w in wires:
        wnet = resolver.net_of_wire(w)
        if wnet == net:
            continue
        # endpoint coincidence with this foreign segment is allowed (connection
        # node); interior contact is the short.
        if _near(pt, w.a, tol) or _near(pt, w.b, tol):
            continue
        if _on_seg_interior_or_corner(pt, w.a, w.b, tol):
            return True
    return False


def segment_is_foreign_wire_contact(
    a: _XY, b: _XY, net, resolver: WireNetResolver, wires: Iterable, *,
    tol: float = _TOL,
) -> bool:
    """True if segment ``a→b`` (on net ``net``) contacts a DIFFERENT net's wire by:
      * an ENDPOINT landing on the foreign wire's interior/corner (point test), OR
      * a proper interior CROSSING, OR
      * a collinear OVERLAP (running on top of the foreign wire).
    Endpoint-touching a foreign wire's endpoint is allowed (connection node)."""
    for w in wires:
        wnet = resolver.net_of_wire(w)
        if wnet == net:
            continue
        # endpoint of THIS segment landing in the foreign span (not at its endpoints)
        for p in (a, b):
            if _near(p, w.a, tol) or _near(p, w.b, tol):
                continue
            if _on_seg_interior_or_corner(p, w.a, w.b, tol):
                return True
        # the foreign wire's endpoint landing in THIS segment's interior
        for p in (w.a, w.b):
            if _near(p, a, tol) or _near(p, b, tol):
                continue
            if _on_seg_interior_or_corner(p, a, b, tol):
                return True
        if _seg_interior_cross(a, b, w.a, w.b):
            return True
        if _segs_collinear_overlap(a, b, w.a, w.b, tol):
            return True
    return False


def path_is_foreign_wire_contact(
    points: list, net, resolver: WireNetResolver, wires: Iterable, *,
    tol: float = _TOL,
) -> bool:
    """True if any vertex OR segment of the polyline ``points`` (net ``net``) is a
    foreign-wire contact. Covers the bq case: the L-bend VERTEX coincides with the
    SDA wire's corner (a vertex test), as well as a leg crossing/overlapping."""
    for p in points:
        if point_is_foreign_wire_contact(p, net, resolver, wires, tol=tol):
            return True
    for a, b in zip(points, points[1:]):
        if segment_is_foreign_wire_contact(a, b, net, resolver, wires, tol=tol):
            return True
    return False
