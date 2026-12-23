"""Scope D — boundary port labels for external-interface nets.

The corpus review (2026-06-08) flagged two defects on the opamp fixture:

  1. ``OUT`` — the amplifier's output, a connection point to ANOTHER system —
     was DROPPED entirely. It is a 2-pin net (``U1.1 → Rf.2``) so the wire-vs-
     label classifier drew it as a plain wire and emitted no label, so a reviewer
     can't tell it's the output port.
  2. ``V_IN`` / ``PINV`` (single-pin interface nets) were labeled AT the IC pin,
     crowded into the pin numbers (``structural_pin_label`` / ``label_over_pin_text``).

Gold draws every external-interface net (``OUT``, ``V_IN``, ``PINV``, ``V+``,
``V-``) as a net label at the cluster BOUNDARY, justified OUTWARD so it reads as
a port: ``OUT`` exits to the right (``justify left``, rot 0); the left-edge
inputs enter from the left (``justify right``, rot 180).

This module is the deterministic core of that fix. It is a LAST-ACTOR pass over
the finished geometry (run after routing / power / label-slide), so it cannot
cascade into routing. It is wired behind a default-OFF lever (``port_labels``)
and auto-selected only where it strictly improves the serialized score — the
rest of the corpus stays byte-identical.

The port trigger is deterministic and tied to the REAL external-interface set,
not "any label":

  - a net is a PORT iff it is non-power AND it is an external interface —
    operationally, a non-power net with at most two pins of which exactly one is
    on a "main" IC (a part with >= ``MAIN_PIN_THRESHOLD`` pins) on a SIGNAL pin,
    OR a single-pin net (the ``isolated_pin_label`` set).
  - an internal multi-part junction (fanout >= 3, e.g. the opamp's NINV feedback
    node) is NOT a port — it has no boundary, it ties three parts together.

Direction (input vs output) comes from the IC pin's electrical type when the
symbol declares one (``output`` → output port); a generic connector symbol
declares every pin ``passive``, so we fall back to GEOMETRY — the pin's outward
axis already separates left-edge inputs from a right-edge output, which is what
the gold convention encodes anyway.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from typing import Callable, Optional

from ..ir import Geometry, LabelGlyph, WireSeg
from .wire_tail import repose_on_stub

_XY = tuple[float, float]

# A part with at least this many pins is a "main" IC/connector — the anchor a
# port net exits FROM. Two-pin passives (R/C/L) are series/terminal elements.
MAIN_PIN_THRESHOLD = 3

# Stub length from the boundary wire endpoint to the port label anchor (one
# 1.27 mm connection-grid step past the cluster edge so the label clears the
# part's pin column / body and reads as leaving the block).
_GRID_MM = 1.27
_PORT_STUB_MM = 2.0 * _GRID_MM  # 2.54 mm, matches the gold port standoff


# Slide outward in 1.27 mm steps until the port label clears foreign bodies, up
# to this many steps (covers a small cluster's worst-case body span).
_MAX_SLIDE_STEPS = 10


def _snap(v: float) -> float:
    return round(v / _GRID_MM) * _GRID_MM


def _writes_same(a: _XY, b: _XY) -> bool:
    """True when ``a`` and ``b`` print identically at the serializer's ``%.4f``
    (the same test as ``serialize_grid._emits_as_point``; kept local because
    layer1 does not import the serializer)."""
    return (f"{a[0]:.4f}", f"{a[1]:.4f}") == (f"{b[0]:.4f}", f"{b[1]:.4f}")


def _port_label_bbox(net: str, anchor: _XY, rotation: int, justify: str,
                     hex_nets=()) -> tuple:
    """Scorer-faithful render footprint of a port label at ``anchor`` (the SAME
    geometry ``obstacle_pool_parser`` registers, so a body-clear placement here
    clears in the scored file).

    SR-1293: ``hex_nets`` (``Geometry.hex_label_nets``) are the nets promoted to
    ``global_label``/``hierarchical_label``, which carry a hex chevron. Without
    it a promoted port label was sized as plain and its real width landed on the
    neighbour. Empty ⇒ unchanged.
    """
    from ...sch.label_geometry import (
        LABEL_CONNECTION_PAD_MM,
        bboxes_for_label_rotations,
        label_glyph_metrics,
    )
    arrow, lateral = label_glyph_metrics(net, hex_nets)
    table = bboxes_for_label_rotations(
        net, anchor, font_size_mm=1.27, arrow_length_mm=arrow,
        lateral_mm=lateral,
        connection_pad_mm=LABEL_CONNECTION_PAD_MM, justify=justify)
    return table.get(int(rotation) % 360, table[0])


def _overlaps_any_body(bb: tuple, bodies: list[tuple], own_ref_bb: Optional[tuple]) -> bool:
    """True if ``bb`` overlaps any body EXCEPT the port's own owning IC body
    (a label may sit just off its own IC edge)."""
    for ob in bodies:
        if own_ref_bb is not None and ob is own_ref_bb:
            continue
        if not (bb[2] <= ob[0] or bb[0] >= ob[2]
                or bb[3] <= ob[1] or bb[1] >= ob[3]):
            return True
    return False


def _foreign_pin_text_zone(
    pin_tips: dict, exclude: set, half_mm: float = 1.6,
) -> list[tuple]:
    """Small bboxes around every pin tip NOT in ``exclude`` — a proxy for the
    pin-number/name text the scorer flags as ``label_over_pin_text``. Keeping the
    port label off these clears the at-pin crowding (the structural_pin_label /
    label_over_pin_text defects the de-crowd targets)."""
    zones = []
    for key, xy in pin_tips.items():
        if key in exclude:
            continue
        zones.append((xy[0] - half_mm, xy[1] - half_mm, xy[0] + half_mm, xy[1] + half_mm))
    return zones


def pin_text_zones_by_pad(parts, catalog) -> dict:
    """REAL pin-name text bboxes keyed by ``(ref, pad)`` — sch_writer's
    ``_pin_text_obstacles_by_part`` formula (pin tip → inward for pin_length +
    lead gap + text width, clamped at the body's far edge, half-text-height
    lateral margin), keyed per-pad so a port can exempt its OWN exit pin.

    Why not the ±1.6 mm tip proxy: long generic pin names ('Pin_1' ≈ 4.5 mm of
    text) extend far past it, so a slide could clear the proxy yet land the
    label on text the scorer flags — the opamp ``OUT`` label's +1 SOFT graze
    that made the guard DE-SELECT the whole port_labels lever under canonical
    input order (3 ports dropped for 1 graze, 2026-06-12). Real boxes make the
    slide's keep-out match the scorer's geometry, so 'fully clear' means
    scorer-clear."""
    from ...sch.geometry import body_world_bbox, pin_outward_unit, pin_world_position
    from ...sch.text_layout import CHAR_WIDTH_RATIO
    from .._util import _lib_id

    FONT_MM = 1.27
    HALF_H = FONT_MM / 2.0
    LEAD_GAP_MM = 0.5
    out: dict = {}
    for ref in sorted(parts):
        part = parts[ref]
        lib_id = _lib_id(part)
        try:
            pads = catalog.pin_numbers(lib_id)
        except Exception:
            continue
        try:
            body_bb = body_world_bbox(part, lib_id, catalog)
        except Exception:
            body_bb = None
        for pad in pads:
            try:
                wx, wy = pin_world_position(part, pad, catalog)
                ox, oy = pin_outward_unit(part, pad, catalog)
            except Exception:
                continue
            try:
                pin_name = catalog.pin_name(lib_id, pad)
            except Exception:
                pin_name = None
            if not pin_name or pin_name == "~":
                continue
            try:
                pin_length = catalog._pins[lib_id][pad].get("length", 0.0)
            except Exception:
                pin_length = 0.0
            text_w = len(pin_name) * FONT_MM * CHAR_WIDTH_RATIO
            ix, iy = -ox, -oy
            ex = wx + ix * (pin_length + LEAD_GAP_MM + text_w)
            ey = wy + iy * (pin_length + LEAD_GAP_MM + text_w)
            if body_bb is not None:
                bx0, by0, bx1, by1 = body_bb
                if ix > 0.5:
                    ex = min(ex, bx1)
                elif ix < -0.5:
                    ex = max(ex, bx0)
                if iy > 0.5:
                    ey = min(ey, by1)
                elif iy < -0.5:
                    ey = max(ey, by0)
            x0, x1 = sorted([wx, ex])
            y0, y1 = sorted([wy, ey])
            out[(ref, str(pad))] = (x0 - HALF_H, y0 - HALF_H,
                                    x1 + HALF_H, y1 + HALF_H)
    return out


def annotation_zones_by_ref(parts, catalog) -> dict:
    """NOMINAL Reference/Value text bboxes keyed by ``ref`` — the SR-1025 helper.

    ``pin_text_zones_by_pad`` above gives the slide real pin-name boxes so
    "fully clear" means scorer-clear. Part ANNOTATIONS had no such helper, so
    the port-label slide was blind to them: on ``bq25622_charger`` a relocated
    label parks where C3's Reference/Value need to go,
    ``resolve_annotation_collisions`` runs out of room (its 16-iteration
    warning) and C3's Reference lands on its own Value.

    Why this is computable at PLACEMENT time even though the shipped boxes are
    derived at SERIALIZE time: ``property_offsets`` places annotations from the
    body bbox + rotation ALONE. That is the same information the placer already
    has, so the DEFAULT anchor is knowable here. The serialize-time occupancy
    pass (``serialize._occupancy_annotation_overrides``) only MOVES a part's
    annotations when the default collides with a glyph obstacle — so these boxes
    are where annotations land unless something else displaces them, which is
    exactly the "reserve the nominal zone" semantics the slide needs.

    ⚠ Nominal, not contractual. A part whose annotations get overridden at
    serialize time will not occupy this box. Treating it as a graze zone (as the
    slide does with pin text) is therefore conservative in the right direction:
    it can cost a slide position that would have been fine, never accept one
    that buries a caption.
    """
    from ...sch.text_layout import annotation_text_bbox, property_offsets
    from .._util import _lib_id

    FONT_MM = 1.27
    out: dict = {}
    for ref in sorted(parts):
        part = parts[ref]
        lib_id = _lib_id(part)
        # ⚠ LIBRARY-LOCAL bbox, not `body_world_bbox`. `property_offsets` does
        # the Y-flip and rotation itself and returns an offset FROM the part
        # origin; handing it a world bbox yields offsets ~the part's own
        # coordinate off (C3's Reference landed at y=-5 instead of y~140).
        # `serialize.py` calls it the same way.
        try:
            body_bb = catalog.body_bbox(lib_id)
        except Exception:
            continue
        if body_bb is None:
            continue
        rot = float(getattr(part, "rotation_deg", 0) or 0)
        try:
            (r_off, r_just), (v_off, v_just) = property_offsets(rot, body_bb)
        except Exception:
            continue
        at = getattr(part, "at_mm", None)
        if not at:
            continue
        boxes = []
        for (ox, oy), just, text in ((r_off, r_just, ref),
                                     (v_off, v_just, str(getattr(part, "value", "") or ""))):
            if not text:
                continue
            try:
                boxes.append(annotation_text_bbox(
                    text, (at[0] + ox, at[1] + oy),
                    font_size_mm=FONT_MM, justify=just))
            except Exception:
                continue
        if boxes:
            out[ref] = tuple(boxes)
    return out


def _stub_crosses_body(a: _XY, b: _XY, bodies: list[tuple],
                       own_ref_bb: Optional[tuple]) -> bool:
    """True if the straight stub ``a→b`` cuts any foreign body interior (the
    port stub would draw a wire_through_body HARD). Own-IC body exempt — the stub
    starts at the IC's own pin."""
    from ...sch.geometry import segment_crosses_bbox
    for ob in bodies:
        if own_ref_bb is not None and ob is own_ref_bb:
            continue
        if segment_crosses_bbox(a, b, ob, margin=0.01):
            return True
    return False


