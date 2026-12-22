"""Wire connectivity and net inference, and the two lethal wire detectors (wire through a pin, net
merge).

Split out of :mod:`boundary_score` (SR-1978); re-exported there.
"""
from __future__ import annotations

from collections.abc import Iterator
from typing import Optional

from .boundary_score_geometry import (
    _pin_tip_net_via_coincidence,
    _seg_passes_through_point,
)
from .boundary_score_model import (
    _LABEL_KINDS,
    Tier,
    Violation,
    ViolationKind,
    _wire_endpoints,
)
from .obstacle_pool import Kind, Obstacle, ObstaclePool


def _build_wire_connectivity(pool: ObstaclePool):
    """One union-find over rounded wire-endpoint coords, shared by the three
    global passes that each used to rebuild it per :func:`score_pool` call
    (S5.1, SR-197): :func:`_infer_wire_nets` (×2 — the score_pool body and the
    recompute inside :func:`_detect_lethal_wire_through_pin`), the WTFP
    terminal-pin exemption's own copy, and :func:`_detect_lethal_net_merge`'s.

    Returns ``(parent, find, wires_with_keys)`` where ``wires_with_keys`` is
    ``[(wire, ka, kb), …]`` in pool insertion order. Byte-identity: the build
    loop is verbatim the one every consumer ran (same iteration order, same
    setdefault/union sequence) → identical parent forest and roots; consumers'
    subsequent ``find`` calls only path-compress, never change roots.
    """
    parent: dict[tuple[float, float], tuple[float, float]] = {}

    def find(x: tuple[float, float]) -> tuple[float, float]:
        # Iterative path compression — avoids recursion-limit risk on
        # very long wire chains.
        root = x
        while parent[root] != root:
            root = parent[root]
        while parent[x] != root:
            parent[x], x = root, parent[x]
        return root

    wires_with_keys: list[tuple[Obstacle, tuple[float, float], tuple[float, float]]] = []
    for wire in pool.iter_kind(Kind.WIRE_SEGMENT):
        endpoints = _wire_endpoints(wire)
        if endpoints is None:
            continue
        a, b = endpoints
        ka = (round(a[0], 3), round(a[1], 3))
        kb = (round(b[0], 3), round(b[1], 3))
        parent.setdefault(ka, ka)
        parent.setdefault(kb, kb)
        ra, rb = find(ka), find(kb)
        if ra != rb:
            parent[ra] = rb
        wires_with_keys.append((wire, ka, kb))
    return parent, find, wires_with_keys


def _wire_components_by_uuid(pool: ObstaclePool, conn=None,
                             conn_resolved=None) -> dict[str, object]:
    """SR-1458: ``{wire_uuid: union-find root}`` for every wire. Two wires with
    the same root are bonded through shared endpoints — one net, named or not.

    Same two input shapes as :func:`_detect_lethal_wire_through_pin`: a fresh
    :func:`_build_wire_connectivity` tuple (``conn``) or the score-cache's
    resolved ``(comp, wire_keys)`` (``conn_resolved``, S6-a0 hit path); with
    neither, the connectivity is built here."""
    if conn_resolved is not None:
        comp, wire_keys = conn_resolved
        return {uuid: comp[ka] for uuid, (ka, _kb) in wire_keys.items()}
    if conn is None:
        conn = _build_wire_connectivity(pool)
    _parent, find, wires_with_keys = conn
    return {wire.uuid: find(ka) for wire, ka, _kb in wires_with_keys}


