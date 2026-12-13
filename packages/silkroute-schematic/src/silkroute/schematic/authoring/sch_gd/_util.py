"""Shared leaf utilities for the sch_gd pipeline (Phase 2 decomposition).

Tiny, dependency-light helpers used by the detectors / levers / scoring /
selection modules and the glue core. Extracted VERBATIM from ``glue.py`` so the
emitted output is byte-identical — these are pure relocations, no logic change.

Zero ``glue`` dependencies (the one-directional import rule): everything here
imports only from the production ``sch`` / ``pcb_writer`` layer or the stdlib,
so detectors / levers can import these without a cycle back through glue.
"""

from __future__ import annotations

from typing import Optional

from silkroute.core.authoring.pcb.spec_model import PartSpec
from silkroute.parts.authoring.pcb.footprint_registry import default_symbol_for
from silkroute.parts.authoring.sch.symbol_catalog import SymbolCatalog

from ..sch.bbox_touch import overlap_area
from ..sch.multi_unit_instances import real_ref_of
from ..sch.power_symbols import power_symbol_for

_XY = tuple[float, float]
_BBox = tuple[float, float, float, float]

# KiCad schematic connection grid; positions must land on it (ERC endpoint_off_grid).
_GRID_MM = 1.27


def _snap_grid(v: float) -> float:
    return round(v / _GRID_MM) * _GRID_MM


# --- helpers ----------------------------------------------------------------

def _lib_id(part: PartSpec) -> str:
    return part.symbol or default_symbol_for(part.ref, part.footprint)


def _emitted_pads(part: PartSpec, catalog) -> list[str]:
    """Pads KiCad actually RENDERS for ``part`` — its primary unit plus any
    ``extra_units`` (an op-amp's shared V± supply unit).

    For a single-unit part this is every pad (``pin_numbers(lib)``) — byte-
    identical with the pre-multi-unit callers. For a multi-unit part it EXCLUDES
    the unused sibling units (a dual op-amp's gate B 5/6/7), whose library-local
    pin coords coincide with the emitted gate's — so the no-connect / keepout
    passes don't drop phantom markers on top of real gate-A pins.
    """
    lib_id = _lib_id(part)
    units = (int(getattr(part, "unit", 1) or 1), *(int(u) for u in
             getattr(part, "extra_units", ()) or ()))
    if len(units) == 1:
        # Single emitted unit: pin_numbers(lib, unit) == all pads for a true
        # single-unit symbol; for a multi-unit part with no extra_units it would
        # (correctly) narrow to that unit. Keep the all-pads view for u==1 to stay
        # byte-identical with every existing single-unit caller — EXCEPT a SR-229
        # placement alias (SR-1038): ``U1#u1`` renders unit 1's pins only, and the
        # all-pads view minted a phantom no-connect on every sibling unit's
        # (congruent) pin coord around the unit-1 body.
        if units[0] == 1:
            if real_ref_of(part, catalog) is not None:
                return catalog.pin_numbers(lib_id, 1)
            return catalog.pin_numbers(lib_id)
        return catalog.pin_numbers(lib_id, units[0])
    seen: list[str] = []
    for u in units:
        for p in catalog.pin_numbers(lib_id, u):
            if p not in seen:
                seen.append(p)
    return seen


def _assign_extra_units(parts: dict, circuit, catalog) -> None:
    """Populate ``PartSpec.extra_units`` from the netlist (in place).

    A multi-unit symbol (dual op-amp) renders only its declared ``unit`` unless
    told otherwise, so the pins of any OTHER unit a net references (the shared V±
    supply unit on pins 4/8) would silently not render → ERC ``pin_not_connected``.
    For each part whose symbol declares >1 unit, collect the units its referenced
    pins fall in and record the ones beyond the primary as ``extra_units`` — so
    ``emit_part_symbol`` draws a coincident ``(symbol (unit N))`` for each. Unused
    sibling gates (a referenced pin never lands there) stay un-emitted. No-op (and
    byte-identical) for every single-unit part.
    """
    import dataclasses as _dc
    # pads referenced per ref, from the nets
    refd: dict[str, set[str]] = {}
    for net in getattr(circuit, "nets", []) or []:
        for node in getattr(net, "nodes", []) or []:
            try:
                ref, pad = node[0], str(node[1])
            except (TypeError, IndexError):
                continue
            refd.setdefault(ref, set()).add(pad)
    for ref, part in list(parts.items()):
        lib_id = _lib_id(part)
        try:
            catalog.ensure(lib_id)
            all_units = {catalog.pin_unit(lib_id, p)
                         for p in catalog.pin_numbers(lib_id)}
        except Exception:
            continue
        if len({u for u in all_units if u}) <= 1:
            continue   # genuine single-unit symbol
        primary = int(getattr(part, "unit", 1) or 1)
        used = set()
        for pad in refd.get(ref, ()):  # which units the design actually wires
            try:
                u = catalog.pin_unit(lib_id, pad)
            except Exception:
                continue
            if u and u != primary:
                used.add(int(u))
        if used:
            parts[ref] = _dc.replace(part, extra_units=tuple(sorted(used)))


