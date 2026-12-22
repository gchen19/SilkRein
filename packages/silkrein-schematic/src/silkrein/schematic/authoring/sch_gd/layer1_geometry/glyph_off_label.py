"""SR-1991 — take a power glyph off a net label that cannot get out from under it.

The power placer (``_place_power_keepout``) does not see net labels unless the
``power_avoid_wires`` lever puts them in its occupancy, and the footprint it
tests for a sideways-facing pin is the legacy outward-text box, which does not
cover where a GND triangle is drawn (2.54 mm below the anchor). So a glyph that
jogs one pitch sideways off a neighbour lands in the next pin's row, on that
pin's label.

The label slide is the pass meant to resolve that, by moving the LABEL outward
on a stub. It cannot when the glyph sits in the label's own outward lane: every
slide's stub would run through the glyph, so the label stays where it is. On the
round-4 ``afe4ch`` sheet J2 (a 1x5 header: +5V, GND, SDA, SCL, ALERT) shipped
its GND triangle on the SCL label — ``power_glyph_on_label``, LETHAL.

This pass moves the GLYPH instead. It runs after the slide, on the labels as
they ended up, and only for a glyph that still has a LETHAL's worth of ink (the
scorer's own measure) on another net's label. Each such glyph is offered the
placer's own stub candidates that are clear of labels, bodies and other glyphs,
and a candidate is kept only when the scored sheet says so: the
``power_glyph_on_label`` count strictly drops and no LETHAL / HARD / SOFT kind
rises. A sheet with no such glyph is not scored at all, so it is untouched.

The gate scores the sheet as it ships (SR-2034), not as the pool used to model
it. Two things differed, both measured on the corpus at this pass's entry:

* pin names the symbol hides. ``score_schematic`` has not modelled them since
  SR-1290; the pool did, so any stub leaving a ``Connector_Generic`` pin's tip
  "grazed" a ``Pin_N`` box KiCad does not draw (SR-2002: a GND triangle stayed on
  the next pin's label for it). The pool now drops them too.
* the glyph-pierce count. ``serialize`` at the ship frame runs two more glyph
  actors after this pass — the crossing-stub relocate and the pierce-clear
  actor — and they move the count (the actor clears 0-9 pierces per sheet;
  the relocate moves it by -1..+2). The pool is built with both run
  (``ship_glyph_passes``), so ``wire_through_own_power_body`` is counted on
  the glyphs where the file draws them.

SR-2002 needed a second, stricter gate because the old pool was wrong both ways:
with the phantom names it held a lethal sheet in place, and without them its
pre-actor pierce count refused moves the shipped file shows to be fine. On the
faithful sheet one gate does both jobs. A candidate is taken when

1. it is CLEAN: ``power_glyph_on_label`` strictly drops and no counted kind
   rises, the pierce count included; or, only when no scored option is clean,
2. it is a TRADE: ``power_glyph_on_label`` strictly drops, no other LETHAL kind
   rises, and ``(lethal, hard, soft)`` — a pierce counted as the HARD it is —
   strictly drops. Measured on solar_mcu_display: both of SR-1991's moves are
   trades on the faithful sheet (one clears a LETHAL for a pierce, one for an
   ``inter_net_label_overlap``), so a clean-only gate leaves LETHAL 6 -> 8.
   Of the scored trades the one with the lowest tier lex is taken: on
   tps546c23 the first spot clears its LETHAL for three pierces and a later
   one for two.

Clean first is what the SR-2002 sheet needs: its first spot is a trade (2 LETHAL
for 2 pierces) and a clean one exists with the PWR_FLAG on a stub of its own
(``_flag_spots``). A glyph that carries its net's flag is offered those spots.
The old second gate's geometric "no stub through the triangle" filter is gone:
the faithful count refuses such a spot when it ships a pierce, and the filter
also refused one that does not (solar_charger_pd, LETHAL 11 -> 12 with it).

SR-2045: a candidate is drawn at the rotation ITS stub calls for, not the one the
glyph had on its old stub (``stub_rotation`` — the placer's
``rotation_for_outward`` on the stub's last leg). Keeping the old one turned a
glyph back over its new stub: rs485_node's ``+5V`` arrow went from its bare pin
at rotation 270 (drawn +x) onto an L whose last leg runs -x, and the stub ran
through it. At the stub's own rotation no spot pierces, and one that still
would (a rotation table this rule does not model) is refused before scoring —
the pierce is never created here for a downstream actor to clear.

Every option, clean or trade, is first held to ``glyph_contacts``: the moved
glyph, stub and flag may touch no wire, pin tip, label or power symbol of
another net that they did not touch before. The pool cannot see a short
(no wire connectivity), and the trade tier once took one: tps546c23 under
``label_outward_justify``, a GND stub through a BP3 label's anchor.

SR-2959: a label the emit draws as a FLAG is sized as one. ``Geometry.hex_label_nets``
names the nets ``serialize`` writes as ``global_label`` / ``hierarchical_label`` (a
sub-sheet's cross-sheet nets, SR-1293, and its single-pin promoted ones, SR-2495): the hex
outline, 5.0 mm past the text in the scorer's model and 2.54 mm tall. This pass and its
gate's pool both sized every label as plain text, so on rp2040_min's one-part SWD page
(J2: SWCLK, GND, SWDIO) the pass took the GND glyph off the SWDIO letters and put it on
the SWDIO flag's outline, 7.62 mm out, and its own gate counted the finding as cleared.
The promoted flags have a file pass that answers to them afterwards
(``sch.promoted_glyph_restub``, SR-2135); the cross-sheet ones have only this.

Sized as flags, two flagged neighbours leave a power pin no spot in the placer's space
(tiers to 10.16 mm; a five-letter flag is 10.4 mm). On a sheet that draws flags the pass
therefore also offers the run-out — the straight stub lengthened past the longest tier
(``_Sheet.spots``) — under the same gate. No flag nets (every default single-sheet
build): plain zones, plain pool, tiers only — unchanged.

Moving the glyph at placement time instead was measured and rejected: with the
labels not yet slid it fired on five corpus fixtures, and on two of them the
slide had been resolving the overlap by itself — the earlier move cascaded into
new LETHALs downstream (tps546c25 0 -> 2, tps59124 0 -> 1).
"""
from __future__ import annotations

