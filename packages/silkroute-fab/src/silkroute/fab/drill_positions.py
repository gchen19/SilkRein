"""Hole POSITIONS of a ``.kicad_pcb`` against its Excellon output (#282).

:mod:`silkroute.fab.drill_census` compares how many holes of each size and
plating the drill files carry. A file exported from the wrong origin, a mirrored
one, or one left over from an older revision with the same census passes that
and the fab drills in the wrong place. This module pairs every board hole with
one drill hit at the same place, of the same size (and plating, and layer pair,
when the file states them), and names what is left over on either side. When one
offset or mirror explains the leftovers it says so: that is a wrong drill origin.

Coordinates are reported in the BOARD frame (mm, Y down). An Excellon file is Y
up, from the page origin or from the board's drill/place origin
(``aux_axis_origin``); which of the two the bundle uses is read off the
Edge.Cuts gerber, so drill files on a different origin from the gerbers fail.
"""
from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from silkroute.core import sexpr
from silkroute.core.analysis.pdn_parse import _footprint_ref, _parse_at, _rotate

#: How far a hit may sit from its hole, before the file's own resolution.
POSITION_TOL_MM = 0.05
#: The Edge.Cuts gerber identifies the bundle's origin when its centre lands
#: this close to the board outline's.
_FRAME_TOL_MM = 0.5
#: Unmatched holes listed per side; the counts are always complete.
_LIST_CAP = 50
#: Below this many holes a mirror always "explains" the positions.
_MIN_HOLES_FOR_MIRROR = 3


@dataclass(frozen=True)
class Hole:
    """One drilled hole. ``(hx, hy)`` is a slot's half axis: centre to the
    centre of either end's tool position, ``(0, 0)`` for a round hole."""

    x: float
    y: float
    size: float
    hx: float = 0.0
    hy: float = 0.0
    kind: str | None = None               # "plated" / "nonplated" / not stated
    span: tuple[int, int] | None = None   # 1-based copper layers, when stated
    label: str = ""

    def row(self) -> dict:
        out: dict[str, Any] = {"at_mm": [round(self.x, 4), round(self.y, 4)],
                               "size_mm": round(self.size, 4), "from": self.label}
        if self.hx or self.hy:
            out["slot_length_mm"] = round(2 * math.hypot(self.hx, self.hy) + self.size, 4)
        if self.kind:
            out["plating"] = self.kind
        if self.span:
            out["layers"] = list(self.span)
        return out


# --- board side ---------------------------------------------------------------


def _copper_order(root: list) -> dict[str, int]:
    """``{copper layer name: 1-based position from the top}``."""
    table = sexpr.first(root, "layers") or []
    names = [str(row[1]) for row in table[1:]
             if isinstance(row, list) and len(row) > 1 and str(row[1]).endswith(".Cu")]

    def depth(name: str) -> float:
        inner = re.fullmatch(r"In(\d+)\.Cu", name)
        return float(inner.group(1)) if inner else (0.0 if name == "F.Cu" else math.inf)

    return {name: i for i, name in enumerate(sorted(names, key=depth), start=1)}


def _pad_hole(fp_at: tuple[float, float, float], pad: list, ref: str,
              through: tuple[int, int] | None) -> Hole | None:
    drill = sexpr.first(pad, "drill")
    kind = {"thru_hole": "plated", "np_thru_hole": "nonplated"}.get(
        sexpr._sym(pad[2]) or str(pad[2])) if len(pad) > 2 else None
    if drill is None or kind is None:
        return None
    dims = [float(v) for v in drill[1:] if isinstance(v, (int, float))]
    if not dims or min(dims) <= 0:
        return None
    px, py, prot = _parse_at(pad)
    wx, wy = _rotate(px, py, -fp_at[2])
    w, h = dims[0], dims[-1]
    half = abs(w - h) / 2.0
    # The pad's angle in the file is absolute; the board frame is Y down.
    hx, hy = _rotate(half, 0.0, -prot) if w > h else _rotate(0.0, half, -prot)
    return Hole(fp_at[0] + wx, fp_at[1] + wy, min(dims), hx, hy, kind, through,
                f"{ref or '?'}.{pad[1]}" if str(pad[1]) else f"{ref or '?'} (unnumbered pad)")


