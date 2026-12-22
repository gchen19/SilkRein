"""SR-3127 — power pins side by side on a sideways run are drawn facing their pins.

The power placer (``power_glyph_refine._place_power_keepout``) keeps a glyph on a
SIDEWAYS pin at rotation 0 — a rail arrow UP from the stub's end, a GND triangle
DOWN — and checks it with a box 3.4 mm tall around that end. Two things follow on
a pin header, where power pins sit 2.54 mm apart:

* the box of the third glyph never fits between the two already placed (measured
  on the SR-3127 sheet: all 20 candidates of J1.2's GND refused, ``fp:power``), so
  the glyph stays on its bare pin, where a PWR_FLAG stacked on it stands on the
  row above — the LETHAL that sheet shipped;
* and the box is not what is drawn. Shrinking it to fit the pitch lets the GND
  onto a stub and ships 2 LETHAL instead of 1: the rot-0 ``+5V`` arrow of the pin
  below rises 2.54 mm, exactly into the GND's row. At this pitch no rot-0 glyph
  leaves its neighbour's row free, whatever the box says.

So when a sideways default glyph has no clear spot, the RUN it belongs to — the
power pins of the same part on the same side, each within one box height of the
next — is drawn the way a hand draws a header: every glyph on a straight stub,
turned to point along its pin. Turned that way a rail arrow is 1.5 mm wide and a
GND triangle 2.54 mm, and they fit one per row.

Only a run that MIXES nets is redrawn. A glyph left on its bare pin beside pins
of its own net cannot stand on another net's wire, and measured on the corpus
(101 emit goldens, the fallback offered to every run) the two sheets that moved
were both same-net GND runs on a regulator: tps546c23 (eight GND pins) went
eyeball HARD 2 → 5 and production SOFT 2 → 3 as its decouplers re-settled around
the turned glyphs, and tps7h4012 lost a ``VIN`` label pair to a drawn wire.
Those runs want one rail, not eight glyphs (SR-550); they are left as they were.

The candidates are checked on drawn ink (SR-2275's ``_glyph_ink_rects``: the
scorer's glyph ink box and name-text zones), glyph against glyph and stub against
glyph, and against the placer's own hard obstacles. Nothing here runs unless the
legacy search has already failed for a sideways pin, and when no facing spot is
clear either the glyph falls back to its bare pin exactly as before — so a sheet
with no such pin is byte-identical. It is not SR-2275's redesign: a glyph with a
legacy-clear spot is still placed by the legacy box alone.
"""
from __future__ import annotations

from .._util import _GRID_MM, _XY
from ..occupancy import Occupancy, glyph_extent_table, power_symbol_bbox
from .flag_riders import carry, flag_riders

#: Half-thickness of a stub as a rectangle, as ``Occupancy.add_segment`` pads it.
_SEG_HALF_MM = 0.05
#: Two points this close are one (``flag_riders._TOL``).
_FLAG_TOL_MM = 0.05


def is_sideways(ps) -> bool:
    """A default-library glyph on a pin its rot-0 drawing is perpendicular to."""
    if getattr(ps, "lib", None) is not None:
        return False
    ex, ey = glyph_extent_table(ps.net)[0]
    return abs(ps.outward[0] * ex + ps.outward[1] * ey) < 1e-9


def face_pin_rotation(net: str, outward: _XY) -> int:
    """The rotation whose glyph body extends along ``outward`` (anchor pin-side)."""
    table = glyph_extent_table(net)
    return max(sorted(table), key=lambda r: outward[0] * table[r][0] + outward[1] * table[r][1])


def _area(a, b) -> float:
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    return w * h if w > 0 and h > 0 else 0.0


def _seg_rect(a: _XY, b: _XY):
    h = _SEG_HALF_MM
    return (min(a[0], b[0]) - h, min(a[1], b[1]) - h, max(a[0], b[0]) + h, max(a[1], b[1]) + h)


def run_of(ps, own, placed: list, pin_owner: dict, pitch_mm: float) -> list:
    """The already-placed sideways glyphs in ``ps``'s run, in placement order:
    same part, same side (``outward`` and the pin-tip coordinate along it), chained
    to ``ps`` by steps of at most ``pitch_mm`` across it."""
    if own is None:
        return []
    ox, oy = ps.outward

    def along(q) -> float:
        return q.at[0] * ox + q.at[1] * oy

    def across(q) -> float:
        return q.at[1] * ox - q.at[0] * oy

    pool = [q for q in placed
            if (pin_owner.get(id(q)) or (None,))[0] == own[0] and is_sideways(q)
            and q.outward == ps.outward and abs(along(q) - along(ps)) < 1e-6]
    chain, grew = [ps], True
    while grew:
        grew = False
        for q in pool:
            if not any(q is c for c in chain) and any(
                    abs(across(q) - across(c)) <= pitch_mm + 1e-6 for c in chain):
                chain.append(q)
                grew = True
    return [q for q in pool if any(q is c for c in chain)]


