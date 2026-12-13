"""SR-271 terminal emit gate — in-memory netlister-fuse model.

Predicts, from a finished :class:`Geometry`, which SPEC nets the emitted
``.kicad_sch`` would FUSE into one net, using the MEASURED kicad-cli 10.0.0
semantics (design/sch_gd_249_track_touch_ban_2026-07-14.md §1):

  F1  two wires sharing an exact vertex are one node;
  F2  a wire collinear FULLY INSIDE another wire's span bonds to it
      (partial overlap does NOT — do not widen this);
  F3  a junction dot bonds every wire passing through its point — junctions
      are predicted with the serializer's own rule
      (:func:`serialize._junction_points_from`: ≥3 coincident endpoints, or a
      same-net-string T), plus the PWR_FLAG de-stack branch junction;
  C1  connect-by-coord coloring: a LABEL anchor lying ON a wire (endpoint or
      interior) attaches its net to that node; a PIN — part pin or power-symbol
      pin — attaches only where it coincides with a segment ENDPOINT (or a
      junction). A pin on a wire's INTERIOR is NOT a connection (SR-1513,
      measured: kicad-cli names it ``unconnected-(R2-Pad1)``).

The model runs on SNAPPED coordinates (the serializer snaps free corners at
emit — snapping is what aligns near-miss geometry onto one node) and tags
segments with their raw net STRINGS only where the junction rule needs them
(that rule is string-aware in the serializer; the model must match it).
Net COLORS come exclusively from pins / labels / power symbols — wire net
strings are untrusted (Layer-2 templates tag wires with qualified internal
names like ``"XTAL:U1"``).

A **fused group** is one bonded component carrying ≥2 distinct spec-net
colors. The glue-level terminal gate converts a member net to labels and
re-checks, so a fused artifact can never ship by construction — the same
guarantee style as the ERC-completeness repair, instead of per-producer
discipline (three producers deep, kit still found a path — SR-271).
"""

from __future__ import annotations

from typing import Optional

from .._util import _on_seg, _snap_grid
from ..ir import Geometry

_XY = tuple[float, float]
_TOL = 1e-3


def _emitted_segments(geometry: Geometry) -> tuple[
        list[tuple[_XY, _XY, str]], list[tuple[_XY, _XY, str]], list[_XY]]:
    """Mirror of what the serializer emits, split by junction relevance:

    Returns ``(wire_segs, stub_segs, flag_junctions)`` —

    * ``wire_segs``: ``geometry.wires`` verbatim (the ONLY input to the
      serializer's ``_junction_points_from`` rule);
    * ``stub_segs``: power-symbol stubs (``ps.stub`` is the full pin→sym
      polyline) and de-stacked PWR_FLAG stubs (fabricated ``[sym, flag_at]``
      when ``flag_stub`` is empty, exactly as the serializer does);
    * ``flag_junctions``: the explicit junction the de-stack emits at each
      flag stub's first point (one flag per net, ``power:PWR_FLAG``-lib
      symbols pre-claim their net — the serializer's ``flagged`` logic).
    """
    wire_segs = [(w.a, w.b, w.net) for w in geometry.wires]
    stub_segs: list[tuple[_XY, _XY, str]] = []
    flag_junctions: list[_XY] = []
    flagged: set[str] = set()
    for ps in geometry.power_symbols:
        if getattr(ps, "lib", None) == "power:PWR_FLAG":
            flagged.add(ps.net)
        sym = ps.sym_at if ps.sym_at is not None else ps.at
        stub = list(ps.stub)
        stub_segs += [(a, b, ps.net) for a, b in zip(stub, stub[1:])]
        if ps.net not in flagged:
            flagged.add(ps.net)
            if getattr(ps, "flag_at", None) is not None:
                fstub = list(getattr(ps, "flag_stub", [])) or [sym, ps.flag_at]
                stub_segs += [(a, b, ps.net) for a, b in zip(fstub, fstub[1:])]
                flag_junctions.append(fstub[0])
    return wire_segs, stub_segs, flag_junctions


