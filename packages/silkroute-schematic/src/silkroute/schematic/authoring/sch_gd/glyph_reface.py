"""SR-1632/SR-1690 — re-face a power glyph the emitter would draw INTO its own part.

Extracted from :mod:`serialize` (SR-1690): the repair plus its guard is ~130 lines
of geometry reasoning that the serializer only calls, and ``serialize.py`` is
over the size ratchet's cap.

The rule it enforces is one sentence: a glyph with NO stub, sitting at its own
pin, that KiCad will draw inside that part, may be turned to a rotation that
clears the part — but only to one that lands on nothing else.

SR-2015 adds the question the passes that TURN a glyph have to ask first:
:func:`faces_into_own_pin` — would this rotation draw a stubless glyph back
along the pin it hangs on.
"""
from __future__ import annotations

#: A glyph counts as "on its pin" when its symbol point and every stub point are
#: within this of the anchor (the emitter snaps all three to the same grid node).
_ON_PIN_TOL_MM = 0.01


def drawn_extent_table(net: str, lib: str | None = None) -> dict:
    """Which way the glyph KiCad will actually draw extends from its anchor, per
    emit rotation.

    ``occupancy.glyph_extent_table`` answers for the lib the in-memory model
    uses (``power_symbol_for(net) or "power:GND"``). The emitter draws a net
    with no recognised rail glyph as a ``power:PWR_FLAG`` instead (SR-468), and a
    flag extends the way a rail arrow does — the opposite side of the anchor
    from the modelled triangle (the SR-1632 lag). This table follows the emit.
    """
    from ..sch.label_geometry import is_rail_glyph
    from ..sch.power_symbols import power_symbol_for
    from .occupancy import _GND_EXTENT, _RAIL_EXTENT

    drawn = lib or power_symbol_for(net) or "power:PWR_FLAG"
    rail = drawn == "power:PWR_FLAG" or is_rail_glyph(drawn)
    return _RAIL_EXTENT if rail else _GND_EXTENT


def faces_into_own_pin(ps, rot, *, sym=None, path=None, lib=None) -> bool:
    """SR-2015 — True when ``ps``, drawn at ``rot`` with NO stub, would extend back
    along the pin it sits on.

    ``ps.outward`` is the direction away from the part at the anchor. A glyph
    on a stub may face any way its incoming leg allows; a glyph sitting on the
    pin tip has one incoming leg, the pin itself, which runs along −outward.
    Turning the body that way draws it over the pin line and the pin number,
    pointing into the part. No scorer kind prices that (the body box stops
    where the pin starts), so a gate that only reads the score cannot refuse
    it — the passes that try rotations ask this instead.

    ``sym`` / ``path`` describe a CANDIDATE placement; left out, the glyph's
    current ``sym_at`` / ``stub`` are used. Any placement that leaves the pin
    tip is not this function's business and returns False.

    ``lib`` (SR-2800) asks the question of ANOTHER symbol drawn on ``ps``'s anchor —
    the net's coincident ``power:PWR_FLAG``, which extends the way a rail arrow
    does whatever glyph it rides.
    """
    at = ps.at
    if sym is None:
        sym = ps.sym_at if ps.sym_at is not None else at
    if path is None:
        path = getattr(ps, "stub", None) or ()
    if any(abs(p[0] - at[0]) > _ON_PIN_TOL_MM or abs(p[1] - at[1]) > _ON_PIN_TOL_MM
           for p in (sym, *path)):
        return False
    ex, ey = drawn_extent_table(ps.net, lib or getattr(ps, "lib", None))[int(rot) % 360]
    ox, oy = ps.outward
    return ex * ox + ey * oy < -0.5


#: SR-2314: a turned glyph may graze a label (a corner on its pad strip) but not be
#: drawn on it — the scorer's cosmetic line, above which it prices the ink.
_TURN_LABEL_TOL_MM2 = 0.5


