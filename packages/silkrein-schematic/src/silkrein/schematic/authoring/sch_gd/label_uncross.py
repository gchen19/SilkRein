"""SR-2461 — take a plain label off the foreign wire that crosses its text, LAST,
on the build that ships.

``sch.label_crossed_by_foreign_wire`` reports a plain net label whose text a
foreign net's wire crosses the short way. On tps546c23 two labels carry three
such crossings, and neither can be repaired where it is posed:

* **U1's ``PMB_DATA``** is moved by the guarded label slide. The slide models a
  left-side pin label as reading INTO its part (KiCad takes the direction from
  ``justify``, SR-2209), so ``PMB_CLK`` one pin down "grazes a body" and is turned
  vertical at its pin; ``PMB_DATA`` then collides with that vertical label at
  every horizontal pose and takes the first clear one — vertical on a 2.54 mm
  stub, across ADDR0's run and RT's stub. Later the legibility refine turns
  ``PMB_CLK`` back and the ship step's flip makes it read outward: the reason
  ``PMB_DATA`` left its pin is gone from the shipped sheet, and nothing returns
  it. SR-2862's re-pose runs right after the slide, while the neighbour is still
  vertical, and finds every horizontal pose blocked.
* **``SMB_ALERT``** is a port label at its wire's corner. Every pose at that
  corner lies along one leg of its own wire or across ADDR0; a point 2.54 mm
  along its own wire is clear.

Both are judged here, after SR-2209's flip and SR-2419's re-pose, on the sheet as it
ships. For each plain label the reporter still finds crossed:

A. **a per-pin label at the end of a slide stub** goes back to the pin tip,
   reading outward, and the stub is removed;
B. **a label anchored on its own net's wire** (no owning pin: a port label) is
   walked along that wire, nearest point first up to :data:`WALK_MAX_MM`, at a
   pose whose text does not run along the wire;
C. **any of them, when neither is kept**, is turned to its other side where it
   stands (:mod:`.label_side_swap`, #914).

A candidate must clear the obstacle pool before it is tried (``label_repose``'s
rule: nothing blocking under the text zone by the scorer's graze threshold, no
wire under it at all; the pin's own tip, stub and text are the label's own).
It is then applied and the sheet SCORED in both lenses; the move is
kept only when the label has no crossing left, is named in no LETHAL / HARD /
SOFT finding it was not named in before, neither lens gains a LETHAL or a HARD,
neither lex is worse, and the sheet's crossing count strictly drops. When a move
is kept the SR-2209 flip is offered once more — a label whose flip the moved label
was blocking (tps546c23's ``ADDR1``) — and kept only if it adds no crossing.

Out of scope, by measurement of what tps546c23 needs: a label turned at its pin
(``label_unturn``, SR-2985, returns the ones the slide stood up for an own-body
graze, whether a wire crosses them or not),
a label on a wire it does not end (a trunk label mid-run is walked like a port
label, but a label at a dangling stub end is left alone), and the wire router's
own labels. ``UNCROSS_LABELS = False`` reproduces the flip + re-pose alone.

A sheet with no crossed label costs one pass over the IR's wires and is not
serialized.
"""
from __future__ import annotations

import copy
import itertools
import tempfile
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

from . import work_bound
from .label_repose import _BLOCKING, _EPS, _on_segment, _overlaps, _seg_box
from .label_side_swap import side_swap_candidates

#: Master switch. False ⇒ the ship step as it was before this pass.
UNCROSS_LABELS = True
#: Furthest a wire-anchored label is walked along its own wire (mm, 1.27 mm steps).
WALK_MAX_MM = 7.62
_STEP = 1.27
#: Scored candidates per label before it is left where it was.
_MAX_TRIES = 3
#: An own-net wire may run under at most this much of a candidate's text (mm):
#: the struck rule's own floor (``label_struck_by_own_wire``).
_ALONG_OWN_MAX_MM = 0.5
_KIND = "label_crossed_by_foreign_wire"


def _near(p, q) -> bool:
    return abs(p[0] - q[0]) <= _EPS and abs(p[1] - q[1]) <= _EPS