def _infer_wire_nets(pool: ObstaclePool, conn=None) -> dict[str, frozenset[str]]:
    """Resolve every wire's net membership via union-find over the
    wire graph plus label/power_symbol coloring.

    Why this is needed: the .kicad_sch format does NOT store a net
    name on each ``(wire …)`` block. The parser sets ``wire.name=""``
    for every wire, so a wire's net has to be inferred from its
    connectivity. A single wire that bends through intermediate
    coords (between labels) has no direct label coincidence at
    either of its own endpoints — but it's still on the same net as
    whichever wire it's electrically bonded to via a shared endpoint
    coord. Union-find handles the transitive closure.

    Algorithm:

    1. Build a union-find over every wire-endpoint coord (rounded to
       1 µm). Each wire unions its two endpoints. Endpoint coords
       shared across wires merge their groups.
    2. For each :class:`Kind.POWER_SYMBOL` / label kind obstacle,
       check if its anchor matches a wire-endpoint coord. If so,
       color that endpoint's group with the obstacle's net name.
    3. Each wire's inferred net set = union of its endpoints'
       group colors.

    **Interior crossings deliberately NOT included.** A wire whose
    interior passes through a label/power_symbol's anchor IS
    bonded by KiCad's connect-by-coord rule — but that's exactly
    the bond pattern we're trying to detect for LETHAL violations.
    Treating it as net evidence would mask the bug we're hunting.

    Returns ``{wire_uuid: frozenset[net_name]}``. Wires with no
    inferable net (no label/power_symbol reachable through the
    wire graph) map to ``frozenset()``. Wires whose ``name``
    attribute is non-empty (synthetic test wires built via
    ``make_wire_obstacle(net_name=…)``) also include that name.

    ``conn`` (PERF, optional): a shared :func:`_build_wire_connectivity`
    result. When given, the union-find build is skipped — byte-identical
    (the build is verbatim what ran here).
    """
    parent, find, wires_with_keys = conn if conn is not None else \
        _build_wire_connectivity(pool)

    # Color each union-find group with the net names of any labels
    # or power_symbols whose anchor coincides with one of the
    # group's coords. Only endpoint coincidence — interior crossings
    # are intentionally excluded (see docstring).
    group_nets: dict[tuple[float, float], set[str]] = {}
    for ob in pool.iter_obstacles():
        if ob.kind not in (Kind.POWER_SYMBOL, *_LABEL_KINDS):
            continue
        key = (round(ob.anchor[0], 3), round(ob.anchor[1], 3))
        if key not in parent:
            continue
        root = find(key)
        group_nets.setdefault(root, set()).add(ob.name)

    # Coord index of labels/power_symbols for interior-crossing
    # fallback (see below).
    coord_label_nets: dict[tuple[float, float], set[str]] = {}
    for ob in pool.iter_obstacles():
        if ob.kind not in (Kind.POWER_SYMBOL, *_LABEL_KINDS):
            continue
        k = (round(ob.anchor[0], 3), round(ob.anchor[1], 3))
        coord_label_nets.setdefault(k, set()).add(ob.name)

    # Per-wire result: union of its endpoints' group colors, plus
    # the wire's own ``name`` (synthetic test wires only).
    out: dict[str, frozenset[str]] = {}
    for wire, ka, kb in wires_with_keys:
        nets = set()
        nets |= group_nets.get(find(ka), set())
        nets |= group_nets.get(find(kb), set())
        if wire.name:
            nets.add(wire.name)

        # Fallback: if the wire's union-find component has NO label
        # or power_symbol at any endpoint coord, the only signal of
        # its net is interior-coincidence with a power_symbol/label.
        # The common case is a PWR_FLAG-style routing where the wire
        # threads through the flag's anchor on its way between
        # components (solar_charger and the dense_corpus exhibit
        # this routinely). Including the interior crossings here
        # avoids false-positive LETHALs on those wires.
        #
        # Critically, this fallback only fires when the wire is
        # truly orphan-net via union-find — wires with endpoint-
        # labeled groups keep their strict net set so the
        # merger-bug detection (wire intended for net A, accidentally
        # interior-bonded to net B) still works.
        if not nets:
            ep = _wire_endpoints(wire)
            if ep is not None:
                a, b = ep
                for coord, coord_nets in coord_label_nets.items():
                    if _seg_passes_through_point(a, b, coord):
                        nets |= coord_nets

        out[wire.uuid] = frozenset(nets)
    return out


