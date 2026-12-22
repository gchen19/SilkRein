"""Framing the sheet: paper choice and centring, power-glyph / label bboxes, subsystem boxes and
their title strips.

Split out of :mod:`serialize` (SR-1825); re-exported there.
"""
from __future__ import annotations

from typing import Optional

from silkroute.core.authoring.pcb.spec_model import layout_group_of

from ..sch.boundary_score import SHEET_DIMS_MM
from ..sch.emit import compute_subsystem_bboxes
from .ir import Geometry, LabelGlyph, PowerSym, WireSeg
from .serialize_grid import (
    _GRID_MM,
)

# --- page-centering (opt-in on serialize(); default-ON for serialize_to_file) ---
# Full landscape page dims (mm) keyed by KiCad paper name. Used to center the
# emitted content on the sheet — the run_on_spec placer lays parts out from a
# fixed origin, leaving the left ~third of the page empty and pushing the
# bottom-right cluster into the title block. Centering is a RIGID translation,
# so every boundary_score metric (overlaps, crossings, pin-text) is invariant —
# the lex tuple is unchanged; only the absolute frame placement moves.
_PAGE_DIMS = SHEET_DIMS_MM  # canonical table lives in the scorer (SR-279) so the
# emitter and the off-sheet detector can never disagree about page sizes.
_PAGE_MARGIN_MM = 15.0          # matches A4_LANDSCAPE_USABLE origin (sheet.py)
_TITLE_BLOCK_W_MM = 110.0       # mirrors sch/cluster_placer.py
_TITLE_BLOCK_H_MM = 40.0


def _xlate(p: tuple[float, float], dx: float, dy: float) -> tuple[float, float]:
    return (p[0] + dx, p[1] + dy)


def _translate_geometry(geometry: Geometry, parts: dict, dx: float, dy: float):
    """Return rigid-translated COPIES of (geometry, parts); never mutate inputs.

    Every coordinate-bearing field shifts by (dx, dy); pin-outward unit vectors
    do NOT (they're directions). Connectivity is preserved because pins, wires,
    labels, power stubs and flags all move together."""
    g = Geometry(sheet=geometry.sheet)
    g.part_poses = {r: (_xlate(xy, dx, dy), rot)
                    for r, (xy, rot) in geometry.part_poses.items()}
    g.wires = [WireSeg(_xlate(w.a, dx, dy), _xlate(w.b, dx, dy), w.net)
               for w in geometry.wires]
    g.labels = [LabelGlyph(_xlate(lb.at, dx, dy), lb.net, lb.rotation,
                           justify=getattr(lb, "justify", ""),
                           is_port=getattr(lb, "is_port", False),
                           # SR-845: provenance must survive the page-centring
                           # rebuild, or a mover downstream of it sees None.
                           owner=getattr(lb, "owner", None),
                           raised=getattr(lb, "raised", False))
                for lb in geometry.labels]
    g.power_symbols = [
        PowerSym(
            at=_xlate(ps.at, dx, dy), net=ps.net, rotation=ps.rotation,
            outward=ps.outward,
            sym_at=None if ps.sym_at is None else _xlate(ps.sym_at, dx, dy),
            stub=[_xlate(p, dx, dy) for p in ps.stub],
            flag_at=None if ps.flag_at is None else _xlate(ps.flag_at, dx, dy),
            flag_stub=[_xlate(p, dx, dy) for p in ps.flag_stub],
            lib=getattr(ps, "lib", None),   # preserve explicit glyph (e.g. PWR_FLAG)
        )
        for ps in geometry.power_symbols
    ]
    g.no_connects = [_xlate(p, dx, dy) for p in geometry.no_connects]
    if getattr(geometry, "buses", None):                       # SR-3146
        from .bus_run import translate_buses
        g.buses = translate_buses(geometry.buses, dx, dy)
    # annotation_hints are OFFSETS from each part's at_mm — translation-invariant
    # (the part moves with them), so carry them verbatim.
    g.annotation_hints = dict(getattr(geometry, "annotation_hints", {}) or {})
    g.reserved_rooms = tuple(getattr(geometry, "reserved_rooms", ()) or ())
    g.framed_rooms = tuple(getattr(geometry, "framed_rooms", ()) or ())
    g.motif_nets = frozenset(getattr(geometry, "motif_nets", ()) or ())   # SR-3431
    # SR-192 S0: lever-carried flag survives the page-centering copy.
    g.own_stub_pierce_guard = bool(getattr(geometry, "own_stub_pierce_guard", False))
    # SR-126: same for the standalone pierce-clear switch — the actor runs on the
    # POST-translate frame, so it must survive this copy or it would silently
    # no-op on the centered emit (the only frame that ships).
    g.pierce_clear = bool(getattr(geometry, "pierce_clear", False))
    from dataclasses import replace as _dc_replace
    new_parts = {r: _dc_replace(p, at_mm=_xlate(p.at_mm, dx, dy))
                 for r, p in parts.items()}
    return g, new_parts