def _ir_wires(geometry) -> list:
    """The IR's conductors as ``(net, a, b)`` records: routed wires plus every
    power glyph's stub and flag stub (the serializer draws those too)."""
    out = list(geometry.wires)
    for ps in geometry.power_symbols:
        for poly in (getattr(ps, "stub", None) or [], getattr(ps, "flag_stub", None) or []):
            out.extend(SimpleNamespace(net=ps.net, a=tuple(a), b=tuple(b))
                       for a, b in itertools.pairwise(poly))
    return out


def any_label_crossed(geometry) -> bool:
    """Cheap IR pre-test: does a foreign conductor cross any plain label's ink?
    (The slide's own geometry, ``label_wire_crossing.crossings_of_pose``.) False
    means the pass does not serialize the sheet at all."""
    from .layer1_geometry.label_wire_crossing import crossings_of_pose
    hexn = getattr(geometry, "hex_label_nets", frozenset())
    wires = _ir_wires(geometry)
    return any(lab.net not in hexn
               and crossings_of_pose(lab.net, lab.at, int(lab.rotation),
                                     lab.justify or "left", wires, hexn)
               for lab in geometry.labels)


def _outward_pose(outward) -> tuple[int, str]:
    """``(rotation, justify)`` of a plain label whose text grows along
    ``outward`` (KiCad reads the direction from justify: left is +X / -Y)."""
    from .occupancy import rotation_for_label_outward
    ox, oy = outward
    return rotation_for_label_outward(outward), ("right" if (ox < 0 or oy > 0) else "")


def _text_zone(lab, anchor, rot: int, justify: str, hex_nets):
    from ..sch.boundary_score_api import _label_text_zone
    from .layer1_geometry.wire_label import _label_bbox
    bb = _label_bbox(lab.net, anchor, rot, justify, hex_nets)
    return _label_text_zone(SimpleNamespace(bbox=bb, anchor=anchor, rotation_deg=rot,
                                            justify=justify or "left"))


def _pin_tip_at(pool, p) -> bool:
    from ..sch.obstacle_pool import Kind
    here = _seg_box(p, p)
    return any(_overlaps(here, ob.bbox, -_EPS) for ob in pool.iter_kind(Kind.PIN_TIP))


def _at_point(pool, p, kinds) -> set[str]:
    """uuids of the pool obstacles of ``kinds`` that touch point ``p``."""
    here = _seg_box(p, p)
    return {ob.uuid for ob in pool.iter_obstacles()
            if ob.kind in kinds and _overlaps(here, ob.bbox, -_EPS)}


def _zone_blocked(pool, zone, exempt: set) -> bool:
    """``label_repose._zone_blocked`` with an explicit exemption set: a blocking
    obstacle under the text zone by the cosmetic threshold, or any wire under it."""
    from ..sch.boundary_score import DEFAULT_COSMETIC_AREA_THRESHOLD_MM2 as _GRAZE
    from ..sch.boundary_score_model import _overlap_area
    from ..sch.obstacle_pool import Kind
    for ob in pool.iter_obstacles():
        if ob.uuid in exempt:
            continue
        if ob.kind.value in _BLOCKING and _overlap_area(zone, ob.bbox) >= _GRAZE:
            return True
        if ob.kind is Kind.WIRE_SEGMENT and _overlap_area(zone, ob.bbox) > 0.0:
            return True
    return False