def _detect_lethal_wire_through_pin(
    pool: ObstaclePool,
    pin_nets: Optional[dict[str, str]] = None,
    wire_nets_by_uuid: Optional[dict[str, frozenset[str]]] = None,
    conn=None,
    conn_resolved=None,
) -> Iterator[Violation]:
    """LETHAL: wire interior passes through a pin tip not on its
    own net. KiCad's connect-by-coord rule means this silently merges
    the wire's net with the pin's net.

    Wire net membership is resolved via :func:`_infer_wire_nets` —
    union-find over the wire graph, colored by label/power_symbol
    endpoint coincidence. That catches the dominant false-positive
    pattern (wire bend points between labels) where the older
    endpoint-only check returned net-less wires that any pin tip
    looked foreign to.

    ``wire_nets_by_uuid`` / ``conn`` (PERF, optional): the caller's
    already-computed :func:`_infer_wire_nets` map and shared
    :func:`_build_wire_connectivity` — pure functions of ``pool``, so passing
    them is byte-identical to recomputing (S5.1, SR-197).

    ``conn_resolved`` (PERF, optional; S6-a0, SR-197): the score-cache's
    resolved form ``(comp, wire_keys)`` — ``comp`` maps every wire-endpoint
    coord to its component's root coord, ``wire_keys`` maps wire uuid to its
    rounded endpoint keys. The terminal-pin exemption below only ever asks
    membership (``k in parent``) and root equality (``find(a) == find(b)``),
    and ``comp`` answers both with the same values the forest would, so
    substituting it is byte-identical. Takes precedence over ``conn``.
    """
    if wire_nets_by_uuid is None:
        wire_nets_by_uuid = _infer_wire_nets(pool, conn)
    pin_tips = list(pool.iter_kind(Kind.PIN_TIP))

    # Union-find over wire endpoints → which wires form one electrical
    # component. Used for the terminal-pin exemption below: a label-less
    # multi-pin net (no label/power to color it) chains its pins with bare
    # wire, so the trunk legitimately passes through an INTERMEDIATE same-net
    # pin (e.g. a 3-pin VDD net U.1→C.1→C.1). That pin coord is itself a wire
    # endpoint in the SAME component, so it is the net's OWN pin — a connection,
    # not a foreign crossing. A real foreign rake-through is NOT a wire terminal
    # (the wire just sweeps past the pin), so it stays flagged.
    if conn_resolved is not None:
        _parent, wire_keys = conn_resolved
        _find = _parent.__getitem__
    else:
        if conn is None:
            conn = _build_wire_connectivity(pool)
        _parent, _find, _wires_with_keys = conn
        wire_keys = {w.uuid: (ka, kb) for w, ka, kb in _wires_with_keys}

    for wire in pool.iter_kind(Kind.WIRE_SEGMENT):
        endpoints = _wire_endpoints(wire)
        if endpoints is None:
            continue
        a, b = endpoints
        wire_nets = wire_nets_by_uuid.get(wire.uuid, frozenset())
        ka, _kb = wire_keys.get(wire.uuid, (None, None))
        wire_root = _find(ka) if ka in _parent else None
        # Cheap bbox pre-reject (padded by the 0.1 tol _seg_passes_through_point
        # uses): a pin can only lie on this axis-aligned segment if it's inside
        # the segment's padded bbox. Skips the per-tip hypot/abs work for the ~all
        # pins far from this wire — the W×P loop was 17.5M _seg_passes calls on a
        # dense board. Byte-identical: _seg_passes returns False for any p outside
        # this envelope anyway, so this only prunes provable non-crossings.
        _wxlo = (a[0] if a[0] < b[0] else b[0]) - 0.1
        _wxhi = (a[0] if a[0] > b[0] else b[0]) + 0.1
        _wylo = (a[1] if a[1] < b[1] else b[1]) - 0.1
        _wyhi = (a[1] if a[1] > b[1] else b[1]) + 0.1
        for tip in pin_tips:
            _px, _py = tip.anchor
            if _px < _wxlo or _px > _wxhi or _py < _wylo or _py > _wyhi:
                continue
            if not _seg_passes_through_point(a, b, tip.anchor):
                continue
            tip_net = _pin_tip_net_via_coincidence(pool, tip.anchor)
            if tip_net is not None and tip_net in wire_nets:
                # Same net (e.g. +3V3 wire crossing +3V3 power pin) —
                # KiCad bonds them correctly, no electrical mismatch.
                continue
            # Spec-intent exemption: the pin's INTENDED (spec) net matches the
            # wire's inferred net — a legitimate same-net bus tap. KiCad bonds a
            # pin lying on a wire to that wire's net; when that IS the pin's net
            # the bond changes nothing (e.g. a VCC rail tapping the VCC pin of
            # three decaps in a row). The pin's net usually has no anchor AT the
            # pin and the tap is mid-wire (not a wire endpoint), so neither the
            # coincidence check above nor the union-find terminal check below sees
            # it. A FOREIGN pin (the real short — a rail swept through a non-rail
            # pin, e.g. the U1.7 VCC-rail bug) has a DIFFERENT spec net and stays
            # flagged. Requires the wire's net to be KNOWN (inferred) and equal.
            if pin_nets:
                pin_net = pin_nets.get(tip.name)
                if pin_net is not None and pin_net in wire_nets:
                    continue
            tkey = (round(tip.anchor[0], 3), round(tip.anchor[1], 3))
            if wire_root is not None and tkey in _parent and _find(tkey) == wire_root:
                # The pin is a TERMINAL of this very wire component — the net's
                # own pin, reached by its own trunk. Not a foreign crossing.
                continue
            yield Violation(
                tier=Tier.LETHAL,
                kind=ViolationKind.WIRE_THROUGH_FOREIGN_PIN,
                items=(wire.uuid, tip.uuid),
                overlap_area_mm2=0.0,  # interior crossing, not bbox overlap
                location=tip.anchor,
                description=(
                    f"wire '{wire.name}' passes through pin '{tip.name}' "
                    f"interior (foreign net)"
                ),
            )