def _content_bbox(geometry, parts, catalog, driven_power_nets):
    """Full rendered extent (bodies, pins, labels, power, wires, AND the
    subsystem boxes) via the in-memory pool — the same geometry KiCad draws."""
    from ..sch.obstacle_pool import Kind
    from ..sch.obstacle_pool_from_geometry import build_pool_from_geometry
    pool = build_pool_from_geometry(geometry, parts, catalog,
                                    driven_power_nets=driven_power_nets)
    xs: list[float] = []
    ys: list[float] = []
    for kind in Kind:
        for ob in pool.iter_kind(kind):
            x0, y0, x1, y1 = ob.bbox
            xs += [x0, x1]
            ys += [y0, y1]
    # Belt-and-suspenders: the subsystem boxes are the outermost glyph; union
    # them directly in case the pool's region registration ever changes.
    try:
        # lift_strips=False: the centering extents run on PRE-relocate geometry
        # (the crossing-stub/joint-relocate passes haven't moved anything yet),
        # so a stub that later relocates away can phantom-fire the SR-431 title
        # lift here and shift the whole sheet's translation — measured on
        # lmr33630 as a serialize-cascade that shipped a GND-over-Value HARD.
        # The lift belongs to the EMISSION boxes only (computed post-relocate,
        # the same geometry the scorer sees); centering tolerates the box top
        # being up to one strip taller than estimated.
        for _name, bb in _expanded_subsystem_boxes(
                parts, catalog, geometry, lift_strips=False).items():
            xs += [bb[0], bb[2]]
            ys += [bb[1], bb[3]]
    except Exception:
        pass
    if getattr(geometry, "buses", None):                       # SR-3146
        from .bus_run import bus_extent
        for bb in bus_extent(geometry.buses):
            xs += [bb[0], bb[2]]
            ys += [bb[1], bb[3]]
    if not xs:
        return None
    return (min(xs), min(ys), max(xs), max(ys))


# A-series ladder for paper="auto": never below the A4 default, escalate only
# while the content (plus both margins) genuinely doesn't fit.
_AUTO_PAPER_LADDER = ("A4", "A3", "A2", "A1", "A0")


def _paper_for_content(content_wh: Optional[tuple[float, float]]) -> str:
    """Smallest ladder page whose usable area (page minus the margin on both
    sides) holds a content extent of ``(w, h)`` mm. ``None`` (empty sheet) and
    beyond-A0 both fall back to the ladder ends ("A4" / "A0")."""
    if content_wh is None:
        return _AUTO_PAPER_LADDER[0]
    cw, ch = content_wh
    for name in _AUTO_PAPER_LADDER:
        pw, ph = _PAGE_DIMS[name]
        if cw <= pw - 2 * _PAGE_MARGIN_MM and ch <= ph - 2 * _PAGE_MARGIN_MM:
            return name
    return _AUTO_PAPER_LADDER[-1]


def _center_translation(geometry, parts, catalog, paper, driven_power_nets):
    """Translation (dx, dy) that centers the content in the page's usable area
    while clearing the bottom-right title block. Grid-snapped so translated
    endpoints stay ERC-on-grid. Returns (0, 0) when already centered or empty."""
    bb = _content_bbox(geometry, parts, catalog, driven_power_nets)
    if bb is None:
        return 0.0, 0.0
    cx0, cy0, cx1, cy1 = bb
    cw, ch = cx1 - cx0, cy1 - cy0
    pw, ph = _PAGE_DIMS.get(paper, _PAGE_DIMS["A4"])
    m = _PAGE_MARGIN_MM
    ux0, uy0, ux1, uy1 = m, m, pw - m, ph - m
    # Center within the usable rect; if content exceeds it, pin to the margin.
    tx = ux0 + ((ux1 - ux0) - cw) / 2.0 if cw <= (ux1 - ux0) else ux0
    ty = uy0 + ((uy1 - uy0) - ch) / 2.0 if ch <= (uy1 - uy0) else uy0
    tx = max(ux0, min(tx, ux1 - cw)) if cw <= (ux1 - ux0) else tx
    ty = max(uy0, min(ty, uy1 - ch)) if ch <= (uy1 - uy0) else ty
    # Title-block keepout (bottom-right): nudge content UP, then LEFT, to clear.
    tb_x0, tb_y0 = pw - _TITLE_BLOCK_W_MM, ph - _TITLE_BLOCK_H_MM
    if (tx + cw) > tb_x0 and (ty + ch) > tb_y0:
        up = tb_y0 - ch
        if up >= uy0:
            ty = up
        else:
            left = tb_x0 - cw
            if left >= ux0:
                tx = left
    dx = round((tx - cx0) / _GRID_MM) * _GRID_MM
    dy = round((ty - cy0) / _GRID_MM) * _GRID_MM
    return dx, dy


