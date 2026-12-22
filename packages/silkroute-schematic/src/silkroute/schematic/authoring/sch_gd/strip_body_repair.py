"""#443 — ship-frame repair: a two-pin part standing in an IC's pin-name strip.

After #459 the corpus still drew 96 items in an IC's pin-name strip
(``pin_label_strip_intrusion``) on 25 of the 101 sheets, and most of them are a two-pin
part — a bypass cap, a feedback or compensation part — with its Reference / Value and
the glyph or label on its far pad, standing in the column where the chip's other pins
write their net names. Attributed to the poser that put each one there: the decoupler
motif's pin-aware snap 52, ``fb_divider``'s lane seats and column 19, ``user_pose``
chains (the side comb's ``pin_pose``) 15, the solver 4, ``pin_anchor`` 2, others 4.

None of those posers can see the strip: it is drawn later, by the label and glyph
passes, from names whose length and stubs are only known then. Two in-pipeline fixes
were measured on the 101 goldens and not shipped (numbers in #443's second PR): seating
the snap's caps past a strip guessed from every pin's net name moved 47 goldens (22
when only sides holding two or more caps moved) and put a LETHAL on sheets that had no
intrusion; a strip pass after the legibility descent, in its own frame, cleared one
intrusion of 96 — the names it measured were not yet the ones that ship. So the seat is
corrected here, where the strip is exact: on the ship frame, after every pass has drawn
its names, the way :mod:`.strip_caption_repair` corrects a caption.

* **trigger on the scored defect**, on the ship-frame pool oracle
  (``build_pool_from_geometry(horizontal_fields=True)`` with this serialize's caption
  overrides); a sheet with no part in a strip is byte-identical;
* **held parts never move**: a part the caller holds (the public writer passes a
  lock's pins and the author's ``draw`` / ``place`` parts) or that ``sch_at_mm`` pins;
* **the part moves whole**: its body, the labels and glyphs drawn on its pins (and
  their stubs and flags), its no-connect marks and its caption overrides, by one rigid
  translation — straight OUT of the strip, one grid step at a time up to
  :data:`MAX_STEPS`, then along it (:data:`STAGGER_MM`). A wire run along the move
  stretches with its pin; a pin whose wire turns away keeps it and gains one straight
  segment from where the pin stood. A part with a pin on another part's pin or on the
  middle of a wire, and a part of three or more pins, are never moved;
* **score-gated accept**, as the caption repair: kept only when the sheet's strip
  intrusions strictly drop and no tier of the scorer's lex rises (COSMETIC included),
  with the eye lens's ink and caption rulers on and the HARD reporters a moved body
  can set off (:func:`_measure`), and the moved body stands clear of every strip by
  :data:`BODY_MARGIN_MM` (:func:`_body_clear`).

Ship frame only (``serialize(strip_body_repair=True)``, a ``golden.SHIP_RUNGS`` rung,
run between two passes of the caption repair: captions first, then the parts whose
intrusion no caption move cleared, then their captions again). It runs wherever the
shipped sheet is serialized — the goldens, the public writer, the ship-step guards that
read that sheet — and in no candidate or in-pipeline scoring frame.
"""
from __future__ import annotations

from dataclasses import replace

#: Outward steps tried, one grid step (1.27 mm) farther each.
MAX_STEPS = 8
_GRID_MM = 1.27
#: Along-strip moves tried when no outward one is kept.
STAGGER_MM = (2.54, 5.08)
#: At most this many parts are walked, and this many candidates scored in all.
MAX_TARGETS = 12
MAX_SCORED = 120
_AT = 0.06
#: A moved body must stand at least this far clear of every strip on the sheet: the ship
#: frame's strips are measured on a pool built from geometry, and the sheet's own parse
#: can draw one a little wider (tps59124: C1 moved off Q3's strip by the geometry pool
#: landed in it on the sheet).
BODY_MARGIN_MM = 0.635
_SIDE_OUT = {"left": (-1.0, 0.0), "right": (1.0, 0.0), "top": (0.0, -1.0),
             "bottom": (0.0, 1.0)}


def _near(p, q, tol: float = _AT) -> bool:
    return abs(p[0] - q[0]) <= tol and abs(p[1] - q[1]) <= tol


