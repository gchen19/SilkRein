"""The 1.27 mm grid: snapping, off-grid connectivity points, and the junction points a finished
sheet needs.

Split out of :mod:`serialize` (SR-1825); re-exported there.
"""
from __future__ import annotations

from .ir import Geometry

# KiCad schematic connection grid (mm). Off-grid endpoints raise ERC warnings.
_GRID_MM = 1.27


def _snap(pt: tuple[float, float]) -> tuple[float, float]:
    return (round(pt[0] / _GRID_MM) * _GRID_MM, round(pt[1] / _GRID_MM) * _GRID_MM)


def _on_grid(pt: tuple[float, float], eps: float = 1e-3) -> bool:
    return (abs(pt[0] / _GRID_MM - round(pt[0] / _GRID_MM)) < eps
            and abs(pt[1] / _GRID_MM - round(pt[1] / _GRID_MM)) < eps)


def _pin_tip_set(parts: dict, catalog) -> set[tuple[float, float]]:
    """World pin-tip coords for every placed part (rounded to µm).

    A wire endpoint coincident with one of these is a *pin connection* and must
    be left EXACT — snapping it independently would shear it off the pin (which,
    for a symbol whose pins sit off the 50-mil grid, is itself off-grid). Free
    routing corners are not in this set, so they snap cleanly.
    """
    from silkrein.parts.authoring.pcb.footprint_registry import default_symbol_for

    from ..sch.geometry import pin_world_position

    tips: set[tuple[float, float]] = set()
    for ref, p in parts.items():
        lib = p.symbol or default_symbol_for(p.ref, p.footprint)
        try:
            pads = catalog.pin_numbers(lib)
        except Exception:
            continue
        for pad in pads:
            try:
                x, y = pin_world_position(p, str(pad), catalog)
            except Exception:
                continue
            tips.add((round(x, 3), round(y, 3)))
    return tips


def _snap_endpoint(pt: tuple[float, float],
                   pin_tips: set[tuple[float, float]]) -> tuple[float, float]:
    """Snap a wire endpoint to the connection grid, unless it sits on a pin tip
    (then keep it exact so the wire stays glued to the pin)."""
    if (round(pt[0], 3), round(pt[1], 3)) in pin_tips:
        return pt
    return _snap(pt)


def _emits_as_point(a: tuple[float, float], b: tuple[float, float]) -> bool:
    """True when a wire ``a → b`` would be WRITTEN with two identical endpoints.

    The test is on the emitted text (``emit_wire_segment`` prints ``%.4f``), not
    on the floats, and that is the whole point (SR-2077). ``_snap_endpoint`` leaves
    a pin-coincident endpoint EXACT, so a segment whose two ends both sit on one
    pin tip but differ in the last bit — ``132.07999999999998`` vs ``132.08``,
    which is what ``_snap(pin + outward * 0.0)`` against the raw pin gives — is
    never collapsed by the snap, passes an ``a != b`` filter, and ships as a
    zero-length ``(wire …)``. Nine such wires sat in six committed goldens.
    """
    return (f"{a[0]:.4f}", f"{a[1]:.4f}") == (f"{b[0]:.4f}", f"{b[1]:.4f}")


def written_leg(net, a: tuple[float, float], b: tuple[float, float]) -> tuple:
    """What makes two wires of a sheet the same one: the net and the two end points as
    WRITTEN (``%.4f``, as in :func:`_emits_as_point`), in either direction."""
    return (net, *sorted(f"{p[0]:.4f} {p[1]:.4f}" for p in (a, b)))