def _detect_lethal_net_merge(pool: ObstaclePool, conn=None,
                             pin_nets: Optional[dict[str, str]] = None,
                             t_junctions: bool = False,
                             ) -> Iterator[Violation]:
    """LETHAL: one electrically-bonded wire component is colored by
    >=2 distinct net identities (labels / power symbols) — i.e. two
    different nets are shorted together. This is KiCad's
    ``multiple_net_names`` error.

    Mechanism the WTFP check can't see: the power-symbol collision-shift
    and stub routing can route two opposite-net stubs through a shared
    wire VERTEX (not a pin interior), so no wire passes through a foreign
    pin yet the rails merge (the four_sided K33 GND/VCC short, signal_bus
    label merges). Reuses the same union-find + endpoint coloring as
    :func:`_infer_wire_nets`; any group whose color set has >=2 names is
    a merge.

    ``pin_nets`` (OPT-IN — SR-249): additionally color each component by the
    SPEC net of every pin tip coinciding with one of its wire-endpoint
    coords. Two WIRE-rendered nets (no label / power glyph anywhere on
    them) that share a vertex are a real netlister fuse — measured against
    kicad-cli 10.0.0, shared-vertex different-net wires ARE one net — yet
    the label/glyph coloring above can't see them (interf_u shipped
    173→171 nets exactly this way; a hygiene reroute landing an elbow
    corner on a foreign wire is the same class). Endpoint coincidence
    only, mirroring the label coloring: interior coincidence was tried for
    labels and reverted (false positives — see :func:`_infer_wire_nets`).
    Default ``None`` ⇒ byte-identical to the pre-SR-249 detector.

    ``t_junctions`` (OPT-IN — SR-1197): also treat a wire ENDPOINT landing on
    another wire's INTERIOR as a connection, which is what KiCad does. Without
    it this detector is structurally blind to the whole T-junction class:
    MEASURED, the legacy engine shorts ``+3V0`` to ``GND`` on
    ``solar_charger_pd`` (66 spec nets → 51 emitted) and ``_scan_net_merge``
    reported **total = 0**. With it, 5 groups, matching kicad-cli exactly.

    Default OFF, and honestly so. Adjudicated against kicad-cli over the
    97 checked-in corpus schematics: 12 files newly flagged, **7 of them real
    merges nothing had ever reported** — `tps546c23/good_placement_wip` fuses
    16 spec nets into 6, `tps65263/good_placement` 26 into 18 — and **5 false
    positives**, every one an `initial.kicad_sch` (the deliberately-naive
    pre-placement fixtures, where glyphs stack within a fraction of a
    millimetre). Since ``_scan_net_merge`` REFUSES by default on ``sch_gd``
    (SR-707), a default-on pass would fail builds on those five. The capability
    ships; flipping the default waits on driving that list to zero.

    ``conn`` (PERF, optional): shared :func:`_build_wire_connectivity` result —
    the build below it replaces is verbatim identical (S5.1, SR-197). Ignored
    when ``t_junctions`` is set, which needs its own build.
    """
    # SR-1197: with ``t_junctions=True`` this detector builds its OWN
    # connectivity, adding the T-junction pass the shared ``conn`` lacks —
    # that one is endpoint-only, which is what left a board with +3V0 shorted
    # to GND reporting zero merges. Every other consumer keeps the shared
    # build unchanged either way, so no score moves.
    if t_junctions:
        from .pin_tap import wire_connectivity_with_t_junctions
        parent, find, _wires_with_keys = wire_connectivity_with_t_junctions(pool)
    else:
        parent, find, _wires_with_keys = conn if conn is not None else \
            _build_wire_connectivity(pool)

    # Color each component by the net names of labels / power symbols
    # whose anchor coincides with one of its wire-ENDPOINT coords. Only
    # endpoint coincidence — matching :func:`_infer_wire_nets`. Interior
    # coincidence (a label sitting on a wire's interior) was tried and
    # reverted: KiCad does bond those, but the file-side inference can't
    # reliably tell a real interior bond from a power symbol that merely
    # sits collinear with a passing wire, and it false-flagged the
    # opamp_inverter reference's GND/V+ as merged when ERC says they're
    # not. Endpoint-only is the conservative subset with zero false
    # positives on the references (the give-up-to-label column-stacking
    # merge, signal_bus, is left to a give-up-to-label emission fix).
    group_nets: dict[tuple[float, float], set[str]] = {}
    for ob in pool.iter_obstacles():
        if ob.kind not in (Kind.POWER_SYMBOL, *_LABEL_KINDS):
            continue
        if not ob.name:
            continue
        # PWR_FLAG is net-AGNOSTIC: it adopts whatever net it sits on, so
        # its name (a stale reference like "GND") is NOT a net identity.
        # A GND-referenced flag dropped on the V+ rail (opamp_inverter)
        # would otherwise read as a GND⇔V+ short that KiCad's netlist
        # doesn't have. Skip it — the rail/GND symbol and labels on the
        # net carry the real identity.
        if getattr(ob, "lib_id", "") == "power:PWR_FLAG":
            continue
        key = (round(ob.anchor[0], 3), round(ob.anchor[1], 3))
        if key not in parent:
            continue
        group_nets.setdefault(find(key), set()).add(ob.name)

    # SR-249 pin coloring (opt-in): a wire endpoint AT a pin tip is that pin's
    # net by construction (hops terminate at pin tips). Colors the label-less
    # wire-rendered nets the loop above can't reach.
    if pin_nets:
        for tip in pool.iter_kind(Kind.PIN_TIP):
            net = pin_nets.get(tip.name)
            if not net:
                continue
            key = (round(tip.anchor[0], 3), round(tip.anchor[1], 3))
            if key not in parent:
                continue
            group_nets.setdefault(find(key), set()).add(net)

    for root, nets in group_nets.items():
        if len(nets) >= 2:
            yield Violation(
                tier=Tier.LETHAL,
                kind=ViolationKind.NET_MERGE,
                items=(),
                overlap_area_mm2=0.0,
                location=root,
                description=(
                    "nets {" + ", ".join(sorted(nets)) + "} are bonded on "
                    "one wire component (multiple_net_names short)"
                ),
            )