def _catalog_for(circuit, extra_lib_symbols: dict) -> SymbolCatalog:
    catalog = SymbolCatalog(preloaded=extra_lib_symbols or {})
    for part in circuit.parts:
        catalog.ensure(_lib_id(part))
    has_power = False
    for net in circuit.nets:
        lib = power_symbol_for(net.name)
        if lib:
            catalog.ensure(lib)
            has_power = True
    if has_power:
        # ERC's power_pin_not_driven needs a PWR_FLAG (power_out) on each rail.
        catalog.ensure("power:PWR_FLAG")
    return catalog


#: SR-985 rung 1 — leader-walk parameters. One wire grid per step keeps every
#: candidate anchor on the KiCad grid (pin tips are grid-snapped); the walk is
#: capped so a pathological bbox/outward combination degrades to "no move"
#: (the label stays at the pin, exactly the pre-lever output) rather than
#: marching a leader across the sheet.
_LEADER_STEP_MM = 1.27
_LEADER_CLEAR_MM = 1.27
_LEADER_MAX_STEPS = 16


def plain_label_bbox(
    net: str, at: _XY, rotation: float, justify: str, hex_nets=(),
) -> _BBox:
    """Scorer-faithful bbox of a net-label glyph — the SAME geometry the
    obstacle-pool parser feeds the production scorer (mirrors serialize.py's
    ``_label_glyph_bbox``, callable before a ``LabelGlyph`` exists).

    SR-1293: ``hex_nets`` (``Geometry.hex_label_nets``) are the nets this emit
    will promote to ``global_label``/``hierarchical_label``, which KiCad draws
    with a hex chevron and so genuinely WIDER. This used to pass
    ``arrow_length_mm=0.0`` unconditionally, sizing a promoted label as plain.
    Empty ⇒ unchanged.
    """
    from ..sch.label_geometry import (
        LABEL_CONNECTION_PAD_MM,
        bboxes_for_label_rotations,
        label_glyph_metrics,
    )
    arrow, lateral = label_glyph_metrics(net, hex_nets)
    table = bboxes_for_label_rotations(
        net, (at[0], at[1]), font_size_mm=1.27, arrow_length_mm=arrow,
        lateral_mm=lateral, connection_pad_mm=LABEL_CONNECTION_PAD_MM,
        justify=justify or "left")
    return table.get(int(rotation) % 360, table[0])


# SR-2400: the shared, touch-tolerant overlap (this module used to define its own
# strict copy, twice).
_bbox_overlap_area = overlap_area


def seg_point_dist(a: _XY, b: _XY, p: _XY) -> float:
    """Distance from point ``p`` to the closed segment ``a``→``b``."""
    ax, ay = a
    bx, by = b
    px, py = p
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    if L2 <= 1e-12:
        return ((px - ax) ** 2 + (py - ay) ** 2) ** 0.5
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / L2))
    cx, cy = ax + t * dx, ay + t * dy
    return ((px - cx) ** 2 + (py - cy) ** 2) ** 0.5


