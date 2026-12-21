"""#443 — ship-frame repair: a part's Reference / Value written in an IC's pin-name strip.

The scorer's ``pin_label_strip_intrusion`` (:mod:`..sch.pin_label_strip`) names a foreign
caption drawn in the column where an IC's pins write their net names: R5's ``100k`` set
against U1's ``PG`` on lt3045 reads ``100k PG``. The caption placer
(``serialize_annotations._annotation_overrides``) keeps a caption clear of bodies, glyphs,
labels and wires, but it has no box for the gap BETWEEN two names, so the first clear side
it tries is often the strip.

This pass moves such a caption to another side of its own part, the way SR-656's
``_repair_ship_annotation_overlaps`` moves a caption off a label, and with the same
discipline:

* **trigger on the scored defect** — the ship-frame pool oracle
  (``build_pool_from_geometry(horizontal_fields=True)`` with the exact ``ann_overrides``
  this serialize will emit); a sheet with no caption in a strip is byte-identical;
* **move text only** — a new ``ann_overrides`` anchor; no body, wire, glyph or label moves;
* **score-gated accept** — a candidate is kept only when the strip count strictly drops
  and no tier of the scorer's lex rises (COSMETIC included: the corpus soft/cosmetic
  floor ratchets it, and a caption moved onto a sub-threshold graze is not a win), so
  it cannot buy a defect the scorer sees; a candidate that would sit nearer a foreign
  body than its own (it would read as that part's caption), farther out than the first
  ring, or inside another strip is not tried.

Ship frame only (``serialize(strip_caption_repair=True)``, a ``golden.SHIP_RUNGS`` rung):
no candidate, selection or in-pipeline scoring frame runs it.
"""
from __future__ import annotations

#: At most this many captions are walked, and this many candidates scored per caption.
MAX_TARGETS = 8
MAX_SCORED = 24
_COSMETIC = 0.5


def _resolve(uuid: str, n_boxes: int, order: list):
    """``(ref, 0 Reference | 1 Value)`` for a part property obstacle ``sym/<i>/prop/<f>``
    of a geometry pool (symbols numbered boxes first, then the sorted parts)."""
    if "/prop/" not in uuid:
        return None
    sym, field = uuid.rsplit("/prop/", 1)
    if field not in ("reference", "value") or not sym.startswith("sym/"):
        return None
    try:
        idx = int(sym.split("/", 1)[1]) - n_boxes
    except ValueError:
        return None
    if not 0 <= idx < len(order):
        return None
    return order[idx], (0 if field == "reference" else 1)


def _gap(a, b) -> float:
    dx = max(0.0, max(a[0], b[0]) - min(a[2], b[2]))
    dy = max(0.0, max(a[1], b[1]) - min(a[3], b[3]))
    return (dx * dx + dy * dy) ** 0.5


def _reads_as_foreign(box, ref, bodies) -> bool:
    """``box`` would not read as ``ref``'s caption: it sits strictly nearer some other
    part's body than its own, or farther from its own body than the first outward ring
    reaches (``serialize_annotations._AnnotationPass._nearer_foreign``'s rule)."""
    from ..sch.text_layout import PROP_CLEARANCE, PROP_SEPARATION
    own = bodies.get(ref)
    if own is None:
        return False
    g = _gap(box, own)
    if g > PROP_CLEARANCE + PROP_SEPARATION + 1.27:
        return True
    return any(_gap(box, bb) < g for r, bb in bodies.items() if r != ref)