def _slide_clear_anchor(
    start: _XY, outward: _XY, net: str, rotation: int, justify: str,
    bodies: list[tuple], own_ref_bb: Optional[tuple],
    pin_zones: Optional[list[tuple]] = None, min_step: int = 0,
    placed_label_bboxes: Optional[list[tuple]] = None,
    foreign_contact: Optional[Callable[[_XY, _XY], bool]] = None,
    hex_nets=(),                       # SR-1293: Geometry.hex_label_nets
) -> Optional[_XY]:
    """Slide ``start`` outward in grid steps until the label footprint clears
    every foreign body AND foreign pin-text zone AND the stub from ``start`` to
    the anchor doesn't cut a body, returning the first clear anchor.

    A body blocking the outward path is a HARD wall: once a stub WOULD cross a
    body, sliding further only makes the stub longer through that body, so we
    stop and return the last position whose stub was body-clear (``min_step``
    standoff at minimum). ``min_step`` forces at least that many stubs of standoff
    (single-pin ports always leave the pin column).

    ``foreign_contact(start, anchor) -> bool`` is the cross-net-wire keep-out
    (FINDINGS bug 1): a True result means this anchor OR the stub to it lands on
    the interior/corner of a DIFFERENT net's wire (the ``V-`` anchor on the
    ``NINV`` bus). Such a position is HARD-rejected — never returned, never kept as
    ``last_clear`` — so the caller falls back to the next ranked boundary/axis
    candidate (``_wire_port_candidates``). Returns ``None`` when no slide position
    clears foreign wires, signalling the caller to try the next candidate."""
    pin_zones = pin_zones or []
    placed_label_bboxes = placed_label_bboxes or []
    # Best fallback = a position whose stub AND label both clear bodies (pin-text
    # may still graze) AND clears foreign-net wires. ``start`` itself is the at-pin
    # label (own-IC body exempt); accept it as the seed only if it isn't a
    # foreign-wire contact AND its label footprint doesn't bury a FOREIGN body.
    # SR-954: the seed used to skip the body check entirely, so a wire-port axis
    # that walks straight into a neighbouring part (bus_with_third_consumer:
    # D2_T/D3_T's leftward axis into R3/R4) returned the seed as ``last_clear``
    # and printed the port label ON the resistor body. Rejecting it (-> None)
    # sends the caller to the next ranked boundary/axis candidate — the same
    # perpendicular escape D0_T/D1_T take.
    seed_ok = not (foreign_contact is not None and foreign_contact(start, start))
    if seed_ok and _overlaps_any_body(
            _port_label_bbox(net, start, rotation, justify, hex_nets),
            bodies, own_ref_bb):
        seed_ok = False
    last_clear: Optional[_XY] = start if seed_ok else None
    for k in range(0, _MAX_SLIDE_STEPS + 1):
        # k=0 stays at the pin; k>=1 starts one full stub out, then +1 grid/step.
        step = 0.0 if k == 0 else _PORT_STUB_MM + _GRID_MM * (k - 1)
        anchor = (_snap(start[0] + outward[0] * step),
                  _snap(start[1] + outward[1] * step))
        # SR-2104: k=0 is "stay at the pin". ``_snap(pin)`` lands one ULP off an
        # on-grid raw pin (132.07999999999998 vs 132.08), so the caller's
        # ``anchor != boundary`` held and a stub was drawn whose two ends WRITE
        # identically — a zero-length wire every scoring frame scored. When the
        # snap does not move the pin in the written precision, keep the pin.
        if k == 0 and _writes_same(anchor, start):
            anchor = (start[0], start[1])
        # If the stub to here would cut a foreign body, stop — going further only
        # lengthens the body cut. Return the best clear position found so far.
        if k > 0 and _stub_crosses_body(start, anchor, bodies, own_ref_bb):
            break
        if k < min_step:
            continue
        bb = _port_label_bbox(net, anchor, rotation, justify, hex_nets)
        if _overlaps_any_body(bb, bodies, own_ref_bb):
            continue  # label buried in a foreign body — never a candidate
        # An already-placed PORT label is a hard obstacle: two port labels on the
        # same row read as one merged net name (inter_net_label_overlap). Never
        # accept an anchor that overlaps one.
        if any(not (bb[2] <= pz[0] or bb[0] >= pz[2]
                    or bb[3] <= pz[1] or bb[1] >= pz[3])
               for pz in placed_label_bboxes):
            continue
        # Cross-net wire keep-out: a stub/anchor on a FOREIGN net's wire interior
        # is an ERC-clean short — reject it (and never keep it as last_clear).
        if foreign_contact is not None and foreign_contact(start, anchor):
            continue
        last_clear = anchor  # stub + label body-clear + foreign-wire-clear
        if not any(not (bb[2] <= z[0] or bb[0] >= z[2]
                        or bb[3] <= z[1] or bb[1] >= z[3])
                   for z in pin_zones):
            return anchor  # fully clear (body + pin text + other ports + wires)
    return last_clear