from collections import Counter
from itertools import islice, pairwise
from types import SimpleNamespace

from ...sch.boundary_score import (
    _POWER_GLYPH_ON_LABEL_LETHAL_MM2,
    _label_text_zone,
    _power_glyph_ink_box,
    score_pool,
)
from ...sch.geometry import body_world_bbox
from ...sch.label_geometry import (
    LABEL_CONNECTION_PAD_MM,
    bboxes_for_label_rotations,
    label_glyph_metrics,
)
from ...sch.power_symbols import _bboxes_overlap, _segment_crosses_bbox
from .. import work_bound
from .._util import _GRID_MM, _XY, _lib_id, _segs_cross, _segs_overlap_collinear
from ..diagnostics import Diagnostics
from ..ir import Geometry
from ..occupancy import power_symbol_bbox, rotation_for_outward
from .glyph_contacts import contacts, pin_tips_by_net
from .power_glyph_refine import _PIERCE_KIND, _own_stub_pierces

_KIND = "power_glyph_on_label"
_STUBS_MM = (2.54, 5.08, 7.62, 10.16)          # the placer's own search space
_LATS_MM = (0.0, 2.54, -2.54, 5.08, -5.08)
_MAX_SCORED = 6                                # scored candidates per glyph
#: SR-2959 — the run-out: straight stubs past the placer's longest tier, offered after the
#: tiers and only on a sheet that draws flags (see ``_Sheet.spots``). 30.48 mm clears a
#: flag of 22 letters; the first :data:`_MAX_RUNOUT` spots that pass the filters are scored.
_RUNOUT_STUBS_MM = tuple(round(2.54 * k, 2) for k in range(5, 13))
_MAX_RUNOUT = 2
#: SR-3286 — the half-pitch straight stubs between the placer's tiers, offered after the
#: tiers and the run-out. The tiers step a whole pitch, so a glyph
#: squeezed between a pin's outward labels and a wire running past them can have no
#: tier that is both off the labels and clear of the wire: ksz8081's RMII header (J1:
#: +3V3, GND, TXD0, TXD1 ...) under ``label_outward_justify`` puts the GND triangle on
#: TXD1 at 2.54 mm and the 5.08 mm triangle on TXD0's text, while 7.62 mm lands on a
#: wire 8.89 mm out. 6.35 mm, on the sheet's 1.27 mm grid, clears both. The first
#: :data:`_MAX_HALF` spots that pass the filters are scored, under the same gate, and
#: only for a glyph the tiers and the run-out offered no spot at all.
_HALF_STUBS_MM = (3.81, 6.35, 8.89)
_MAX_HALF = 2
_FLAG_STEPS_MM = (2.54, 5.08)                  # a de-stacked flag's stub lengths
_FLAG_HALF_W_MM, _FLAG_H_MM = 1.52, 3.04       # the PWR_FLAG box, as the serializer models it
_EPS = 1e-6


