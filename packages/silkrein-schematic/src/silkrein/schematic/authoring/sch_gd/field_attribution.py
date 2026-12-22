"""SR-2353 — move a Reference / Value that reads as a NEIGHBOUR's field.

The annotation placer (:class:`serialize_annotations._AnnotationPass`) picks a
field's slot by what the slot overlaps — bodies, power glyphs, labels, wires,
other fields. Nothing in that ranking asks which symbol a reader will pair the
text with. A slot that overlaps nothing can still sit nearer a foreign body
than its own, and then it reads as that part's field:

* usb_front_end_c with SR-2351: every first-ring side of U2 is blocked (the VBUS
  stub and label above, the USB_D* labels left and right, its own Reference
  below), so the de-stack's outward ring took the slot two text rows above the
  body — directly under C2, beside C2's Reference. A blind judge read
  "USBLC6-2SC6" as C2's value.
* wheatstone_bridge_rail (main): Rw2's "Rw2" and "1k" sit 3.3 mm right of Rw2
  and 2.0 / 3.1 mm left of Rw4.

:func:`reattribute_fields` runs after every part is placed (it sees every
annotation) and moves such a field to the nearest slot that is clear of
everything the placer models AND reads as its own part's. Nothing qualifies =>
the field stays, so the pass can only trade a misattributed field for a clear,
attributable one.

SHIP-FRAME ONLY (``escape_rings``), the SR-1977 / SR-1710 shape: the score frames
inside ``_run_once`` keep their placement, so selection cannot move.
"""
from __future__ import annotations

#: The part's two fields must read as two words: on one line at least this far
#: apart (one character at the 1.27 mm font), else on different lines. A slot
#: abutting the other field printed R1's pair as "R127R".
WORD_MM = 1.27

#: A move may not leave the field more DETACHED than it was by more than this.
#: Detachment = max(gap to its own body, gap to its own other field). The
#: first cut ranked slots by body gap alone, and a blind judge preferred base on
#: 5 of 50 sheets, each one a field pulled away from its pair: boot_strap_button's
#: "BOOT" 3.4 -> 9.5 mm from "SW1", source_follower's "Q1" 4.1 -> 9.9 mm. A field
#: grouped with its own other field still reads as its part's, even when it is
#: nearer a neighbour's body; a lone field beside the body does not (SR-2357).
#: 2.0 mm is under one 2.54 mm text row, and above every move the judge took.
DETACH_SLACK_MM = 2.0


def _apart(a, b) -> bool:
    """Do two field boxes read as separate words (different lines, or a word
    space apart on one line)?"""
    dx = max(0.0, max(a[0], b[0]) - min(a[2], b[2]))
    dy = max(0.0, max(a[1], b[1]) - min(a[3], b[3]))
    return dy > 0.0 or dx >= WORD_MM


def _gap(a, b) -> float:
    dx = max(0.0, max(a[0], b[0]) - min(a[2], b[2]))
    dy = max(0.0, max(a[1], b[1]) - min(a[3], b[3]))
    return (dx * dx + dy * dy) ** 0.5


def _detachment(sb, bb, other_sb) -> float:
    """How far a field box sits from its part: the larger of its gap to the
    part's body and its gap to the part's other field."""
    return max(_gap(sb, bb), _gap(sb, other_sb))


def _candidates(bb, other) -> list:
    """Slots for one field of a part with body ``bb`` whose other field is
    anchored at ``other`` = ``(x, y, justify)``.

    The stack under / over the other field first (a part's pair reads
    as a pair), then the four body sides at the first ring, then the same at
    one more text row out. Above and below, the text may start at the body
    centre (the placer's slot) or end there, or sit off either corner — text
    run from the body centre lands on whatever the top / bottom pin's stub and
    label occupy (U2's VBUS), the corners clear it."""
    from ..sch.text_layout import PROP_CLEARANCE, PROP_SEPARATION
    bx0, by0, bx1, by1 = bb
    cx, cy = (bx0 + bx1) / 2.0, (by0 + by1) / 2.0
    # The stack pitch is PROP_SEPARATION (5.08 mm), the placer's own
    # stack-below slot and the SR-1025 de-stack floor. A tighter 2.54 mm stack
    # (KiCad's ``Device:R`` spacing) is unsafe: a 90°/270° part's fields print
    # HORIZONTAL only in the ship frame (``horizontal_fields``); in every other
    # frame they are vertical, up to ~3.5 mm tall, so one grid line apart they
    # overlap (signal_bus_crossing's "R3" over "100", 1.7 mm²) and re-open the
    # self-stack SR-1025 closes (tests/test_destack_outward_rings_1025.py).
    out = [((other[0], other[1] + PROP_SEPARATION), other[2]),
           ((other[0], other[1] - PROP_SEPARATION), other[2])]
    for step in (0.0, PROP_SEPARATION):
        c = PROP_CLEARANCE + step
        out += [((bx1 + c, cy), "left"), ((bx0 - c, cy), "right")]
        for y in (by1 + c, by0 - c):
            out += [((cx, y), "left"), ((cx, y), "right"),
                    ((bx1, y), "left"), ((bx0, y), "right")]
    return out


