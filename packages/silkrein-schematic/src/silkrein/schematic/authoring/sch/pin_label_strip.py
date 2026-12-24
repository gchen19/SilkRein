"""#427 — a foreign part, caption or label drawn in an IC's pin-label strip.

An IC (a part with three or more pins: the parser makes ``PIN_STUB`` obstacles only for
those) writes its pins' net names at the pin tips: a label or power glyph on the tip, or at
the dead end of a short wire run out of it. On each side of the IC those names form a
column — the *strip*: from the pin tips outward to the farthest of them, and across from the
first named pin to the last. A reader takes anything inside it as one of the IC's pin names.

The scorer prices two boxes only where they OVERLAP by area (``sub_threshold_graze`` below
0.5 mm²), so none of these is seen when it lands between the names rather than on one:

* another part's body in the strip (the decoupler snap's cap column, #427);
* another part's Reference / Value text in it — ``C2`` written beside an unnamed pin reads
  as that pin's net;
* another part's net label in it — ``PGIND`` run up against U1's ``PG`` reads ``PGIND PG``.

The strip reaches :data:`CLEARANCE_MM` past its names, so a word set right against the
column counts as in it.

Wires are not intruders: a wire runs through the strip to reach the pins it serves.

:func:`strip_intrusions` reads an obstacle pool; ``sch_gd.pin_label_strip`` adds the
shipped-sheet helpers (``text_intrusions``, ``sheet_intrusions``) the declared-motif
re-lay (``sch_gd.declared_motif_steer``) rejects a re-laid sheet with.

#443 — it is also a SCORED kind, ``pin_label_strip_intrusion``
(:func:`detect_strip_intrusions`): one violation per intruding item per strip, at
:data:`TIER`. ``score_schematic(detect_pin_label_strip=True)`` runs it; the argument
defaults OFF, so every scorer call inside emission (``_run_once``'s gates, the ship
guards, the rescue's ``diagnose(..., ink_overlaps=False)`` frame) is unchanged. The
frames that turn it on READ a sheet: ``schematic_inspect``'s production lens
(``score_schematic_report``, the MCP ``score_schematic`` tool) and, when
:data:`IN_SELECTION` is on (OFF, see its note), the lever selector's
``scoring._serialized_lex`` (and through it the registry fold, the rescue's
``_shipped_tuple`` and the declared-motif re-lay). Not the eyeball lens /
``corpus_render.diagnose``'s ink frame: selection-stage guards read that frame with its
SOFT tier held (``lever_wire_first.shipped_not_worse``), so a kind there would be a
selection input too.
"""
from __future__ import annotations

from collections import defaultdict

from .boundary_score_model import Tier, Violation, ViolationKind
from .obstacle_pool import Kind

#: #443 — the tier of ``pin_label_strip_intrusion``: SOFT. A word set beside a pin
#: name misleads the reader but overprints nothing; the overprint kinds it neighbours
#: (``annotation_over_foreign_body``, ``label_over_annotation``) are HARD, the
#: proximity ones (``annotation_crowds_foreign_part``, ``label_over_pin_text``) SOFT.
#: Measured both ways in the selector's frame (#443's PR): SOFT moves 10 of 101 picks
#: and clears 4 sheets; HARD moves 10 of the 23 carriers it was run on and clears 5 —
#: and each tier ships 2 sheets with a LETHAL / HARD more in the eye's (ink) lens,
#: kinds the selector's frame cannot see. Hence :data:`IN_SELECTION` OFF.
TIER = Tier.SOFT
#: #443 — does the lever selector's lex (``scoring._serialized_lex``) price it? OFF:
#: priced there (either tier) it moved picks into reporter kinds the selector's frame
#: is blind to (a label struck by its own wire, a wire across a lead) on 2 sheets per
#: tier. The guarded ``decap_fan_out`` lever (``sch_gd.lever_fan_out``, also OFF) is the
#: other way in. Flipping either is one flag; the measurements are in #443's PR.
IN_SELECTION: bool = False

#: How long a wire run out of a pin tip may be and still carry the pin's own name at its
#: dead end (a GND glyph drawn on a stub, U1.2 on the regulator sheet: 7.62 mm).
STUB_REACH_MM = 10.16
#: Two points closer than this are one point (the emitter's print noise is 0.0001 mm).
_AT_MM = 0.06
#: Overlap below this area is a touch, not an intrusion.
MIN_OVERLAP_MM2 = 0.05
#: The strip reaches this far past its names (out and across): a word set closer to
#: the column than half a grid step reads as part of it (``PGIND`` 1.3 mm short of U1's
#: ``PG`` reads ``PGIND PG``; a vertical ``PGIND`` against the column's end reads as
#: another of its names).
CLEARANCE_MM = 1.27