def label_text_zones(labels, flag_nets=frozenset()) -> list:
    """``(text zone, net)`` per net label, in the scorer's geometry: the box
    ``_register_label`` gives the label, cut to the half the text is in.

    SR-2959: a label of ``flag_nets`` (``Geometry.hex_label_nets`` — the nets this emit
    draws as a ``global_label`` / ``hierarchical_label``) gets the FLAG's box, the hex
    outline past the end of the text and its full height; any other label the plain
    one. Sized plain, the first spot "clear" of a 5-letter flag was on its outline."""
    out = []
    for lab in labels:
        just = getattr(lab, "justify", "") or "left"
        rot = int(lab.rotation) % 360
        arrow, lateral = label_glyph_metrics(str(lab.net), flag_nets)
        table = bboxes_for_label_rotations(
            str(lab.net), lab.at, 1.27, arrow_length_mm=arrow, lateral_mm=lateral,
            connection_pad_mm=LABEL_CONNECTION_PAD_MM, justify=just)
        zone = _label_text_zone(SimpleNamespace(
            bbox=table.get(rot, table[0]), anchor=lab.at, justify=just, rotation_deg=rot))
        out.append((zone, lab.net))
    return out


def glyph_ink_on_labels(net: str, sym: _XY, rot: int, label_zones) -> float:
    """mm² of the glyph drawn at ``sym`` lying on another net's label text — the
    ink the scorer's ``power_glyph_on_label`` rule prices."""
    x0, y0, x1, y1 = _power_glyph_ink_box(SimpleNamespace(
        anchor=sym, bbox=power_symbol_bbox(net, sym, rotation=int(rot))))
    ink = 0.0
    for (zx0, zy0, zx1, zy1), lnet in label_zones:
        if lnet == net:
            continue
        w, h = min(x1, zx1) - max(x0, zx0), min(y1, zy1) - max(y0, zy0)
        if w > 0.0 and h > 0.0:
            ink += w * h
    return ink


def stub_through_label(net: str, segs, label_zones) -> bool:
    """A stub segment runs through another net's label text (a strike-through)."""
    for (zx0, zy0, zx1, zy1), lnet in label_zones:
        if lnet == net:
            continue
        for a, b in segs:
            if (min(a[0], b[0]) < zx1 - _EPS and max(a[0], b[0]) > zx0 + _EPS
                    and min(a[1], b[1]) < zy1 - _EPS and max(a[1], b[1]) > zy0 + _EPS):
                return True
    return False


def _body(part, catalog):
    """``part``'s body box, or ``None`` for one with no drawable body (it blocks nothing)."""
    try:
        return body_world_bbox(part, _lib_id(part), catalog)
    except Exception:
        return None


def _sym(ps) -> _XY:
    return ps.sym_at if ps.sym_at is not None else ps.at


def stuck_glyphs(geometry: Geometry, label_zones) -> list:
    """The power symbols drawn with a LETHAL's worth of ink on a foreign label.
    An explicit-library symbol (a standalone PWR_FLAG) is not this pass's."""
    return [ps for ps in geometry.power_symbols
            if ps.lib is None and glyph_ink_on_labels(
                ps.net, _sym(ps), int(ps.rotation), label_zones)
            >= _POWER_GLYPH_ON_LABEL_LETHAL_MM2]


