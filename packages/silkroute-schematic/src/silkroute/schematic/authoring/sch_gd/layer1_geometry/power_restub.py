"""Wire-hygiene pass 3: re-stub power glyphs off wires and other power glyphs.

Split out of :mod:`wire_cleanup` (SR-2052, which sat at 1,499 lines) when the dirty
test learned to leave a same-net glyph graze alone.
"""
from __future__ import annotations

from itertools import pairwise

from .._util import _XY
from ..ir import Geometry
from .wire_cleanup import (
    _GRID_MM,
    _bbox_overlap,
    _collinear_overlap_len,
    _near_pin,
    _pt_eq,
    _seg_through_bbox,
)

# --- Pass 3: re-stub power symbols off wires / other power glyphs -----------

_PWR_STUBS_MM = (2.54, 5.08, 7.62, 10.16)
_PWR_LATS_MM = (0.0, 2.54, -2.54, 5.08, -5.08, 7.62, -7.62)


def restub_dirty_power(
    geometry: Geometry,
    *,
    pin_tips: dict[tuple[str, str], _XY],
    pwr_pin_owner: dict[int, tuple[str, str]],
    glyph_bbox,
    pin_tol: float = 0.2,
    bodies: dict | None = None,
    net_refs: dict | None = None,
) -> int:
    """Re-stub power symbols whose glyph pin sits ON a wire, or whose stub
    collinear-overlaps another wire/stub, or whose glyph overlaps another power
    glyph — the residual same-net power-symbol *clustering* defects the detector
    flags (two GND symbols with crossing stubs; a VDD glyph on a foreign signal
    wire). The production scorer exempts these (same-net / cosmetic), so they
    persist; gold avoids them by spreading the symbols.

    For each offending symbol, try the same stub-tier × lateral fan the upstream
    placer uses, re-emitting from the symbol's OWN pin (``ps.at``), and accept the
    FIRST candidate whose GLYPH pin is wire-clear, whose stub doesn't graze any
    foreign pin / collinear-overlap any other wire/stub, and whose glyph doesn't
    overlap another power glyph. Endpoints stay at the part pin (``ps.at``) so the
    electrical connection is preserved; only the symbol position + stub move.
    The caller score-gates the whole cleanup, so a re-stub that worsens HARD
    reverts. Returns the number of symbols re-stubbed.

    ``bodies`` (SR-2794, ``{ref: body bbox}``): a candidate whose drawn glyph would
    stand on another part's body is passed over (see :func:`_on_foreign_body`). When
    every clean candidate is such a spot the glyph stays where it is — unless it
    already stands on a body, and then the first candidate is taken as before.
    ``net_refs`` (``{net: refs on it}``) tells that check which bodies carry the
    glyph's own net; without it every body is held to the foreign-net line."""
    syms = list(geometry.power_symbols)
    if not syms:
        return 0
    net_refs = net_refs or {}

    def _sym_pin(ps) -> _XY:
        return ps.sym_at if ps.sym_at is not None else ps.at

    # The "other geometry" a symbol must clear = all routed wires PLUS every
    # OTHER power symbol's stub (stubs are emitted as wires, so the detector
    # sees them). Rebuilt per symbol so a prior re-stub is reflected and the
    # current symbol's own stub is excluded (it's free to move).
    base_wire_segs = [(w.a, w.b, w.net) for w in geometry.wires]

    def _wire_snapshot(skip) -> list:
        segs = list(base_wire_segs)
        for p2 in syms:
            if p2 is skip:
                continue
            st = list(p2.stub) if p2.stub else (
                [p2.at, _sym_pin(p2)] if _sym_pin(p2) != p2.at else [])
            for a, b in zip(st, st[1:]):
                segs.append((a, b, p2.net))
        return segs

    def _glyph_pin_on_wire(wire_segs, net: str, sym_xy: _XY, own_pin: _XY) -> bool:
        for a, b, wn in wire_segs:
            if wn == net:
                # A same-net wire ending AT this glyph is the legit connection.
                if _near_pin(a, b, sym_xy, pin_tol):
                    # only count it dirty if the glyph is MID-span (not endpoint)
                    if not (_pt_eq(a, sym_xy) or _pt_eq(b, sym_xy)):
                        return True
                continue
            if _near_pin(a, b, sym_xy, pin_tol):
                return True
        return False

    def _stub_dirty(wire_segs, net: str, path: list, own_pin: _XY) -> bool:
        for (a, b) in zip(path, path[1:]):
            # collinear-overlap with ANY other wire/stub
            for (wa, wb, wn) in wire_segs:
                if _collinear_overlap_len((a, b), (wa, wb)) > 0.1:
                    return True
        return False

    rerouted = 0
    for ps in syms:
        net = ps.net
        own = pwr_pin_owner.get(id(ps))
        sym_xy = _sym_pin(ps)
        wire_segs = _wire_snapshot(ps)
        # Foreign pins this symbol's stub must keep clear of.
        foreign = [xy for key, xy in pin_tips.items() if key != own]
        glyph = glyph_bbox(net, sym_xy)
        # Other power glyphs (for glyph-vs-glyph overlap).
        others = [p2 for p2 in syms if p2 is not ps]
        other_glyphs = [glyph_bbox(p2.net, _sym_pin(p2)) for p2 in others]

        dirty = (_glyph_pin_on_wire(wire_segs, net, sym_xy, ps.at)
                 or _stub_dirty(wire_segs, net, ps.stub or [ps.at, sym_xy], ps.at)
                 or any(_bbox_overlap(glyph, g) and not _same_net_graze(ps, p2, glyph, g)
                        for p2, g in zip(others, other_glyphs, strict=True)))
        if not dirty:
            continue

        ox, oy = ps.outward
        chosen = None
        on_body = None                      # SR-2794: first candidate, drawn on a body
        for stub in _PWR_STUBS_MM:
            base = (ps.at[0] + ox * stub, ps.at[1] + oy * stub)
            for lat in _PWR_LATS_MM:
                sx = round((base[0] - oy * lat) / _GRID_MM) * _GRID_MM
                sy = round((base[1] + ox * lat) / _GRID_MM) * _GRID_MM
                cand_sym = (sx, sy)
                path = [ps.at, cand_sym] if lat == 0.0 else [
                    ps.at,
                    (round(base[0] / _GRID_MM) * _GRID_MM,
                     round(base[1] / _GRID_MM) * _GRID_MM),
                    cand_sym]
                gb = glyph_bbox(net, cand_sym)
                # The symbol's electrical pin (cand_sym) must NOT land on/near a
                # foreign part pin — that is a real cross-net short (LETHAL).
                if any(abs(cand_sym[0] - t[0]) <= pin_tol
                       and abs(cand_sym[1] - t[1]) <= pin_tol for t in foreign):
                    continue
                if _glyph_pin_on_wire(wire_segs, net, cand_sym, ps.at):
                    continue
                if _stub_dirty(wire_segs, net, path, ps.at):
                    continue
                # stub must not graze a foreign pin
                if any(_near_pin(a, b, t, pin_tol)
                       for (a, b) in zip(path, path[1:]) for t in foreign):
                    continue
                # glyph must not overlap another power glyph
                if any(_bbox_overlap(gb, g) for g in other_glyphs):
                    continue
                # #320: nor may the stub cut through a part body
                if bodies and _path_cuts_body(path, bodies):
                    continue
                if bodies and _on_foreign_body(ps, cand_sym, own, bodies,
                                               net_refs.get(net, ())):
                    on_body = on_body or (cand_sym, path)
                    continue
                chosen = (cand_sym, path)
                break
            if chosen is not None:
                break
        if chosen is None and on_body is not None and _on_foreign_body(
                ps, sym_xy, own, bodies, net_refs.get(net, ())):
            chosen = on_body                # already on a body: the old rule
        if chosen is None:
            continue
        ps.sym_at, ps.stub = chosen
        rerouted += 1
    return rerouted