class _Repair:
    """The state one :func:`repair_strip_captions` call threads through its walks."""

    def __init__(self, parts, catalog, geometry, ann_overrides, driven_power_nets,
                 subsys_boxes, title_bboxes):
        from ..sch.geometry import body_world_bbox
        self.parts, self.catalog, self.geometry = parts, catalog, geometry
        self.ann_overrides, self.driven = ann_overrides, driven_power_nets
        self.subsys_boxes, self.title_bboxes = subsys_boxes or {}, title_bboxes
        self.order = sorted(parts)

        def body_of(p):
            try:
                return body_world_bbox(p, self.lib_of(p), catalog)
            except Exception:
                return None

        self.bodies = {r: bb for r, bb in ((r, body_of(p)) for r, p in parts.items())
                       if bb is not None}

    @staticmethod
    def lib_of(p):
        from silkroute.parts.authoring.pcb.footprint_registry import default_symbol_for
        return p.symbol or default_symbol_for(p.ref, p.footprint)

    def final_fields(self, ref):
        """``((rx, ry, rj), (vx, vy, vj))`` as ``emit_part_symbol`` will place them."""
        from ..sch.text_layout import property_offsets
        ov = self.ann_overrides.get(ref)
        if ov is not None:
            return ov
        p = self.parts[ref]
        (roff, rj), (voff, vj) = property_offsets(
            p.rotation_deg, self.catalog.body_bbox(self.lib_of(p)))
        return ((p.at_mm[0] + roff[0], p.at_mm[1] + roff[1], rj),
                (p.at_mm[0] + voff[0], p.at_mm[1] + voff[1], vj))

    def measure(self, ov):
        """``(pool, lex, strip intrusions)`` of the ship frame under ``ov``."""
        from ..sch.boundary_score import score_pool
        from ..sch.obstacle_pool_from_geometry import build_pool_from_geometry
        from ..sch.pin_label_strip import detect_strip_intrusions
        pool = build_pool_from_geometry(
            self.geometry, self.parts, self.catalog, driven_power_nets=self.driven,
            subsys_boxes_override=self.subsys_boxes, horizontal_fields=True,
            ann_overrides_override=ov)
        # The eyeball lens's ink and caption rulers too: a caption moved where a
        # wire strikes it through is a HARD there that the box frame calls a graze
        # (tps7h4012's ``label_over_annotation``).
        sc = score_pool(pool, detect_net_merge=True, detect_wire_over_pin_stub=True,
                        detect_wire_body_lethal=True, detect_overlay_short=True,
                        detect_annotation_stack=True, detect_ink_overlaps=True,
                        detect_text_eclipse=True, detect_wire_through_caption=True)
        return pool, sc.lex_tuple(), detect_strip_intrusions(pool)

    def targets(self, hits) -> list:
        """The ``(ref, field)`` captions among ``hits``, in order, once each."""
        out: list = []
        for v in hits:
            t = _resolve(v.items[0], len(self.subsys_boxes), self.order)
            if t is not None and t not in out:
                out.append(t)
        return out

    def occ_for(self, ref):
        from .serialize_annotations import _annotation_repair_occ
        return _annotation_repair_occ(self.parts, self.catalog, self.geometry,
                                      self.title_bboxes, ref, self.final_fields,
                                      self.lib_of)


def repair_strip_captions(parts, catalog, geometry, ann_overrides, *,
                          driven_power_nets=frozenset(), subsys_boxes=None,
                          title_bboxes=()) -> int:
    """Move the captions the ship frame draws in an IC's pin-name strip (module
    docstring). Mutates ``ann_overrides`` in place; returns how many moved."""
    from ..sch.pin_label_strip import _strips
    from .serialize_annotations import (
        _annotation_side_candidates,
        _rect_overlap_area,
        _ship_prop_box,
    )
    rp = _Repair(parts, catalog, geometry, ann_overrides, driven_power_nets,
                 subsys_boxes, title_bboxes)
    pool, cur_lex, hits = rp.measure(ann_overrides)
    targets = rp.targets(hits)
    if not targets:
        return 0
    strip_boxes = [s["box"] for s in _strips(pool)]
    cur_n, moved = len(hits), 0
    helpers = (_annotation_side_candidates, _rect_overlap_area, _ship_prop_box)
    for ref, field_idx in sorted(targets)[:MAX_TARGETS]:
        p, bb = parts.get(ref), rp.bodies.get(ref)
        if p is None or bb is None:
            continue
        got = _walk(p, ref, field_idx, bb, rp.occ_for(ref), ann_overrides,
                    rp.final_fields, rp.measure, (cur_lex, cur_n), strip_boxes,
                    rp.bodies, helpers)
        if got is not None:
            (cur_lex, cur_n), moved = got, moved + 1
    # A caption one move could not clear (its sibling holds the one free side): move
    # the Reference and the Value together, stacked on one side of the part.
    if moved < len(targets):
        stuck = sorted({t[0] for t in rp.targets(rp.measure(ann_overrides)[2])})
        for ref in stuck[:MAX_TARGETS]:
            p, bb = parts.get(ref), rp.bodies.get(ref)
            if p is None or bb is None:
                continue
            got = _walk_pair(p, ref, bb, rp.occ_for(ref), ann_overrides, rp.measure,
                             (cur_lex, cur_n), strip_boxes, rp.bodies, helpers)
            if got is not None:
                (cur_lex, cur_n), moved = got, moved + 1
    return moved