def _turn_off_own_pin(lib: str, ps, rot: int, bodies, lands_on_something_worse,
                      labels=(), wires=()):
    """SR-2314 — the rotation that turns a stubless glyph drawn back along its own
    pin to point along ``+outward`` instead, or None to leave it.

    The placer picks the rotation from the NET's glyph table
    (``occupancy.rotation_for_outward``). A ``PowerSym.lib`` override — an op-amp
    template's ``power:PWR_FLAG`` on ``V+`` / ``V-`` — is drawn the other way
    round from the GND triangle that table describes, so the flag went down the
    supply pin onto its pin number (20 flags on 11 goldens). The placer's own
    box for it extends along ``+outward``: that is where it cleared room, so the
    turn lands the drawn flag in the space the model reserved. The SR-1690 guard
    still applies — a turn onto a foreign wire, another glyph or another part's
    body is refused and the glyph stays as placed (SR-2015 records those) — and so
    does one onto a net label, own net or not: opamp_differentiator's V- flag
    turned down lands on its own ``V-`` label, a SOFT
    ``power_glyph_on_own_net_label`` the pin number never cost.

    SR-2382: and so does one whose drawn glyph a wire runs THROUGH, own net or not
    (``wires``, the scorer's ``wire_through_own_power_body`` predicate). On an
    op-amp's V+ pin ``+outward`` is the decap's supply wire, so the turned flag's
    stem and diamond were strung on it — an eyeball HARD on five goldens, bought
    for a pin number. When ``+outward`` is pierced, a SIDEWAYS turn (across the
    pin, still off it) is tried under the same checks, own body included; when
    no turn is clean the glyph keeps its placement.
    """
    from ..sch.boundary_score import _overlap_area

    table = drawn_extent_table(ps.net, lib)
    ox, oy = ps.outward
    ex, ey = table[int(rot) % 360]
    if ex * ox + ey * oy >= -0.5:
        return None
    if any(abs(p[0] - ps.at[0]) > _ON_PIN_TOL_MM or abs(p[1] - ps.at[1]) > _ON_PIN_TOL_MM
           for p in (ps.sym_at if ps.sym_at is not None else ps.at,
                     *(getattr(ps, "stub", None) or ()))):
        return None
    away = next((r for r in sorted(table)
                 if table[r][0] * ox + table[r][1] * oy > 0.5), None)
    if away is None:
        return None
    # Its own part is the body the turned-AWAY box does not need to avoid: the
    # one the current (inward) box reaches into, nearest the anchor. A sideways
    # box (SR-2382) gets no such pass — it has no reason to reach its own part.
    from ..sch.label_geometry import bboxes_for_power_symbol_rotations
    boxes = bboxes_for_power_symbol_rotations(ps.net, ps.at, lib_id=lib)
    own = min((b for b in bodies if _overlap_area(boxes[int(rot) % 360], b) > 0.0),
              key=lambda b: abs((b[0] + b[2]) / 2 - ps.at[0]) + abs((b[1] + b[3]) / 2 - ps.at[1]),
              default=None)
    side = [r for r in sorted(table)
            if abs(table[r][0] * ox + table[r][1] * oy) <= 0.5]

    def clean(r: int, own_bb) -> bool:
        if lands_on_something_worse(r, own_bb):
            return False
        if _wire_through_glyph(boxes[r], ps.at, wires):
            return False
        ink = _drawn_ink(lib, ps.at, table[r], boxes[r])
        return not any(sum(_overlap_area(q, _label_text_box(lab)) for q in ink)
                       > _TURN_LABEL_TOL_MM2 for lab in labels)

    if clean(away, own):
        return away
    return next((r for r in side if clean(r, None)), None)