def segments_touch(a1: _XY, a2: _XY, b1: _XY, b2: _XY, *,
                   tol: float = 0.1) -> bool:
    """True when the two axis-aligned segments cross, T-touch, or run
    collinearly within ``tol`` — KiCad bonds a vertex landing anywhere on
    another wire, and a perpendicular crossing is a lethal-crossing defect
    either way, so the caller treats ANY touch as disqualifying."""
    # Cheap reject: inflated bounding boxes must overlap.
    if (max(a1[0], a2[0]) + tol < min(b1[0], b2[0])
            or max(b1[0], b2[0]) + tol < min(a1[0], a2[0])
            or max(a1[1], a2[1]) + tol < min(b1[1], b2[1])
            or max(b1[1], b2[1]) + tol < min(a1[1], a2[1])):
        return False
    # Any endpoint within tol of the other segment ⇒ touch/T/collinear-overlap.
    if (seg_point_dist(a1, a2, b1) <= tol or seg_point_dist(a1, a2, b2) <= tol
            or seg_point_dist(b1, b2, a1) <= tol
            or seg_point_dist(b1, b2, a2) <= tol):
        return True
    # Proper crossing (both segments axis-aligned in every emitted case, but
    # the orientation test is general): opposite-side straddle on both.
    def _cross(o, p, q):
        return (p[0] - o[0]) * (q[1] - o[1]) - (p[1] - o[1]) * (q[0] - o[0])
    d1 = _cross(a1, a2, b1)
    d2 = _cross(a1, a2, b2)
    d3 = _cross(b1, b2, a1)
    d4 = _cross(b1, b2, a2)
    return ((d1 > 0) != (d2 > 0)) and ((d3 > 0) != (d4 > 0))


def exterior_label_anchor(
    xy: _XY, outward: _XY, body_bbox: _BBox,
    glyph_bbox,
    accept=None,
) -> _XY | None:
    """SR-985 rung 1: exit anchor for a pin label whose GLYPH would overlap its
    own body outline (interior-pin symbols: DB9s, transistor circles, valves —
    and edge-anchored pins whose text box straddles the outline).

    Such a label is the ``structural_pin_label`` demotion class, or a
    ``label_inside_body`` HARD when SR-984 revokes the demotion. Instead of
    demoting or sliding after the fact, walk OUT along the pin's outward axis
    in grid steps until the scorer-faithful glyph box (``glyph_bbox(anchor)``,
    see :func:`plain_label_bbox`) clears the body; the caller draws a leader
    wire pin→anchor so the label stays electrically pin-attached (the scorer's
    single-stub effective anchor). Returns ``None`` when the glyph is already
    clear (no move — the dominant, byte-identical case) or when the walk can't
    clear within the cap (the label stays at the pin, exactly the pre-lever
    output).
    """
    if _bbox_overlap_area(glyph_bbox(xy), body_bbox) <= 1e-3:
        return None
    ox, oy = outward
    if abs(ox) < 1e-6 and abs(oy) < 1e-6:
        return None
    ax, ay = xy
    for _ in range(_LEADER_MAX_STEPS):
        ax += ox * _LEADER_STEP_MM
        ay += oy * _LEADER_STEP_MM
        cand = (round(ax / _LEADER_STEP_MM) * _LEADER_STEP_MM,
                round(ay / _LEADER_STEP_MM) * _LEADER_STEP_MM)
        gb = glyph_bbox(cand)
        inflated = (body_bbox[0] - _LEADER_CLEAR_MM / 2.0,
                    body_bbox[1] - _LEADER_CLEAR_MM / 2.0,
                    body_bbox[2] + _LEADER_CLEAR_MM / 2.0,
                    body_bbox[3] + _LEADER_CLEAR_MM / 2.0)
        # Body-clear AND ``accept`` (the caller's landing-zone check: foreign
        # pins, existing wires, existing label glyphs) — a vetoed spot keeps
        # the walk stepping; a clean anchor a grid further out beats declining
        # the whole move (measured on pic_programmer: the first body-clear
        # spot often sits on a neighbour pin's text band).
        if (_bbox_overlap_area(gb, inflated) <= 1e-3
                and (accept is None or accept(cand, gb))):
            return cand
    return None


def anchor_inside_foreign_body(
    anchor: _XY, own_ref: str, ref_bboxes: dict[str, _BBox],
) -> bool:
    """True when ``anchor`` falls strictly inside ANY other part's body bbox —
    the caller then declines the leader move (a label pushed INTO a foreign
    body would trade the structural cosmetic for the SR-954 burial class)."""
    for ref, (bx0, by0, bx1, by1) in ref_bboxes.items():
        if ref == own_ref:
            continue
        if bx0 < anchor[0] < bx1 and by0 < anchor[1] < by1:
            return True
    return False