def _title_strips(apass) -> list:
    """Each subsystem title's band run across its whole frame. The title's
    occupancy box covers only the title text; signal_bus_crossing's R1 "100"
    was otherwise moved into the "dac" strip beside the word."""
    from ..sch.geometry import bbox_overlap
    return [(f[0], t[1], f[2], t[3]) for t in apass.title_bboxes
            for f in apass.frames if bbox_overlap(t, f)]


def _clear(apass, ref, text, anchor, just, own_box, other_box, other_sb, bb,
           frame) -> bool:
    """Is ``text`` at ``anchor`` clear of everything the placer models, and
    does it read as ``ref``'s? Same no-fly set as ``_stub_free_slot``."""
    from ..sch.geometry import bbox_overlap
    from .serialize_annotations import _inside
    sb = apass.scorer_abox(text, anchor, just)
    nofly = apass._FAT_BASE | frozenset({"title", "ann", "wire"})
    # the field's own current box is an "ann" entry: don't count it
    hits = apass.occ.count(sb, exempt_key=ref, kinds=nofly) - (
        1 if bbox_overlap(sb, own_box) else 0)
    return not (
        hits > 0
        or bbox_overlap(sb, other_box) or not _apart(sb, other_sb)
        or bbox_overlap(sb, bb)
        or any(bbox_overlap(sb, st) for st in _title_strips(apass))
        or (frame is not None and not _inside(sb, frame))
        or apass.stub_grazed(text, anchor, just)
        or any(bbox_overlap(sb, h) for h in apass.power_halo)
        or any(r != ref and bbox_overlap(sb, h) for r, h in apass._hint_boxes())
        or apass._wire_between(sb, bb)
        or apass.struck_by_wire(text, anchor, just)
        or apass._nearer_foreign(sb, ref))


def _slot(apass, ref, text, cur, own_box, other_text, other, other_box, bb):
    """The least-detached attributable slot (nearest the body on a tie), or
    None. A slot more than ``DETACH_SLACK_MM`` more detached than the current
    one is refused: the field stays where it reads as one of a pair."""
    from .serialize_annotations import _inside
    frame = next((f for f in apass.frames if _inside(bb, f)), None)
    other_sb = apass.scorer_abox(other_text, other[:2], other[2])
    limit = _detachment(apass.scorer_abox(text, cur[:2], cur[2]), bb,
                        other_sb) + DETACH_SLACK_MM
    best = None
    for k, ((ax, ay), j) in enumerate(_candidates(bb, other)):
        if (ax, ay, j) == tuple(cur):
            continue
        sb = apass.scorer_abox(text, (ax, ay), j)
        det = _detachment(sb, bb, other_sb)
        if det > limit:
            continue
        if not _clear(apass, ref, text, (ax, ay), j, own_box, other_box, other_sb,
                      bb, frame):
            continue
        key = (round(det, 3), round(_gap(sb, bb), 3), k)
        if best is None or key < best[0]:
            best = (key, (ax, ay, j))
    return None if best is None else best[1]


