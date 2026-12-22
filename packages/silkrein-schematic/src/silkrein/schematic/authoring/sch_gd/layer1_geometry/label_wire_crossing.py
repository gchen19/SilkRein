"""SR-2461 — the label slide's own test for a plain label a foreign wire crosses.

``sch.label_crossed_by_foreign_wire`` REPORTS a plain net label whose text a
foreign net's wire crosses perpendicular to the way it reads (41 on 19 emit
goldens, none on the hand-wired references). The guarded label slide
(``wire_label._slide_labels_off_annotations``) is the pass that poses most of
them (10 of the 28 present before the ship step, by stage trace): it takes the
FIRST anchor + rotation whose box clears annotations / glyphs / labels /
titles, and a foreign wire under the text is none of those kinds. So tps56a37's
``VIN`` at R1 is laid across the VOUT lead beside it while a pose
further out along its stub is clear.

:func:`repose_crossed_slides` gives the slide that test, on the label's INK
(the reporter's geometry, so a pose called clear here is one the reporter does
not report). After the slide's own guard has settled, each label the slide
MOVED and left crossed is offered the other poses of the slide's own search
(same anchors, same rotations, same clearances) that no foreign wire crosses in
either reading direction and that do not read back along the label's own stub;
one is kept only when the stage's serialized lex is no worse than with the pose
the slide chose.

Not a scorer kind, a selection term, or a term of ``one_global_label``: the
reporter stays report-only (ink lens), and what moves is which of the slide's
own candidates it takes. ``AVOID_FOREIGN_WIRE_CROSSING = False`` restores the
slide byte for byte.

Measured and NOT done here (census of the 101 + 5 goldens, main 21e72d75):

* the same test INSIDE the slide's search (a crossed pose as the last resort)
  moves 8 goldens, gains a HARD on two (indicator_not_anchored, tps546c23) and
  a new crossing on tps61088 — each label's pose is the next label's obstacle,
  so the change cascades down a pin column;
* refusing the refine pass's turn into a crossing only relocates tps546c23's
  ``SMB_ALERT`` crossing: unturned, the label lies along its own wire, the ship
  step's struck-label flip (SR-2209) reverses it, and it then crosses ADDR0's
  other leg.
* a re-pose that reads back along its own stub (the pose the slide itself
  gives ``RT`` on tps546c23) relies on the ship step's flip to turn it outward.
  Allowed, it takes tps59124 from 7 crossings to 4 and its SOFT down, but
  ``PGOOD1``'s flip is refused by a PWR_FLAG placed after the slide and the
  label ships struck through by its own stub: one HARD more on the ink lens.
  Those poses are not offered (:func:`_reads_back_along_stub`).
* a label the slide only TURNED at its pin is left alone: the horizontalize /
  legibility passes re-turn those later, and re-posing one onto a stub blocked
  that repair (tps546c23's ``COMP`` shipped vertical, one cosmetic worse).
"""
from __future__ import annotations

from collections.abc import Callable
from types import SimpleNamespace

from ...sch import label_crossed_by_foreign_wire as _lcw
from ...sch.obstacle_pool import Kind
from ..ir import Geometry, WireSeg
from .wire_label import (
    _LABEL_HARD_KINDS,
    _LABEL_SLIDE_MM,
    _glyph_justify,
    _keep_pin_at_slide0,
    _label_bbox,
    _snap_grid,
)

#: Master switch. False ⇒ the pre-SR-2461 poses.
AVOID_FOREIGN_WIRE_CROSSING: bool = True

#: Serialize + score trials :func:`repose_crossed_slides` may spend on one sheet.
#: Each is one whole-sheet score (the slide guard's own frame); the cap bounds a
#: sheet whose every slid label is crossed.
REPOSE_TRIAL_CAP = 24


def crossings_of_pose(net: str, anchor, rotation: int, justify: str, wires,
                      hex_nets=()) -> int:
    """Foreign wire segments that cross the INK of a plain label of ``net`` posed
    at ``anchor`` / ``rotation`` — ``label_crossed_by_foreign_wire``'s geometry
    (ink box, perpendicular, at least half the glyph height) on the IR's wires.
    A wire is foreign when its ``net`` differs from the label's."""
    rot = int(rotation) % 360
    lab = SimpleNamespace(
        bbox=_label_bbox(net, anchor, rot, justify, hex_nets), anchor=anchor,
        rotation_deg=rot, justify=justify, kind=Kind.LABEL)
    box = _lcw.ink_box(lab)
    if box is None:
        return 0
    return sum(1 for w in wires
               if w.net != net and _lcw._crossing(box, w.a, w.b) is not None)