def _collinear_contained(a1: _XY, b1: _XY, a2: _XY, b2: _XY) -> bool:
    """F2: segment 1 lies collinear FULLY INSIDE segment 2's span."""
    if abs(a1[1] - b1[1]) < 1e-6 and abs(a2[1] - b2[1]) < 1e-6 \
            and abs(a1[1] - a2[1]) < _TOL:            # both horizontal, same y
        lo2, hi2 = sorted((a2[0], b2[0]))
        lo1, hi1 = sorted((a1[0], b1[0]))
        return lo2 - _TOL <= lo1 and hi1 <= hi2 + _TOL
    if abs(a1[0] - b1[0]) < 1e-6 and abs(a2[0] - b2[0]) < 1e-6 \
            and abs(a1[0] - a2[0]) < _TOL:            # both vertical, same x
        lo2, hi2 = sorted((a2[1], b2[1]))
        lo1, hi1 = sorted((a1[1], b1[1]))
        return lo2 - _TOL <= lo1 and hi1 <= hi2 + _TOL
    return False


def _predicted_junctions(segs) -> list[_XY]:
    """Mirror of ``serialize._junction_points_from`` on the emitted segment set
    (≥3 coincident endpoints; same-net-STRING T-points), plus the PWR_FLAG
    branch junction the de-stack emits at ``flag_stub[0]`` — kept as a local
    mirror because the two modules would import-cycle, pinned by
    ``test_net_fuse.py::test_junction_rule_matches_serializer``."""
    counts: dict[_XY, int] = {}
    for a, b, _n in segs:
        for pt in (a, b):
            counts[pt] = counts.get(pt, 0) + 1
    out = {pt for pt, n in counts.items() if n >= 3}
    for i, (ai, bi, ni) in enumerate(segs):
        for pt in (ai, bi):
            if pt in out:
                continue
            for j, (aj, bj, nj) in enumerate(segs):
                if i == j or ni != nj:
                    continue
                if _on_seg(pt, aj, bj, tol=_TOL) and pt != aj and pt != bj:
                    out.add(pt)
                    break
    return sorted(out)


