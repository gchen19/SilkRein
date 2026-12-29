"""SR-3146 — what the scorer knows about a drawn KiCad bus.

A bus is three things on the sheet: ``(bus …)`` lines, ``(bus_entry …)``
diagonals, and the wires that end on those diagonals. Until SR-3146 the pool
parser skipped the first two, so every member wire read as a stub hanging in
space (HARD ``unconnected_wire_endpoint`` per member) while a wire drawn straight
across the bus read as nothing at all.

The pool keeps them as FACTS, like ``pool.junctions`` — not as wire obstacles: a
bus line that were a wire would bond every member net into one in the
in-process netlist. Two readers use the facts:

* :func:`entry_anchors` — the points where a wire end is CONNECTED to a bus: the
  free end of an entry whose other end lies on a bus line. An entry on no bus
  anchors nothing, so a wire ending on it still reads as dangling.
* :func:`detect_wire_across_bus` — SOFT ``wire_across_bus`` for a wire that
  crosses a bus line, or crosses an entry anywhere but at the entry's own wire
  end. KiCad joins nothing there (measured: kicad-cli keeps the nets apart); it
  is the bus's cousin of ``inter_net_wire_crossing``, with its own kind because
  the tier maps and count gates key on that name.

* :func:`detect_label_over_bus` — HARD ``label_over_bus`` for a net label whose
  text box a bus line or an entry runs through. The bus's own label (anchored on
  the line) is not one.

Member wires crossing EACH OTHER, a label over a member wire and a wire through a
member label stay with the ordinary WIRE / LABEL rules: members are plain wires
and plain labels.

Two more shapes are found but NOT priced (#73): :func:`text_or_glyph_over_bus` and
:func:`entry_without_wire` return plain dicts, not ``Violation`` objects, and
``score_pool`` never calls them. Their one reader is the eyeball report's
report-only ``composition`` block, which is in no tier. Making either
a scorer kind can change which candidate sheet ships, so that is a separate step.
"""
from __future__ import annotations

from .boundary_score_model import _LABEL_KINDS, Tier, Violation, ViolationKind, _wire_endpoints
from .obstacle_pool import Kind, ObstaclePool

_TOL = 0.05


def register_bus(pool: ObstaclePool, a, b) -> None:
    """Record one ``(bus (pts a b))`` line on ``pool``."""
    pool.bus_segments.append(((float(a[0]), float(a[1])), (float(b[0]), float(b[1]))))


def register_bus_entry(pool: ObstaclePool, at, size) -> None:
    """Record one ``(bus_entry (at) (size))`` diagonal on ``pool``."""
    p = (float(at[0]), float(at[1]))
    pool.bus_entries.append((p, (p[0] + float(size[0]), p[1] + float(size[1]))))


def register_buses_from_tree(pool: ObstaclePool, root: list) -> ObstaclePool:
    """Record every top-level ``(bus …)`` and ``(bus_entry …)`` of a parsed sheet on
    ``pool`` and return it."""
    from itertools import pairwise

    from silkrein.core.sexpr import tag_of

    from .obstacle_pool_parser_sexpr import _find_atom, _xy
    for node in root[1:]:
        if not isinstance(node, list) or not node:
            continue
        head = tag_of(node)
        if head == "bus":
            pts = [c for c in (_find_atom(node, "pts") or [])[1:]
                   if isinstance(c, list) and tag_of(c) == "xy"]
            for p, q in pairwise(pts):
                register_bus(pool, _xy(p), _xy(q))
        elif head == "bus_entry":
            at_node, size_node = _find_atom(node, "at"), _find_atom(node, "size")
            if at_node is not None and size_node is not None:
                register_bus_entry(pool, _xy(at_node), _xy(size_node))
    return pool