def _on_mid(pt, a, b) -> bool:
    """``pt`` lies on segment ``a``-``b`` strictly between its ends."""
    if _near(pt, a) or _near(pt, b):
        return False
    if abs(a[0] - b[0]) <= _AT:
        return abs(pt[0] - a[0]) <= _AT and min(a[1], b[1]) < pt[1] < max(a[1], b[1])
    if abs(a[1] - b[1]) <= _AT:
        return abs(pt[1] - a[1]) <= _AT and min(a[0], b[0]) < pt[0] < max(a[0], b[0])
    return False


def _pin_at(part, pad, catalog, pin_world_position):
    """``pad``'s world position, or ``None`` when the catalog cannot place it."""
    try:
        return pin_world_position(part, pad, catalog)
    except Exception:
        return None


class _Sheet:
    """The parts, their pins and the movers of one :func:`repair_strip_bodies` call."""

    def __init__(self, parts, catalog, geometry, ann_overrides, hold=frozenset()):
        from ..sch.geometry import pin_world_position
        from .pin_seed import position_pins
        self.parts, self.catalog, self.geometry = parts, catalog, geometry
        self.ann_overrides = ann_overrides
        #: parts nothing here may move: the caller's (a lock's pins, the author's
        #: ``draw`` / ``place`` entries) and every ``sch_at_mm`` pin (#405)
        self.hold = frozenset(hold) | frozenset(position_pins(parts))
        self.order = sorted(parts)
        self.pins: dict[str, list] = {}
        for r, p in parts.items():
            try:
                pads = catalog.pin_numbers(self.lib_of(p))
            except Exception:
                pads = []
            self.pins[r] = [xy for xy in (_pin_at(p, pad, catalog, pin_world_position)
                                          for pad in pads) if xy is not None]

    @staticmethod
    def lib_of(p):
        from silkroute.parts.authoring.pcb.footprint_registry import default_symbol_for
        return p.symbol or default_symbol_for(p.ref, p.footprint)

    def movable(self, ref) -> bool:
        """A two-pin part nothing holds, whose pins touch no other part's pin and no
        wire's middle."""
        pts = self.pins.get(ref) or []
        if len(pts) != 2 or ref in self.hold:
            return False
        for r, others in self.pins.items():
            if r != ref and any(_near(a, b) for a in pts for b in others):
                return False
        return not any(_on_mid(pt, w.a, w.b) for pt in pts for w in self.geometry.wires)

    def owner_of_point(self, pt):
        """The two-pin part with a pin at ``pt``, or ``None``."""
        for r in self.order:
            if len(self.pins.get(r) or ()) == 2 and any(_near(pt, q, 0.4) for q in self.pins[r]):
                return r
        return None

    def translate(self, ref, dx: float, dy: float):
        """Move ``ref`` and everything drawn on its pins by ``(dx, dy)``; returns an undo
        list, or ``None`` (nothing moved). A wire end on a pin moves with it when every
        wire there runs along the move (the wire stretches); otherwise the wires stay
        and one new segment joins the pin's old place to its new one, along the move —
        never along the part's own pins, and never a stretch that shrinks a wire to a
        point (``None`` for either)."""
        g, pins = self.geometry, self.pins[ref]
        along_x = abs(dx) > _AT
        # the part's own pin axis: a joining segment along it would run along a pin
        own_axis_x = abs(pins[0][1] - pins[1][1]) <= _AT
        stretch = [all((abs(w.a[1] - w.b[1]) <= _AT) if along_x
                       else (abs(w.a[0] - w.b[0]) <= _AT) for w in self._wires_at(q))
                   for q in pins]
        if own_axis_x == along_x and not all(stretch):
            return None
        undo = self._join(pins, stretch, dx, dy)
        p = self.parts[ref]
        undo.append(("part", ref, p))
        self.parts[ref] = replace(p, at_mm=(p.at_mm[0] + dx, p.at_mm[1] + dy))
        if ref in g.part_poses:
            undo.append(("pose", ref, g.part_poses[ref]))
            (x, y), rot = g.part_poses[ref]
            g.part_poses[ref] = ((x + dx, y + dy), rot)
        self._stretch([q for q, st in zip(pins, stretch, strict=True) if st], dx, dy, undo)
        if any(u[0] == "wire" and _near(u[1].a, u[1].b) for u in undo):
            self.pins[ref] = pins
            undo.append(("pins", ref, pins))
            self.revert(undo)               # a wire stretched to a point: not a move
            return None
        self._carry(ref, pins, dx, dy, undo)
        self.pins[ref] = [(x + dx, y + dy) for x, y in pins]
        undo.append(("pins", ref, pins))
        return undo

    def _wires_at(self, q) -> list:
        return [w for w in self.geometry.wires if _near(w.a, q) or _near(w.b, q)]

    def _join(self, pins, stretch, dx, dy) -> list:
        """One segment from each non-stretching wired pin's place to where it goes."""
        from .ir import WireSeg
        undo: list = []
        for q, st in zip(pins, stretch, strict=True):
            if not st:
                bridge = WireSeg(a=q, b=(q[0] + dx, q[1] + dy), net=self._wires_at(q)[0].net)
                self.geometry.wires.append(bridge)
                undo.append(("bridge", bridge, None))
        return undo

    def _stretch(self, moving, dx, dy, undo) -> None:
        """Move the wire ends on the ``moving`` pin places (never a joining segment)."""
        bridges = [u[1] for u in undo if u[0] == "bridge"]
        for w in self.geometry.wires:
            if any(w is b for b in bridges):
                continue
            na = any(_near(w.a, q) for q in moving)
            nb = any(_near(w.b, q) for q in moving)
            if na or nb:
                undo.append(("wire", w, (w.a, w.b)))
                w.a = (w.a[0] + dx, w.a[1] + dy) if na else w.a
                w.b = (w.b[0] + dx, w.b[1] + dy) if nb else w.b

    def _carry(self, ref, pins, dx, dy, undo) -> None:
        """Move what is drawn on ``ref``'s pins: its own labels, the glyphs (stubs and
        flags too), no-connect marks, and its caption overrides."""
        g = self.geometry

        def mv(pt):
            return (pt[0] + dx, pt[1] + dy) if pt is not None else None
        for lab in g.labels:
            owner = getattr(lab, "owner", None)
            if not any(_near(lab.at, q) for q in pins) or (owner is not None and owner[0] != ref):
                continue
            undo.append(("label", lab, lab.at))
            lab.at = mv(lab.at)
        for ps in g.power_symbols:
            if not any(_near(ps.at, q) for q in pins):
                continue
            undo.append(("power", ps, (ps.at, ps.sym_at, list(ps.stub), ps.flag_at,
                                       list(ps.flag_stub))))
            ps.at, ps.sym_at, ps.flag_at = mv(ps.at), mv(ps.sym_at), mv(ps.flag_at)
            ps.stub = [mv(q) for q in ps.stub]
            ps.flag_stub = [mv(q) for q in ps.flag_stub]
        for i, nc in enumerate(list(g.no_connects)):
            if any(_near(nc, q) for q in pins):
                undo.append(("nc", i, nc))
                g.no_connects[i] = mv(nc)
        if ref in self.ann_overrides:
            undo.append(("ann", ref, self.ann_overrides[ref]))
            (rx, ry, rj), (vx, vy, vj) = self.ann_overrides[ref]
            self.ann_overrides[ref] = ((rx + dx, ry + dy, rj), (vx + dx, vy + dy, vj))

    def revert(self, undo) -> None:
        g = self.geometry
        for kind, obj, old in reversed(undo):
            if kind == "part":
                self.parts[obj] = old
            elif kind == "pose":
                g.part_poses[obj] = old
            elif kind == "wire":
                obj.a, obj.b = old
            elif kind == "label":
                obj.at = old
            elif kind == "power":
                obj.at, obj.sym_at, obj.stub, obj.flag_at, obj.flag_stub = old
            elif kind == "nc":
                g.no_connects[obj] = old
            elif kind == "ann":
                self.ann_overrides[obj] = old
            elif kind == "pins":
                self.pins[obj] = old
            elif kind == "bridge":
                g.wires.remove(obj)