def _pin_pose(geometry, pool, i: int, uuid: str, stub, pin, hex_nets) -> list[tuple]:
    """Class A candidate: label ``i`` at ``pin`` reading outward, when its text
    zone there is clear of everything but its own pin and the stub it leaves."""
    from ..sch.obstacle_pool import Kind
    lab = geometry.labels[i]
    rot, justify = _outward_pose((lab.at[0] - pin[0], lab.at[1] - pin[1]))
    exempt = ({uuid}
              | _at_point(pool, pin, (Kind.PIN_TIP, Kind.PIN_STUB, Kind.PIN_TEXT))
              | {w.uuid for w in pool.iter_kind(Kind.WIRE_SEGMENT)
                 if _overlaps(w.bbox, _seg_box(stub.a, stub.b), -_EPS)
                 and _overlaps(_seg_box(stub.a, stub.b), w.bbox, -_EPS)
                 and w.bbox[2] - w.bbox[0] <= abs(stub.a[0] - stub.b[0]) + 4 * _EPS
                 and w.bbox[3] - w.bbox[1] <= abs(stub.a[1] - stub.b[1]) + 4 * _EPS})
    zone = _text_zone(lab, pin, rot, justify, hex_nets)
    return [] if _zone_blocked(pool, zone, exempt) else [(pin, rot, justify)]


def _stub_and_pin(geometry, lab):
    """``(stub, pin)``: the one same-net wire at ``lab``'s anchor and its far end,
    when the label stands at one END of that wire and the wire is axis-aligned."""
    at = tuple(lab.at)
    touching = [w for w in geometry.wires if w.net == lab.net and _on_segment(at, w.a, w.b)]
    if len(touching) != 1:
        return None
    stub = touching[0]
    pin = tuple(stub.b) if _near(stub.a, at) else tuple(stub.a) if _near(stub.b, at) else None
    if (pin is None or _near(pin, at)
            or (abs(pin[0] - at[0]) > _EPS and abs(pin[1] - at[1]) > _EPS)):
        return None                              # mid-wire, zero-length or diagonal
    return stub, pin


def _slide_stub(geometry, pool, i: int):
    """Class A: ``(stub, pin)`` when label ``i`` is a per-pin label standing at
    the free end of a stub drawn from its pin tip — the only same-net wire at
    either end, and the only label on it. None otherwise."""
    lab = geometry.labels[i]
    found = _stub_and_pin(geometry, lab) if getattr(lab, "owner", None) is not None else None
    if found is None:
        return None
    stub, pin = found
    pure = (
        # the pin end carries no more wire: a pure stub
        not any(w is not stub and w.net == lab.net and _on_segment(pin, w.a, w.b)
                for w in geometry.wires)
        and not any(o is not lab and _on_segment(tuple(o.at), stub.a, stub.b)
                    for o in geometry.labels)
        and _pin_tip_at(pool, pin))
    return (stub, pin) if pure else None


def _walk_points(geometry, lab) -> list[tuple[float, float]]:
    """Class B: the 1.27 mm points of the label's own net's wires within
    :data:`WALK_MAX_MM` of its anchor ALONG the wire, nearest first (then x, y)."""
    own = [w for w in geometry.wires if w.net == lab.net]
    pts: dict[tuple, set] = {}

    def _key(p):
        return (round(p[0], 2), round(p[1], 2))

    for w in own:
        (ax, ay), (bx, by) = w.a, w.b
        if abs(ax - bx) > _EPS and abs(ay - by) > _EPS:
            continue
        n = max(1, round((abs(bx - ax) + abs(by - ay)) / _STEP))
        run = [(ax + (bx - ax) * k / n, ay + (by - ay) * k / n) for k in range(n + 1)]
        for p, q in itertools.pairwise(run):
            pts.setdefault(_key(p), set()).add(_key(q))
            pts.setdefault(_key(q), set()).add(_key(p))
    start = _key(lab.at)
    if start not in pts:
        return []
    dist = {start: 0.0}
    frontier = [start]
    while frontier:
        nxt = []
        for p in frontier:
            for q in sorted(pts[p]):
                d = dist[p] + abs(p[0] - q[0]) + abs(p[1] - q[1])
                if q not in dist and d <= WALK_MAX_MM + 1e-6:
                    dist[q] = d
                    nxt.append(q)
        frontier = nxt
    return [p for p in sorted(dist, key=lambda p: (round(dist[p], 2), p)) if p != start]