_NAME_KINDS = (Kind.LABEL, Kind.GLOBAL_LABEL, Kind.HIER_LABEL, Kind.POWER_SYMBOL)
_INTRUDER_KINDS = (Kind.BODY, Kind.FREE_TEXT, *_NAME_KINDS)


def _owner(uuid: str) -> str:
    """The symbol an obstacle belongs to: the head of its uuid in a parsed sheet
    (``<symbol uuid>/pin/3``), ``sym/<i>`` in a pool built from geometry
    (``build_pool_from_geometry`` numbers symbols ``sym/<i>/…``)."""
    head, _, rest = uuid.partition("/")
    if head == "sym" and rest:
        return "sym/" + rest.split("/", 1)[0]
    return head


def _near(p, q) -> bool:
    return abs(p[0] - q[0]) <= _AT_MM and abs(p[1] - q[1]) <= _AT_MM


def _wire_ends(ob) -> tuple:
    """A wire obstacle's two end points (an orthogonal segment's bbox is its span, padded
    0.05 mm across)."""
    x0, y0, x1, y1 = ob.bbox
    if x1 - x0 >= y1 - y0:
        y = (y0 + y1) / 2.0
        return (x0, y), (x1, y)
    x = (x0 + x1) / 2.0
    return (x, y0), (x, y1)


def _outward(stub) -> tuple[int, int]:
    """The unit direction a pin points out of its part: from the stub's root to its tip."""
    tx, ty = stub.anchor
    x0, y0, x1, y1 = stub.bbox
    cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
    if abs(tx - cx) >= abs(ty - cy):
        return (1 if tx > cx else -1, 0)
    return (0, 1 if ty > cy else -1)


def _key(p) -> tuple:
    return (round(p[0], 2), round(p[1], 2))


class _Wires:
    """The sheet's wire segments as a graph on their end points."""

    def __init__(self, pool):
        self.segs = [_wire_ends(w) for w in pool.iter_kind(Kind.WIRE_SEGMENT)]
        #: part pin tips (not a power glyph's): a run that ends on one ends at a part
        self.pins = {_key(o.anchor) for o in pool.iter_kind(Kind.PIN_TIP)
                     if not o.name.startswith("#")}
        self.at: dict = defaultdict(list)
        for i, (a, b) in enumerate(self.segs):
            self.at[_key(a)].append(i)
            self.at[_key(b)].append(i)

    def walk(self, tip) -> tuple[dict, set]:
        """``({end point: run length from tip}, {segment index})`` — every wire run out of
        ``tip`` (end to end), with the shortest length along the wires to each end."""
        dist = {_key(tip): 0.0}
        seen: set = set()
        todo = [_key(tip)]
        while todo:
            p = min(todo, key=dist.__getitem__)
            todo.remove(p)
            for i in self.at.get(p, ()):
                seen.add(i)
                a, b = self.segs[i]
                q = _key(b) if _key(a) == p else _key(a)
                d = dist[p] + abs(a[0] - b[0]) + abs(a[1] - b[1])
                if d < dist.get(q, float("inf")):
                    dist[q] = d
                    todo.append(q)
        return dist, seen

    def on(self, pt, segs) -> bool:
        """Does ``pt`` lie on one of the segments ``segs``?"""
        for i in segs:
            (x0, y0), (x1, y1) = self.segs[i]
            if (min(x0, x1) - _AT_MM <= pt[0] <= max(x0, x1) + _AT_MM
                    and min(y0, y1) - _AT_MM <= pt[1] <= max(y0, y1) + _AT_MM):
                return True
        return False


def _pin_names(tip, wires: _Wires, names) -> tuple[list, list]:
    """``(own, on_net)`` for one pin: ``own`` the names that write the pin's net AT the pin
    — on the tip, or on the dead end of a wire run out of it no longer than
    :data:`STUB_REACH_MM` (a run that ends on another part's pin is a connection, and a
    name there that part's as much as this one's); ``on_net`` every name standing
    anywhere on the pin's wire runs (the pin's own net, wherever it is written)."""
    dist, segs = wires.walk(tip)
    ends = [p for p, d in dist.items()
            if d == 0.0 or (d <= STUB_REACH_MM and len(wires.at.get(p, ())) == 1
                            and p not in wires.pins)]
    own = [o for o in names if any(_near(o.anchor, p) for p in ends)]
    on_net = [o for o in names if _key(o.anchor) in dist or wires.on(o.anchor, segs)]
    return own, on_net


def _overlap(a, b) -> float:
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    return w * h if w > 0 and h > 0 else 0.0


