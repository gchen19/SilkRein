"""What the user says about the board: the placement brief.

    {"fixed":   {"J1": {"at_mm": [3, 20], "rotation_deg": 90}},   # a mating or mounting position
     "edges":   {"J2": "right", "J3": "any"},                     # on an edge, sliding along it
     "regions": [{"refs": ["U5", "L1"], "rect_mm": [0, 0, 20, 40], "why": "power corner"}],
     "keepouts": [{"rect_mm": [50, 0, 60, 10], "why": "antenna"}],
     "near":    [{"a": "C5", "b": "U1.3", "max_mm": 2.0}],
     "apart":   [{"a": "L1", "b": "Y1", "min_mm": 10}],
     "group":   [{"refs": ["R1", "R2", "C9"]}],
     "variant": 0}                                                # another floorplan of the same

Millimetres from the board's top-left corner; the board's own size and shape stay in
``board``. Every entry is a constraint with its own row in the result, met or not. What cannot
hold is refused before any search (:meth:`Brief.check`).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from itertools import pairwise

from . import shapes
from .problem import length_along

#: A distance broken by no more than this is met: positions are kept to 0.01 mm.
MET_MM = 0.005
EDGES = ("left", "right", "top", "bottom")
LISTS = ("regions", "keepouts", "near", "apart", "group")
KEYS = ("fixed", "edges", *LISTS, "variant")
#: What each entry must say. It may also say ``why``, and a fixed part its ``rotation_deg``; a key
#: that starts with ``_`` is the caller's own. Anything else is refused, not ignored (#684).
ROW_NEEDS = {
    "fixed": ("at_mm",),
    "regions": ("refs", "rect_mm"),
    "keepouts": ("rect_mm",),
    "near": ("a", "b", "max_mm"),
    "apart": ("a", "b", "min_mm"),
    "group": ("refs",),
}
ROW_MAY = {"fixed": ("rotation_deg", "why")}


class BriefError(ValueError):
    """The brief cannot be read, or cannot hold; ``problems`` lists every reason."""

    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


@dataclass
class Brief:
    fixed: dict[str, dict] = field(default_factory=dict)
    edges: dict[str, str] = field(default_factory=dict)
    regions: list[dict] = field(default_factory=list)
    keepouts: list[dict] = field(default_factory=list)
    near: list[dict] = field(default_factory=list)
    apart: list[dict] = field(default_factory=list)
    group: list[dict] = field(default_factory=list)
    variant: int = 0

    def __post_init__(self) -> None:
        self.regions = [_sorted_rect(row) for row in self.regions]
        self.keepouts = [_sorted_rect(row) for row in self.keepouts]

    @classmethod
    def from_dict(cls, raw: dict | None) -> Brief:
        raw = dict(raw or {})
        unknown = sorted(set(raw) - set(KEYS))
        if unknown:
            raise BriefError(
                [f"unknown key {k!r}; the keys are {', '.join(KEYS)}" for k in unknown]
            )
        bad = [
            f"{key} must be {'an object' if kind is dict else 'a list'}"
            for key, kind in (("fixed", dict), ("edges", dict), *((k, list) for k in LISTS))
            if not isinstance(raw.get(key, kind()), kind)
        ]
        if type(raw.get("variant", 0)) is not int:
            bad.append("variant must be a whole number")
        if bad:
            raise BriefError(bad)
        rows = [("fixed", f"fixed.{ref}", row) for ref, row in raw.get("fixed", {}).items()]
        rows += [(k, f"{k}[{n}]", row) for k in LISTS for n, row in enumerate(raw.get(k, ()))]
        bad = [f"{where}: {said}" for key, where, row in rows for said in _misread(key, row)]
        if bad:
            raise BriefError(bad)
        return cls(**raw)

    def check(self, problem, hold=()) -> None:
        """Raise :class:`BriefError` naming everything that cannot be met by any placement.
        ``hold``: parts taken where they are, whatever they overlap."""
        bad = [*self._names(problem), *self._shapes()]
        if not bad:
            bad = [*_room(self, problem, hold), *_fixed_clash(self, problem)]
        if bad:
            raise BriefError(bad)

    def _names(self, problem) -> list[str]:
        known = problem.by_ref
        said = [("fixed", r) for r in self.fixed] + [("edges", r) for r in self.edges]
        said += [
            (k, r) for k in ("regions", "group") for row in getattr(self, k) for r in row["refs"]
        ]
        said += [
            (k, row[s].partition(".")[0])
            for k in ("near", "apart")
            for row in getattr(self, k)
            for s in "ab"
        ]
        bad = [f"{where}: no part {ref!r} on the board" for where, ref in said if ref not in known]
        for row in (*self.near, *self.apart):
            for ref, _, num in (row["a"].partition("."), row["b"].partition(".")):
                nums = {"*", *(p.num for p in known[ref].pads)} if ref in known else {num}
                if num and num not in nums:
                    bad.append(f"near/apart: {ref} has no pad {num!r}")
        return bad

    def _shapes(self) -> list[str]:
        bad = [
            f"edges: {r} is {e!r}; use {', '.join(EDGES)} or any"
            for r, e in self.edges.items()
            if e not in (*EDGES, "any")
        ]
        bad += [
            f"{r} is both fixed and on an edge; give one" for r in self.fixed if r in self.edges
        ]
        return bad


def _is_number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _numbers(v, count) -> bool:
    return isinstance(v, (list, tuple)) and len(v) == count and all(map(_is_number, v))


def _misread(key: str, row) -> list[str]:
    """What is wrong with one entry of ``key``: a key it lacks or does not have, a wrong value."""
    if not isinstance(row, dict):
        return [f"needs {', '.join(ROW_NEEDS[key])}"]
    need, may = ROW_NEEDS[key], ROW_MAY.get(key, ("why",))
    lacks = [k for k in need if k not in row]
    bad = [f"needs {', '.join(need)}"] if lacks else []
    bad += [
        f"unknown key {k!r}; the keys are {', '.join((*need, *may))}"
        for k in row
        if k not in need and k not in may and not str(k).startswith("_")
    ]
    if "at_mm" in row and not _numbers(row["at_mm"], 2):
        bad.append("at_mm must be 2 numbers")
    r = row.get("rect_mm")
    if "rect_mm" in row and not (_numbers(r, 4) and r[0] != r[2] and r[1] != r[3]):
        bad.append(f"rect_mm {r} is not a rectangle; give two opposite corners")
    refs = row.get("refs", ["-"])
    if not (isinstance(refs, (list, tuple)) and refs and all(isinstance(r, str) for r in refs)):
        bad.append("refs must be a list of part names")
    bad += [f"{k} must be a part or a pad" for k in "ab" if not isinstance(row.get(k, ""), str)]
    bad += [
        f"{k} must be a number"
        for k in ("rotation_deg", "max_mm", "min_mm")
        if k in row and not _is_number(row[k])
    ]
    return bad


def _sorted_rect(row: dict) -> dict:
    """``row`` with its rectangle as left, top, right, bottom, whichever corners were given."""
    a, b, c, d = row["rect_mm"]
    return {**row, "rect_mm": [min(a, c), min(b, d), max(a, c), max(b, d)]}


def keepout_name(row) -> str:
    return f"keepout {row.get('why') or list(row['rect_mm'])}"


def corners(rect) -> list[tuple[float, float]]:
    x0, y0, x1, y1 = rect
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def corners_at(part, at, rot, bare=False) -> list[tuple[float, float]]:
    """The part's box on the board, turned as it is and not boxed in again. ``bare``: only its
    courtyard, without the room a part to be placed is given; a fixed part may do without."""
    c, s = round(math.cos(math.radians(rot)), 9), round(math.sin(math.radians(rot)), 9)
    box = (bare and part.body) or part.box
    return [(at[0] + x * c + y * s, at[1] - x * s + y * c) for x, y in corners(box)]


def way_out(a, b) -> float:
    """How far rectangle ``a`` must move to be clear of ``b``, both at any angle, given by their
    corners: 0 when they are apart (the separating axis test)."""
    out = math.inf
    for poly in (a, b):
        for (x0, y0), (x1, y1) in pairwise(poly[:3]):
            size = math.hypot(x1 - x0, y1 - y0)
            if not size:
                continue
            nx, ny = (y1 - y0) / size, (x0 - x1) / size
            p, q = ([x * nx + y * ny for x, y in shape] for shape in (a, b))
            out = min(out, max(p) - min(q), max(q) - min(p))
    return max(0.0, out)


def fits(part, rect, turn=None) -> bool:
    """Whether the part goes into ``rect`` some way round, or turned as ``turn`` says."""
    w, h = rect[2] - rect[0] + MET_MM, rect[3] - rect[1] + MET_MM
    a, b, c, d = part.box if turn is None else _box_at(part, (0, 0), turn)
    if turn is not None:
        return c - a <= w and d - b <= h
    return min(c - a, d - b) <= min(w, h) and max(c - a, d - b) <= max(w, h)


def _size(problem) -> tuple[float, float]:
    x0, y0, x1, y1 = problem.rect
    return x1 - x0, y1 - y0


def _room(brief, problem, hold) -> list[str]:
    w, h = _size(problem)
    bad = []
    for side in "FB":
        area = sum(
            _on_board(p, brief, problem)
            for p in problem.parts
            if p.side == side and p.ref not in hold
        )
        if area > w * h:
            bad.append(
                f"the parts' courtyards on side {side} need {area:.0f} mm2 and the board has "
                f"{w * h:.0f} mm2 ({w:g} x {h:g} mm)"
            )
    for p in problem.parts:
        pw, ph = p.box[2] - p.box[0], p.box[3] - p.box[1]
        if (
            p.ref not in brief.fixed
            and p.ref not in brief.edges
            and p.ref not in hold
            and (min(pw, ph) > min(w, h) or max(pw, ph) > max(w, h))
        ):
            bad.append(
                f"{p.ref} is {pw:.1f} x {ph:.1f} mm and does not fit a {w:g} x {h:g} mm board"
            )
    for edge in EDGES:
        refs = [r for r, e in brief.edges.items() if e == edge]
        need = sum(length_along(problem.by_ref[r], edge) for r in refs)
        has = h if edge in ("left", "right") else w
        if need > has:
            bad.append(
                f"edges: {', '.join(refs)} need {need:.1f} mm of the {edge} edge, "
                f"which is {has:g} mm long"
            )
    for ref in (r for r, e in brief.edges.items() if e == "any"):
        part = problem.by_ref[ref]
        if all(length_along(part, e) > (h if e in ("left", "right") else w) for e in EDGES):
            bad.append(f"edges: {ref} is longer than every edge of the {w:g} x {h:g} mm board")
    for row in brief.regions:
        x0, y0, x1, y1 = row["rect_mm"]
        on_board = (max(x0, 0.0), max(y0, 0.0), min(x1, w), min(y1, h))
        for ref in row["refs"]:
            f = brief.fixed.get(ref)
            part = problem.by_ref[ref]
            turn = f.get("rotation_deg", part.rot) if f else None
            if ref not in hold and not fits(part, row["rect_mm"] if f else on_board, turn):
                bad.append(f"region {row.get('why') or row['rect_mm']}: {ref} does not fit in it")
        area = sum(problem.by_ref[r].taken for r in set(row["refs"]))
        if area > (x1 - x0) * (y1 - y0):
            bad.append(
                f"region {row.get('why') or row['rect_mm']}: its parts need {area:.0f} mm2, "
                f"it has {(x1 - x0) * (y1 - y0):.0f}"
            )
    return bad


def _on_board(part, brief, problem) -> float:
    """The area ``part`` takes of the board: a part to be placed, all; a fixed one, its inside."""
    f = brief.fixed.get(part.ref)
    if f is None:
        return part.taken
    x0, y0, x1, y1 = problem.rect
    a, b, c, d = _box_at(part, f["at_mm"], f.get("rotation_deg", part.rot), True)
    inside = max(0.0, min(c, x1 - x0) - max(a, 0.0)) * max(0.0, min(d, y1 - y0) - max(b, 0.0))
    return min(inside, part.taken)


def _box_at(part, at, rot, bare=False):
    xs, ys = zip(*corners_at(part, at, rot, bare), strict=True)
    return min(xs), min(ys), max(xs), max(ys)


def _fixed_clash(brief, problem) -> list[str]:
    boxes = {
        r: corners_at(
            problem.by_ref[r], f["at_mm"], f.get("rotation_deg", problem.by_ref[r].rot), True
        )
        for r, f in brief.fixed.items()
    }
    bad, refs = [], sorted(boxes)
    for i, a in enumerate(refs):
        for b in refs[i + 1 :]:
            if problem.by_ref[a].side != problem.by_ref[b].side:
                continue
            deep = _deep(problem.by_ref[a], brief.fixed[a], problem.by_ref[b], brief.fixed[b])
            if deep > 0.01:
                bad.append(f"fixed: {a} and {b} overlap by {deep:.2f} mm")
    for row in brief.keepouts:
        for ref, box in sorted(boxes.items()):
            deep = way_out(box, corners(row["rect_mm"]))
            if deep > 0.01:
                bad.append(f"{ref} is fixed {deep:.2f} mm inside the {keepout_name(row)}")
    for row in brief.near:
        ends = [_ends(problem, brief, row[k]) for k in "ab"]
        if all(ends):
            d = min(math.dist(u, v) for u in ends[0] for v in ends[1])
            if d > row["max_mm"] + MET_MM:
                bad.append(
                    f"near: {row['a']} and {row['b']} are both fixed, {d:.1f} mm apart "
                    f"(limit {row['max_mm']:g})"
                )
    return bad


def _deep(a, at_a, b, at_b) -> float:
    """How far two fixed parts are in each other: what KiCad would report, where the footprints
    say what they draw. People build boards whose parts' boxes overlap."""
    p, q = ((*f["at_mm"], f.get("rotation_deg", x.rot)) for x, f in ((a, at_a), (b, at_b)))
    if a.drawn is not None and b.drawn is not None:
        nets = [{pad.num: pad.net for pad in x.pads} for x in (a, b)]
        return shapes.clash(a.drawn, p, b.drawn, q, nets=nets)
    return way_out(corners_at(a, p[:2], p[2], True), corners_at(b, q[:2], q[2], True))


def _ends(problem, brief, name: str) -> list[tuple[float, float]]:
    """Where pad ``"U1.3"``, or the origin of ``"U1"``, is when the part is fixed."""
    ref, _, num = name.partition(".")
    at = brief.fixed.get(ref)
    part = problem.by_ref[ref]
    if not at:
        return []
    if not num:
        return [tuple(at["at_mm"])]
    turn = at.get("rotation_deg", part.rot)
    return [part.pad_at(p, at["at_mm"], turn) for p in part.pads if num in (p.num, "*")]