def board_holes(root: list) -> list[Hole]:
    """Every drilled hole of a parsed board, in the board frame."""
    order = _copper_order(root)
    through = (1, len(order)) if order else None
    holes: list[Hole] = []
    for via in sexpr.find_all(root, "via"):
        size = sexpr.value_of(via, "drill")
        if sexpr.first(via, "at") is None or not isinstance(size, (int, float)):
            continue
        x, y, _ = _parse_at(via)
        ends = [order[str(n)] for n in (sexpr.first(via, "layers") or [])[1:]
                if str(n) in order]
        span = (min(ends), max(ends)) if len(ends) > 1 else through
        holes.append(Hole(x, y, float(size), kind="plated", span=span, label="via"))
    for fp in sexpr.find_all(root, "footprint"):
        fp_at, ref = _parse_at(fp), _footprint_ref(fp) or ""
        pads = (_pad_hole(fp_at, pad, ref, through) for pad in sexpr.find_all(fp, "pad"))
        holes.extend(h for h in pads if h is not None)
    return holes


def drill_origin(root: list) -> tuple[float, float]:
    """The board's drill/place origin, ``(0, 0)`` when unset."""
    node = sexpr.first(sexpr.first(root, "setup") or [], "aux_axis_origin")
    return (float(node[1]), float(node[2])) if node and len(node) >= 3 else (0.0, 0.0)


# --- Excellon side ------------------------------------------------------------

_TOOL = re.compile(r"^T(\d+)C([\d.]+)")
_XY = re.compile(r"(?:X([+-]?[\d.]+))?(?:Y([+-]?[\d.]+))?")
_FUNCTION = re.compile(r"TF\.FileFunction,\s*(\w+)(?:,(\d+),(\d+))?", re.IGNORECASE)
_APERTURE = re.compile(r"TA\.AperFunction,\s*(Plated|NonPlated)", re.IGNORECASE)
_FORMAT = re.compile(r"FORMAT=\{(\d+):(\d+)/")
_UNITS = re.compile(r"^(METRIC|INCH)(?:,(LZ|TZ))?", re.MULTILINE)


class _Coordinates:
    """One file's number format: decimal, or fixed digits with zeros dropped."""

    def __init__(self, text: str) -> None:
        units = _UNITS.search(text)
        inch = bool(units and units.group(1) == "INCH")
        fmt = _FORMAT.search(text)
        # KiCad writes 3:3 metric and 2:4 inch, and states it unless the header
        # is minimal.
        self.whole, self.frac = ((int(fmt.group(1)), int(fmt.group(2))) if fmt
                                 else (2, 4) if inch else (3, 3))
        # "LZ" = leading zeros kept, so it is the trailing ones that are missing.
        self.pad_right = bool(units and units.group(2) == "LZ")
        self.unit = 25.4 if inch else 1.0
        self.resolution = self.unit * 10.0 ** -self.frac

    def mm(self, token: str) -> float:
        if "." in token:
            return float(token) * self.unit
        digits = token.lstrip("+-")
        if self.pad_right:
            digits = digits.ljust(self.whole + self.frac, "0")
        value = int(digits) * 10.0 ** -self.frac * self.unit
        return -value if token.startswith("-") else value


@dataclass
class DrillFile:
    """The hits of one Excellon file, file frame (mm, Y up)."""

    name: str
    hits: list[Hole]
    resolution_mm: float
    unreadable: list[str]