def stub_rotation(net: str, path) -> int:
    """SR-2045 — the rotation for a glyph at the end of ``path``: the placer's
    ``rotation_for_outward`` taken along the stub's LAST leg, the direction the
    stub arrives at the anchor from. Its body then extends away from that leg,
    never back over it. On a straight stub that is the placer's own pick for the
    pin (the leg is ``outward``); on an L it follows the turn."""
    (ax, ay), (bx, by) = path[-2], path[-1]
    dx, dy = bx - ax, by - ay
    n = abs(dx) + abs(dy)
    return rotation_for_outward(net, (dx / n, dy / n))


def _candidates(ps, label_zones, bodies, glyphs, wires=(), *,
                stubs=_STUBS_MM, lats=_LATS_MM):
    """The placer's stub tiers x lateral fan from ``ps``'s own pin, minus every
    spot that is on a foreign label, a body or another glyph, or whose stub runs
    through the glyph's own body. Yields ``(sym, path, rot)``: each spot carries
    the rotation its own stub calls for (``stub_rotation``), not the one the
    glyph had on its old stub (SR-2045).

    SR-2423: and minus every spot where an ALREADY-DRAWN segment (``wires``: the
    sheet's wires plus the other glyphs' stubs and flag stubs, any net) runs
    through the glyph at that rotation. SR-2045 asked the question of the glyph's
    own new stub only; on tps61088 under {connection_aware_orient, pin_anchor,
    port_labels} the turned GND triangle landed on a neighbouring GND glyph's
    stub corner, which ran on through it (a ``wire_through_own_power_body`` the
    old rotation had refused) and moved that fixture's production pick."""
    ox, oy = ps.outward
    for stub in stubs:
        base = (ps.at[0] + ox * stub, ps.at[1] + oy * stub)
        for lat in lats:
            sym = (round((base[0] - oy * lat) / _GRID_MM) * _GRID_MM,
                   round((base[1] + ox * lat) / _GRID_MM) * _GRID_MM)
            path = [ps.at, sym] if lat == 0.0 else [
                ps.at, (round(base[0] / _GRID_MM) * _GRID_MM,
                        round(base[1] / _GRID_MM) * _GRID_MM), sym]
            segs = list(pairwise(path))
            rot = stub_rotation(ps.net, path)
            if (glyph_ink_on_labels(ps.net, sym, rot, label_zones) > 0.0
                    or stub_through_label(ps.net, segs, label_zones)):
                continue
            fp = power_symbol_bbox(ps.net, sym, rotation=rot)
            if any(_bboxes_overlap(fp, bb) for bb in (*bodies, *glyphs)):
                continue
            if any(_segment_crosses_bbox(a, b, bb) for a, b in segs for bb in bodies):
                continue
            if _own_stub_pierces(ps.net, sym, rot, segs):
                continue                           # the stub through its own glyph
            if wires and _own_stub_pierces(ps.net, sym, rot, wires):
                continue                           # a drawn wire through it (SR-2423)
            yield sym, path, rot


def flag_carriers(syms, driven_power_nets=frozenset()) -> set:
    """``id`` of each symbol its net's PWR_FLAG rides — the serializer's rule:
    the first symbol of every net that is neither driven nor an explicit flag."""
    out, flagged = set(), set(driven_power_nets)
    for ps in syms:
        if ps.lib == "power:PWR_FLAG":
            flagged.add(ps.net)
        elif ps.net not in flagged:
            flagged.add(ps.net)
            out.add(id(ps))
    return out