def _c1_colors(
    geometry: Geometry,
    *,
    pin_net: dict,          # (ref, pad) -> spec net name
    pin_tips: dict,         # (ref, pad) -> world xy
    S,                      # snap-and-round, from the caller
    segs: list[tuple[_XY, _XY, str]],
    parent: dict[_XY, _XY],
    union,
    find,
) -> dict[_XY, set[str]]:
    """C1: coloring — pins, labels, power-symbol nets. An anchor ON a segment
    (endpoint or interior) attaches; an anchor touching nothing is inert.
    Returns ``root -> {net names}``; mutates ``parent`` via ``union``, since
    attaching an anchor is itself a bond.

    SR-790: a LABEL / POWER-SYMBOL anchor must attach to EVERY segment it lies
    on, not just the first one found. Two early exits hid a real short:

      * ``if pt in parent: return find(pt)`` — an anchor that is already a node
        (typically an endpoint of its OWN net's stub) returned that component
        without ever testing the foreign segments it also lies inside.
      * ``return find(pt)`` inside the loop — an anchor on two foreign segments
        bonded to whichever came first in ``segs`` order, making the result
        depend on segment ordering.

    Measured on solar_charger (kicad-cli 10.0.0, the shipped sheet): the
    ``+3V0_Display`` global label at (167.64, 92.71) is an endpoint of its own
    stub AND interior to ``Net-(C30-Pad2)``'s wire (167.64, 77.47)-(167.64,
    100.33). kicad-cli fuses the two nets; the model saw only the stub, so the
    terminal gate never fired and the short shipped.

    SR-1513: a PIN attaches at a segment ENDPOINT only — never on an interior.
    SR-790's widening was measured on a LABEL and applied to power symbols too; a
    power symbol's anchor is a pin, and kicad-cli 10.0.0 does not bond a pin —
    part or power-symbol — lying on a foreign wire's interior (bare, with its own
    perpendicular stub, or as a collinear PARTIAL overlap; the truth table with
    its two fusing controls is ``test_pin_on_wire_interior_oracle_1513``). The
    old ``multi=False`` path was only right by accident: it bonded via
    ``_on_seg`` (interiors included) whenever the pin was not already a node.
    Measured cost of the false positive: i2c_pullup_pair's SDA trunk, snapped
    onto the +3V3 stub row, was labelled by the terminal gate on a short KiCad
    never reported.

    The F1/F2/F3 BONDING rules are untouched (F2's "partial overlap does NOT
    bond" caveat included); this only makes C1 colour what its contract says.
    """
    def _attach(pt: _XY, *, multi: bool = False,
                endpoint_only: bool = False) -> Optional[_XY]:
        if endpoint_only:
            # SR-1513: a PIN. Every segment endpoint (F1) and every predicted
            # junction (F3) is already a node; anything else is a wire interior,
            # which KiCad does not connect a pin to.
            return find(pt) if pt in parent else None
        if not multi:
            if pt in parent:
                return find(pt)
            for a, b, _n in segs:
                if _on_seg(pt, a, b, tol=_TOL):
                    union(pt, a)
                    return find(pt)
            return None
        touching = [a for a, b, _n in segs if _on_seg(pt, a, b, tol=_TOL)]
        if pt not in parent and not touching:
            return None
        parent.setdefault(pt, pt)
        for a in touching:
            union(pt, a)
        return find(pt)

    colors: dict[_XY, set[str]] = {}
    for (r, pad), xy in sorted(pin_tips.items()):
        net = pin_net.get((r, pad))
        if not net:
            continue
        root = _attach(S(xy), endpoint_only=True)
        if root is not None:
            colors.setdefault(root, set()).add(net)
    for lab in geometry.labels:
        root = _attach(S(lab.at), multi=True)
        if root is not None:
            colors.setdefault(root, set()).add(lab.net)
    for ps in geometry.power_symbols:
        sym = ps.sym_at if ps.sym_at is not None else ps.at
        for pt in (ps.at, sym):          # part-pin end AND the symbol's own pin
            root = _attach(S(pt), endpoint_only=True)   # SR-1513: both are PINS
            if root is not None:
                colors.setdefault(root, set()).add(ps.net)
    return colors


def predicted_fused_groups(
    geometry: Geometry,
    *,
    pin_net: dict,          # (ref, pad) -> spec net name
    pin_tips: dict,         # (ref, pad) -> world xy
    snap=None,
) -> list[dict]:
    """The fused groups the emitted file would carry: ``[{"nets": frozenset,
    "root": (x, y)}, ...]`` sorted by net names — deterministic. Empty on a
    fuse-free geometry (the gate is a no-op by construction there)."""
    snap = snap or _snap_grid
    S = lambda p: (round(snap(p[0]), 3), round(snap(p[1]), 3))  # noqa: E731

    wire_raw, stub_raw, flag_j_raw = _emitted_segments(geometry)
    wire_segs = [(S(a), S(b), n) for a, b, n in wire_raw if S(a) != S(b)]
    segs = wire_segs + [(S(a), S(b), n) for a, b, n in stub_raw if S(a) != S(b)]

    parent: dict[_XY, _XY] = {}

    def find(x: _XY) -> _XY:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: _XY, b: _XY) -> None:
        parent.setdefault(a, a)
        parent.setdefault(b, b)
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    # F1: endpoint coincidence.
    for a, b, _n in segs:
        union(a, b)

    # F2: collinear containment (either direction).
    for i in range(len(segs)):
        a1, b1, _ = segs[i]
        for j in range(i + 1, len(segs)):
            a2, b2, _ = segs[j]
            if _collinear_contained(a1, b1, a2, b2) \
                    or _collinear_contained(a2, b2, a1, b1):
                union(a1, a2)

    # F3: junction dots bond every segment passing through their point. The
    # coincidence/T rule sees WIRES only (the serializer's input); the explicit
    # flag-branch junctions come from the de-stack. The BOND applies to all
    # emitted segments (a stub passing through a dot is bonded like any wire).
    jpts = set(_predicted_junctions(wire_segs))
    jpts |= {S(p) for p in flag_j_raw}
    for jp in sorted(jpts):
        parent.setdefault(jp, jp)
        for a, b, _n in segs:
            if jp == a or jp == b or _on_seg(jp, a, b, tol=_TOL):
                union(jp, a)

    colors = _c1_colors(
        geometry, pin_net=pin_net, pin_tips=pin_tips,
        S=S, segs=segs, parent=parent, union=union, find=find,
    )

    out = [{"nets": frozenset(nets), "root": root}
           for root, nets in colors.items() if len(nets) >= 2]
    out.sort(key=lambda g: tuple(sorted(g["nets"])))
    return out