def _half_extent(bbox: _BBox) -> tuple[float, float]:
    return ((bbox[2] - bbox[0]) / 2.0, (bbox[3] - bbox[1]) / 2.0)


def _net_refs(net) -> list[str]:
    return [n[0] for n in net.nodes]


def _is_unconnected_pseudo_net(net) -> bool:
    """True for a single-pin net named by KiCad's ``unconnected-(...)``
    convention — a genuinely-unconnected pad, which the extractor preserves from
    a source board (e.g. ``unconnected-(J1-Pad10)``). These must render as an
    explicit no_connect, never a label (a label + its slide stub can short the
    pin onto a foreign net — issue SR-196). A leading sheet-path ``/`` is
    tolerated. Named single-pin interface nets (test points, edge pins) do NOT
    match and stay labels."""
    if len(net.nodes) != 1:
        return False
    name = (net.name or "").lstrip("/")
    return name.startswith("unconnected-(")


def _segs_cross(p1: _XY, p2: _XY, p3: _XY, p4: _XY) -> bool:
    """True if segments p1-p2 and p3-p4 properly cross. Strict orientation signs
    so a mere shared endpoint (a ccw of 0) is NOT a crossing — the flag stub may
    start at the power node without that counting against it."""
    def ccw(a, b, c):
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
    d1, d2 = ccw(p3, p4, p1), ccw(p3, p4, p2)
    d3, d4 = ccw(p1, p2, p3), ccw(p1, p2, p4)
    return ((d1 > 0) != (d2 > 0)) and ((d3 > 0) != (d4 > 0))


def _segs_overlap_collinear(p1: _XY, p2: _XY, q1: _XY, q2: _XY) -> bool:
    """True if two axis-aligned segments are collinear and overlap on more than a
    point (the flag stub running ON TOP of an existing wire/stub — what
    ``_segs_cross`` misses because collinear orientations are all 0)."""
    if abs(p1[1] - p2[1]) < 1e-6 and abs(q1[1] - q2[1]) < 1e-6 and abs(p1[1] - q1[1]) < 1e-3:
        lo = max(min(p1[0], p2[0]), min(q1[0], q2[0]))
        hi = min(max(p1[0], p2[0]), max(q1[0], q2[0]))
        return hi - lo > 1e-3
    if abs(p1[0] - p2[0]) < 1e-6 and abs(q1[0] - q2[0]) < 1e-6 and abs(p1[0] - q1[0]) < 1e-3:
        lo = max(min(p1[1], p2[1]), min(q1[1], q2[1]))
        hi = min(max(p1[1], p2[1]), max(q1[1], q2[1]))
        return hi - lo > 1e-3
    return False


def _near_pt(a: _XY, b: _XY, tol: float = 0.05) -> bool:
    return abs(a[0] - b[0]) < tol and abs(a[1] - b[1]) < tol