def _flag_spots(ps, sym, path, label_zones, bodies, glyphs, wires):
    """De-stacked spots for the PWR_FLAG riding ``ps`` once the glyph is at
    ``sym``: one or two pitches off the anchor, square to the stub's last leg (so
    neither along the stub nor into the glyph), clear of labels, bodies and other
    glyphs, and on a stub that crosses nothing. Yields ``(flag_at, flag_stub)``.

    A coincident flag is drawn above the anchor and a GND triangle below it, so a
    stub that turns a corner to reach the glyph comes in through one of them: the
    flag has to step aside for such a spot to be clean."""
    (ax, ay), rot = path[-2], int(ps.rotation)
    ux, uy = sym[0] - ax, sym[1] - ay
    norm = abs(ux) + abs(uy)
    if norm < _EPS:
        return
    ux, uy = ux / norm, uy / norm
    own = power_symbol_bbox(ps.net, sym, rotation=rot)
    for step in _FLAG_STEPS_MM:
        for px, py in ((-uy, ux), (uy, -ux)):
            at = (round((sym[0] + px * step) / _GRID_MM) * _GRID_MM,
                  round((sym[1] + py * step) / _GRID_MM) * _GRID_MM)
            # the serializer turns a flag upside down when its stub comes down into it
            below = abs(at[0] - sym[0]) < _EPS and at[1] > sym[1]
            fp = ((at[0] - _FLAG_HALF_W_MM, at[1], at[0] + _FLAG_HALF_W_MM, at[1] + _FLAG_H_MM)
                  if below else
                  (at[0] - _FLAG_HALF_W_MM, at[1] - _FLAG_H_MM, at[0] + _FLAG_HALF_W_MM, at[1]))
            if any(_bboxes_overlap(fp, bb)
                   for bb in (own, *bodies, *glyphs, *(z for z, _net in label_zones))):
                continue
            if any(_segment_crosses_bbox(sym, at, bb) for bb in (*bodies, *glyphs)):
                continue
            if any(_segment_crosses_bbox(a, b, fp) for a, b in pairwise(path)):
                continue                           # the glyph's own stub, through the flag
            if (stub_through_label(ps.net, [(sym, at)], label_zones)
                    or _own_stub_pierces(ps.net, sym, rot, [(sym, at)])):
                continue
            if any(_segs_cross(sym, at, a, b) or _segs_overlap_collinear(sym, at, a, b)
                   for a, b in wires):
                continue
            yield at, [sym, at]


def _flag_nets(geometry) -> frozenset:
    """SR-2959 — the nets whose labels this emit draws as flags (``hex_label_nets``)."""
    return frozenset(getattr(geometry, "hex_label_nets", ()) or ())


def _sheet_counts(geometry: Geometry, parts: dict, catalog, spec, driven_power_nets) -> Counter:
    """Per-kind LETHAL+HARD+SOFT counts of the sheet as it ships: the detectors
    ``score_schematic`` runs by default plus the ink ruler (which prices a glyph
    on a label), on a pool with hidden pin names dropped and the ship frame's
    glyph actors run (see the module docstring), plus the glyph-pierce count —
    which those defaults leave out — under ``_PIERCE_KIND``. Tier totals ride
    along as ``#L`` / ``#H`` / ``#S`` and each LETHAL kind as ``L:<kind>``. The
    pool builder relocates glyphs in place, so every symbol is restored after."""
    from ...sch.boundary_score import (
        _pin_nets_from_spec,
        _spec_get,
        derive_critical_attachments,
        pin_xy_from_pool,
    )
    from ...sch.obstacle_pool_from_geometry import build_pool_from_geometry
    from ...sch.pair_classify import count_glyph_pierces

    snap = [(q, q.sym_at, list(q.stub), q.rotation, q.flag_at, list(q.flag_stub))
            for q in geometry.power_symbols]
    try:
        pool = build_pool_from_geometry(geometry, parts, catalog,
                                        driven_power_nets=driven_power_nets,
                                        drop_hidden_pin_names=True,
                                        ship_glyph_passes=True,
                                        flag_nets=_flag_nets(geometry))
    finally:
        for q, sa, st, r, fa, fs in snap:
            q.sym_at, q.stub, q.rotation, q.flag_at, q.flag_stub = sa, st, r, fa, fs
    ca = (derive_critical_attachments(_spec_get(spec, "parts", []) or [],
                                      _spec_get(spec, "nets", []) or [],
                                      pin_xy_from_pool(pool))
          if spec is not None else None)
    sc = score_pool(pool, critical_attachments=ca, pin_nets=_pin_nets_from_spec(spec),
                    detect_net_merge=True, detect_wire_over_pin_stub=True,
                    detect_wire_body_lethal=True, detect_overlay_short=True,
                    detect_ink_overlaps=True)
    counts = Counter(v.kind.value for v in (*sc.lethal, *sc.hard, *sc.soft))
    counts[_PIERCE_KIND] = count_glyph_pierces(pool)
    counts.update(f"L:{v.kind.value}" for v in sc.lethal)
    counts["#L"], counts["#H"], counts["#S"] = len(sc.lethal), len(sc.hard), len(sc.soft)
    return counts