def _strips(pool) -> list[dict]:
    """``[{ic, owner, side, box, names}]`` — one strip per named side of each IC; ``names``
    are the IC's own (every name on one of its pins' nets), never an intruder in it."""
    wires = _Wires(pool)
    names = [o for k in _NAME_KINDS for o in pool.iter_kind(k)]
    by_side: dict = defaultdict(lambda: {"tips": [], "names": [], "on_net": set()})
    on_ic: dict = defaultdict(set)
    for stub in pool.iter_kind(Kind.PIN_STUB):
        out = _outward(stub)
        own, on_net = _pin_names(stub.anchor, wires, names)
        key = (_owner(stub.uuid), stub.name.rsplit(".", 1)[0], out)
        by_side[key]["tips"].append(stub.anchor)
        by_side[key]["names"].extend(own)
        on_ic[key[0]].update(o.uuid for o in on_net)
    out_list = []
    for (owner, ic, out), side in sorted(by_side.items(), key=lambda kv: (kv[0][1], kv[0][2])):
        own = side["names"]
        if not own:
            continue
        c = CLEARANCE_MM
        xs = [b for o in own for b in (o.bbox[0] - c, o.bbox[2] + c)]
        ys = [b for o in own for b in (o.bbox[1] - c, o.bbox[3] + c)]
        tips = side["tips"]
        # Along the pins: from the tips out to the farthest name. Across: the names' span.
        if out[0]:
            edge = max(t[0] for t in tips) if out[0] < 0 else min(t[0] for t in tips)
            box = (min(xs), min(ys), edge, max(ys)) if out[0] < 0 else (
                edge, min(ys), max(xs), max(ys))
        else:
            edge = max(t[1] for t in tips) if out[1] < 0 else min(t[1] for t in tips)
            box = (min(xs), min(ys), max(xs), edge) if out[1] < 0 else (
                min(xs), edge, max(xs), max(ys))
        side_name = {(-1, 0): "left", (1, 0): "right", (0, -1): "top", (0, 1): "bottom"}[out]
        out_list.append({"ic": ic, "owner": owner, "side": side_name, "box": box,
                         "names": {o.uuid for o in own} | on_ic[owner]})
    return out_list


def _raw_hits(pool, min_overlap_mm2: float) -> list[tuple]:
    """``[(strip, obstacle, kind, overlap area)]`` — every foreign item in a strip."""
    strips = _strips(pool)
    owned_names = set().union(*(s["names"] for s in strips)) if strips else set()
    out: list[tuple] = []
    for s in strips:
        for k in _INTRUDER_KINDS:
            for o in pool.iter_kind(k):
                if _owner(o.uuid) == s["owner"] or o.uuid in s["names"]:
                    continue
                if k in _NAME_KINDS and o.uuid in owned_names:
                    continue            # another IC's own pin name: that IC's strip, not this
                area = _overlap(o.bbox, s["box"])
                if area >= min_overlap_mm2:
                    out.append((s, o, k, area))
    return out


def _centre(bbox) -> tuple[float, float]:
    return (round((bbox[0] + bbox[2]) / 2, 2), round((bbox[1] + bbox[3]) / 2, 2))


def strip_intrusions(pool, *, min_overlap_mm2: float = MIN_OVERLAP_MM2) -> list[dict]:
    """Every foreign body, Reference / Value text or net name drawn in an IC's pin-label
    strip (module docstring), as ``{ic, side, kind, item, of, overlap_mm2, at}``: ``kind``
    is ``body`` / ``free_text`` / ``label`` / ``power_symbol`` …, ``item`` its text or
    library id, ``of`` the part it belongs to (``None`` for a net name). ``[]`` when the
    sheet has none. Deterministic order."""
    refs = {_owner(o.uuid): o.name.split(" ", 1)[1]
            for o in pool.iter_kind(Kind.FREE_TEXT) if o.name.startswith("[Reference] ")}
    hits = [{"ic": s["ic"], "side": s["side"], "kind": k.value, "item": o.name,
             "of": refs.get(_owner(o.uuid)) if k in (Kind.BODY, Kind.FREE_TEXT) else None,
             "overlap_mm2": round(area, 2), "at": _centre(o.bbox)}
            for s, o, k, area in _raw_hits(pool, min_overlap_mm2)]
    return sorted(hits, key=lambda h: (h["ic"], h["side"], h["kind"], h["item"], h["at"]))