class _Body:
    """Reads the drilling commands: hits, ``G85`` slots and routed slots."""

    def __init__(self, coords: _Coordinates) -> None:
        self.coords = coords
        self.at: tuple[float, float] | None = None
        self.start: tuple[float, float] | None = None   # a routed slot's plunge
        self.unreadable: list[str] = []

    def point(self, text: str) -> tuple[float, float] | None:
        """The coordinate in ``text``; an axis it omits keeps its last value."""
        m = _XY.fullmatch(text)
        if m is None or not any(m.groups()):
            return None
        x, y = (self.coords.mm(v) if v is not None else self.at and self.at[i]
                for i, v in enumerate(m.groups()))
        if x is None or y is None:
            return None
        self.at = (x, y)
        return self.at

    def feed(self, line: str) -> tuple[tuple[float, float], tuple[float, float]] | None:
        """The two ends of the hole this line completes (equal when round)."""
        if self.start is not None and line == "M16":    # tool up: the slot is cut
            ends = (self.start, self.at or self.start)
            self.start = None
            return ends
        if line.startswith(("G00X", "G00Y", "G01X", "G01Y")):
            here = self.point(line[3:])
            if here is None:
                self.unreadable.append(line)
            elif line.startswith("G00"):
                self.start = here
            return None
        if line.startswith(("X", "Y")):
            first, _, second = line.partition("G85")
            a = self.point(first)
            b = self.point(second) if second else a
            if a is None or b is None:
                self.unreadable.append(line)
                return None
            return a, b
        if re.match(r"R\d+[XY]", line) or line == "G91":   # repeats, incremental
            self.unreadable.append(line)
        return None


def read_drill_file(path: str | Path) -> DrillFile:
    """Every hit of one Excellon file with its place, size, plating and layers."""
    text = Path(path).read_text(errors="replace")
    coords = _Coordinates(text)
    fn = _FUNCTION.search(text)
    kinds = {"plated": "plated", "nonplated": "nonplated"}
    name = Path(path).name.upper()
    file_kind = kinds.get(fn.group(1).lower()) if fn else (
        "nonplated" if "-NPTH" in name else "plated" if "-PTH" in name else None)
    span = (int(fn.group(2)), int(fn.group(3))) if fn and fn.group(2) else None

    header, _, program = text.partition("\n%")
    tools: dict[str, tuple[float, str | None]] = {}
    pending = None
    for line in map(str.strip, header.splitlines()):
        if a := _APERTURE.search(line):
            pending = kinds[a.group(1).lower()]
        elif t := _TOOL.match(line):
            tools[t.group(1)] = (float(t.group(2)) * coords.unit, pending or file_kind)
            pending = None

    body = _Body(coords)
    hits: list[Hole] = []
    size, kind = 0.0, file_kind
    for line in map(str.strip, program.splitlines()):
        if (sel := re.fullmatch(r"T(\d+)", line)) and sel.group(1) in tools:
            size, kind = tools[sel.group(1)]
        elif ends := body.feed(line):
            (ax, ay), (bx, by) = ends
            hits.append(Hole((ax + bx) / 2, (ay + by) / 2, size, (bx - ax) / 2,
                             (by - ay) / 2, kind, span, Path(path).name))
    return DrillFile(Path(path).name, hits, coords.resolution, body.unreadable)


# --- pairing ------------------------------------------------------------------


def _compatible(a: Hole, b: Hole, size_tol: float) -> bool:
    return (abs(a.size - b.size) <= size_tol
            and (a.kind is None or b.kind is None or a.kind == b.kind)
            and (a.span is None or b.span is None or a.span == b.span))


def _miss(a: Hole, b: Hole) -> float:
    """How far ``b`` is from ``a``: the worse end of a slot, either way round."""
    dx, dy = b.x - a.x, b.y - a.y
    return min(
        max(math.hypot(dx + s * b.hx - a.hx, dy + s * b.hy - a.hy),
            math.hypot(dx - s * b.hx + a.hx, dy - s * b.hy + a.hy))
        for s in (1, -1))