def _on_seg(p: _XY, a: _XY, b: _XY, tol: float = 0.05) -> bool:
    """True if point p lies on segment a-b (within tol)."""
    if not (min(a[0], b[0]) - tol <= p[0] <= max(a[0], b[0]) + tol
            and min(a[1], b[1]) - tol <= p[1] <= max(a[1], b[1]) + tol):
        return False
    length = ((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** 0.5 or 1e-9
    dist = abs((b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])) / length
    return dist <= tol


def _bbox_interior_hit(seg, bb, inset=0.3):
    """True if segment ``seg`` (a, b) passes through the INTERIOR of bbox ``bb``
    (shrunk by ``inset`` so a wire merely touching/riding the edge — a pin tip on
    the body edge — doesn't count). Orthogonal-segment AABB overlap."""
    (ax, ay), (bx, by) = seg
    x0, y0, x1, y1 = bb[0] + inset, bb[1] + inset, bb[2] - inset, bb[3] - inset
    if x0 >= x1 or y0 >= y1:
        return False
    lo_x, hi_x = (ax, bx) if ax <= bx else (bx, ax)
    lo_y, hi_y = (ay, by) if ay <= by else (by, ay)
    return lo_x < x1 and hi_x > x0 and lo_y < y1 and hi_y > y0


def _pad_on_net(circuit, ref, pad) -> Optional[str]:
    """The net name carrying (ref, pad), or None."""
    for net in circuit.nets:
        for (r, p) in net.nodes:
            if r == ref and str(p) == str(pad):
                return net.name
    return None


# Two-pin passive classes, keyed by ref prefix. The symbol sets each recognizer
# already carries are the PREFERRED signal; this is the fallback for the specs
# that have no symbol at all.
_TWO_PIN_SYMS: dict[str, frozenset[str]] = {
    "R": frozenset({"Device:R", "Device:R_Small", "Device:R_US"}),
    "C": frozenset({"Device:C", "Device:C_Small", "Device:C_Polarized"}),
    "L": frozenset({"Device:L", "Device:L_Small",
                    "Device:L_Core_Ferrite", "Device:L_Core_Iron"}),
    "D": frozenset({"Device:D", "Device:D_Small",
                    "Device:D_Schottky", "Device:D_Schottky_Small"}),
}


def two_pin_class(ref: str, symbol: Optional[str], pin_count: int) -> Optional[str]:
    """Class a 2-pin passive as ``"R"`` / ``"C"`` / ``"L"`` / ``"D"``, else ``None``.

    Prefers the spec's ``symbol`` when it carries one and falls back to the ref
    prefix when it does not — which is the only thing that works on the
    vendor-extracted (``board``-dialect) fixtures, where every part is
    ``{ref, value, footprint}`` and ``PartSpec.symbol`` is ``None`` (SR-407).

    ``pin_count != 2`` is always ``None``. That guard is load-bearing, not
    decoration: ``default_symbol_for`` catch-alls **any** unrecognised ref prefix
    to ``Device:R`` (``pcb_writer.py:1092``), so on this corpus ``U1`` on an
    ``LT3045_DFN10`` / ``LT8640_UDCF`` / ``LT8640S_LQFN`` footprint resolves to
    ``Device:R``. The pin count is what keeps a 10-pin regulator from classing as
    a resistor. Never reintroduce a caller that skips it.

    Extracted from the byte-identical copies in ``bootstrap_cap.py`` and
    ``fb_divider.py`` (SR-407 reason 2 — two is a pattern, four is a migration).
    """
    if pin_count != 2:
        return None
    sym = (symbol or "").strip()
    if sym:
        for cls, syms in _TWO_PIN_SYMS.items():
            if sym in syms:
                return cls
        return None            # a symbol IS present and names something else
    prefix = ref[:1].upper() if ref else ""
    return prefix if prefix in _TWO_PIN_SYMS else None


def is_two_pin(ref: str, symbol: Optional[str], pin_count: int, cls: str) -> bool:
    """``two_pin_class(...) == cls`` — the predicate form the recognizers want."""
    return two_pin_class(ref, symbol, pin_count) == cls


# ---------------------------------------------------------------------------
# "Who owns this net?" — the shared discriminator (SR-407 step 3)
# ---------------------------------------------------------------------------
#
# This concept was open-coded FIVE times across the motif library, in two
# mutually inconsistent polarities and with two different pin-count thresholds:
#
#   bias_string.py:109,129     net IS a rail and has ZERO >=3-pin members   >=3
#   fb_divider.py:162,187      net is NOT a rail (IC-on-net check removed)  >=3
#   bootstrap_cap.py:165       net has EXACTLY ONE >=3-pin member           >=3
#   t_filter / rc_lowpass /    highest-pin-count non-2-pin-passive member
#     lc_output_filter           = "the consumer"                        best_pc=1
#   lc_output_filter.py:209    any member with >= _REG_PIN_MIN pins
#                                = "the owning regulator"                    >=4
#
# The two *questions* are genuinely different — "which IC consumes this net?"
# vs "is this net someone's driven output?" — so these helpers unify only the
# first, mechanical half. The polarity question stays with each recognizer,
# because bias_string and fb_divider are deliberate reciprocals of each other.
#
# ⚠ MEASURED THRESHOLD DISCREPANCY, NOT FIXED HERE. `_REG_PIN_MIN = 4` has a
# real blind spot: a 3-pin SOT-23 LDO is a regulator. On this corpus `ams1117`'s
# U1 and `dual_ldo_power_tree`'s U1/U2 are exactly that, and `lc_output_filter`'s
# guard (c) cannot see them. Lowering it to 3 is NOT a free change — at >=3 the
# three-terminal TRANSISTORS (`Q*` on tps59124, esp_prog, tigard, and every
# mosfet_* fixture) start counting as "ICs" too, which is the exact confusion
# `_is_transistor_ref` exists to prevent. Unifying the constant therefore needs a
# measured pass over the full 33-fixture floor set, not a one-line edit. The
# threshold stays an explicit per-caller argument here so the disagreement is
# visible at every call site instead of buried in three private closures.


def dominant_consumer(nodes, pin_count: dict, *, exclude=(),
                      is_passive=None) -> Optional[tuple[str, str]]:
    """The highest-pin-count non-passive member of a net: ``(ref, pad)`` or ``None``.

    ``nodes`` is that net's ``[(ref, pad), ...]``. ``exclude`` are the motif's own
    members. ``is_passive(ref)`` skips a member the caller has already classified
    as a two-pin passive.

    Extracted VERBATIM from the three identical ``consumer_on`` / ``best_pc``
    closures in ``t_filter``, ``rc_lowpass`` and ``lc_output_filter``. Two details
    are load-bearing and deliberately preserved:

    * the seed is ``best_pc = 1`` with a strict ``>``, so a 2-pin member that the
      caller does NOT classify as a passive (an unclassified part on a
      symbol-less spec) still counts as a consumer;
    * ties keep the FIRST maximum in ``nodes`` order, so the result depends on
      net-node ordering exactly as before. ``spec_canon`` makes that order
      deterministic; do not "improve" it to a sorted scan.
    """
    best: Optional[tuple[str, str]] = None
    best_pc = 1
    for ref, pad in nodes:
        if ref in exclude:
            continue
        if is_passive is not None and is_passive(ref):
            continue
        pc = pin_count.get(ref, 0)
        if pc > best_pc:
            best_pc, best = pc, (ref, pad)
    return best


def net_ics(nodes, pin_count: dict, parts_by_ref: dict, *,
            min_pins: int = 3, unique: bool = True) -> list[str]:
    """Multi-pin parts sitting on a net — the "is there an IC here?" probe.

    ``unique=True`` (the default) returns each ref once, sorted — the form
    ``fb_divider`` / ``bootstrap_cap`` / ``compensation_network`` use for their
    "exactly one regulator on this net" guard.

    ``unique=False`` returns one entry per PIN, in node order. ``bias_string``
    needs this: it counts memberships, so an IC with two pins on the same net
    contributes two entries and its ``len(jics) != 1`` tap check rejects it.
    Collapsing that to a set would silently change which ladders it accepts.

    ``min_pins`` is explicit rather than a module constant — see the threshold
    note above; 3 and 4 are both in use and both have a defensible reading.
    """
    if unique:
        refs = {r for r, _p in nodes}
        return [r for r in sorted(refs)
                if pin_count.get(r, 0) >= min_pins and r in parts_by_ref]
    return [r for r, _p in nodes
            if pin_count.get(r, 0) >= min_pins and r in parts_by_ref]


def _is_transistor_ref(ref, parts) -> bool:
    """A 3-terminal active device (FET/BJT): ref Q*, or its value/lib names a
    transistor. Used to exclude a gate-drive from the FB-divider motif (#6/#7)."""
    if ref.startswith("Q"):
        return True
    p = parts.get(ref)
    v = ((getattr(p, "value", "") or "") + " " + _lib_id(p)).lower() if p else ""
    return any(k in v for k in ("mosfet", "fet", "transistor", "npn", "pnp", "bjt"))


# Ground-reference net detection (moved VERBATIM from opamp_inverting for SR-106
# — the single-rail retrofit needs it in opamp_buffer, which opamp_inverting
# imports FROM, so the shared leaf is the only cycle-free home). A blank-named
# output / a bias net is NOT ground; only these power-ground spellings count.
_GND_NAMES = {"GND", "GNDA", "AGND", "DGND", "GNDD", "VSS", "VSSA", "GNDPWR",
              "GNDREF", "0", "EARTH"}


def _is_ground(name: Optional[str]) -> bool:
    if not name:
        return False
    u = name.strip().upper()
    return u in _GND_NAMES or u.startswith("GND")