class PinnedFrame(tuple):
    """#405: a ``(dx, dy)`` the sheet MUST be emitted in — the frame authored
    ``sch_at_mm`` pins fix. Unlike a lock's held frame it is never given up for a
    re-centre: a pin off the A4 page escalates the paper instead."""

    def __new__(cls, dx: float, dy: float):
        return super().__new__(cls, (float(dx), float(dy)))


def _paper_for_pinned(bb, frame) -> str:
    """Smallest ladder page whose usable area reaches the content's far corner
    once ``frame`` is applied (the near corner is wherever the pins put it)."""
    if bb is None:
        return _AUTO_PAPER_LADDER[0]
    x1, y1 = bb[2] + frame[0], bb[3] + frame[1]
    for name in _AUTO_PAPER_LADDER:
        pw, ph = _PAGE_DIMS[name]
        if x1 <= pw - _PAGE_MARGIN_MM and y1 <= ph - _PAGE_MARGIN_MM:
            return name
    return _AUTO_PAPER_LADDER[-1]


def _page_translation(geometry, parts, catalog, paper, driven_power_nets, center_on_page):
    """The emit translation for ``center_on_page``: ``True`` centres the content
    (:func:`_center_translation`); a ``(dx, dy)`` tuple HOLDS that frame.

    SR-2352: a lock-preserving rebuild passes the frame the previous build was
    emitted in. Centring afresh moves the whole sheet whenever a hand edit changes
    the content's extent, which lands the hand-moved part one grid step from where
    the user put it (opamp_inverter's Cvn: placed at x 163.83, re-emitted at
    162.56). The held frame is used only while it keeps the content inside the
    page's usable area and off the title block; otherwise the sheet is centred as
    before, because content off the page is worse than a re-centred one."""
    if center_on_page is True or not isinstance(center_on_page, tuple):
        return _center_translation(geometry, parts, catalog, paper, driven_power_nets)
    dx, dy = (float(v) for v in center_on_page)
    if isinstance(center_on_page, PinnedFrame):
        return dx, dy                         # #405: the pins fix the frame
    bb = _content_bbox(geometry, parts, catalog, driven_power_nets)
    if bb is None:
        return dx, dy
    x0, y0, x1, y1 = bb[0] + dx, bb[1] + dy, bb[2] + dx, bb[3] + dy
    pw, ph = _PAGE_DIMS.get(paper, _PAGE_DIMS["A4"])
    m = _PAGE_MARGIN_MM
    on_page = x0 >= m and y0 >= m and x1 <= pw - m and y1 <= ph - m
    on_title = x1 > pw - _TITLE_BLOCK_W_MM and y1 > ph - _TITLE_BLOCK_H_MM
    if on_page and not on_title:
        return dx, dy
    return _center_translation(geometry, parts, catalog, paper, driven_power_nets)


def _pwr_glyph_bbox(ps) -> tuple[float, float, float, float]:
    """Approximate bbox of a power symbol's glyph + Value text (matches the
    glue's keepout model): a 1.7 mm half-glyph at the symbol position, with the
    net-name text extending ~ (3 + 0.85·len) mm along the pin-outward axis."""
    g = 1.7
    sym = ps.sym_at if ps.sym_at is not None else ps.at
    tlen = 3.0 + len(ps.net) * 0.85
    tx, ty = ps.outward
    return (sym[0] - g + min(0.0, tx * tlen), sym[1] - g + min(0.0, ty * tlen),
            sym[0] + g + max(0.0, tx * tlen), sym[1] + g + max(0.0, ty * tlen))


def _flag_descends_from_above(prev: tuple, fa: tuple) -> bool:
    """True when a de-stacked PWR_FLAG's final stub leg reaches its anchor
    vertically FROM ABOVE (flag below the branch node). The flag glyph body
    extends ~3.04 mm UP from the anchor at rot 0, so that leg would run the
    body's full height — the wire_through_own_power_body HARD
    (crystal_load_caps GND). Such flags are emitted (and modeled) at rot 180
    instead: body hangs BELOW, the stub touches only the anchor edge."""
    return abs(prev[0] - fa[0]) < 1e-6 and prev[1] < fa[1]