def _wire_terminates_at_pin(wire: Obstacle, pin_anchor: tuple[float, float],
                            *, tol: float = 0.1) -> bool:
    """True if the wire has an endpoint at ``pin_anchor``. Used to
    filter out legitimate wire-to-pin terminations from the
    wire-over-pin-text SOFT check."""
    import math
    endpoints = _wire_endpoints(wire)
    if endpoints is None:
        return False
    a, b = endpoints
    return (
        math.hypot(a[0] - pin_anchor[0], a[1] - pin_anchor[1]) < tol
        or math.hypot(b[0] - pin_anchor[0], b[1] - pin_anchor[1]) < tol
    )


#: SR-2840: a pin NAME box runs from the pin tip into the body and is padded half a
#: font height (0.635 mm) on every side, so it overhangs its own tip into empty
#: paper. A wire that ENDS on that tip overlaps the overhang by 0.635 x 0.1 mm2 and
#: was charged a ``wire_over_pin_text`` for meeting the pin it connects to. The
#: exemption written for exactly that compared the wire's end with the name
#: obstacle's ``anchor`` — the CENTRE of the box — so it only fired for a wire
#: ending in the middle of the word. It now also asks the pin's own tip
#: (``…/pin/<i>`` pairs with ``…/pintip/<i>`` in every pool builder).
#:
#: Two handles, and they are not the same thing:
#:
#: * ``score_pool(own_pin_tip_ends_clear_of_name=True)`` (and the same kwarg on
#:   ``score_schematic``) is the READER LENS the decision on SR-2840 adopted
#:   (2026-11-24, "lens-only"). Only the surfaces that READ a finished sheet pass
#:   it — ``invariants.shipped_lex`` / ``score_schematic_lex``, the corpus
#:   floors (``READER_LENS_KWARGS``). Both default OFF, so every scorer
#:   call inside emission (``ship_lethal_guard``, ``ship_guard``,
#:   ``glue._ship_frame_lex_cost``, ``registry_frames``, ``label_justify_guard``,
#:   the refine passes, ``IncrementalScorer``) is the pre-SR-2840 ruler and what
#:   ships is byte-identical. It reports; it never re-ranks.
#: * this module switch turns the rule on in EVERY frame, emission included. It
#:   stays OFF and is only the A/B handle. The census on main 299ba0f3: all 248
#:   ``wire_over_pin_text`` on the 101 recorded goldens are this phantom (45
#:   floors fall, none rises, when the goldens are only RE-SCORED). But every
#:   in-pipeline accept gate reads this same pair rule, so ON in every frame is
#:   not a pure scorer change: 34 fixed-combo emits move, 29 of 94 swept picks
#:   move and 6 of those ship a LETHAL/HARD the recorded golden does not have.
OWN_PIN_TIP_ENDS_CLEAR_OF_NAME = False