def crossings_either_way(net: str, anchor, rotation: int, wires, hex_nets=()) -> int:
    """:func:`crossings_of_pose` summed over both reading directions about the
    anchor. The ship step's struck-label flip (SR-2209) may still reverse a slid
    label's ``justify``, so a pose is clear only if it is clear both ways."""
    return sum(crossings_of_pose(net, anchor, rotation, j, wires, hex_nets)
               for j in ("left", "right"))


def _reads_back_along_stub(rot: int, justify: str, outward) -> bool:
    """Does text posed ``rot`` / ``justify`` at the far end of a stub drawn along
    ``outward`` run back over that stub (``label_struck_by_own_wire``)? KiCad
    takes a label's reading direction from ``justify`` (SR-2209): left reads +X at
    rot 0 / 180 and -Y at rot 90 / 270, right the reverse. Such a pose ships
    clean only if the ship step's flip is accepted, which the slide cannot know
    (tps59124 ``PGOOD1``: the flip is refused by a PWR_FLAG placed later, and the
    label ships struck — a HARD on the ink lens)."""
    sign = 1.0 if (justify or "left") != "right" else -1.0
    reads = (sign, 0.0) if rot % 180 == 0 else (0.0, -sign)
    return reads[0] * -outward[0] + reads[1] * -outward[1] > 0.5


def _swap_stub(wires: list, at: int | None, cur: WireSeg | None,
               new: WireSeg | None) -> None:
    """Put ``new`` where the slide's stub sits. ``at`` is the list index the
    slide's own stub holds (None: the slide drew none, a trial stub goes last),
    ``cur`` the stub there now. Swapping back restores the list exactly."""
    if at is None:
        if cur is not None:
            del wires[next(k for k, w in enumerate(wires) if w is cur)]
        if new is not None:
            wires.append(new)
    elif cur is not None and new is not None:
        wires[at] = new
    elif cur is not None:
        del wires[at]
    elif new is not None:
        wires.insert(at, new)


def _clear_poses(lab, pin, chosen, own, outward, occ, others, hexn, horizontal_only):
    """``(anchor, rotation)`` candidates for ``lab`` in the slide's own order
    (shortest slide first), other than ``chosen``: the stub clears foreign
    bodies / pins / glyphs / wires and the anchor sits on no foreign wire (the
    slide's rules); the box clears the slide's HARD kinds and part bodies in BOTH
    reading directions; no foreign wire in ``others`` crosses the ink either way;
    and the text does not read back along its own stub."""
    ox, oy = outward
    just = _glyph_justify(lab)
    clear = _LABEL_HARD_KINDS | {"body"}
    rots = (chosen[1], 0, 90, 180, 270)
    if horizontal_only:
        rots = tuple(r for r in rots if r % 180 == 0)
    for slide in _LABEL_SLIDE_MM:
        anchor = _keep_pin_at_slide0(
            (_snap_grid(pin[0] + ox * slide), _snap_grid(pin[1] + oy * slide)),
            pin, slide)
        if slide > 0.0 and (occ.segment_collides(
                pin, anchor, net=lab.net, exempt_key=own,
                kinds=frozenset({"body", "pin", "power", "wire"}))
                or occ.count((anchor[0] - 0.05, anchor[1] - 0.05,
                              anchor[0] + 0.05, anchor[1] + 0.05),
                             net=lab.net, exempt_key=own,
                             kinds=frozenset({"wire"}))):
            continue
        for rot in dict.fromkeys(rots):
            if (anchor, rot) == chosen:
                continue
            # Clear whichever way it ends up reading: the ship step's flip
            # (SR-2209) reverses a label left along its own stub, and is refused
            # when the reversed text lands on something — the label then ships
            # struck through by its own wire.
            if any(occ.collides(_label_bbox(lab.net, anchor, rot, j, hexn),
                                net=lab.net, exempt_key=own, kinds=clear)
                   for j in dict.fromkeys((just, "left", "right"))):
                continue
            if crossings_either_way(lab.net, anchor, rot, others, hexn):
                continue
            if anchor != pin and _reads_back_along_stub(rot, just, outward):
                continue
            yield anchor, rot