def offgrid_connectivity_points(geometry: Geometry, parts: dict, catalog) -> list:
    """Audit: connectivity-bearing coords that are off the 1.27 mm grid AND not
    pinned to an (off-grid) pin tip. The serializer's grid invariant is that this
    list is empty for the emitted artifact. Returns ``(kind, net_or_ref, pt)``
    tuples so a failing test can name the offenders.

    Pin-coincident wire endpoints are exempt: they legitimately inherit an
    off-grid pin's position (a library-symbol defect, not a serializer one).
    """
    pin_tips = _pin_tip_set(parts, catalog)
    bad: list = []
    for ref, p in parts.items():
        if not _on_grid(p.at_mm):
            bad.append(("anchor", ref, tuple(round(c, 4) for c in p.at_mm)))
    for w in geometry.wires:
        for end in (w.a, w.b):
            if _on_grid(end):
                continue
            if (round(end[0], 3), round(end[1], 3)) in pin_tips:
                continue  # glued to an off-grid pin — exempt
            bad.append(("wire", w.net, tuple(round(c, 4) for c in end)))
    for lab in geometry.labels:
        if not _on_grid(lab.at):
            bad.append(("label", lab.net, tuple(round(c, 4) for c in lab.at)))
    for nc in geometry.no_connects:
        if not _on_grid(nc):
            bad.append(("no_connect", "", tuple(round(c, 4) for c in nc)))
    for ps in geometry.power_symbols:
        sym = ps.sym_at if ps.sym_at is not None else ps.at
        pts = [("power_sym", sym)] + [("power_stub", s) for s in ps.stub]
        if ps.flag_at is not None:
            pts += [("flag", ps.flag_at)] + [("flag_stub", s) for s in ps.flag_stub]
        for kind, pt in pts:
            if not _on_grid(pt):
                bad.append((kind, ps.net, tuple(round(c, 4) for c in pt)))
    return bad


def _on_segment_interior(pt, a, b, *, tol=1e-3) -> bool:
    """True if ``pt`` lies STRICTLY inside segment a→b (collinear, between, not at an
    endpoint). Wires are axis-aligned; a general collinearity test covers the rare diagonal."""
    (px, py), (ax, ay), (bx, by) = pt, a, b
    # collinear: cross product of (b-a) x (pt-a) ≈ 0
    cross = (bx - ax) * (py - ay) - (by - ay) * (px - ax)
    if abs(cross) > tol:
        return False
    dot = (px - ax) * (bx - ax) + (py - ay) * (by - ay)
    seg_len2 = (bx - ax) ** 2 + (by - ay) ** 2
    if seg_len2 == 0:
        return False
    if dot <= tol or dot >= seg_len2 - tol:        # at or beyond an endpoint
        return False
    return True


def _junction_points_from(
    wire_ends: list[tuple[tuple[float, float], tuple[float, float]]],
    nets: list | None = None,
) -> list[tuple[float, float]]:
    """Coords needing an explicit KiCad junction dot:
      (1) where ≥3 wire endpoints coincide, and
      (2) T-junctions — a wire ENDPOINT landing on the INTERIOR (midspan) of ANOTHER wire.
    KiCad draws no implicit junction in either case, so without a dot the connection does
    not take (a degree-1 stub T'd into a bus islands). The T-test is NET-AWARE when ``nets``
    is given (only bond same-net wires — a junction across two different nets would SHORT
    them); without nets it is geometry-only (legacy ≥3 behaviour augmented).
    Operates on the emitted (post-snap) endpoints so the dot coincides with the actual node."""
    counts: dict[tuple[float, float], int] = {}
    for a, b in wire_ends:
        for pt in (a, b):
            key = (round(pt[0], 3), round(pt[1], 3))
            counts[key] = counts.get(key, 0) + 1
    out = {pt for pt, n in counts.items() if n >= 3}

    # (2) T-junctions: endpoint of wire i on the interior of wire j (same net).
    for i, (ai, bi) in enumerate(wire_ends):
        for pt in (ai, bi):
            for j, (aj, bj) in enumerate(wire_ends):
                if i == j:
                    continue
                if nets is not None and nets[i] != nets[j]:
                    continue
                if _on_segment_interior(pt, aj, bj):
                    out.add((round(pt[0], 3), round(pt[1], 3)))
                    break
    return list(out)


def _junction_points(geometry: Geometry) -> list[tuple[float, float]]:
    """Junctions over a Geometry's raw (pre-snap) wire endpoints."""
    return _junction_points_from([(w.a, w.b) for w in geometry.wires])