def _turn_off_crossing_wire(lib: str, ps, rot: int, sym, blocking,
                            lands_on_something_worse, labels=(), wires=()):
    """SR-3000 — the rotation that takes a stubless PWR_FLAG off another net's wire drawn
    across its ink, or None to leave it.

    The hop router knows no flag, and a net with no rail symbol is drawn as one (SR-468):
    ft2232hl's VPLL ran one grid step above VPHY's pin, through VPHY's flag, which reads
    as a short (eyeball LETHAL). Same checks as SR-2314's turn: onto a foreign wire, another
    glyph, a body or a label, strung on a wire, or back along its own pin is refused."""
    if not lib.endswith("PWR_FLAG"):
        return None
    from ..sch.boundary_score import _overlap_area
    from ..sch.label_geometry import bboxes_for_power_symbol_rotations
    from ..sch.power_symbols import _segment_crosses_bbox

    table = drawn_extent_table(ps.net, lib)
    boxes = bboxes_for_power_symbol_rotations(ps.net, sym, lib_id=lib)

    def ink(r: int) -> tuple:
        # Stem and diamond as one box: the stem ends on the grid row a wire runs on.
        qs = _drawn_ink(lib, sym, table[r], boxes[r])
        return (min(q[0] for q in qs), min(q[1] for q in qs),
                max(q[2] for q in qs), max(q[3] for q in qs))

    def crossed(r: int) -> bool:
        return any(_segment_crosses_bbox(a, b, ink(r)) for a, b in blocking)
    if not crossed(int(rot) % 360):
        return None
    for r in sorted(table):
        if r == int(rot) % 360 or faces_into_own_pin(ps, r, sym=sym, lib=lib):
            continue
        # A wire is judged against the ink, not the keep-out box: the wire being turned
        # from is one grid step off, inside the box at every rotation.
        if (crossed(r) or lands_on_something_worse(r, None, wires=False)
                or _wire_through_glyph(ink(r), sym, wires)):
            continue
        if any(_overlap_area(ink(r), _label_text_box(lab)) > _TURN_LABEL_TOL_MM2
               for lab in labels):
            continue
        return r
    return None


def _ship_turn(lib, ps, rot, sym, bodies, blocking, worse, geometry):
    """The ship frame's two turns: off the glyph's own pin, off another net's wire."""
    labels = getattr(geometry, "labels", ()) or ()
    # SR-2382: every drawn wire, own net included, plus the other glyphs' stubs.
    drawn = [(w.a, w.b) for w in getattr(geometry, "wires", ()) or ()] + blocking
    turned = _turn_off_own_pin(lib, ps, rot, bodies, worse, labels, drawn)
    if turned is None:
        turned = _turn_off_crossing_wire(lib, ps, rot, sym, blocking, worse, labels, drawn)
    return turned


def _wire_through_glyph(box, anchor, wires) -> bool:
    """SR-2382 — would any of ``wires`` (``(a, b)`` segments, any net) run through
    the glyph drawn as ``box`` at ``anchor``? The scorer's own predicate
    (``pair_classify._glyph_pierce_hit``): the glyph part of the box, a run and a
    penetration into the body both over the pierce floor. A wire that only ends
    at the anchor from the pin side has no penetration and passes."""
    from ..sch.boundary_score_geometry import (
        _GLYPH_PIERCE_MIN_MM,
        _PWR_GLYPH_DEPTH_MM,
        _glyph_pierce_run_pen,
    )
    ax, ay = anchor
    d = _PWR_GLYPH_DEPTH_MM
    glyph = (max(box[0], ax - d), max(box[1], ay - d),
             min(box[2], ax + d), min(box[3], ay + d))
    for a, b in wires:
        run, pen = _glyph_pierce_run_pen((tuple(a), tuple(b)), glyph, anchor)
        if run > _GLYPH_PIERCE_MIN_MM and pen > _GLYPH_PIERCE_MIN_MM:
            return True
    return False