def _path_cuts_body(path, bodies: dict) -> bool:
    """#320: does a candidate stub run through the interior of any part body?

    The fan checked the glyph's spot against bodies (SR-2794), never the stub that
    reaches it. On usb_hs_si (Opus t2 spec, #210) the FT232H's VCCIO pin 46 glyph
    took a 10.16 mm stub whose lateral leg ran along C7's pin axis, through the
    plates, and stood the ``+3V3`` arrow on C7's GND lead: ``wire_through_body``
    (LETHAL) plus a glyph on the body. The cleanup gate that keeps this pass's
    work scores with ``detect_wire_body_lethal=False``, so nothing downstream
    refused it, and every lever combo ships the same base build. The predicate is
    the hop rerouter's own (``wire_cleanup._seg_through_bbox``, 0.3 mm inset), so
    a stub ending on a pin tip at a body edge is not a cut."""
    return any(_seg_through_bbox(a, b, bb)
               for a, b in pairwise(path) for bb in bodies.values())


#: The scorer's default ``cosmetic_area_threshold_mm2``: a same-net glyph overlap
#: under it is a ``sub_threshold_graze``, not a ``same_net_power_symbol_overlap``.
_GRAZE_MM2 = 0.5


def _same_net_graze(ps, p2, box, box2) -> bool:
    """SR-2052: two SAME-net rail arrows whose keep-out boxes overlap by less than the
    scorer's graze threshold. The scorer files that as a cosmetic graze, not a
    defect, so it is no reason to re-stub. On the SR-2023 sheet U3.VO's +5V box
    grazed the corner of C9's +5V box (0.31 mm² of empty paper beside C9's stem),
    and the re-stub's first clear candidate stood the arrow under its own stub."""
    if ps.net != p2.net or "PWR_FLAG" in f"{ps.lib}{p2.lib}":
        return False
    # Rail arrows only: GND triangles on adjacent pins read as a stack even at a
    # graze (tps7h4012's U1 ground pins, judged worse in both orders).
    from ...sch.bbox_touch import overlap_area
    from ...sch.label_geometry import is_rail_glyph
    from ...sch.power_symbols import power_symbol_for
    if not is_rail_glyph(ps.lib or power_symbol_for(ps.net) or "power:GND"):
        return False
    return overlap_area(box, box2) < _GRAZE_MM2


