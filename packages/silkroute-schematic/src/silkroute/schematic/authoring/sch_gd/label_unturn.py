"""SR-2985 — return a pin label the slide stood up for a graze the shipped sheet
does not have, LAST, on the build that ships.

A plain label at a left-side pin tip is posed ``(at x y 180) (justify left)``.
KiCad reads a horizontal label's direction from ``justify`` (SR-2209), so at slide
time its text is modelled running back along the pin line into the label's OWN
part. The guarded slide reads that as a body graze and turns the label vertical
at its pin, or slides it out on a stub and stands it up there; a neighbour then
collides with it and does the same. The ship step (SR-2209) turns the at-pin pose
outward, so the graze the label was moved for is not on the sheet a user
receives — on the 101 routine goldens 17 labels ship vertical for it (6 at the
pin, 11 on a stub).

Fixing the slide's own test was measured and refused (SR-2985: 4 of 10 moved
sheets worse — what is clear at slide time does not predict what the ship flip
meets). So this is SR-2461's ship-step repair (``label_uncross``) pointed at that
population, judged on the sheet as it ships.

**Which labels.** A plain per-pin label, reading vertically, that

* stands on the tip of its own pin, or at the free end of a pure stub drawn
  from that tip along the pin's axis (``label_uncross._slide_stub``);
* whose pin is horizontal;
* whose footprint at the tip, read INWARD along the pin, enters its own part's
  body (the graze the slide moved it for);
* and whose text zone at the tip, read OUTWARD, clears the obstacle pool
  (``label_uncross._zone_blocked``: nothing blocking by the scorer's graze
  threshold, no wire under it; the pin's own tip, stub and name, and the slide
  stub it leaves, are its own).

**The move.** Back to the pin tip, horizontal, reading outward; a slide stub is
removed.

**Keep rule** — ``label_uncross``'s, with the progress term this population
needs. The sheet is scored in both lenses after each move, and the move is kept
only when the label has no foreign wire across it, is named in no LETHAL / HARD
/ SOFT finding it was not named in before, neither lens gains a LETHAL or a
HARD, neither lex is worse, and the sheet's crossing count does not rise. A
label whose outward pose lands on something (a flag placed after the slide, a
neighbour's text) is simply left where it was. When a move is kept the SR-2209
flip is offered once more, under ``label_uncross``'s rule.

``UNTURN_LABELS = False`` restores the previous ship step. A sheet with no
vertical per-pin label is not serialized; one with any costs one score, plus
one per candidate up to :data:`_MAX_TRIES`.
"""
from __future__ import annotations

from collections import Counter

from .label_repose import _EPS, _overlaps, _seg_box
from .label_uncross import (
    _at_point,
    _near,
    _offer_flip_again,
    _outward_pose,
    _Sheet,
    _slide_stub,
    _text_zone,
    _zone_blocked,
)

#: Master switch. False ⇒ the ship step as it was before this pass.
UNTURN_LABELS = True
#: Scored candidates per sheet.
_MAX_TRIES = 16


def _vertical_pin_label(lab, hex_nets) -> bool:
    return (getattr(lab, "owner", None) is not None
            and not getattr(lab, "is_port", False)
            and lab.net not in hex_nets
            and round(lab.rotation) % 180 == 90)


def any_turned_label(geometry) -> bool:
    """Cheap IR pre-test: is any plain per-pin label drawn vertically?"""
    hexn = getattr(geometry, "hex_label_nets", frozenset())
    return any(_vertical_pin_label(lab, hexn) for lab in geometry.labels)


def _pin_outward(pool, owner, pin):
    """``(outward unit vector, pin-line box)`` of ``owner``'s pin whose tip is
    ``pin``, when that pin is HORIZONTAL; None otherwise. Read off the pool's
    pin-line box (tip to body-edge root, inflated on every side by the same half
    width)."""
    from ..sch.obstacle_pool import _PIN_STUB_HALF_MM, Kind
    name = f"{owner[0]}.{owner[1]}"
    for ob in pool.iter_kind(Kind.PIN_STUB):
        if ob.name != name or not _near(ob.anchor, pin):
            continue
        x0, y0, x1, y1 = ob.bbox
        length = (x1 - x0) - 2 * _PIN_STUB_HALF_MM
        if length <= _EPS or (y1 - y0) - 2 * _PIN_STUB_HALF_MM > _EPS:
            return None                                   # vertical or zero-length
        return ((-1, 0) if abs(pin[0] - (x0 + _PIN_STUB_HALF_MM)) <= _EPS else (1, 0)), ob.bbox
    return None


def _where(geometry, pool, i: int):
    """``(pin, stub, outward, pin-line box)`` when label ``i`` stands on the tip
    of its own horizontal pin (``stub`` None; the tip carries no wire of its
    net) or at the free end of a pure stub drawn from that tip along the pin's
    axis. None otherwise."""
    lab = geometry.labels[i]
    at = tuple(lab.at)
    line = _pin_outward(pool, lab.owner, at)
    if line is not None:
        if any(w.net == lab.net and (_near(w.a, at) or _near(w.b, at)) for w in geometry.wires):
            return None                                   # the tip carries a wire
        return at, None, *line
    found = _slide_stub(geometry, pool, i)
    if found is None:
        return None
    stub, pin = found
    line = _pin_outward(pool, lab.owner, pin)
    if line is None or abs(at[1] - pin[1]) > _EPS or (at[0] - pin[0]) * line[0][0] <= 0:
        return None                                       # not along the pin's axis
    return pin, stub, *line