def _targets(sheet, pool, hits, n_boxes) -> list:
    """``[(ref, side)]`` — the movable two-pin parts the strip hits name: by the part an
    intruding body / caption belongs to, or the part whose pin a glyph / label stands
    on. In order, once each."""
    from ..sch.pin_label_strip import _owner
    out: list = []
    for v in hits:
        uuid = v.items[0]
        ref = None
        head = _owner(uuid)
        if head.startswith("sym/"):
            try:
                idx = int(head.split("/", 1)[1]) - n_boxes
            except ValueError:
                idx = -1
            if 0 <= idx < len(sheet.order):
                ref = sheet.order[idx]
        if ref is None:
            ob = next((o for o in pool.iter_obstacles() if o.uuid == uuid), None)
            if ob is not None:
                ref = sheet.owner_of_point(ob.anchor)
        side = v.description.split("'s ", 1)[1].split(" ", 1)[0] if "'s " in v.description \
            else None
        if ref is None or side not in _SIDE_OUT or not sheet.movable(ref):
            continue
        if (ref, side) not in out:
            out.append((ref, side))
    return out


def _measure(rp, ann_overrides):
    """``(pool, lex, strip hits)`` of the ship frame, as the caption repair measures it,
    with the eye lens's HARD reporters a moved BODY can set off and a moved caption
    cannot added to the HARD slot: a subsystem frame through a body (the frames are
    drawn round where the parts stood), a glyph into its own pin, a wire run along its
    own pin."""
    from ..sch.frame_through_body import detect_frame_through_body
    from ..sch.glyph_into_own_pin import detect_glyphs_into_own_pin
    from ..sch.wire_along_own_pin import detect_wires_along_own_pin
    pool, lex, hits = rp.measure(ann_overrides)
    extra = (sum(1 for _ in detect_frame_through_body(pool))
             + len(list(detect_glyphs_into_own_pin(pool)))
             + len(list(detect_wires_along_own_pin(pool))))
    return pool, (lex[0], lex[1] + extra, *lex[2:]), hits


