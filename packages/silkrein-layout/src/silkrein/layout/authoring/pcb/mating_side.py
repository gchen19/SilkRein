"""#1045 — which side of a connector its mating face is on, and the turn that
points it off the board. The one rule for the automatic edge arrangement
(:func:`.connector_edges.facing_rotation`), for a part's own ``edge``
(:func:`.placer_constraints._orient_pads_outward`) and for the placer of a
``placement`` block (:func:`.floorplan.problem.edge_turns`).

A side-entry connector has its contacts at the back and its mouth at the front,
so the mating side is the side of the drawn body furthest from the contacts.
The first two used to lay the longer side along the edge first and then only
consider a 180 degree flip: a part deeper than it is wide (a JST S2B-PH, a barrel
jack) ended up with its mouth ALONG the edge.

Two things decide what "off centre" is measured on (all 8,016 connector and
terminal block footprints of KiCad 10.0.9 were read for this):

* **the drawn body**, not the placer's box. That box has room for the Reference
  text, which makes a USB-C receptacle taller than it is wide.
* **every contact, and no mounting tab.** One pad per number, or counting the
  tabs, puts the centre of a latched header or of a two-pin JST SH in the wrong
  place.

The pins of a screw terminal are about under the middle of its body and say nothing of
the side its wires go in at; where they are off it, they are nearer to that side. For
the families where that side is known, :func:`opening_of` names it (#1150).
"""
from __future__ import annotations

import re

from silkrein.parts.authoring.library_footprint import resolve_th_alias
from silkrein.parts.authoring.pcb.back_side import is_back

from . import footprint_geom as geom

#: Contacts nearer than this to the body's centre name no mating side.
MIN_OFF_CENTRE_MM = 1.0
#: Nor do contacts off centre by less than this share of the body along that
#: axis. Nearly every side-entry part is above 10 %; below it are long blocks with
#: staggered pins (a 93 mm WAGO 236: 2.65 mm, 3 %), which would be stood on end.
MIN_OFF_CENTRE_SHARE = 0.10

#: Sides this close in length are equal: drawings are rounded to 0.01 mm.
_SQUARE_MM = 0.02

#: KiCad's pad names for a mounting tab and a shield, and for a pad with no net.
_NOT_CONTACTS = frozenset({"MP", "SH", ""})

#: KiCad's screw terminals whose wire openings are on +y at rotation 0, as KiCad's 3D
#: models show them. No other family is here: which way it opens has not been looked at.
_OPENS_ON_PLUS_Y = re.compile(
    r"(?:.*:)?(?:TerminalBlock_Phoenix_(?:MKDS-(?:1|1,5|3)|PT-1,5|MPT-0,5)-\d|Altech_AK300_)")
#: A terminal block by its name: something with a side the wires go in at.
_TERMINAL = re.compile(r"TerminalBlock|(?:.*:)?(?:TerminalBlock|Altech)_")

Point = tuple[float, float]
Box = tuple[float, float, float, float]


def side_of(contacts: list[Point], body: Box) -> Point | None:
    """Unit vector, in the frame of ``contacts`` and ``body``, from the contacts to
    the mating face, or ``None`` when they show no such side."""
    if not contacts:
        return None
    best, side = 0.0, None
    for axis, unit in enumerate(((1.0, 0.0), (0.0, 1.0))):
        lo, hi = body[axis], body[axis + 2]
        off = sum(p[axis] for p in contacts) / len(contacts) - (lo + hi) / 2.0
        if (abs(off) > max(MIN_OFF_CENTRE_MM, best)
                and abs(off) >= MIN_OFF_CENTRE_SHARE * (hi - lo)):
            sign = -1.0 if off > 0 else 1.0
            best, side = abs(off), (sign * unit[0], sign * unit[1])
    return side


def opening_of(footprint: str, back: bool = False) -> Point | None:
    """The side the wires go in at of a screw terminal of a known family, in the frame of
    its footprint as the board has it: KiCad's flip to the ``back`` negates y."""
    name = resolve_th_alias(footprint) or footprint or ""
    if not _OPENS_ON_PLUS_Y.match(name):
        return None
    return (0.0, -1.0) if back else (0.0, 1.0)


def is_terminal(footprint: str) -> bool:
    """Whether the name of ``footprint`` says that it is a terminal block."""
    return bool(_TERMINAL.match(resolve_th_alias(footprint) or footprint or ""))


def is_antenna(footprint: str) -> bool:
    """Whether ``footprint`` is a printed or chip antenna of KiCad's. One with the role of a
    connector has nothing that mates with it, so its pads name no side to turn outward."""
    return (footprint or "").startswith("RF_Antenna:")


def turn_outward(side: Point, outward: Point) -> float:
    """The turn (0/90/180/270) that points ``side`` along ``outward``, an edge's
    outward normal."""
    return max((0.0, 90.0, 180.0, 270.0),
               key=lambda rot: _dot(geom._rotate2(*side, rot), outward))


def turn_along(contacts: list[Point], body: Box, outward: Point) -> float:
    """0 or 90: the turn that lays the longer side of ``body`` along the edge with
    normal ``outward``. A square one (a 1x02 socket, 1.27 mm pitch) lies with its
    row of contacts along the edge; with no row either, 0."""
    x0, y0, x1, y1 = body
    longer = (x1 - x0) - (y1 - y0)
    if abs(longer) <= _SQUARE_MM and contacts:
        xs, ys = zip(*contacts, strict=True)
        longer = (max(xs) - min(xs)) - (max(ys) - min(ys))
    if outward[0]:                                      # a left or right edge
        longer = -longer
    return 0.0 if longer >= -_SQUARE_MM else 90.0


def contacts_of(pads: list[tuple[str, Point]]) -> list[Point]:
    """Where the contacts among ``(number, centre)`` ``pads`` are: every pad but the
    mounting tabs and shields, or every pad when there is nothing else."""
    return [at for num, at in pads if num not in _NOT_CONTACTS] or [at for _, at in pads]


def mating_side(part) -> Point | None:
    """:func:`opening_of` or else :func:`side_of` a spec part, in its footprint's own
    frame. ``None`` for a vertical pin header."""
    return (opening_of(part.footprint, is_back(part))
            or side_of(_contacts(part), geom.body_bbox_local(part)))


def facing_warnings(parts, edges) -> list[str]:
    """A warning that names the terminal blocks among ``parts`` that were sent to an edge
    (``edges``: their refs) and whose side for the wires is not known: the family is not
    listed. Its pads are no evidence (see the module text), so a guess from them is none."""
    refs = sorted(p.ref for p in parts if p.ref in edges and is_terminal(p.footprint)
                  and opening_of(p.footprint, is_back(p)) is None)
    if not refs:
        return []
    said = (f"edge: which side the wires go in at is not known for {', '.join(refs)}: it may "
            "lie so that its openings point along the edge or into the board. Look at the board, "
            "and turn it with pcb_rotation_deg and pcb_at_mm if they do.")
    return [said]


def mating_rotation(part, outward: Point) -> float | None:
    """The turn that points ``part``'s mating face along ``outward``, or ``None``
    when it has no mating side."""
    side = mating_side(part)
    return None if side is None else turn_outward(side, outward)


def along_rotation(part, outward: Point) -> float:
    """:func:`turn_along` for a spec part, on its drawn body."""
    return turn_along(_contacts(part), geom.body_bbox_local(part), outward)


def _contacts(part) -> list[Point]:
    return contacts_of([(str(p[0]), p[1]) for p in geom.catalog_entry(part)["pads"]])


def _dot(a: Point, b: Point) -> float:
    return a[0] * b[0] + a[1] * b[1]