def _justify_rotation_for_outward(outward: _XY) -> tuple[str, int]:
    """``(justify, rotation_deg)`` for a horizontal port label whose text grows
    along ``+outward``. Gold never rotates a net label vertical, so a vertical
    pin's port snaps to the horizontal side matching its X (a top/bottom port
    still reads left/right): a left-exiting port is ``justify right`` at rot 180,
    a right-exiting port is ``justify left`` at rot 0."""
    ox, _oy = outward
    if ox < 0:
        return ("right", 180)
    return ("left", 0)


@dataclass
class _PortNet:
    name: str
    # The pin the port exits from: the IC signal pin, or (single-pin net) the
    # lone pin. ``ic_pin`` is its world coord; ``outward`` its exit axis.
    ic_ref: str
    ic_pad: str
    ic_pin: _XY
    outward: _XY
    elec_type: str          # IC pin electrical type ("output"/"input"/"passive"/…)
    is_single_pin: bool     # the isolated_pin_label set (already label-rendered)


def detect_port_nets(
    circuit,
    parts: dict,
    catalog,
    *,
    pin_xy: Callable[[str, str], Optional[_XY]],
    pin_outward: Callable[[str, str], _XY],
    pin_count: dict[str, int],
    power_symbol_for: Callable[[str], object],
    pin_type: Callable[[str, str], str],
    internal_nets: Optional[set] = None,
) -> list[_PortNet]:
    """Deterministic external-interface (port) net set. See module docstring.

    A net qualifies when it is non-power AND either:
      - it is single-pin (the ``isolated_pin_label`` set), or
      - it has <= 2 pins with EXACTLY ONE pin on a main IC (>= ``MAIN_PIN_THRESHOLD``
        pins) — a signal entering/leaving the IC through at most a series passive.
    A fanout-3+ net (an internal multi-part junction) is excluded: it has no
    single boundary and ties parts together internally.

    ``internal_nets`` (optional) names nets that are INTERNAL to a coupled IC pair
    (driver -> series-R -> receiver, both ICs in one merged cluster — see
    ``_coupled_pair_internal_nets``). Those read as 2-pin one-IC-pin nets but are
    NOT boundary ports: the pair is wired directly with no label, so they are
    excluded here (Scope D x E specificity — kickoff #3).
    """
    internal = internal_nets or set()
    ports: list[_PortNet] = []
    for net in circuit.nets:
        if power_symbol_for(net.name):
            continue
        if net.name in internal:
            continue
        nodes = list(net.nodes)
        if len(nodes) == 0:
            continue
        ic_nodes = [(r, pad) for r, pad in nodes
                    if pin_count.get(r, 0) >= MAIN_PIN_THRESHOLD]
        if len(nodes) == 1:
            # Single-pin interface net (V_IN, PINV). Exit pin is its lone pin.
            r, pad = nodes[0]
            xy = pin_xy(r, pad)
            if xy is None:
                continue
            ports.append(_PortNet(
                name=net.name, ic_ref=r, ic_pad=pad, ic_pin=xy,
                outward=pin_outward(r, pad), elec_type=pin_type(parts[r].symbol, pad)
                if r in parts else "passive", is_single_pin=True))
            continue
        if len(nodes) <= 2 and len(ic_nodes) == 1:
            # IC-bridge net through at most one series passive (OUT, V+, V-).
            r, pad = ic_nodes[0]
            xy = pin_xy(r, pad)
            if xy is None:
                continue
            ports.append(_PortNet(
                name=net.name, ic_ref=r, ic_pad=pad, ic_pin=xy,
                outward=pin_outward(r, pad),
                elec_type=pin_type(parts[r].symbol, pad) if r in parts else "passive",
                is_single_pin=False))
    return ports