def _body_clear(sheet, ref, pool) -> bool:
    """``ref``'s body, grown by :data:`BODY_MARGIN_MM`, overlaps no IC's strip."""
    from ..sch.geometry import body_world_bbox
    from ..sch.pin_label_strip import _strips
    try:
        x0, y0, x1, y1 = body_world_bbox(sheet.parts[ref], sheet.lib_of(sheet.parts[ref]),
                                         sheet.catalog)
    except Exception:
        return False
    m = BODY_MARGIN_MM
    for s in _strips(pool):
        bx0, by0, bx1, by1 = s["box"]
        if x0 - m < bx1 and bx0 < x1 + m and y0 - m < by1 and by0 < y1 + m:
            return False
    return True


def _candidates(side: str) -> list[tuple[float, float]]:
    """Straight out of the strip, shortest first, then along it."""
    ox, oy = _SIDE_OUT[side]
    out = [(ox * k * _GRID_MM, oy * k * _GRID_MM) for k in range(1, MAX_STEPS + 1)]
    out += [(abs(oy) * sgn * d, abs(ox) * sgn * d) for d in STAGGER_MM for sgn in (1.0, -1.0)]
    return out


def repair_strip_bodies(parts, catalog, geometry, ann_overrides, *,
                        driven_power_nets=frozenset(), subsys_boxes=None,
                        hold=frozenset()) -> dict:
    """Move the two-pin parts the ship frame draws in an IC's pin-name strip (module
    docstring), never one in ``hold`` or pinned by ``sch_at_mm``. Mutates ``parts``,
    ``geometry`` and ``ann_overrides`` in place; returns ``{ref: (dx, dy)}``, each
    moved part's total move (``{}``: nothing moved), so a caller holding the parts in
    another frame (the public writer's lock) can carry the moves over."""
    from .strip_caption_repair import _Repair
    rp = _Repair(parts, catalog, geometry, ann_overrides, driven_power_nets,
                 subsys_boxes, ())
    pool, cur_lex, hits = _measure(rp, ann_overrides)
    if not hits:
        return {}
    sheet = _Sheet(parts, catalog, geometry, ann_overrides, hold)
    n_boxes = len(subsys_boxes or {})
    cur_n, scored = len(hits), 0
    moved: dict = {}
    done: set = set()
    while scored < MAX_SCORED and len(done) < MAX_TARGETS:
        todo = [t for t in _targets(sheet, pool, hits, n_boxes) if t not in done]
        if not todo:
            break
        ref, side = todo[0]
        done.add((ref, side))
        for dx, dy in _candidates(side):
            if scored >= MAX_SCORED:
                break
            undo = sheet.translate(ref, dx, dy)
            if undo is None:
                continue
            pool1, lex1, hits1 = _measure(rp, ann_overrides)
            scored += 1
            if (len(hits1) < cur_n and all(a <= b for a, b in zip(lex1, cur_lex, strict=True))
                    and _body_clear(sheet, ref, pool1)):
                pool, cur_lex, hits, cur_n = pool1, lex1, hits1, len(hits1)
                mx, my = moved.get(ref, (0.0, 0.0))
                moved[ref] = (mx + dx, my + dy)
                break
            sheet.revert(undo)
    return moved