def _kinds(c: Counter) -> set:
    return {k for k in c if not k.startswith(("#", "L:"))}


def _clean(cand: Counter, base: Counter) -> bool:
    """No counted kind above ``base`` (the pierce count included)."""
    return all(cand.get(k, 0) <= base.get(k, 0) for k in _kinds(base) | _kinds(cand))


def _tier_lex(c: Counter) -> tuple:
    return (c.get("#L", 0), c.get("#H", 0) + c.get(_PIERCE_KIND, 0), c.get("#S", 0))


def _trade(cand: Counter, base: Counter) -> bool:
    """No LETHAL kind but the pass's own above ``base``, and the tier lex down."""
    lethal = {k for k in (*base, *cand) if k.startswith("L:") and k != f"L:{_KIND}"}
    return (all(cand.get(k, 0) <= base.get(k, 0) for k in lethal)
            and _tier_lex(cand) < _tier_lex(base))


class _Sheet:
    """What one ``refine_glyph_off_label`` call holds fixed, and the one move it makes."""

    def __init__(self, geometry, parts, catalog, spec, driven_power_nets, zones):
        self.geometry, self.zones = geometry, zones
        self.score_args = (geometry, parts, catalog, spec, driven_power_nets)
        self.syms = list(geometry.power_symbols)
        self.bodies = [bb for bb in (_body(part, catalog) for part in parts.values())
                       if bb is not None]
        self.carriers = flag_carriers(self.syms, driven_power_nets)
        self.pin_tips = pin_tips_by_net(parts, catalog, spec)

    def counts(self) -> Counter:
        return _sheet_counts(*self.score_args)

    def _flag_options(self, ps, sym, path, glyphs) -> list:
        """Where ``ps``'s flag may go with the glyph at ``sym``. A de-stacked flag
        is stale once the glyph moves, so it is coincident again — or, for the
        glyph that carries its net's flag, on one of ``_flag_spots``."""
        options = [(None, [])]
        if id(ps) in self.carriers:
            # every drawn segment but the stub's last leg, which the flag's own
            # stub leaves at a right angle (a shared end reads as a crossing)
            wires = [(w.a, w.b) for w in self.geometry.wires] + list(pairwise(path[:-1])) + [
                seg for q in self.syms if q is not ps
                for seg in (*pairwise(q.stub), *pairwise(q.flag_stub))]
            options += _flag_spots(ps, sym, path, self.zones, self.bodies, glyphs, wires)
        return options

    def spots(self, ps, glyphs, drawn):
        """``ps``'s candidates in the order they are scored: the placer's tiers x
        lateral fan, at most :data:`_MAX_SCORED`; then, on a sheet that draws flags,
        the run-out (SR-2959) — the straight stub lengthened past the placer's longest
        tier, at most :data:`_MAX_RUNOUT`.

        The tiers stop at 10.16 mm, sized for plain labels. A flag of five letters is
        10.4 mm long in the scorer's model, so a power pin between two flagged pins
        of a header (rp2040_min's SWD header: SWCLK, GND, SWDIO) has no tier that
        reaches past its neighbours' flags and no lateral jog that leaves their rows:
        every spot in the placer's space is on a flag. The run-out draws the stub on
        down its own row to the first spot past them. A sheet with no flag (every
        single-sheet build) is not offered the run-out.

        Last, and only when neither offered a spot, the half-pitch straight stubs
        (SR-3286, :data:`_HALF_STUBS_MM`), at most :data:`_MAX_HALF`: the spots
        between two tiers, for a glyph whose whole-pitch spots are all on a label,
        a body, a glyph or a wire. A glyph with any whole-pitch spot is offered
        exactly what it was before."""
        offered = False
        for spot in islice(_candidates(ps, self.zones, self.bodies, glyphs, drawn),
                           _MAX_SCORED):
            offered = True
            yield spot
        if _flag_nets(self.geometry):
            for spot in islice(
                    _candidates(ps, self.zones, self.bodies, glyphs, drawn,
                                stubs=_RUNOUT_STUBS_MM, lats=(0.0,)), _MAX_RUNOUT):
                offered = True
                yield spot
        if not offered:                    # SR-3286: only when nothing above was clear
            yield from islice(
                _candidates(ps, self.zones, self.bodies, glyphs, drawn,
                            stubs=_HALF_STUBS_MM, lats=(0.0,)), _MAX_HALF)

    def restub(self, ps, base: Counter) -> Counter | None:
        """Offer ``ps`` its candidates. Returns the counts of the sheet with the
        taken one in place, or ``None`` with ``ps`` as it was: the first CLEAN
        option, else the scored TRADE with the lowest tier lex, the earliest on
        a tie (module docstring)."""
        glyphs = [power_symbol_bbox(q.net, _sym(q), rotation=int(q.rotation))
                  for q in self.syms if q is not ps]
        snap = (ps.sym_at, list(ps.stub), ps.rotation, ps.flag_at, list(ps.flag_stub))
        touched = contacts(ps, self.geometry, self.pin_tips)
        trade = None
        drawn = [(w.a, w.b) for w in getattr(self.geometry, "wires", ()) or ()] + [
            seg for q in self.syms if q is not ps
            for seg in (*pairwise(q.stub), *pairwise(q.flag_stub))]
        for sym, path, rot in self.spots(ps, glyphs, drawn):
            ps.sym_at, ps.stub, ps.rotation = sym, path, float(rot)
            for flag_at, flag_stub in self._flag_options(ps, sym, path, glyphs):
                ps.flag_at, ps.flag_stub = flag_at, flag_stub
                if not contacts(ps, self.geometry, self.pin_tips) <= touched:
                    continue                        # it would join another net
                if not work_bound.take("glyph_off_label"):
                    break
                cand = self.counts()
                if cand.get(_KIND, 0) >= base[_KIND]:
                    break                           # the spot itself is still on a label
                if _clean(cand, base):
                    return cand
                if _trade(cand, base) and (
                        trade is None or _tier_lex(cand) < _tier_lex(trade[-1])):
                    trade = (sym, path, float(rot), flag_at, flag_stub, cand)
        if trade is not None:
            ps.sym_at, ps.stub, ps.rotation, ps.flag_at, ps.flag_stub, cand = trade
            return cand
        ps.sym_at, ps.stub, ps.rotation, ps.flag_at, ps.flag_stub = snap
        return None