def _wire_endpoints_for_net(geometry: Geometry, net_name: str) -> list[_XY]:
    pts: list[_XY] = []
    for w in geometry.wires:
        if w.net == net_name:
            pts.append(w.a)
            pts.append(w.b)
    return pts


def _wire_port_candidates(
    port: _PortNet, geometry: Geometry, ic_body_center: _XY,
) -> list[tuple[_XY, _XY]]:
    """Ranked ``(boundary_pt, exit_outward)`` candidates for a wire-rendered port
    (OUT/V+/V-). The boundary is a wire endpoint that exits the cluster; we rank
    by distance from the IC and, for the best endpoint, offer BOTH its primary
    exit axis and the perpendicular axis so a colliding primary placement can fall
    back to the other side without burying the label in the cluster."""
    pts = _wire_endpoints_for_net(geometry, port.name)
    if not pts:
        return []
    # Dedup endpoints (snap to grid key) and sort farthest-from-IC first.
    seen: set = set()
    uniq: list[_XY] = []
    for p in pts:
        k = (round(p[0], 3), round(p[1], 3))
        if k not in seen:
            seen.add(k)
            uniq.append(p)
    uniq.sort(key=lambda p: -((p[0] - ic_body_center[0]) ** 2
                              + (p[1] - ic_body_center[1]) ** 2))

    cands: list[tuple[_XY, _XY]] = []
    for boundary in uniq:
        dx = boundary[0] - ic_body_center[0]
        dy = boundary[1] - ic_body_center[1]
        ax = (1.0 if dx >= 0 else -1.0, 0.0)
        ay = (0.0, 1.0 if dy >= 0 else -1.0)
        # Primary = the dominant exit axis; secondary = the perpendicular one
        # (lets V- exit UP/DOWN when its leftward row is taken by PINV).
        if abs(dx) >= abs(dy):
            cands.append((boundary, ax))
            cands.append((boundary, ay))
        else:
            cands.append((boundary, ay))
            cands.append((boundary, ax))
    return cands