def _flag_prev_point(ps) -> tuple:
    """The stub point feeding a de-stacked flag's anchor (the leg direction
    the rot-flip decision reads). Falls back to the symbol position when the
    stub is empty (serialize then draws sym→flag directly)."""
    stub = list(getattr(ps, "flag_stub", ()) or ())
    if len(stub) >= 2:
        return stub[-2]
    return ps.sym_at if ps.sym_at is not None else ps.at


def _wire_thin_bbox(w, pad: float = 0.3) -> tuple[float, float, float, float]:
    """Return a thin padded bbox for wire ``w``.

    Default ``pad=0.3`` provides a generous annotation-avoidance margin for
    the ``_annotation_overrides`` placer — wider than the scorer's 0.05 mm
    per-side wire thickness to give annotations breathing room from nearby
    wires at placement time.  The production scorer uses ``make_wire_obstacle``
    (0.05 mm per side) for DETECTION; this wider value is intentional for
    PLACEMENT to prevent annotations from landing so close to wires that they
    graze.  Callers that need scorer-faithful geometry can pass ``pad=0.05``.
    """
    x0, x1 = sorted((w.a[0], w.b[0]))
    y0, y1 = sorted((w.a[1], w.b[1]))
    return (x0 - pad, y0 - pad, x1 + pad, y1 + pad)


def _label_glyph_bbox(lab) -> tuple[float, float, float, float]:
    """Scorer-faithful bbox of a plain net-label glyph at its emitted rotation.

    Reuses ``bboxes_for_label_rotations`` — the SAME geometry the obstacle-pool
    parser feeds the production scorer — so the box we union here matches what
    ``label_over_annotation`` actually detects. Plain labels: no hex arrow,
    text-height lateral, one-grid connection pad on the wire side."""
    from ..sch.label_geometry import LABEL_CONNECTION_PAD_MM, bboxes_for_label_rotations

    rot = int(getattr(lab, "rotation", 0)) % 360
    # SR-192 S0 enrollment: model the glyph's TRUE justify — a right-justified
    # label's text extends −X from the anchor, so the title-strip union must
    # follow it. Between c35afd56 and the enrollment this was hardwired
    # "left" for default byte-safety (Scope-D PORT labels already carry
    # justify=right, and modeling them truthfully moves opamp_inverter's
    # 'amp' subsystem box −0.63 mm). That byte change is now part of the
    # SR-192 enrollment re-record set (deliberate, lex-checked).
    table = bboxes_for_label_rotations(
        lab.net, (lab.at[0], lab.at[1]),
        font_size_mm=1.27,
        arrow_length_mm=0.0,
        lateral_mm=None,
        connection_pad_mm=LABEL_CONNECTION_PAD_MM,
        justify=getattr(lab, "justify", "") or "left",
    )
    return table.get(rot, table[0])


def _pin_group_index(parts, catalog, sub_of: dict, boxed) -> dict:
    """``{pin-tip key: {group, …}}`` for every pin of a part in a BOXED group.

    SR-2014: a power glyph belongs to the part whose pin it is on. ``PowerSym.at``
    is that pin tip, so the owner is a lookup, not a distance. Only parts whose
    group actually carries a box are indexed — a glyph on any other part keeps
    the nearest-centre rule it always had (nothing else would grow a box for it).
    """
    from silkroute.parts.authoring.pcb.footprint_registry import default_symbol_for

    from ..sch.geometry import part_pin_tips

    index: dict = {}
    for r, p in parts.items():
        sub = sub_of.get(r)
        if not sub or sub not in boxed:
            continue
        try:
            lib = p.symbol or default_symbol_for(p.ref, p.footprint)
        except Exception:
            continue
        for _pad, (x, y) in part_pin_tips(p, lib, catalog):
            index.setdefault(_pin_key((x, y)), set()).add(sub)
    return index


def _pin_key(pt) -> tuple[int, int]:
    """A pin tip as an integer key (0.01 mm) — float-noise-proof equality."""
    return (round(pt[0] * 100.0), round(pt[1] * 100.0))


def _union_power_glyphs(geometry, pin_groups: dict, nearest_sub, union_into) -> None:
    """Union each power glyph into the box of the group that owns its pin."""
    for ps in geometry.power_symbols:
        sym = ps.sym_at if ps.sym_at is not None else ps.at
        # EXP-1: rotation-aware faithful bbox for rotated power glyphs.
        _rot = int(getattr(ps, "rotation", 0) or 0)
        if _rot == 0:
            gbb = _pwr_glyph_bbox(ps)  # baseline (unperturbed)
        else:
            from .occupancy import power_symbol_bbox as _psb
            gbb = _psb(ps.net, sym, rotation=_rot)
        # SR-2014: the pin's own group(s); several only when pins of different
        # groups share the point, and then the nearest of THOSE decides. None
        # (no boxed group's pin there) ⇒ nearest centre over every group.
        union_into(nearest_sub(sym, pin_groups.get(_pin_key(ps.at))), gbb)