def _on_segment(p, a, b, tol: float = _TOL) -> bool:
    cross = (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])
    length = ((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** 0.5
    if length < 1e-9:
        return abs(p[0] - a[0]) <= tol and abs(p[1] - a[1]) <= tol
    if abs(cross) / length > tol:
        return False
    return (min(a[0], b[0]) - tol <= p[0] <= max(a[0], b[0]) + tol
            and min(a[1], b[1]) - tol <= p[1] <= max(a[1], b[1]) + tol)


def _entries_on_bus(pool) -> list[tuple]:
    """``[(wire end, bus end)]`` for every entry with exactly one end on a bus line."""
    out = []
    for p, q in getattr(pool, "bus_entries", ()):
        on_p = any(_on_segment(p, a, b) for a, b in pool.bus_segments)
        on_q = any(_on_segment(q, a, b) for a, b in pool.bus_segments)
        if on_p != on_q:
            out.append((q, p) if on_p else (p, q))
    return out


def entry_anchors(pool: ObstaclePool) -> list[tuple[float, float]]:
    """Points where a wire end connects to a bus (see the module docstring)."""
    return [free for free, _bus in _entries_on_bus(pool)]


def _crossing(a, b, c, d):
    """The point where segments ``ab`` and ``cd`` properly intersect, else None."""
    r = (b[0] - a[0], b[1] - a[1])
    s = (d[0] - c[0], d[1] - c[1])
    den = r[0] * s[1] - r[1] * s[0]
    if abs(den) < 1e-9:
        return None
    t = ((c[0] - a[0]) * s[1] - (c[1] - a[1]) * s[0]) / den
    u = ((c[0] - a[0]) * r[1] - (c[1] - a[1]) * r[0]) / den
    if -1e-6 <= t <= 1 + 1e-6 and -1e-6 <= u <= 1 + 1e-6:
        return (a[0] + t * r[0], a[1] + t * r[1])
    return None


def detect_wire_across_bus(pool: ObstaclePool) -> list[Violation]:
    """SOFT ``wire_across_bus`` per (wire, bus line or entry) crossing that is not
    the wire's own connection to the bus. Pure function of ``pool``; pool order."""
    segs = list(getattr(pool, "bus_segments", ()))
    entries = _entries_on_bus(pool)
    if not segs and not entries:
        return []
    out: list[Violation] = []
    for w in pool.iter_kind(Kind.WIRE_SEGMENT):
        ep = _wire_endpoints(w)
        if ep is None:
            continue
        hits = []
        for a, b in segs:
            x = _crossing(ep[0], ep[1], a, b)
            if x is not None:
                hits.append((x, "bus line"))
        for free, bus in entries:
            x = _crossing(ep[0], ep[1], free, bus)
            if x is None:
                continue
            at_own_end = any(abs(x[0] - e[0]) <= _TOL and abs(x[1] - e[1]) <= _TOL
                             and abs(x[0] - free[0]) <= _TOL and abs(x[1] - free[1]) <= _TOL
                             for e in ep)
            # A crossing AT the bus end of an entry is the bus-line crossing above.
            at_bus_end = abs(x[0] - bus[0]) <= _TOL and abs(x[1] - bus[1]) <= _TOL
            if not at_own_end and not at_bus_end:
                hits.append((x, "bus entry"))
        for x, what in hits:
            out.append(Violation(
                tier=Tier.SOFT, kind=ViolationKind.WIRE_ACROSS_BUS, items=(w.uuid,),
                overlap_area_mm2=0.0, location=(x[0], x[1]),
                description=(f"wire crosses a {what} at ({x[0]:.2f}, {x[1]:.2f}) "
                             "without entering the bus"),
            ))
    return out


#: A label box is shrunk by this before the bus test: the pool's box is the
#: perceptual footprint, a little larger than the ink (a geometric gate needs a
#: tolerance — a member label ends 0.5 mm short of its own bus line by rule).
_LABEL_MARGIN_MM = 0.2


def _segment_in_box(a, b, box) -> bool:
    """Does segment ``ab`` pass through the open rectangle ``box``?"""
    x0, y0, x1, y1 = box
    if x1 <= x0 or y1 <= y0:
        return False
    t0, t1 = 0.0, 1.0
    for p, d, lo, hi in ((a[0], b[0] - a[0], x0, x1), (a[1], b[1] - a[1], y0, y1)):
        if abs(d) < 1e-12:
            if not (lo < p < hi):
                return False
            continue
        ta, tb = (lo - p) / d, (hi - p) / d
        t0, t1 = max(t0, min(ta, tb)), min(t1, max(ta, tb))
    return t1 - t0 > 1e-6


def detect_label_over_bus(pool: ObstaclePool) -> list[Violation]:
    """HARD ``label_over_bus`` per label whose text a bus line or entry runs through.
    Pure function of ``pool``; pool order, one finding per label."""
    from .boundary_score_api import _label_text_zone
    lines = [(a, b, "bus line") for a, b in getattr(pool, "bus_segments", ())]
    lines += [(p, q, "bus entry") for p, q in getattr(pool, "bus_entries", ())]
    if not lines:
        return []
    out: list[Violation] = []
    for lab in pool.iter_obstacles():
        if lab.kind not in _LABEL_KINDS:
            continue
        if any(_on_segment(lab.anchor, a, b) for a, b in pool.bus_segments):
            continue                                  # the bus's own label
        z = _label_text_zone(lab)
        m = _LABEL_MARGIN_MM
        box = (z[0] + m, z[1] + m, z[2] - m, z[3] - m)
        hit = next((what for a, b, what in lines if _segment_in_box(a, b, box)), None)
        if hit is not None:
            out.append(Violation(
                tier=Tier.HARD, kind=ViolationKind.LABEL_OVER_BUS, items=(lab.uuid,),
                overlap_area_mm2=0.0, location=(lab.anchor[0], lab.anchor[1]),
                description=f"label {lab.name!r} text is drawn across a {hit}",
            ))
    return out


def _over(box, lines) -> tuple | None:
    """The first of ``lines`` (``(a, b, what)``) that runs through ``box``, or None."""
    return next((ln for ln in lines if _segment_in_box(ln[0], ln[1], box)), None)


def _glyph_over(pwr, lines) -> tuple | None:
    """The first of ``lines`` that shares ink with the power glyph's symbol. Its pool
    box is a keep-out much wider than the drawing, so it is only the fallback for a
    glyph whose direction the box does not tell."""
    from .power_glyph_ink import glyph_ink_polys, wire_ink_clearance
    if glyph_ink_polys(pwr) is None:
        return _over(pwr.bbox, lines)
    return next((ln for ln in lines if wire_ink_clearance(ln[:2], pwr) < 0.0), None)


def text_or_glyph_over_bus(pool: ObstaclePool, glyph_names: dict | None = None,
                           hidden: set | frozenset = frozenset()) -> tuple[list[dict], int]:
    """``(findings, items examined)``: each Reference / Value text and each power glyph
    that a bus line or a bus entry runs through. One finding per text or glyph.

    Text is read as its drawn glyph band. ``glyph_names`` is ``{power glyph uuid: box of
    its visible name text}``: the name is drawn past the symbol and can lie on the line
    while the symbol does not. ``hidden`` holds the uuids of field texts the pool has but
    KiCad does not draw. REPORT-ONLY; ``([], 0)`` on a sheet with no bus."""
    lines = [(a, b, "bus line") for a, b in pool.bus_segments]
    lines += [(p, q, "bus entry") for p, q in pool.bus_entries]
    if not lines:
        return [], 0
    fields = [o for o in pool.iter_kind(Kind.FREE_TEXT) if "/prop/" in o.uuid]
    ref_of = {o.uuid.rsplit("/prop/", 1)[0]: o.name.split("] ", 1)[-1]
              for o in fields if o.uuid.endswith("/prop/reference")}
    rows = []                       # (obstacle, ref, field, text, box, line)
    for o in fields:
        if o.uuid in hidden:
            continue
        owner, fld = o.uuid.rsplit("/prop/", 1)
        text = o.name.split("] ", 1)[-1]
        box = o.glyph_ink_bbox or o.bbox
        rows.append((o, ref_of.get(owner, text), fld, text, box, _over(box, lines)))
    for g in pool.iter_kind(Kind.POWER_SYMBOL):
        fld, box, hit = "power_glyph", g.bbox, _glyph_over(g, lines)
        name_box = (glyph_names or {}).get(g.uuid)
        if hit is None and name_box is not None:
            fld, box, hit = "power_glyph_name", name_box, _over(name_box, lines)
        rows.append((g, g.name, fld, g.name, box, hit))
    out = []
    for o, ref, fld, text, box, hit in rows:
        if hit is None:
            continue
        what = {"power_glyph": f"the {text} power glyph",
                "power_glyph_name": f"the {text} power glyph's name"
                }.get(fld, f"{ref}'s {fld} '{text}'")
        out.append({
            "kind": "text_or_glyph_over_bus", "refs": [ref], "items": [o.uuid],
            "location": [round((box[0] + box[2]) / 2.0, 2), round((box[1] + box[3]) / 2.0, 2)],
            "field": fld, "text": text, "over": hit[2],
            "description": f"{what} is drawn over a {hit[2]}",
        })
    return out, len(rows)


def entry_without_wire(pool: ObstaclePool, wires) -> tuple[list[dict], int]:
    """``(findings, entries examined)``: each bus entry with no wire END on its free
    end. KiCad reads it the same way: its ERC calls the entry unconnected also when a
    label or a pin sits there, or a wire runs past the point (kicad-cli 10.0.9). An
    entry that joins two buses has no free end. An entry on no bus is reported when
    neither end has a wire; with one, the wire is the scorer's dangling end already.
    ``wires`` is ``(start, end, …)`` per drawn segment: the pool's wire boxes do not
    keep the ends of a diagonal or a very short wire. REPORT-ONLY."""
    entries = pool.bus_entries
    if not entries:
        return [], 0
    ends = [e for w in wires for e in w[:2]]
    out = []
    for entry in entries:
        free = [p for p in entry
                if not any(_on_segment(p, a, b) for a, b in pool.bus_segments)]
        if not free or any(abs(e[0] - p[0]) <= _TOL and abs(e[1] - p[1]) <= _TOL
                           for p in free for e in ends):
            continue
        x, y = free[0]
        on_bus = len(free) == 1
        out.append({
            "kind": "bus_entry_without_wire", "refs": [], "items": [],
            "location": [round(x, 2), round(y, 2)], "on_bus": on_bus,
            "description": (f"the bus entry at ({x:.2f}, {y:.2f}) has no wire on it"
                            + ("" if on_bus else " and is on no bus")),
        })
    return out, len(entries)