@work_bound.stage("glyph_off_label")
def refine_glyph_off_label(
    geometry: Geometry,
    parts: dict,
    catalog,
    *,
    spec=None,
    driven_power_nets=frozenset(),
    diag: Diagnostics | None = None,
) -> dict:
    """Re-stub each power glyph that is drawn on a foreign net's label (see the
    module docstring). Gated per glyph on the sheet as it ships: a clean move,
    else a lex-lowering trade that raises no other LETHAL — else the glyph
    stays. Mutates ``geometry``; returns a report."""
    zones = (label_text_zones(geometry.labels, _flag_nets(geometry))
             if geometry.power_symbols else [])
    stuck = stuck_glyphs(geometry, zones)
    if not stuck:
        return {"n_stuck": 0, "n_moved": 0}
    sheet = _Sheet(geometry, parts, catalog, spec, driven_power_nets, zones)
    n_stuck, n_moved = len(stuck), 0
    base = sheet.counts()
    for ps in stuck:
        if not base.get(_KIND):
            break
        was = ps.sym_at
        got = sheet.restub(ps, base)
        if got is None:
            continue
        base = got
        n_moved += 1
        if diag is not None:
            diag.record(component="glyph_off_label", subject=ps.net,
                        decision="restubbed", rule="power_glyph_on_label_emit_gated",
                        rationale=(f"{ps.net} glyph at pin {ps.at}: {was} -> {ps.sym_at} "
                                   f"(was drawn on a foreign net's label)"
                                   + (f"; its PWR_FLAG to {ps.flag_at}" if ps.flag_at else "")))
    return {"n_stuck": n_stuck, "n_moved": n_moved}