def _expanded_subsystem_boxes(parts, catalog, geometry, *,
                              lift_strips: bool = True) -> dict:
    """Subsystem bboxes expanded to enclose their power symbols AND net labels.

    ``compute_subsystem_bboxes`` sizes a box from part BODIES only, so glyphs
    that stub up/out from top-row parts poke into the title strip at the box top
    → ``label/power_symbol over annotation`` HARDs:

    - power symbols (e.g. ``+3V3`` above a resistor) → ``power_symbol over
      annotation 'charger'``;
    - net labels bonded to a TOP-ROW pin whose glyph extends UP toward the title
      strip → ``label 'D1' over annotation 'dac'`` (EXP-2: signal_bus's 2
      title-clearance HARDs). A label's anchor is pinned to its connection point
      and orientation alone clears only a sliver, so the durable fix is to lift
      the title strip above the label glyph.

    Unioning each glyph's bbox into the box of its part lifts the title strip
    above BOTH classes. ONE geometry: power symbols (rotation-aware via EXP-1)
    and labels share the union mechanism; the label bbox is the scorer-faithful
    one (``_label_glyph_bbox``).

    WHOSE box (SR-2014). A power glyph goes to the group of the part whose PIN it
    is on (``PowerSym.at`` is that pin tip — ``_pin_group_index``). It used to go
    to the nearest part-body CENTRE, and a tall body's centre is far from its own
    edge: on ``rs485_node`` the GND glyph under a 71 mm MCU body was nearer a
    pull-up 26 mm below it than the MCU's centre 38 mm above, so the headers box
    grew 19 mm up to the MCU's foot, put its title strip on the MCU body, and the
    SR-820 lift then carried the box top 71 mm over it. Nearest-centre remains the
    rule for a glyph whose pin is on no boxed group's part, and for labels (a
    label's anchor is a wire point; ``wire_net_name`` mirrors that rule)."""
    from silkroute.parts.authoring.pcb.footprint_registry import default_symbol_for

    from ..sch.geometry import body_world_bbox

    boxes = dict(compute_subsystem_bboxes(parts, catalog))
    if not boxes:
        return boxes
    sub_of = {r: layout_group_of(p) for r, p in parts.items()}
    centers: list[tuple[tuple[float, float], str]] = []
    for r, p in parts.items():
        if not sub_of.get(r):
            continue
        try:
            b = body_world_bbox(p, p.symbol or default_symbol_for(p.ref, p.footprint), catalog)
        except Exception:
            continue
        centers.append((((b[0] + b[2]) / 2.0, (b[1] + b[3]) / 2.0), sub_of[r]))

    def _nearest_sub(pt, among=None) -> Optional[str]:
        best, bd = None, 1e18
        for (cxy, s) in centers:
            if among is not None and s not in among:
                continue
            d = (cxy[0] - pt[0]) ** 2 + (cxy[1] - pt[1]) ** 2
            if d < bd:
                bd, best = d, s
        return best

    def _union_into(sub, gbb) -> None:
        if sub not in boxes:
            return
        gx0, gy0, gx1, gy1 = gbb
        x0, y0, x1, y1 = boxes[sub]
        boxes[sub] = (min(x0, gx0), min(y0, gy0), max(x1, gx1), max(y1, gy1))

    _union_power_glyphs(geometry, _pin_group_index(parts, catalog, sub_of, boxes)
                        if geometry.power_symbols else {}, _nearest_sub, _union_into)
    # Lift the title strip above top-row net labels that bond UP toward it. Only
    # the label's wire-anchor matters for subsystem assignment (the glyph trails
    # away from it); union the full glyph bbox so the title clears the text too.
    for lab in geometry.labels:
        try:
            _union_into(_nearest_sub(lab.at), _label_glyph_bbox(lab))
        except Exception:
            continue
    # Lift the title strip above each part's REFERENCE annotation, which sits
    # ABOVE the body (default ``property_offsets``) and so pokes UP into the title
    # strip for a TOP-ROW part — the scorer-blind ``annotation_over_annotation``
    # cross (title 'dac' over '[Reference] R1', 'led' over 'D1', 'mcu_osc' over
    # 'U1'). The body+power+label union above doesn't reach it; union the refdes
    # bbox at its default anchor so the box top — and the title with it — lifts
    # clear. (Value sits BELOW the body, away from the top strip, so only the
    # reference needs lifting.) Same one-geometry mechanism as power/labels.
    from ..sch.text_layout import annotation_text_bbox, property_offsets
    for r, p in parts.items():
        sub = sub_of.get(r)
        if not sub:
            continue
        try:
            lib = p.symbol or default_symbol_for(p.ref, p.footprint)
            (roff, rj), _ = property_offsets(p.rotation_deg, catalog.body_bbox(lib))
            rdef = (p.at_mm[0] + roff[0], p.at_mm[1] + roff[1])
            _union_into(sub, annotation_text_bbox(p.ref, rdef, font_size_mm=1.27, justify=rj))
        except Exception:
            continue
    _enclose_bodies_the_border_cuts(boxes, parts, catalog, _union_into)
    if lift_strips:
        for ref, b in getattr(geometry, "framed_rooms", ()) or ():      # #557
            if ref in parts and sub_of.get(ref) in boxes:
                x, y = parts[ref].at_mm
                _union_into(sub_of[ref], (b[0] + x, b[1] + y, b[2] + x, b[3] + y))
        _lift_title_strips_clear_of_bodies(boxes, parts, catalog, _union_into)
        _lift_title_strips_clear_of_wires(boxes, geometry, _union_into)
        _enclose_bodies_the_border_cuts(boxes, parts, catalog, _union_into)
    return boxes