def _candidate(geometry, pool, i: int, uuid: str, hex_nets):
    """``(pin, rotation, justify, stub)`` for label ``i`` under the module's
    "which labels" rule, or None. ``stub`` is the slide stub to remove (None for
    a label already on its pin tip)."""
    from ..sch.obstacle_pool import Kind
    from .layer1_geometry.wire_label import _label_bbox
    lab = geometry.labels[i]
    where = _where(geometry, pool, i) if _vertical_pin_label(lab, hex_nets) else None
    if where is None:
        return None
    pin, stub, outward, pin_line = where
    rot, justify = _outward_pose(outward)
    inward = _label_bbox(lab.net, pin, rot, "" if justify == "right" else "right", hex_nets)
    # Its own part's body is the one its pin line runs into (the pool names a
    # body by its library symbol, not its reference).
    if not any(_overlaps(pin_line, ob.bbox) and _overlaps(inward, ob.bbox)
               for ob in pool.iter_kind(Kind.BODY)):
        return None                                       # no own-body graze to undo
    exempt = {uuid} | _at_point(pool, pin, (Kind.PIN_TIP, Kind.PIN_STUB, Kind.PIN_TEXT))
    if stub is not None:
        box = _seg_box(stub.a, stub.b)
        exempt |= {w.uuid for w in pool.iter_kind(Kind.WIRE_SEGMENT)
                   if _overlaps(w.bbox, box, -_EPS)
                   and w.bbox[2] - w.bbox[0] <= abs(stub.a[0] - stub.b[0]) + 4 * _EPS
                   and w.bbox[3] - w.bbox[1] <= abs(stub.a[1] - stub.b[1]) + 4 * _EPS}
    if _zone_blocked(pool, _text_zone(lab, pin, rot, justify, hex_nets), exempt):
        return None
    return pin, rot, justify, stub


def _kept(new, old, i: int) -> bool:
    """The keep rule: label ``i`` uncrossed and named in nothing new, neither
    lens gains a LETHAL or a HARD, neither lex worse, no crossing gained."""
    return (new is not None and not new.crossed.get(i)
            and not (new.named.get(i, Counter()) - old.named.get(i, Counter()))
            and all(a <= b for a, b in zip(new.prod[:2], old.prod[:2], strict=True))
            and all(a <= b for a, b in zip(new.eye[:2], old.eye[:2], strict=True))
            and new.prod <= old.prod and new.eye <= old.eye and new.n <= old.n)


def unturn_labels(geometry, parts, catalog, circuit,
                  driven_power_nets=frozenset(), diag=None) -> list[str]:
    """Return every label under the module's rule to its pin tip, horizontal and
    reading outward, keeping each move only under the keep rule. Mutates
    ``geometry.labels`` (``at``, ``rotation``, ``justify``) and removes a
    returned label's slide stub from ``geometry.wires``. Returns the nets of the
    kept moves."""
    if not UNTURN_LABELS or not any_turned_label(geometry):
        return []
    sheet = _Sheet(geometry, parts, catalog, circuit, driven_power_nets)
    try:
        best = sheet.read()
    except Exception:
        return []
    hexn = getattr(geometry, "hex_label_nets", frozenset())
    moved: list[str] = []
    tries = 0
    for i, lab in enumerate(geometry.labels):
        if tries >= _MAX_TRIES:
            break
        cand = _candidate(geometry, best.pool, i, sheet.uuid_at[i], hexn)
        if cand is None:
            continue
        pin, rot, justify, stub = cand
        snapshot = (lab.at, lab.rotation, lab.justify)
        stub_at = (next(k for k, w in enumerate(geometry.wires) if w is stub)
                   if stub is not None else None)
        if stub_at is not None:
            del geometry.wires[stub_at]
        lab.at, lab.rotation, lab.justify = pin, float(rot), justify
        tries += 1
        try:
            new = sheet.read()
        except Exception:
            new = None
        if _kept(new, best, i):
            if diag is not None:
                diag.record(
                    component="label_unturn", subject=lab.net, decision="moved",
                    rule="label_turned_for_own_body",
                    rationale=f"{lab.net} {snapshot[0]} rot {int(snapshot[1])} → its pin "
                              f"{pin} rot {rot}, reading outward"
                              f"{' (slide stub removed)' if stub is not None else ''}")
            best = new
            moved.append(lab.net)
            continue
        lab.at, lab.rotation, lab.justify = snapshot
        if stub_at is not None:
            geometry.wires.insert(stub_at, stub)
    if moved:
        _offer_flip_again(sheet, best, circuit, diag)
    return sorted(moved)