def _pair_slot(apass, ref, p, rfin, rfbox, vfin, vfbox, bb):
    """SR-2426: both fields moved TOGETHER — the Reference on a body-side slot,
    the Value one stack pitch under it (then over it) — to the least-detached
    pair that is clear and reads as ``ref``'s on both; ``None`` when there is
    none.

    :func:`_slot` moves one field at a time and measures its detachment
    against the OTHER field where it is now, so a pair that is misattributed
    as a pair can never leave: each field's move alone splits the pair past
    ``DETACH_SLACK_MM`` and is refused (tps546c23: "R3" and "10k" both sit
    3.6 mm from R4, the clear slot on R3's far side is 7.8 mm from the field
    that stays, limit 5.4). Judged as a pair, the two land stacked, so each is
    detached only by its body gap."""
    from ..sch.text_layout import PROP_SEPARATION
    from .serialize_annotations import _inside
    frame = next((f for f in apass.frames if _inside(bb, f)), None)
    r_cur = apass.scorer_abox(p.ref, rfin[:2], rfin[2])
    v_cur = apass.scorer_abox(p.value, vfin[:2], vfin[2])
    r_lim = _detachment(r_cur, bb, v_cur) + DETACH_SLACK_MM
    v_lim = _detachment(v_cur, bb, r_cur) + DETACH_SLACK_MM
    best = None
    for k, ((ax, ay), j) in enumerate(_candidates(bb, rfin)[2:]):   # body sides only
        for dy in (PROP_SEPARATION, -PROP_SEPARATION):
            r_at, v_at = (ax, ay, j), (ax, ay + dy, j)
            if r_at == tuple(rfin) and v_at == tuple(vfin):
                continue
            r_sb = apass.scorer_abox(p.ref, r_at[:2], j)
            v_sb = apass.scorer_abox(p.value, v_at[:2], j)
            r_det, v_det = _detachment(r_sb, bb, v_sb), _detachment(v_sb, bb, r_sb)
            if r_det > r_lim or v_det > v_lim:
                continue
            if not (_clear(apass, ref, p.ref, r_at[:2], j, rfbox, vfbox, v_sb, bb, frame)
                    and _clear(apass, ref, p.value, v_at[:2], j, vfbox, rfbox, r_sb,
                               bb, frame)):
                continue
            key = (round(max(r_det, v_det), 3),
                   round(_gap(r_sb, bb) + _gap(v_sb, bb), 3), k, dy < 0)  # under first
            if best is None or key < best[0]:
                best = (key, r_at, v_at)
    return None if best is None else (best[1], best[2])


def reattribute_fields(apass) -> None:
    """Move every placed Reference / Value that reads as a foreign part's
    (``_AnnotationPass._nearer_foreign``) to the nearest clear slot that reads
    as its own. Ship frame only; comb-hinted parts are left to their hint.
    A part whose BOTH fields read as a neighbour's is tried as a stacked pair
    first (SR-2426, :func:`_pair_slot`), then field by field as before."""
    if not apass.escape_rings:
        return
    hinted = {r for r, _ in apass._hint_boxes()}
    for ref in sorted(apass.placed):
        if ref in hinted:
            continue
        p = apass.parts[ref]
        rfin, rfbox, vfin, vfbox, bb = apass.placed[ref]
        moved = False
        v_bad = apass._nearer_foreign(apass.scorer_abox(p.value, vfin[:2], vfin[2]), ref)
        r_bad = apass._nearer_foreign(apass.scorer_abox(p.ref, rfin[:2], rfin[2]), ref)
        if v_bad and r_bad:
            got = _pair_slot(apass, ref, p, rfin, rfbox, vfin, vfbox, bb)
            if got is not None:
                rfin, vfin = got
                rfbox = apass.abox(p.ref, rfin[:2], rfin[2])
                vfbox = apass.abox(p.value, vfin[:2], vfin[2])
                apass.occ.add(rfbox, kind="ann")
                apass.occ.add(vfbox, kind="ann")
                moved, v_bad, r_bad = True, False, False
        if v_bad:
            got = _slot(apass, ref, p.value, vfin, vfbox, p.ref, rfin, rfbox, bb)
            if got is not None:
                vfin, vfbox = got, apass.abox(p.value, got[:2], got[2])
                apass.occ.add(vfbox, kind="ann")
                moved = True
        if r_bad:
            got = _slot(apass, ref, p.ref, rfin, rfbox, p.value, vfin, vfbox, bb)
            if got is not None:
                rfin, rfbox = got, apass.abox(p.ref, got[:2], got[2])
                apass.occ.add(rfbox, kind="ann")
                moved = True
        if moved:
            apass.overrides[ref] = (tuple(rfin), tuple(vfin))
            apass.placed[ref] = (rfin, rfbox, vfin, vfbox, bb)