def place_port_labels(
    geometry: Geometry,
    ports: list[_PortNet],
    *,
    ref_bboxes: dict,
    existing_label_nets: set[str],
    pin_tips: Optional[dict] = None,
    pin_net: Optional[dict] = None,
    pin_text_zones: Optional[dict] = None,
    annotation_zones: dict | None = None,   # SR-1025, OPT-IN
    live_tips: Collection[_XY] = (),        # #546: every netted pin's live tip
) -> int:
    """Emit / relocate a boundary port label for each external-interface net.

    - SINGLE-PIN ports already have an at-pin label (the classifier's
      ``single_pin_label``). We RELOCATE its anchor outward to the cluster edge
      along the pin's outward axis (with a same-net stub so it stays bonded), and
      set its justify so it reads as an inbound port.
    - WIRE-rendered ports (the DROPPED case — OUT/V+/V-) get a NEW label at the
      boundary wire endpoint, with a short outward stub.

    ``live_tips`` lets a re-posed single-pin label take back the longer stub an earlier
    slide drew for it (``wire_tail``); without them that wire is left as it was.

    Returns the number of port labels placed/relocated. Mutates ``geometry``
    (labels + stub wires)."""
    placed = 0
    bodies = list(ref_bboxes.values())
    pin_tips = pin_tips or {}
    # Cross-net wire keep-out (FINDINGS bug 1): resolve every routed wire to its
    # spec net so a port stub/anchor can be rejected when it lands on the interior
    # of a DIFFERENT net's wire (the V- anchor on the NINV bus). Built once over the
    # finished geometry; deterministic (stable wire order, no id()-hashing).
    from .foreign_wire import (
        WireNetResolver,
        point_is_foreign_wire_contact,
        segment_is_foreign_wire_contact,
    )
    _resolver = WireNetResolver(geometry, pin_net=pin_net or {}, pin_tips=pin_tips)
    _wires_snapshot = list(geometry.wires)
    # SR-1293: nets this emit promotes to global/hier labels are drawn with a hex
    # chevron and must be SIZED with one here, or the slide clears a footprint
    # narrower than the ink that actually lands. Empty ⇒ unchanged.
    _hex = getattr(geometry, "hex_label_nets", frozenset())

    def _foreign_contact_for(net_name: str):
        def _f(stub_start: _XY, anchor: _XY) -> bool:
            if point_is_foreign_wire_contact(
                    anchor, net_name, _resolver, _wires_snapshot):
                return True
            if anchor != stub_start and segment_is_foreign_wire_contact(
                    stub_start, anchor, net_name, _resolver, _wires_snapshot):
                return True
            return False
        return _f

    # IC body centers for the wire-port boundary pick.
    by_ref_center: dict[str, _XY] = {}
    for r, bb in ref_bboxes.items():
        by_ref_center[r] = ((bb[0] + bb[2]) / 2.0, (bb[1] + bb[3]) / 2.0)

    # Index single-pin labels by net so we can relocate them in place.
    label_by_net: dict[str, LabelGlyph] = {}
    for lab in geometry.labels:
        label_by_net.setdefault(lab.net, lab)

    # Two port labels on the same row read as one merged net name
    # (inter_net_label_overlap). Track each placed port label's footprint so
    # later ports steer clear. Single-pin ports are the most constrained (often
    # body-blocked, so stuck at their pin) — place them FIRST so the freer
    # wire-ports route around them. Stable order within a tier (spec net order).
    placed_label_bboxes: list[tuple] = []
    ordered = ([p for p in ports if p.is_single_pin]
               + [p for p in ports if not p.is_single_pin])

    for port in ordered:
        own_bb = ref_bboxes.get(port.ic_ref)
        # Foreign pin-text zones: every pin EXCEPT this port's own exit pin (the
        # label connects there). Keeps the port label off neighbouring pin
        # numbers (the structural_pin_label / label_over_pin_text crowding).
        # ``pin_text_zones`` (the REAL per-pad text bboxes, see
        # ``pin_text_zones_by_pad``) makes the keep-out match the scorer; the
        # tip proxy is the legacy fallback for callers without a catalog.
        if pin_text_zones is not None:
            pin_zones = [bb for key, bb in sorted(pin_text_zones.items())
                         if key != (port.ic_ref, str(port.ic_pad))]
        else:
            pin_zones = _foreign_pin_text_zone(
                pin_tips, exclude={(port.ic_ref, port.ic_pad)})
        # SR-1025: part ANNOTATION zones join the graze set. The slide's obstacle
        # set was bodies + pin text + placed ports + foreign wires — never
        # Reference/Value — so a relocated label could park exactly where a
        # neighbour's captions need to go, leaving
        # ``resolve_annotation_collisions`` no room (bq25622_charger: C3's
        # Reference ends up on its own Value).
        #
        # ⚠ These boxes are NOMINAL. Measured on 4 fixtures, the serialize-time
        # occupancy pass overrides 14 of 25 parts' annotations, so the nominal
        # box is the shipped box for only ~44 % of parts. Reserving it is a bet
        # that fewer slide intrusions means fewer overrides needed; that bet is
        # what the lever exists to measure, which is why it ships OFF.
        if annotation_zones:
            own = {port.ic_ref}
            for ref, boxes in sorted(annotation_zones.items()):
                if ref in own:
                    continue
                pin_zones = pin_zones + list(boxes)
        if port.is_single_pin:
            lab = label_by_net.get(port.name)
            if lab is None:
                continue  # nothing to relocate (shouldn't happen)
            justify, rot = _justify_rotation_for_outward(port.outward)
            # Slide the anchor outward off the pin to the cluster edge — at least
            # one stub of standoff (clear the pin column), and far enough that the
            # label footprint clears every foreign body + pin-text zone. A same-net
            # stub from the pin to the chosen anchor keeps connectivity / ERC.
            anchor = _slide_clear_anchor(
                tuple(port.ic_pin), port.outward, port.name, rot, justify,
                bodies, own_bb, pin_zones=pin_zones, min_step=1,
                placed_label_bboxes=placed_label_bboxes,
                foreign_contact=_foreign_contact_for(port.name), hex_nets=_hex)
            if anchor is None:
                # No foreign-wire-clear relocation; leave the at-pin label in place
                # (already ERC-connected) rather than draw a stub onto a foreign
                # net's wire. The pin keeps its original label.
                continue
            repose_on_stub(geometry, lab, port.ic_pin, anchor, live_tips)     # #546
            lab.rotation = float(rot)
            lab.justify = justify
            lab.is_port = True
            placed_label_bboxes.append(_port_label_bbox(port.name, anchor, rot, justify, _hex))
            placed += 1
            continue

        # Wire-rendered port: was DROPPED. Add a boundary label. Try each ranked
        # boundary/axis candidate and keep the FIRST whose label fully clears
        # bodies + pin text + already-placed ports; fall back to the best
        # body/port-clear position otherwise (never a buried or merged label).
        if port.name in existing_label_nets:
            continue
        center = by_ref_center.get(port.ic_ref, port.ic_pin)
        best: Optional[tuple[_XY, _XY, str, int]] = None  # (boundary, anchor, justify, rot)
        _fc = _foreign_contact_for(port.name)
        for boundary, outward in _wire_port_candidates(port, geometry, center):
            justify, rot = _justify_rotation_for_outward(outward)
            anchor = _slide_clear_anchor(
                boundary, outward, port.name, rot, justify, bodies, own_bb,
                pin_zones=pin_zones, placed_label_bboxes=placed_label_bboxes,
                foreign_contact=_fc, hex_nets=_hex)
            if anchor is None:
                continue  # this boundary/axis can't clear foreign wires — try next
            bb = _port_label_bbox(port.name, anchor, rot, justify, _hex)
            collides_port = any(
                not (bb[2] <= pz[0] or bb[0] >= pz[2]
                     or bb[3] <= pz[1] or bb[1] >= pz[3])
                for pz in placed_label_bboxes)
            grazes_pin = any(
                not (bb[2] <= z[0] or bb[0] >= z[2]
                     or bb[3] <= z[1] or bb[1] >= z[3])
                for z in pin_zones)
            if not collides_port and not grazes_pin:
                best = (boundary, anchor, justify, rot)
                break
            # Keep the first port-clear (even if it grazes pin text) as fallback.
            if best is None and not collides_port:
                best = (boundary, anchor, justify, rot)
        if best is None:
            continue
        boundary, anchor, justify, rot = best
        if anchor != boundary:
            geometry.wires.append(WireSeg(a=boundary, b=anchor, net=port.name))
        lab = LabelGlyph(at=anchor, net=port.name, rotation=float(rot),
                         justify=justify, is_port=True)
        geometry.labels.append(lab)
        existing_label_nets.add(port.name)
        placed_label_bboxes.append(_port_label_bbox(port.name, anchor, rot, justify, _hex))
        placed += 1
    return placed