#: #443 — how far a pin's name reaches out of its tip, for a poser that plans a slot
#: BEFORE the names are drawn. Measured on the 101 routine goldens (every name the
#: strip counts, on a horizontal pin): a net label reaches 1.08 mm a character (the
#: median for every length from 1 to 11). A power glyph reaches 4.05 mm at the median
#: when no pin one row pitch away also takes a glyph (78 pins); with such a
#: neighbour the power pass staggers them, every other one on a 2.54 mm stub, and the
#: median is 6.54 mm (52 pins). Which glyph gets the stub is decided later, so a
#: neighboured glyph is predicted at the stub's reach.
LABEL_MM_PER_CHAR = 1.08
GLYPH_REACH_MM = 4.05
GLYPH_STAGGER_REACH_MM = 6.54
#: Pin pitch: a glyph pin this far from another one is its neighbour.
_PITCH_MM = 2.54
#: Half the height a name takes across its pin's row.
_NAME_HALF_MM = 0.75


def predicted_reach_mm(net: str, glyph: bool, staggered: bool = False) -> float:
    """How far out of its tip a pin on ``net`` will write its name: a glyph when
    ``glyph`` (:data:`GLYPH_STAGGER_REACH_MM` when a glyph pin is its neighbour,
    ``staggered``, else :data:`GLYPH_REACH_MM`), else a label of the net's name."""
    if glyph:
        return GLYPH_STAGGER_REACH_MM if staggered else GLYPH_REACH_MM
    return LABEL_MM_PER_CHAR * len(str(net))


def pin_name_reach(pool) -> dict:
    """``{"REF.PAD": mm}`` — how far out of its tip each IC pin writes its own name on
    the sheet ``pool`` was built from (the farthest of the names the strip counts for
    it). A pin with no name there is absent. For a planner that reads a built sheet:
    a pin it leaves alone keeps a name it already has (a glyph the power pass hung on
    an L-shaped stub reaches 9-11 mm, past any prediction from the net)."""
    wires = _Wires(pool)
    names = [o for k in _NAME_KINDS for o in pool.iter_kind(k)]
    out: dict = {}
    for stub in pool.iter_kind(Kind.PIN_STUB):
        own, _on = _pin_names(stub.anchor, wires, names)
        if not own:
            continue
        (ox, oy), (tx, ty) = _outward(stub), stub.anchor
        reach = max(((tx - o.bbox[0]) if ox < 0 else (o.bbox[2] - tx)) if ox else
                    ((ty - o.bbox[1]) if oy < 0 else (o.bbox[3] - ty)) for o in own)
        out[stub.name] = round(max(reach, out.get(stub.name, 0.0)), 3)
    return out


def predicted_strip(named) -> tuple[float, float, float] | None:
    """#443 — the strip one IC side WILL have, predicted from what a planner knows:
    ``named`` is ``[(row, net, glyph)]`` for each pin of the side expected to carry
    its name at the tip (``row``: the pin's coordinate across the side); an entry may
    carry a fourth item, a reach (mm) the name is known to have already
    (:func:`pin_name_reach`), which the prediction never goes below. Returns
    ``(depth, lo, hi)``: the strip reaches ``depth`` mm out of the tips (the farthest
    name plus :data:`CLEARANCE_MM`) and spans ``lo`` .. ``hi`` across. ``None`` when no
    pin is named. The planner decides which pins those are; a pin it wires itself, or
    one on no net, writes no name."""
    named = [(*n[:3], n[3] if len(n) > 3 else 0.0) for n in named]
    if not named:
        return None
    glyph_rows = [r for r, _n, g, _k in named if g]

    def staggered(row) -> bool:
        return any(abs(abs(row - r) - _PITCH_MM) < 0.1 for r in glyph_rows)

    depth = max(max(predicted_reach_mm(net, g, g and staggered(r)), known)
                for r, net, g, known in named)
    pad = _NAME_HALF_MM + CLEARANCE_MM
    return (round(depth + CLEARANCE_MM, 3), min(n[0] for n in named) - pad,
            max(n[0] for n in named) + pad)


def detect_strip_intrusions(pool) -> list[Violation]:
    """#443 — :func:`strip_intrusions` as scored violations: one
    ``pin_label_strip_intrusion`` per foreign item per strip, at :data:`TIER`, with
    ``items`` = ``(intruder uuid, the IC symbol uuid)`` and ``location``
    the intruder's centre. Deterministic order."""
    out: list[Violation] = []
    for s, o, k, area in _raw_hits(pool, MIN_OVERLAP_MM2):
        out.append(Violation(
            tier=TIER, kind=ViolationKind.PIN_LABEL_STRIP_INTRUSION,
            items=(o.uuid, s["owner"]), overlap_area_mm2=area, location=_centre(o.bbox),
            description=(f"{k.value} {o.name!r} drawn in {s['ic']}'s {s['side']} "
                         f"pin-name strip ({area:.2f} mm²): reads as one of its pin "
                         "names")))
    return sorted(out, key=lambda v: (v.description, v.location))