class _Grid:
    """Hits bucketed by position, so each hole looks at its neighbours only."""

    def __init__(self, hits: list[Hole], tol: float, size_tol: float) -> None:
        self.hits, self.tol, self.size_tol = hits, tol, size_tol
        self.cells: dict[tuple[int, int], list[int]] = defaultdict(list)
        for i, h in enumerate(hits):
            self.cells[self._cell(h.x, h.y)].append(i)

    def _cell(self, x: float, y: float) -> tuple[int, int]:
        return math.floor(x / self.tol), math.floor(y / self.tol)

    def near(self, hole: Hole, dx: float = 0.0, dy: float = 0.0) -> list[tuple[float, int]]:
        """``[(distance, hit index)]`` around ``hole`` moved by ``(dx, dy)``."""
        want = replace(hole, x=hole.x + dx, y=hole.y + dy)
        cx, cy = self._cell(want.x, want.y)
        return [(d, i) for gx in (cx - 1, cx, cx + 1) for gy in (cy - 1, cy, cy + 1)
                for i in self.cells.get((gx, gy), ())
                if _compatible(hole, self.hits[i], self.size_tol)
                and (d := _miss(want, self.hits[i])) <= self.tol]


def _pair(holes: list[Hole], grid: _Grid, dx: float = 0.0, dy: float = 0.0,
          ) -> list[tuple[int, int]]:
    """Closest-first one-to-one pairs ``(hole index, hit index)``."""
    ranked = sorted((d, i, j) for i, h in enumerate(holes)
                    for d, j in grid.near(h, dx, dy))
    used_holes: set[int] = set()
    used_hits: set[int] = set()
    pairs = []
    for _, i, j in ranked:
        if i not in used_holes and j not in used_hits:
            used_holes.add(i)
            used_hits.add(j)
            pairs.append((i, j))
    return pairs


_MIRRORS = {(1, 1): None, (-1, 1): "left-right (X)", (1, -1): "top-bottom (Y)",
            (-1, -1): "both axes (rotated 180 degrees)"}


def fit_displacement(holes: list[Hole], hits: list[Hole], tol: float,
                     size_tol: float) -> dict | None:
    """The one offset, or mirror plus offset, that puts every hit on a hole.

    ``offset_mm`` is how far the hits sit from the holes, board frame; with a
    mirror, it is what remains after mirroring the hits about the board origin.
    """
    if not holes or len(holes) != len(hits):
        return None
    sizes = Counter(round(h.size, 3) for h in holes)
    anchor = min(holes, key=lambda h: sizes[round(h.size, 3)])
    for (sx, sy), mirror in _MIRRORS.items():
        if mirror and len(holes) < _MIN_HOLES_FOR_MIRROR:
            break
        turned = [replace(h, x=sx * h.x, y=sy * h.y, hx=sx * h.hx, hy=sy * h.hy)
                  for h in hits]
        grid = _Grid(turned, tol, size_tol)
        offsets = sorted(((h.x - anchor.x, h.y - anchor.y) for h in turned
                          if _compatible(anchor, h, size_tol)), key=lambda d: math.hypot(*d))
        for dx, dy in offsets:
            if not all(grid.near(h, dx, dy) for h in holes):
                continue
            pairs = _pair(holes, grid, dx, dy)
            if len(pairs) == len(holes):
                n = len(pairs)
                return {"mirror": mirror, "offset_mm": [
                    round(sum(turned[j].x - holes[i].x for i, j in pairs) / n, 3),
                    round(sum(turned[j].y - holes[i].y for i, j in pairs) / n, 3)]}
    return None


def _describe(fit: dict) -> str:
    dx, dy = fit["offset_mm"]
    shift = f"offset by ({dx:+g}, {dy:+g}) mm (board frame, Y down)"
    return f"mirrored {fit['mirror']} and {shift}" if fit["mirror"] else shift


# --- the check ----------------------------------------------------------------