def _on_foreign_body(ps, at: _XY, own, bodies: dict, same_net=()) -> bool:
    """SR-2794: would ``ps``'s glyph, drawn at ``at`` in its present rotation, stand on
    a part body other than its own pin's part, far enough that the scorer reports it?

    The re-stub fan checked wires, pins and other glyphs, never bodies. On
    solar_charger_full a ``+5V`` arrow that a moved decoupler had made dirty took the
    fan's first clean spot, the end of a 10.16 mm stub, and that spot was the
    plates of the next cap in the bank (4.94 mm² of arrow on C18). The box is the one
    the scorer prices a glyph on a body with (``_power_glyph_box``), and the line
    depends on whose body it is:

    * a part that does not carry the glyph's net: the scorer's graze threshold. At
      or over it the glyph is ``power_glyph_on_body``, the rail read as bonded to a
      part it does not touch.
    * a part in ``same_net`` (the refs on the glyph's own net): the scorer's own-axis
      line, ``_OWN_AXIS_GLYPH_INSIDE_BODY_HARD_MM2``, the same line
      ``refine_glyph_pierce`` holds a turned glyph to — or, past the graze threshold,
      the glyph's own connection point inside the body. Under that line a rail mark
      beside a part of its own rail is the pin label the shipped frame takes it for.
      tps61088 is why the line is not the graze threshold here too: a ``GND`` mark
      whose corner is 2.29 mm² onto C7, a ``GND`` cap, ships unreported, and passing
      that spot over changed three selection candidates and moved the fixture's
      pick to a sheet that ships a ``power_symbol_inside_body`` this pass never
      touches. The connection point is why the area alone is not enough:
      solar_charger_full's next spot for that ``+5V`` arrow is 2.54 mm up the same
      cap, 2.47 mm² of glyph, with the stub ending between C18's plates. No area
      line separates the two; where the stub ends does. (Off the part's own pin
      axis the scorer reports a same-net overlap from the graze threshold up; this
      pass has no pin axes, and before SR-2794 it took every such spot.)

    A ``lib``-overridden glyph (a PWR_FLAG carrier) has a body this box does not
    model and is left to the old rule."""
    if ps.lib is not None:
        return False
    from ...sch.bbox_touch import overlap_area
    from ...sch.boundary_score_model import _OWN_AXIS_GLYPH_INSIDE_BODY_HARD_MM2
    from .power_glyph_refine import _glyph_ink_rects
    box = _glyph_ink_rects(ps.net, at, int(ps.rotation or 0))[1]
    own_ref = own[0] if own else None
    for ref, bb in bodies.items():
        if ref == own_ref:
            continue
        area = overlap_area(box, bb)
        if area < _GRAZE_MM2:
            continue
        if (ref not in same_net or area >= _OWN_AXIS_GLYPH_INSIDE_BODY_HARD_MM2
                or (bb[0] < at[0] < bb[2] and bb[1] < at[1] < bb[3])):
            return True
    return False