def _drawn_ink(lib: str, at, extent, box) -> list:
    """What the turned glyph puts on paper: a PWR_FLAG's stem + diamond (the
    scorer's ``pwr_flag_ink_rects``; its box is as wide as the diamond all the way
    down the stem), else the glyph box."""
    if not lib.endswith("PWR_FLAG"):
        return [box]
    from ..sch.pwr_flag_glyph_ink import (
        PWR_FLAG_DIAMOND_HALF_MM,
        PWR_FLAG_STEM_HALF_MM,
        PWR_FLAG_STEM_MM,
        PWR_FLAG_TIP_MM,
    )
    (ax, ay), (dx, dy) = at, extent

    def span(near, far, half):
        if dx == 0:
            lo, hi = sorted((ay + dy * near, ay + dy * far))
            return (ax - half, lo, ax + half, hi)
        lo, hi = sorted((ax + dx * near, ax + dx * far))
        return (lo, ay - half, hi, ay + half)

    return [span(0.0, PWR_FLAG_STEM_MM, PWR_FLAG_STEM_HALF_MM),
            span(PWR_FLAG_STEM_MM, PWR_FLAG_TIP_MM, PWR_FLAG_DIAMOND_HALF_MM)]


def _label_text_box(lab) -> tuple:
    """A net label's TEXT, without the connection-pad strip the placers reserve:
    a flag on the label's own wire end touches the pad by construction."""
    from ..sch.label_geometry import bboxes_for_label_rotations

    table = bboxes_for_label_rotations(
        lab.net, (lab.at[0], lab.at[1]), font_size_mm=1.27, arrow_length_mm=0.0,
        lateral_mm=None, connection_pad_mm=0.0,
        justify=getattr(lab, "justify", "") or "left")
    return table.get(int(getattr(lab, "rotation", 0)) % 360, table[0])


def _safe_body_bbox(part, catalog):
    """``body_world_bbox`` for a part, or None when it cannot be modelled (a
    stand-in part in a unit test, a lib the catalog has no body for)."""
    from silkroute.parts.authoring.pcb.footprint_registry import default_symbol_for

    from ..sch.geometry import body_world_bbox
    try:
        return body_world_bbox(
            part, part.symbol or default_symbol_for(part.ref, part.footprint), catalog)
    except Exception:
        return None


