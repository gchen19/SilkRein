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

EDGES = ("left", "right", "top", "bottom")
KEYS = ("fixed", "edges", "regions", "keepouts", "near", "apart", "group", "variant")
ROW_NEEDS = {
    "regions": ("refs", "rect_mm"),
    "keepouts": ("rect_mm",),
    "near": ("a", "b", "max_mm"),
    "apart": ("a", "b", "min_mm"),
    "group": ("refs",),
}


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
            f"{key}[{n}]: needs {', '.join(need)}"
            for key, need in ROW_NEEDS.items()
            for n, row in enumerate(raw.get(key) or ())
            if not set(need) <= set(row)
        ]
        bad += [
            f"fixed.{ref}: needs at_mm"
            for ref, f in (raw.get("fixed") or {}).items()
            if "at_mm" not in f
        ]
        bad += [
            f"{key}[{n}]: rect_mm {row['rect_mm']} is not a rectangle; give two opposite corners"
            for key in ("regions", "keepouts")
            for n, row in enumerate(raw.get(key) or ())
            if "rect_mm" in row and not _is_rect(row["rect_mm"])
        ]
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
                if num and ref in known and num not in {p.num for p in known[ref].pads}:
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


def _is_rect(r) -> bool:
    return len(r) == 4 and r[0] != r[2] and r[1] != r[3]


def _sorted_rect(row: dict) -> dict:
    """``row`` with its rectangle as left, top, right, bottom, whichever corners were given."""
    a, b, c, d = row["rect_mm"]
    return {**row, "rect_mm": [min(a, c), min(b, d), max(a, c), max(b, d)]}


def keepout_name(row) -> str:
    return f"keepout {row.get('why') or list(row['rect_mm'])}"


def depth_in(box, rect) -> float:
    """How far ``box`` reaches into ``rect``: the shortest way out, 0 when they are apart."""
    dx = min(box[2], rect[2]) - max(box[0], rect[0])
    dy = min(box[3], rect[3]) - max(box[1], rect[1])
    return max(0.0, min(dx, dy))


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
        # the shorter side of each part, so a part turned either way is not refused wrongly
        need = sum(
            min(q.box[2] - q.box[0], q.box[3] - q.box[1]) for q in (problem.by_ref[r] for r in refs)
        )
        has = h if edge in ("left", "right") else w
        if need > has:
            bad.append(
                f"edges: {', '.join(refs)} need {need:.1f} mm of the {edge} edge, "
                f"which is {has:g} mm long"
            )
    for row in brief.regions:
        x0, y0, x1, y1 = row["rect_mm"]
        area = sum(problem.by_ref[r].area for r in row["refs"])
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
        return part.area
    x0, y0, x1, y1 = problem.rect
    a, b, c, d = _box_at(part, f["at_mm"], f.get("rotation_deg", part.rot))
    return max(0.0, min(c, x1 - x0) - max(a, 0.0)) * max(0.0, min(d, y1 - y0) - max(b, 0.0))


def _box_at(part, at, rot):
    c, s = round(math.cos(math.radians(rot)), 9), round(math.sin(math.radians(rot)), 9)
    xs, ys = [], []
    x0, y0, x1, y1 = part.box
    for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1)):
        xs.append(at[0] + x * c + y * s)
        ys.append(at[1] - x * s + y * c)
    return min(xs), min(ys), max(xs), max(ys)


def _fixed_clash(brief, problem) -> list[str]:
    boxes = {
        r: _box_at(problem.by_ref[r], f["at_mm"], f.get("rotation_deg", problem.by_ref[r].rot))
        for r, f in brief.fixed.items()
    }
    bad, refs = [], sorted(boxes)
    for i, a in enumerate(refs):
        for b in refs[i + 1 :]:
            if problem.by_ref[a].side != problem.by_ref[b].side:
                continue
            A, B = boxes[a], boxes[b]
            dx, dy = min(A[2], B[2]) - max(A[0], B[0]), min(A[3], B[3]) - max(A[1], B[1])
            if dx > 0.01 and dy > 0.01:
                bad.append(f"fixed: {a} and {b} overlap by {min(dx, dy):.2f} mm")
    for row in brief.keepouts:
        for ref, box in sorted(boxes.items()):
            deep = depth_in(box, row["rect_mm"])
            if deep > 0.01:
                bad.append(f"{ref} is fixed {deep:.2f} mm inside the {keepout_name(row)}")
    for row in brief.near:
        ends = [_ends(problem, brief, row[k]) for k in "ab"]
        if all(ends):
            d = min(math.dist(u, v) for u in ends[0] for v in ends[1])
            if d > row["max_mm"]:
                bad.append(
                    f"near: {row['a']} and {row['b']} are both fixed, {d:.1f} mm apart "
                    f"(limit {row['max_mm']:g})"
                )
    return bad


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
    return [part.pad_at(p, at["at_mm"], turn) for p in part.pads if p.num == num]