def _enclose_bodies_the_border_cuts(boxes: dict, parts, catalog, union_into) -> None:
    """SR-2599: grow each frame until its DRAWN border cuts no symbol body.

    A frame is sized from its group's parts plus the power glyphs, labels and
    refdes the passes above union into it, then drawn with
    ``SUBSYSTEM_BOX_MARGIN`` round it and ``SUBSYSTEM_TITLE_HEIGHT`` on top.
    Nothing in that sizing looks at the bodies of parts OUTSIDE the group, so a
    frame grown by a glyph can end half way across one. Reported on a 9-part
    nRF52832 build: the only boxed group was D1 + R4, every MCU rail glyph and
    pin label fell to it by the nearest-centre rule (no other group to be
    nearer to), and the left edge landed at x = 87.2 inside the MCU body
    (x 76.2 … 116.8). Four of the 101 emit goldens carried the same line
    (lt8640, mcu_decoupling_congestion, tps546c23, tps59124).

    A body (with its pin tips) the drawn border cuts is unioned into the box — the
    ``_lift_title_strips_clear_of_bodies`` reading of an unassigned part (drawn
    round, not cut) applied to all four edges — repeated until no edge cuts one
    (a grown edge can reach the next body). Narrowing the frame instead
    (letting unboxed parts' glyphs grow nothing) was measured and declined on
    SR-2599: it moved 19 goldens, cut 14 new bodies before this pass existed, and
    on the stm32 sibling fixture the smaller frame changed the selector's pick
    and shipped 3 more HARDs.

    The crossing test is the reporter's own (``frame_through_body.border_crossings``),
    so what this pass leaves is exactly what ``frame_through_body`` would price.
    A body of ANOTHER boxed group is skipped (SR-2014's rule): swallowing a
    neighbour would hide a placement collision ``cluster_bbox_overlap`` must see.
    """
    from silkroute.parts.authoring.pcb.footprint_registry import default_symbol_for

    from ..sch.emit import SUBSYSTEM_BOX_MARGIN as _M
    from ..sch.emit import SUBSYSTEM_TITLE_HEIGHT as _TH
    from ..sch.frame_through_body import border_crossings
    from ..sch.geometry import body_world_bbox, part_pin_tips

    owned = []
    for p in parts.values():
        lib = p.symbol or default_symbol_for(p.ref, p.footprint)
        try:
            b = body_world_bbox(p, lib, catalog)
        except Exception:
            continue
        # The pins too: a border that clears the body but runs across the pin
        # lines and their no-connect marks reads as the same cut.
        for _pad, (x, y) in part_pin_tips(p, lib, catalog):
            b = (min(b[0], x), min(b[1], y), max(b[2], x), max(b[3], y))
        owned.append((b, layout_group_of(p)))
    for sub in sorted(boxes):
        bodies = [b for b, g in owned if g == sub or g not in boxes]
        for _ in range(8):
            x0, y0, x1, y1 = boxes[sub]
            drawn = (x0 - _M, y0 - _M - _TH, x1 + _M, y1 + _M)
            cut = [b for b in bodies if border_crossings(drawn, b)]
            if not cut:
                break
            for b in cut:
                union_into(sub, b)