def _collinear_overlap(s, t, eps: float = 0.05) -> bool:
    """Do axis-aligned segments ``s`` and ``t`` lie on one line and share more than ``eps``?"""
    (a, b), (c, d) = s, t
    for ax in (0, 1):
        o = 1 - ax
        if (abs(a[o] - b[o]) < 1e-6 and abs(c[o] - d[o]) < 1e-6 and abs(a[o] - c[o]) < 1e-6):
            lo = max(min(a[ax], b[ax]), min(c[ax], d[ax]))
            hi = min(max(a[ax], b[ax]), max(c[ax], d[ax]))
            if hi - lo > eps:
                return True
    return False


def _other_snap(v: float) -> float:
    """The grid line on the far side of ``v`` from ``round`` (``v`` off the grid)."""
    k = v / _GRID_MM
    r = round(k)
    return (r + (1 if k > r else -1)) * _GRID_MM


def snap_wire_ends(wires, pin_tips: set) -> list:
    """``[(a, b)]``: every wire's ends snapped as :func:`_snap_endpoint` does, except a free
    run the snap would lay on top of ANOTHER net's wire (SR-3000, SR-3287).

    The pipeline routes and scores on the raw coordinates, and a free corner can sit off
    the grid: R2-3's reroute puts a jog on the midpoint of two pins an odd number of grid
    steps apart (sc16is752: RTSB at x = 188.595 between pins at 180.34 and 196.85). The
    snap rounds it to 187.96, where a later pass had put TXB's jog because the raw
    coordinates were 0.635 mm apart, and the sheet shipped RTSB drawn over TXB (LETHAL
    ``inter_net_wire_overlap``). Such a run takes the grid line on its other side instead,
    for every end of that net at that raw coordinate, when that lies on no other net's
    wire. Nothing changes where the snap merges no two nets."""
    nets = [getattr(w, "net", None) for w in wires]
    raw = [(w.a, w.b) for w in wires]
    ends = [(_snap_endpoint(a, pin_tips), _snap_endpoint(b, pin_tips)) for a, b in raw]

    def line(seg):
        (a, b) = seg
        for ax in (0, 1):
            if abs(a[1 - ax] - b[1 - ax]) < 1e-6:
                return (ax, round(a[1 - ax], 3))
        return None
    on_line: dict = {}
    for k, seg in enumerate(ends):
        on_line.setdefault(line(seg), []).append(k)

    def clash(i, seg) -> bool:
        return any(j != i and nets[j] != nets[i] and _collinear_overlap(seg, ends[j])
                   and not _collinear_overlap(raw[i], raw[j])
                   for j in on_line.get(line(seg), ()))

    for i in range(len(ends)):
        if line(ends[i]) is None or not clash(i, ends[i]):
            continue
        (a, b) = raw[i]
        ax = 0 if abs(a[0] - b[0]) < 1e-6 else (1 if abs(a[1] - b[1]) < 1e-6 else None)
        if ax is None or abs(a[ax] / _GRID_MM - round(a[ax] / _GRID_MM)) < 1e-3:
            continue                      # an on-grid run: the snap did not move it
        v, alt = a[ax], _other_snap(a[ax])

        def moved(p, v=v, alt=alt, ax=ax):
            if abs(p[ax] - v) > 1e-6 or (round(p[0], 3), round(p[1], 3)) in pin_tips:
                return None
            q = list(_snap(p))
            q[ax] = alt
            return tuple(q)
        trial = {k: tuple(moved(p) or e for p, e in zip(raw[k], ends[k], strict=True))
                 for k in range(len(ends)) if nets[k] == nets[i]
                 and any(moved(p) is not None for p in raw[k])}
        if any(line(seg) is not None and clash(k, seg) for k, seg in trial.items()):
            continue
        for k, seg in trial.items():
            on_line[line(ends[k])].remove(k)
            ends[k] = seg
            on_line.setdefault(line(seg), []).append(k)
    return ends