def _walk_candidates(geometry, pool, i: int, uuid: str, hex_nets) -> list[tuple]:
    """Class B candidates ``(anchor, rotation, justify)`` for label ``i``: a point
    of its own wire no foreign conductor touches, at a pose whose text zone no
    own-net wire runs under and that clears the pool. Empty when moving the
    label would leave a wire end dangling (it sits at a stub's free end)."""
    from ..sch.obstacle_pool import Kind
    lab = geometry.labels[i]
    if getattr(lab, "owner", None) is not None:
        return []
    at = tuple(lab.at)
    own = [w for w in geometry.wires if w.net == lab.net]
    ends = [w for w in own if _near(w.a, at) or _near(w.b, at)]
    through = [w for w in own if _on_segment(at, w.a, w.b) and w not in ends]
    if not (ends or through):
        return []
    if len(ends) == 1 and not through and not _pin_tip_at(pool, at):
        return []
    foreign = [w for w in _ir_wires(geometry) if w.net != lab.net]
    out = []
    for pt in _walk_points(geometry, lab):
        if any(_on_segment(pt, w.a, w.b) for w in foreign):
            continue
        exempt = {uuid} | _at_point(pool, pt, (Kind.WIRE_SEGMENT,))
        for rot, justify in ((0, ""), (0, "right"), (90, ""), (90, "right")):
            zone = _text_zone(lab, pt, rot, justify, hex_nets)
            axis = 0 if rot == 0 else 1
            if any(_overlaps(zone, _seg_box(w.a, w.b))
                   and (min(zone[axis + 2], max(w.a[axis], w.b[axis]))
                        - max(zone[axis], min(w.a[axis], w.b[axis]))) > _ALONG_OWN_MAX_MM
                   for w in own):
                continue                                  # text along its own wire
            if _zone_blocked(pool, zone, exempt):
                continue
            keep_rot = int(lab.rotation) % 360 if (int(lab.rotation) - rot) % 180 == 0 else rot
            out.append((pt, keep_rot, justify))
    return out


class _Sheet:
    """Serialize-and-score in both lenses, as ``label_repose._Scorer`` serializes
    (private copy, A4, page centring off so the pool shares the IR's frame)."""

    def __init__(self, geometry, parts, catalog, circuit, driven_power_nets):
        self.geometry, self.parts, self.catalog = geometry, parts, catalog
        self.circuit, self.driven = circuit, driven_power_nets
        from ..sch.uuids import deterministic_uuid
        self.uuid_at = {i: deterministic_uuid(f"label/{i}/{lab.net}")
                        for i, lab in enumerate(geometry.labels)}
        self.index_of = {u: i for i, u in self.uuid_at.items()}

    def read(self) -> SimpleNamespace:
        from ...schematic_inspect import EYEBALL_SCORE_KWARGS
        from ..sch.boundary_score import Tier, score_schematic
        from ..sch.obstacle_pool_parser import build_pool_from_sch
        from .serialize import serialize_to_file
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "uncross.kicad_sch"
            serialize_to_file(copy.deepcopy(self.geometry), self.parts, self.catalog, p,
                              paper="A4", driven_power_nets=self.driven, center_on_page=False)
            prod = score_schematic(p, spec=self.circuit).lex_tuple()
            # SR-3140: the split-crossing reporter is held out — this keep rule
            # compares the whole eyeball lex, and a reporter must not decide it.
            eye = score_schematic(p, spec=self.circuit, **{
                **EYEBALL_SCORE_KWARGS, "detect_split_wire_crossings": False})
            pool = build_pool_from_sch(p)
        crossed: Counter = Counter()
        named: dict[int, Counter] = {}
        for v in eye.all():
            if v.tier not in (Tier.LETHAL, Tier.HARD, Tier.SOFT):
                continue
            for u in v.items:
                if u in self.index_of:
                    if v.kind.value == _KIND:
                        crossed[self.index_of[u]] += 1
                    else:
                        named.setdefault(self.index_of[u], Counter())[v.kind.value] += 1
        return SimpleNamespace(prod=prod, eye=eye.lex_tuple(), pool=pool, crossed=crossed,
                               named=named, n=sum(crossed.values()))