def predicted_dangling_labels(
    geometry: Geometry,
    *,
    pin_tips: dict,         # (ref, pad) -> world xy
    snap=None,
) -> list[int]:
    """SR-277: indices into ``geometry.labels`` that would report ERC
    ``label_dangling`` — MEASURED kicad-cli 10.0.0 semantics
    (scratchpad/erc_label_attach_groundtruth.py):

      * a label ATTACHES iff its anchor lies ON a wire/stub segment (endpoint
        or interior) or sits exactly on a connectable PIN point (a part pin
        TIP or a power symbol's own pin — a pin-lead interior does NOT
        connect), AND
      * the bonded component reaches ≥1 pin. A pin-less wire island dangles
        every label on it (the labels name a net with no members).

    The bond graph mirrors :func:`predicted_fused_groups` (F1 vertex / F2
    containment / F3 junction on the same snapped coordinates) so the two
    terminal gates share one connectivity model. Kept standalone rather than
    refactoring the pinned fused-groups builder — byte-safety over DRY.
    Deterministic: returns sorted indices."""
    snap = snap or _snap_grid
    S = lambda p: (round(snap(p[0]), 3), round(snap(p[1]), 3))  # noqa: E731

    wire_raw, stub_raw, flag_j_raw = _emitted_segments(geometry)
    wire_segs = [(S(a), S(b), n) for a, b, n in wire_raw if S(a) != S(b)]
    segs = wire_segs + [(S(a), S(b), n) for a, b, n in stub_raw if S(a) != S(b)]

    parent: dict[_XY, _XY] = {}

    def find(x: _XY) -> _XY:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: _XY, b: _XY) -> None:
        parent.setdefault(a, a)
        parent.setdefault(b, b)
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    for a, b, _n in segs:                                  # F1
        union(a, b)
    for i in range(len(segs)):                             # F2
        a1, b1, _ = segs[i]
        for j in range(i + 1, len(segs)):
            a2, b2, _ = segs[j]
            if _collinear_contained(a1, b1, a2, b2) \
                    or _collinear_contained(a2, b2, a1, b1):
                union(a1, a2)
    jpts = set(_predicted_junctions(wire_segs))            # F3
    jpts |= {S(p) for p in flag_j_raw}
    for jp in sorted(jpts):
        parent.setdefault(jp, jp)
        for a, b, _n in segs:
            if jp == a or jp == b or _on_seg(jp, a, b, tol=_TOL):
                union(jp, a)

    def _attach(pt: _XY) -> Optional[_XY]:
        if pt in parent:
            return pt
        for a, b, _n in segs:
            if _on_seg(pt, a, b, tol=_TOL):
                union(pt, a)
                return pt
        return None

    # Connectable pin points: part pin TIPS + each power symbol's own pin.
    pin_pts: set[_XY] = {S(xy) for xy in pin_tips.values()}
    for ps in geometry.power_symbols:
        sym = ps.sym_at if ps.sym_at is not None else ps.at
        pin_pts.add(S(sym))

    pin_nodes = [n for n in (_attach(p) for p in sorted(pin_pts)) if n is not None]
    label_nodes = [(i, S(lab.at), _attach(S(lab.at)))
                   for i, lab in enumerate(geometry.labels)]
    pinned_roots = {find(n) for n in pin_nodes}

    out = []
    for i, spt, node in label_nodes:
        if node is None:
            if spt not in pin_pts:          # exactly-on-pin, wire-less: attached
                out.append(i)
        elif find(node) not in pinned_roots:
            out.append(i)
    return out