def _bundle_origin(aux: tuple[float, float], outlines: tuple[dict | None, dict | None],
                   ) -> tuple[str, dict[str, tuple[float, float]]]:
    """``(name, {name: origin})`` the drill files may be on.

    One origin when the Edge.Cuts gerber identifies it, or the board has only
    one; else both, named ``undetermined``.
    """
    origins = {"page origin": (0.0, 0.0)}
    if aux != (0.0, 0.0):
        origins["drill/place origin"] = aux
    if len(origins) == 1:
        return "page origin", origins
    board, gerber = outlines
    if board and gerber:
        bx, by = ((board["min_mm"][i] + board["max_mm"][i]) / 2 for i in (0, 1))
        gx, gy = ((gerber["min_mm"][i] + gerber["max_mm"][i]) / 2 for i in (0, 1))
        miss, name = min((math.hypot(gx + ox - bx, oy - gy - by), name)
                         for name, (ox, oy) in origins.items())
        if miss <= _FRAME_TOL_MM:
            return name, {name: origins[name]}
    return "undetermined", origins


def _to_board(hits: Iterable[Hole], origin: tuple[float, float]) -> list[Hole]:
    ox, oy = origin
    return [replace(h, x=h.x + ox, y=oy - h.y, hy=-h.hy) for h in hits]


def size_tolerance_mm(files: list[DrillFile]) -> float:
    """Two drill sizes this close are one tool: half the last digit of the
    coarsest file (an inch file writes 0.25 mm as 0.0098 in)."""
    return max([1e-3, *(0.505 * f.resolution_mm for f in files)])


def drill_position_check(pcb: str | Path, files: list[DrillFile],
                         board_outline: dict | None, gerber_outline: dict | None) -> dict:
    """The ``drill_positions`` check: each board hole has its own drill hit.

    ``detail`` lists the holes no hit drills and the hits on no hole, and names
    the offset or mirror when one explains them (``displacement``; its
    ``explains`` says whether that is every hole or only the unmatched ones).
    """
    root = sexpr.load(Path(pcb))
    holes = board_holes(root)
    raw = [h for f in files for h in f.hits]
    tol = POSITION_TOL_MM + max((f.resolution_mm for f in files), default=0.0)
    size_tol = size_tolerance_mm(files)
    frame, origins = _bundle_origin(drill_origin(root), (board_outline, gerber_outline))

    best = None
    for name, origin in origins.items():
        hits = _to_board(raw, origin)
        pairs = _pair(holes, _Grid(hits, tol, size_tol))
        if best is None or len(pairs) > len(best[2]):
            best = (name, hits, pairs)
    used_origin, hits, pairs = best
    paired_holes, paired_hits = {i for i, _ in pairs}, {j for _, j in pairs}
    lost = [h for i, h in enumerate(holes) if i not in paired_holes]
    stray = [h for j, h in enumerate(hits) if j not in paired_hits]

    problems: list[str] = []
    fit = None
    if lost or stray:
        problems.append(f"{len(lost)} board hole(s) have no drill hit and "
                        f"{len(stray)} drill hit(s) are on no board hole")
        for scope, (a, b) in {"all holes": (holes, hits),
                              "unmatched holes": (lost, stray)}.items():
            fit = fit_displacement(a, b, tol, size_tol)
            if fit:
                fit["explains"] = scope
                problems.append(f"{scope}: the drill hits are {_describe(fit)}")
                break
    unreadable = [f"{f.name}: {line}" for f in files for line in f.unreadable]
    if unreadable:
        problems.append(f"{len(unreadable)} drill line(s) could not be read")
    return {
        "name": "drill_positions",
        "ok": not problems,
        "detail": {
            "board_holes": len(holes),
            "drill_hits": len(hits),
            "matched": len(pairs),
            "tolerance_mm": round(tol, 4),
            "gerber_origin": frame,
            "drill_origin_assumed": used_origin,
            "displacement": fit,
            "holes_without_hit_count": len(lost),
            "holes_without_hit": [h.row() for h in lost[:_LIST_CAP]],
            "hits_without_hole_count": len(stray),
            "hits_without_hole": [h.row() for h in stray[:_LIST_CAP]],
            "unreadable_lines": unreadable[:_LIST_CAP],
            "problems": problems,
        },
    }