def _lift_title_strips_clear_of_bodies(boxes: dict, parts, catalog,
                                       union_into) -> None:
    """SR-820: lift each subsystem's title strip clear of part BODIES that cross it.

    ``compute_subsystem_bboxes`` only unions the parts that CARRY a
    ``subsystem`` (and skips single-part subsystems), while the rectangle it
    produces is DRAWN around the whole cluster. When a design's grouping leaves
    a part unassigned, that part's body is inside the drawn box but outside the
    geometry that sized it — and a TALL unassigned body then pokes out of the
    top, straight into the title strip: measured on ``adp5052``, where 11 of 34
    parts (including U1, the ADP5052 itself, a 124.5 mm ``Conn_01x49``
    placeholder) have ``subsystem is None``, so U1's body top sits 3.38 mm ABOVE
    the box top → ``annotation 'subsystem_0' overlaps body
    'Connector_Generic:Conn_01x49' (8.48 mm2)``, a standing corpus-floor HARD.

    Same one-geometry mechanism as ``_lift_title_strips_clear_of_wires``
    (TOP-ONLY union, clamped to the box's existing x-span — never widen toward
    the body) and the same two gates:

    * **actual strip intersection** — a sheet whose title strips are clear of
      every body keeps byte-identical boxes. Measured statically over the 100
      committed emit goldens: exactly ONE (``adp5052``) has a body in a strip.
    * **HARD-scale overlap only** — below the scorer's cosmetic threshold a lift
      is pure churn with cascade risk.

    NB this also subsumes the HORIZONTAL-wire case the wire pass deliberately
    declines (the lmr33630 lesson): on adp5052 the same box carries a 24.1 mm
    horizontal trunk lying in the strip, and lifting past the body top (which is
    ABOVE the trunk) carries the strip clear of it too. The wire pass's
    vertical-only scope is unchanged.

    Bodies are read at their DEFAULT (unrotated-property) world bbox via
    ``body_world_bbox`` — the same surface ``compute_subsystem_bboxes`` sizes
    from, so the lift is expressed in the box's own coordinate system.

    **Never over a FOREIGN body (SR-2014).** The lift exists for a body the box
    is drawn around but was not sized from — an unassigned part, or one whose
    group draws no box of its own. A body of ANOTHER boxed group in the strip
    is a neighbour, and lifting past its top carries this frame across it:
    measured on ``rs485_node`` (``repro_frame_lift_v2s``), the RS-485 frame
    was lifted over the Power block's LED, its strip landing on U3/U4's rail
    and the frame holding 8 Power-group parts. Such a body is skipped; the
    residual title-over-neighbour cross is a placement collision the scorer
    keeps seeing, rather than one hidden by swallowing the neighbour.
    """
    from silkroute.parts.authoring.pcb.footprint_registry import default_symbol_for

    from ..sch.boundary_score import DEFAULT_COSMETIC_AREA_THRESHOLD_MM2 as _HARD_MM2
    from ..sch.emit import SUBSYSTEM_BOX_MARGIN as _SB_M
    from ..sch.emit import SUBSYSTEM_TITLE_HEIGHT as _SB_TH
    from ..sch.geometry import body_world_bbox

    def _body_of(p):
        try:
            return body_world_bbox(
                p, p.symbol or default_symbol_for(p.ref, p.footprint), catalog)
        except Exception:
            return None

    owned = [(b, layout_group_of(p)) for p in parts.values()
             if (b := _body_of(p)) is not None]
    if not owned:
        return
    for _ in range(4):
        lifted = False
        for sub in sorted(boxes):
            # SR-2014: a body of another BOXED group is a neighbour, not content.
            bodies = [b for b, g in owned if g == sub or g not in boxes]
            x0, y0, x1, _y1 = boxes[sub]
            rx0, ry0, rx1 = x0 - _SB_M, y0 - _SB_M - _SB_TH, x1 + _SB_M
            sy0 = ry0 + _SB_TH / 2.0
            sy1 = sy0 + _SB_TH
            sx0 = rx0 + 1.27
            sx1 = max(rx1 - 1.27, sx0 + 20.0)   # emit floors title_w at 20 mm
            for bx0, by0, bx1, by1 in bodies:
                ox = min(bx1, sx1) - max(bx0, sx0)
                oy = min(by1, sy1) - max(by0, sy0)
                if ox <= 0.0 or oy <= 0.0 or ox * oy < _HARD_MM2:
                    continue
                if by0 - 1.0 < y0:
                    union_into(sub, (x0, by0 - 1.0, x1, y0))
                    x0, y0, x1, _y1 = boxes[sub]
                    lifted = True
        if not lifted:
            break