def _no_worse(new, old) -> bool:
    """Neither lens gains a LETHAL or a HARD, neither lex is worse, and the
    sheet's crossing count strictly drops."""
    return (all(a <= b for a, b in zip(new.prod[:2], old.prod[:2], strict=True))
            and all(a <= b for a, b in zip(new.eye[:2], old.eye[:2], strict=True))
            and new.prod <= old.prod and new.eye <= old.eye and new.n < old.n)


@work_bound.stage("label_uncross")
def uncross_labels(geometry, parts, catalog, circuit,
                   driven_power_nets=frozenset(), diag=None) -> list[str]:
    """Move every plain label a foreign wire crosses to its first candidate that
    is kept under the rules in the module docstring. Mutates ``geometry.labels``
    (``at``, ``rotation``, ``justify``) and removes a returned label's slide stub
    from ``geometry.wires``. Returns the nets of the kept moves."""
    if not UNCROSS_LABELS or not geometry.labels or not any_label_crossed(geometry):
        return []
    sheet = _Sheet(geometry, parts, catalog, circuit, driven_power_nets)
    try:
        best = sheet.read()
    except Exception:
        return []
    if not best.n:
        return []
    hexn = getattr(geometry, "hex_label_nets", frozenset())
    moved: list[str] = []
    for i in sorted(best.crossed):
        lab = geometry.labels[i]
        uuid = sheet.uuid_at[i]
        slide = _slide_stub(geometry, best.pool, i)
        if slide is not None:
            stub, pin = slide
            cands = _pin_pose(geometry, best.pool, i, uuid, stub, pin, hexn)
        else:
            stub = None
            cands = _walk_candidates(geometry, best.pool, i, uuid, hexn)
        snapshot = (lab.at, lab.rotation, lab.justify)
        stub_at = (next(k for k, w in enumerate(geometry.wires) if w is stub)
                   if stub is not None else None)
        tries = [(*c, stub_at) for c in cands[:_MAX_TRIES]] + [
            (*c, None) for c in side_swap_candidates(geometry, best.pool, i, uuid, hexn)]
        for anchor, rot, justify, drop in work_bound.each("label_uncross", tries):
            if drop is not None:
                del geometry.wires[stub_at]
            lab.at, lab.rotation, lab.justify = anchor, float(rot), justify
            try:
                new = sheet.read()
            except Exception:
                new = None
            if (new is not None and not new.crossed.get(i)
                    and not (new.named.get(i, Counter()) - best.named.get(i, Counter()))
                    and _no_worse(new, best)):
                if diag is not None:
                    how = ("back at its pin" if drop is not None else
                           "read the other way" if anchor == snapshot[0] else "along its wire")
                    diag.record(
                        component="label_uncross", subject=lab.net, decision="moved",
                        rule=_KIND,
                        rationale=f"{lab.net} {snapshot[0]} rot {int(snapshot[1])} lay "
                                  f"across a foreign wire → {anchor} rot {rot} "
                                  f"({how}; "
                                  f"crossings {best.n} → {new.n})")
                best = new
                moved.append(lab.net)
                break
            lab.at, lab.rotation, lab.justify = snapshot
            if drop is not None:
                geometry.wires.insert(drop, stub)
    if moved:
        _offer_flip_again(sheet, best, circuit, diag)
    return sorted(moved)


def _offer_flip_again(sheet: _Sheet, best, circuit, diag) -> None:
    """SR-2209's flip once more, for a label whose flip a moved label was blocking;
    put back whole when it adds a crossing or costs either lens anything."""
    from .struck_label_flip import flip_struck_labels
    geometry = sheet.geometry
    before = [lab.justify for lab in geometry.labels]
    try:
        flipped = flip_struck_labels(geometry, sheet.parts, sheet.catalog, circuit,
                                     driven_power_nets=sheet.driven, diag=diag)
        if not flipped:
            return
        new = sheet.read()
        ok = (new.n <= best.n and new.prod <= best.prod and new.eye <= best.eye
              and all(a <= b for a, b in zip(new.eye[:2], best.eye[:2], strict=True)))
    except Exception:
        ok = False
    if not ok:
        for lab, justify in zip(geometry.labels, before, strict=True):
            lab.justify = justify