def _box_ok(cb, ref, bb, occ, strip_boxes, bodies, rect_overlap_area) -> bool:
    """A caption box may be tried: clear of every glyph, label, title, foreign body and
    other caption, off its own body, off wires and strips, and reading as ``ref``'s."""
    return not (occ.count(cb, exempt_key=ref,
                          kinds=frozenset({"body", "power", "label", "title", "ann"})) > 0
                or rect_overlap_area(cb, bb) >= 0.25
                or occ.overlap_area(cb, exempt_key=ref, kinds=frozenset({"wire"})) >= _COSMETIC
                or any(rect_overlap_area(cb, s) > 0.0 for s in strip_boxes)
                or _reads_as_foreign(cb, ref, bodies))


def _pair_candidates(bb) -> list:
    """``[(Reference anchor, Value anchor)]``, each ``(x, y, justify)``: the two fields
    stacked 2.54 mm apart on one side of the body, at the first two rings."""
    from ..sch.text_layout import PROP_CLEARANCE, PROP_SEPARATION
    bx0, by0, bx1, by1 = bb
    cx, cy = (bx0 + bx1) / 2.0, (by0 + by1) / 2.0
    out = []
    for mult in (0.0, 1.0):
        d = PROP_CLEARANCE + PROP_SEPARATION * mult
        out += [((bx1 + d, cy - 1.27, "left"), (bx1 + d, cy + 1.27, "left")),
                ((bx0 - d, cy - 1.27, "right"), (bx0 - d, cy + 1.27, "right")),
                ((cx, by1 + d, "left"), (cx, by1 + d + 2.54, "left")),
                ((cx, by0 - d - 2.54, "left"), (cx, by0 - d, "left"))]
    return out


def _walk_pair(p, ref, bb, occ, ann_overrides, measure, cur, strip_boxes, bodies, helpers):
    """Both fields of ``ref`` moved together (:func:`_pair_candidates`), kept on the
    same terms as :func:`_walk`."""
    _side, rect_overlap_area, ship_prop_box = helpers
    cur_lex, cur_n = cur
    for rf, vf in _pair_candidates(bb):
        rb = ship_prop_box(p.ref, rf[:2], rf[2], p.rotation_deg)
        vb = ship_prop_box(p.value, vf[:2], vf[2], p.rotation_deg)
        if (rect_overlap_area(rb, vb) >= _COSMETIC
                or not _box_ok(rb, ref, bb, occ, strip_boxes, bodies, rect_overlap_area)
                or not _box_ok(vb, ref, bb, occ, strip_boxes, bodies, rect_overlap_area)):
            continue
        prev = ann_overrides.get(ref)
        ann_overrides[ref] = (rf, vf)
        _pool, lex1, hits1 = measure(ann_overrides)
        if all(a <= b for a, b in zip(lex1, cur_lex, strict=True)) and len(hits1) < cur_n:
            return lex1, len(hits1)
        if prev is None:
            del ann_overrides[ref]
        else:
            ann_overrides[ref] = prev
    return None


def _walk(p, ref, field_idx, bb, occ, ann_overrides, final_fields, measure, cur,
          strip_boxes, bodies, helpers):
    """One caption's bounded candidate walk; keeps the first candidate that takes a
    strip intrusion off the sheet without raising any tier of the lex. Returns the
    new ``(lex, strip count)``, or ``None`` with ``ann_overrides`` untouched."""
    side_candidates, rect_overlap_area, ship_prop_box = helpers
    cur_lex, cur_n = cur
    rfin, vfin = final_fields(ref)
    text = p.ref if field_idx == 0 else p.value
    sib = vfin if field_idx == 0 else rfin
    sib_box = ship_prop_box(p.value if field_idx == 0 else p.ref, (sib[0], sib[1]), sib[2],
                            p.rotation_deg)
    scored = 0
    for (ax, ay), j in side_candidates(bb):
        if scored >= MAX_SCORED:
            break
        cb = ship_prop_box(text, (ax, ay), j, p.rotation_deg)
        if (rect_overlap_area(cb, sib_box) >= _COSMETIC
                or not _box_ok(cb, ref, bb, occ, strip_boxes, bodies, rect_overlap_area)):
            continue
        prev = ann_overrides.get(ref)
        ann_overrides[ref] = ((ax, ay, j), vfin) if field_idx == 0 else (rfin, (ax, ay, j))
        _pool, lex1, hits1 = measure(ann_overrides)
        scored += 1
        if all(a <= b for a, b in zip(lex1, cur_lex, strict=True)) and len(hits1) < cur_n:
            return lex1, len(hits1)
        if prev is None:
            del ann_overrides[ref]
        else:
            ann_overrides[ref] = prev
    return None