def repair_glyph_drawn_into_own_body(lib: str, ps, sym, rot: int,
                                      parts: dict, catalog, geometry=None, *,
                                      turn_off_pin: bool = False) -> int:
    """SR-1632 — flip a STUBLESS power glyph that is drawn INTO its own part.

    The placer picks a rotation whose glyph body extends away from the part, but
    it dispatches direction from ``power_symbol_for(net) or "power:GND"`` while
    SR-468 emits a net with no recognised rail glyph as a **PWR_FLAG**, which
    extends on the opposite side of the anchor. On window_comparator that faced
    VREF's flag INTO R1 — 3.60 mm² of diamond inside the resistor, which SR-1552's
    own-axis rule prices HARD (declared as SR-1632).

    Deliberately narrow, so this is a repair and not a policy (the SR-1101 rule —
    a sheet without the defect is byte-identical):

    * only a glyph with NO stub, sitting at its own pin. With a stub there is an
      incoming leg, and flipping the body across the anchor is how you buy a
      ``wire_through_own_power_body`` pierce instead;
    * only when the box KiCad will actually draw overlaps its own part's body by
      the scorer's own HARD threshold;
    * only if another rotation measurably clears it (else the placement stands);
    * **and only if the cleared box lands on nothing worse** (SR-1690): the flip
      swings the glyph to the other side of its anchor, which is empty as far as
      its own body is concerned and may be full of everything else.
      mcu_quad_decoupling's VDD flag re-faced straight under a foreign-net wire
      — ``wire_over_power_glyph``, which reads as a short, so the repair traded
      a HARD the reader sees for a LETHAL the reader sees. A rotation that buys
      a foreign-net wire across the glyph, or an overlap with another part's
      body, is rejected and the original placement stands.
    """
    from itertools import pairwise

    from ..sch.boundary_score import (
        _OWN_AXIS_GLYPH_INSIDE_BODY_HARD_MM2,
        _overlap_area,
    )
    from ..sch.label_geometry import bboxes_for_power_symbol_rotations
    from ..sch.power_symbols import _segment_crosses_bbox, power_symbol_for

    if [p for p in (getattr(ps, "stub", None) or []) if tuple(p) != tuple(sym)]:
        return rot
    table = bboxes_for_power_symbol_rotations(ps.net, sym, lib_id=lib)
    if rot % 360 not in table:
        return rot

    bodies = [bb_ for bb_ in (_safe_body_bbox(p, catalog) for p in parts.values())
              if bb_ is not None]

    def _own_body():
        """The part whose body the glyph is drawn into (nearest by centre, as the
        scorer's own pin→body index is)."""
        best, best_d = None, None
        for bb_ in bodies:
            if _overlap_area(table[rot % 360], bb_) <= 0.0:
                continue
            cx, cy = (bb_[0] + bb_[2]) / 2.0, (bb_[1] + bb_[3]) / 2.0
            d = abs(cx - sym[0]) + abs(cy - sym[1])
            if best_d is None or d < best_d:
                best, best_d = bb_, d
        return best

    #: SR-1690 — a candidate rotation must not buy a defect of its own. A wire
    #: across the glyph is ``wire_over_power_glyph`` (LETHAL, "reads as a
    #: short"); another part's body under it is ``power_glyph_on_body``.
    #:
    #: The blocking set is NOT just ``geometry.wires``: mcu_quad_decoupling's
    #: re-faced VDD flag landed under a neighbouring power symbol's STUB, which
    #: this function is emitting alongside it and which no routed-wire list
    #: carries. A bare stub reaches the scorer with net ``''`` — foreign to
    #: every glyph — so any other symbol's stub counts, whatever net it serves.
    blocking = [(w.a, w.b) for w in getattr(geometry, "wires", ()) or ()
                if getattr(w, "net", None) != ps.net]
    #: Other symbols' GLYPH boxes block too: the first cleared rotation on
    #: mcu_quad_decoupling swung VDD onto the GND flag beside it —
    #: ``inter_net_power_symbol_overlap``, "reads as a rail-to-rail short".
    def _emitted_box(sym_):
        """The box another symbol is drawn as, or None if it cannot be modelled."""
        at_ = getattr(sym_, "sym_at", None) or getattr(sym_, "at", None)
        if at_ is None:
            return None
        try:
            lib_ = (getattr(sym_, "lib", None)
                    or power_symbol_for(sym_.net) or "power:PWR_FLAG")
            tab_ = bboxes_for_power_symbol_rotations(sym_.net, at_, lib_id=lib_)
        except Exception:
            return None
        return tab_.get(int(getattr(sym_, "rotation", 0) or 0) % 360, tab_[0])

    glyph_boxes: list = []
    for other in getattr(geometry, "power_symbols", ()) or ():
        if other is ps:
            continue
        for run in (getattr(other, "stub", None) or (),
                    getattr(other, "flag_stub", None) or ()):
            blocking.extend(pairwise(run))
        box_ = _emitted_box(other)
        if box_ is not None:
            glyph_boxes.append(box_)

    def _lands_on_something_worse(r: int, own_bb, wires: bool = True) -> bool:
        box = table[r]
        if wires and any(_segment_crosses_bbox(a, b, box) for a, b in blocking):
            return True
        if any(_overlap_area(box, gb) > 0.0 for gb in glyph_boxes):
            return True
        return any(bb_ is not own_bb and _overlap_area(box, bb_) > 0.0
                   for bb_ in bodies)

    # SR-2314, ship frame only (``serialize(turn_flags_off_own_pin=True)``).
    if turn_off_pin:
        turned = _ship_turn(lib, ps, rot, sym, bodies, blocking, _lands_on_something_worse,
                            geometry)
        if turned is not None:
            return turned
    bb = _own_body()
    if bb is None:
        return rot
    cur = _overlap_area(table[rot % 360], bb)
    if cur < _OWN_AXIS_GLYPH_INSIDE_BODY_HARD_MM2:
        return rot
    best_rot, best_over = rot, cur
    for r in sorted(table):                     # deterministic order
        over = _overlap_area(table[r], bb)
        if over < best_over and not _lands_on_something_worse(r, bb):
            best_rot, best_over = r, over
    return best_rot
