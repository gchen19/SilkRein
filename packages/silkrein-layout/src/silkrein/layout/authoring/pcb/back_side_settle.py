"""A part the placer moves to the back is a back-side part from then on (SR-3513).

Three placer paths decide a part's side after it has been packed as a
front-side part: a ``side="opposite"`` companion, ``relocate_backside`` and the
enclosure head-room flip. A back-side footprint is the front-side one mirrored
(:mod:`silkrein.parts.authoring.pcb.back_side`), so from the moment of that
decision the part's pads are somewhere else: pins 1 and 3 of a SOT-23-6 change
places, 1.9 mm apart; pins 1 and 4 of a SOIC-8, 3.81 mm.

Until SR-3513 the placer kept the front-side part to the end and
``BoardPlacement.apply_to`` made the change, so the stages in between — the
legalizer, the refine, the pad-short guard, the decoupler distances and the
score the placement reports — read pads the board file does not have.

:func:`pack_on_back` makes the change before anything is packed, for the two
paths whose answer is known by then (:func:`planned_back_refs`: the
``opposite`` companions and the relocation set are in the constraints and the
config): the part is a ``layer="B.Cu"`` part through the whole cascade, so a
companion is seated and turned toward its pin with the pads it will have.

:func:`settle_on_back` makes it where the side is decided late — the enclosure
flip, which needs the final XY: the part becomes ``layer="B.Cu"`` at the
back-side pose that fills the envelope it was packed in
(``footprint_geom.back_pose_in_place``, the pose ``apply_to`` gave it). The
envelope does not move. A back-side part may already lie there (#634);
``enclosure_side_first`` then runs the cascade again.

For a chip passive a back-side part has the same pads and the same envelope
as a front-side one, so every late flip before SR-3513 places byte-identically.
"""
from __future__ import annotations

from dataclasses import replace

from silkrein.parts.authoring.pcb.back_side import is_back

from . import footprint_geom as geom

__all__ = ["pack_on_back", "parts_as_placed", "planned_back_refs", "settle_on_back"]


def planned_back_refs(cfg, constraints, by_ref: dict) -> frozenset:
    """The refs the cascade will put on the back that are known before it packs
    anything: the relocation set, and — with ``cfg.backside_opposite`` — every
    ``side="opposite"`` relative anchor between two parts of the circuit (the
    set ``_CascadePass.companions`` arrives at)."""
    refs = {r for r in (cfg.backside_relocate_refs or ()) if r in by_ref}
    if cfg.backside_opposite and constraints is not None:
        refs.update(
            ref for ref, c in constraints.fixed.items()
            if getattr(c, "relative_to", None) and (c.side or "near") == "opposite"
            and ref in by_ref and c.relative_to in by_ref)
    return frozenset(refs)


def pack_on_back(refs, parts: list, by_ref: dict) -> frozenset:
    """Make every front-side part named in ``refs`` a ``B.Cu`` part, in place,
    before it has a position. Returns the refs changed."""
    done = set()
    for i, part in enumerate(parts):
        if part.ref in refs and not is_back(part):
            parts[i] = by_ref[part.ref] = replace(part, layer="B.Cu")
            done.add(part.ref)
    return frozenset(done)


def settle_on_back(refs, parts: list, by_ref: dict, positions: dict,
                   rotations: dict, settled: frozenset = frozenset()) -> frozenset:
    """Turn every front-side part named in ``refs`` into a back-side part, in
    place: ``parts`` / ``by_ref`` get the ``B.Cu`` part, ``positions`` /
    ``rotations`` its back-side pose.

    Returns ``settled`` plus the refs changed here — the refs whose pose in
    ``positions`` is already the one the board file stores, which
    ``BoardPlacement.back_posed_refs`` carries so ``apply_to`` does not turn
    them a second time. A part the spec put on the back, or one with no
    position, is left alone."""
    done = set(settled)
    for i, part in enumerate(parts):
        ref = part.ref
        if ref not in refs or ref not in positions or is_back(part):
            continue
        positions[ref], rotations[ref] = geom.back_pose_in_place(
            part, at=positions[ref], rot_deg=rotations.get(ref, part.rotation_deg))
        parts[i] = by_ref[ref] = replace(part, layer="B.Cu")
        done.add(ref)
    return frozenset(done)


def parts_as_placed(placement, parts) -> list:
    """``parts`` as ``placement`` holds them: a part the placer settled on the
    back (``back_posed_refs``) reads as a back-side part, so its pads at
    ``placement.positions`` are the pads of the emitted file."""
    posed = getattr(placement, "back_posed_refs", None) or ()
    if not posed:
        return list(parts)
    return [replace(p, layer="B.Cu") if p.ref in posed and not is_back(p) else p
            for p in parts]