def _lift_title_strips_clear_of_wires(boxes: dict, geometry, union_into) -> None:
    """SR-431: lift each subsystem's title strip clear of WIRES that cross it.

    The oscillator canonical frame arcs its XTAL_OUT leg along the content top;
    the title text_box (``emit_subsystem_box``: full box width, anchored in the
    top strip) then straddles that arc's vertical drops → 2× "wire_segment
    overlaps annotation 'mcu_osc'" HARDs on crystal_damping_r. Same
    one-geometry mechanism as ``_expanded_subsystem_boxes``'s glyph/label/refdes
    unions, but GATED on an actual strip intersection so a sheet whose wires
    stay out of its title strips keeps byte-identical boxes. Fixpoint loop:
    lifting the box top moves the strip up, which can land it on a higher wire
    (the arc's horizontal run) — re-test until stable, bounded.

    Strip geometry mirrors ``emit_subsystem_box``: rect top
    ``ry0 = y0 - margin - title_height``; the title text_box spans
    ``(rx0+1.27 .. rx1-1.27, ry0+th/2 .. ry0+th/2+th)`` (its ``(at)`` is the
    top-left, height ``title_height``). The union pads the wire 1.0 mm above so
    the re-derived strip clears it with margin. Mutates ``boxes`` in place via
    the caller's ``union_into``.

    SCOPE (SR-431 follow-up, the lmr33630 lesson — both gates load-bearing):

    * **Vertical wires only** — the defect class is a leg DROPPING through the
      title band (the osc frame's XTAL verticals). A horizontal trunk lying
      along the band is a different animal: ``serialize`` runs inside every
      score-gated glue actor's candidate frame, and a trunk that merely
      grazes the band in one of those transient frames re-decides
      annotation/relocate outcomes across the whole pipeline (measured on
      lmr33630 as a shipped GND-over-Value HARD that main does not carry).
      The fixpoint stays: lifting for the verticals alone already clears the
      strip past the arc's horizontal run (crystal_damping_r converges in one
      pass — union to wy0-1.0 puts the strip bottom above the arc).
    * **HARD-scale overlap only** — the padded wire rect's overlap with the
      strip must reach the scorer's cosmetic/HARD threshold, the exact
      boundary where ``label_over_annotation`` stops being a sub-threshold
      graze. Below it the scorer ships a cosmetic at worst and a lift is pure
      churn with cascade risk."""
    from ..sch.boundary_score import DEFAULT_COSMETIC_AREA_THRESHOLD_MM2 as _HARD_MM2
    from ..sch.emit import SUBSYSTEM_BOX_MARGIN as _SB_M
    from ..sch.emit import SUBSYSTEM_TITLE_HEIGHT as _SB_TH
    _WIRE_PAD = 0.05     # obstacle-pool wire half-thickness (make_wire_obstacle)
    for _ in range(4):
        lifted = False
        for sub in sorted(boxes):
            x0, y0, x1, _y1 = boxes[sub]
            rx0, ry0, rx1 = x0 - _SB_M, y0 - _SB_M - _SB_TH, x1 + _SB_M
            sy0 = ry0 + _SB_TH / 2.0
            sy1 = sy0 + _SB_TH
            sx0 = rx0 + 1.27
            sx1 = max(rx1 - 1.27, sx0 + 20.0)   # emit floors title_w at 20 mm
            for w in geometry.wires:
                wx0, wx1 = sorted((w.a[0], w.b[0]))
                wy0, wy1 = sorted((w.a[1], w.b[1]))
                if wx1 - wx0 > 2 * _WIRE_PAD:
                    continue   # not a vertical drop — out of scope (see above)
                ox = min(wx1 + _WIRE_PAD, sx1) - max(wx0 - _WIRE_PAD, sx0)
                oy = min(wy1 + _WIRE_PAD, sy1) - max(wy0 - _WIRE_PAD, sy0)
                if ox <= 0.0 or oy <= 0.0 or ox * oy < _HARD_MM2:
                    continue   # clear, or a sub-threshold graze the scorer
                               # would only ever call cosmetic — do not churn
                if wy0 - 1.0 < y0:
                    # TOP-ONLY union, clamped to the box's existing x-span:
                    # never WIDEN the box toward the wire's run.
                    union_into(sub, (x0, wy0 - 1.0, x1, y0))
                    x0, y0, x1, _y1 = boxes[sub]
                    lifted = True
        if not lifted:
            break


def _title_bboxes_from(boxes: dict) -> list:
    """Title-text bboxes (top-left, 2mm bold) for the given subsystem boxes, so
    annotations steer clear of them."""
    out = []
    for name, (x0, y0, _x1, _y1) in boxes.items():
        w = len(name) * 2.0 * 0.85
        out.append((x0, y0 - 2.5, x0 + w, y0 + 1.0))
    return out