def _wire_terminates_at_own_pin(wire: Obstacle, pin_text: Obstacle, pool,
                                *, tol: float = 0.1, own_tip: bool = False) -> bool:
    """True when ``wire`` legitimately meets the pin ``pin_text`` names, so their
    overlap is the connection and not a wire over a word.

    Two ways: the legacy test (an endpoint on the name box's centre), and SR-2840's —
    an endpoint on the pin's own TIP with the rest of the wire not running inward
    over the name. "Inward" is tip -> box centre; a wire that reaches the tip from
    INSIDE the body lies on the word and stays charged. A zero-length wire ON the
    tip (the in-memory frame keeps the point wires that bond stacked pins; the
    serializer collapses them) is the same connection.

    The tip test runs when the caller asks for it (``own_tip`` — the reader lens,
    ``score_pool(own_pin_tip_ends_clear_of_name=True)``) or when the module switch
    is on (every frame; OFF)."""
    if _wire_terminates_at_pin(wire, pin_text.anchor, tol=tol):
        return True
    if not (own_tip or OWN_PIN_TIP_ENDS_CLEAR_OF_NAME):
        return False
    head, sep, idx = pin_text.uuid.rpartition("/pin/")
    tip_ob = pool.get(f"{head}/pintip/{idx}") if sep else None
    if tip_ob is None:
        return False
    tx, ty = tip_ob.anchor
    endpoints = _wire_endpoints(wire)
    if endpoints is None:
        x0, y0, x1, y1 = wire.bbox
        return (x1 - x0 < 0.2 and y1 - y0 < 0.2
                and abs((x0 + x1) / 2.0 - tx) < tol and abs((y0 + y1) / 2.0 - ty) < tol)
    ix, iy = pin_text.anchor[0] - tx, pin_text.anchor[1] - ty
    for end, other in (endpoints, endpoints[::-1]):
        if abs(end[0] - tx) < tol and abs(end[1] - ty) < tol:
            return (other[0] - tx) * ix + (other[1] - ty) * iy <= tol
    return False