def repose_crossed_slides(
    moves: list,                    # the slide's ``moves_out`` records
    geometry: Geometry,
    occ,                            # the slide's occupancy, as the slide left it
    label_owner: dict,              # id(LabelGlyph) → (ref, pad)
    pin_outward,
    score_fn: Callable[[], tuple | None],
    *,
    horizontal_only: bool = False,
    diag=None,
) -> int:
    """Offer each slid label a foreign wire still crosses a pose of the slide's
    own search that no foreign wire crosses. Returns the number re-posed.

    Runs after the slide's guard (whole-pass keep, revert, or per-label
    salvage), on the moves still applied. A candidate is one the slide could
    have taken: an anchor on ``_LABEL_SLIDE_MM`` along the pin's outward axis
    whose stub clears foreign bodies / pins / glyphs / wires, at a rotation
    whose box clears the slide's HARD kinds — and, here, part bodies and every
    other label as finally posed. The first such candidate whose ink no foreign
    wire crosses is tried, in the slide's order (shortest slide first); it is
    kept only when ``score_fn`` (the stage guard's serialized lex) is no worse
    than with the pose the slide chose, so a re-pose can never cost a tier.
    """
    if not AVOID_FOREIGN_WIRE_CROSSING or not moves:
        return 0
    hexn = getattr(geometry, "hex_label_nets", frozenset())
    best: tuple | None = None
    trials = 0
    reposed = 0
    for lab, pin, _old_rot, new_at, new_rot, stub in moves:
        if lab.at != new_at or lab.rotation != new_rot:
            continue                                # the guard took this slide back
        if new_at == pin:
            continue                # turned at its pin: later passes re-turn those
        just = _glyph_justify(lab)
        if not crossings_of_pose(lab.net, lab.at, int(lab.rotation), just,
                                 geometry.wires, hexn):
            continue
        own = label_owner.get(id(lab))
        if own is None:
            continue
        if best is None:
            try:
                best = score_fn()
            except Exception:
                best = None
            if best is None:
                return reposed
        stub_at = (next(k for k, w in enumerate(geometry.wires) if w is stub)
                   if stub is not None else None)
        for anchor, rot in _clear_poses(lab, pin, (new_at, int(new_rot)), own,
                                        pin_outward(*own), occ,
                                        [w for w in geometry.wires if w is not stub],
                                        hexn, horizontal_only):
            new_stub = (WireSeg(a=pin, b=anchor, net=lab.net)
                        if anchor != pin else None)
            if trials >= REPOSE_TRIAL_CAP:
                return reposed
            trials += 1
            _swap_stub(geometry.wires, stub_at, stub, new_stub)
            lab.at, lab.rotation = anchor, float(rot)
            try:
                cand = score_fn()
            except Exception:
                cand = None
            if cand is not None and cand <= best:
                best = cand
                reposed += 1
                occ.add(_label_bbox(lab.net, anchor, rot, just, hexn),
                        net=lab.net, key=own, kind="label")
                if diag is not None:
                    diag.record(
                        component="label_slide", subject=lab.net,
                        decision="reposed", rule="label_off_foreign_wire",
                        rationale=f"{lab.net} {new_at} rot {int(new_rot)} lay "
                                  f"across a foreign wire → {anchor} rot {rot} "
                                  f"(lex {cand})")
                break
            _swap_stub(geometry.wires, stub_at, new_stub, stub)
            lab.at, lab.rotation = new_at, new_rot
    return reposed


def repose_after_slide(moves, geometry: Geometry, occ, label_owner, pin_outward,
                       lex_of_text, parts, catalog, driven_power_nets, *,
                       horizontal_only: bool = False, diag=None) -> int:
    """:func:`repose_crossed_slides` scored on the guarded slide's own frame:
    ``lex_of_text`` (the stage's ``_hard_of``) of the sheet serialized exactly as
    the slide guard serializes it."""
    from ..serialize import serialize

    def _lex():
        return lex_of_text(serialize(
            geometry, parts, catalog, driven_power_nets=driven_power_nets,
            destack_annotations=False, snap_wires=False))
    return repose_crossed_slides(moves, geometry, occ, label_owner, pin_outward, _lex,
                                 horizontal_only=horizontal_only, diag=diag)