def pick_facing_pin(ps, occ: Occupancy, own, placed: list, *, fp_hard) -> tuple | None:
    """``(sym, path, tier)`` of the shortest straight stub along the pin on which
    the glyph, turned to face the pin, is clear — None if no tier is.

    Clear means: the stub crosses no body, foreign pin tip or foreign power stub
    (the placer's ``_PWR_SEG_HARD_KINDS``); the glyph's box is on no body or title
    (``fp_hard`` less the legacy glyph boxes, which model what is not drawn); its
    ink is on no foreign power stub and on no ``placed`` glyph's ink; and the stub
    runs through no other net's glyph ink."""
    from .power_glyph_refine import (
        _INK_TOL_MM2,
        _PWR_SEG_HARD_KINDS,
        _PWR_STUBS_MM,
        _glyph_ink_rects,
    )
    ox, oy = ps.outward
    rot = face_pin_rotation(ps.net, ps.outward)
    others = [(q, _glyph_ink_rects(q.net, q.sym_at, int(q.rotation))[0])
              for q in placed if q is not ps and q.sym_at is not None]
    for ti, stub in enumerate(_PWR_STUBS_MM):
        sym = (round((ps.at[0] + ox * stub) / _GRID_MM) * _GRID_MM,
               round((ps.at[1] + oy * stub) / _GRID_MM) * _GRID_MM)
        if occ.segment_collides(ps.at, sym, net=ps.net, exempt_key=own,
                                kinds=_PWR_SEG_HARD_KINDS):
            continue
        if occ.collides(power_symbol_bbox(ps.net, sym, rotation=rot), net=ps.net,
                        exempt_key=own, kinds=fp_hard - {"power"}):
            continue
        rects = _glyph_ink_rects(ps.net, sym, rot)[0]
        if any(occ.collides(r, net=ps.net, exempt_key=own, kinds=frozenset({"pwrstub"}))
               for r in rects):
            continue
        srect = _seg_rect(ps.at, sym)
        if any(any(_area(r, o) > _INK_TOL_MM2 for r in rects for o in qr)
               or (q.net != ps.net and any(_area(srect, o) > _INK_TOL_MM2 for o in qr))
               for q, qr in others):
            continue
        return sym, [ps.at, sym], ti
    return None


def face_run(ps, occ: Occupancy, own, placed: list, fan: set, pin_owner: dict, *,
             fp_hard) -> bool:
    """Draw ``ps`` — which the legacy search left without a spot — and the
    fan-placed glyphs of its run facing their pins. True when ``ps`` got a stub
    (``occ`` and the glyphs updated); False with nothing changed.

    Nothing is done unless the run carries a second net. The whole run is tried
    first, so the header reads as one comb; if a member has no clear facing spot
    the run is left as placed and ``ps`` alone is tried."""
    from .power_glyph_refine import _PWR_GLYPH_HALF_MM, _commit_glyph
    if not is_sideways(ps):
        return False
    run = run_of(ps, own, placed, pin_owner, 2 * _PWR_GLYPH_HALF_MM)
    if all(q.net == ps.net for q in run):
        return False                    # no other net beside it: see the module note
    run = [q for q in run if id(q) in fan]
    for members in ([*run, ps], [ps]) if run else ([ps],):
        snap = [(q, q.sym_at, list(q.stub), q.rotation, q.flag_at, list(q.flag_stub),
                 flag_riders(placed, q)) for q in members]
        trial = occ
        for q in members:
            trial = trial.without_key(("glyph", id(q)))
        rest = [q for q in placed if not any(q is m for m in members)]
        ok = True
        for q, *_was, riders in snap:
            got = pick_facing_pin(q, trial, pin_owner.get(id(q)), rest, fp_hard=fp_hard)
            if got is None:
                ok = False
                break
            rot = face_pin_rotation(q.net, q.outward)
            q.rotation = float(rot)
            _commit_glyph(q, trial, rot, got, ("glyph", id(q)))
            _rehang_flags(q, riders)
            rest.append(q)
        if ok:
            alias = dict(occ._alias)
            occ.clear()
            occ._alias.update(alias)
            for bb, n, k, kind in trial.items:
                occ.add(bb, net=n, key=k, kind=kind)
            return True
        for q, sym_at, stub, rotation, flag_at, flag_stub, riders in snap:
            q.sym_at, q.stub, q.rotation = sym_at, stub, rotation
            q.flag_at, q.flag_stub = flag_at, flag_stub
            carry(riders, None)
    return False


def _rehang_flags(q, riders: list) -> None:
    """SR-3076 / SR-2815: a re-picked glyph takes its PWR_FLAGs with it.

    The placer runs before ``_place_flags``, so in the pipeline no glyph carries a
    flag yet and this does nothing. It is here so the rule holds wherever the
    placer is called. A flag on a stub of its own that does not start on the new
    lead goes back to coincident with the glyph — where ``flag_riders.own_flag``
    leaves a flag it cannot re-hang, and the flag stage de-stacks it again. A
    stubless flag another glyph bonded at the old anchor (``riders``, taken
    before the pick) is carried to the new one. Neither is left on a lead that
    reaches nothing."""
    stub = q.flag_stub
    if q.flag_at is not None and len(stub) > 1 and not any(
            abs(stub[0][0] - x) <= _FLAG_TOL_MM and abs(stub[0][1] - y) <= _FLAG_TOL_MM
            for x, y in q.stub):
        q.flag_at, q.flag_stub = None, []
    carry(riders, q.sym_at)
