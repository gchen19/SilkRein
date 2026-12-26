"""A board outline out of a mechanical DXF drawing, as a spec's ``board`` block.

Reads an ASCII DXF without a dependency: ``LINE``, ``ARC``, ``CIRCLE``,
``LWPOLYLINE`` and ``POLYLINE`` (bulges included). The largest closed shape becomes
``outline_polygon``, every closed shape inside it a ``cutouts`` entry. The drawing's
y points up and a board's points down, so it is mirrored; its lower-left corner lands
on (0, height) and its upper-left on (0, 0).

What it cannot use it refuses by name: a run that does not close, a curve that is
neither a line nor an arc (``SPLINE``, ``ELLIPSE``), a block insert, an unknown unit.
A dropped edge would be a wrong board, so nothing geometric is skipped in silence;
text, dimensions and hatches are listed in ``ignored``.
"""
from __future__ import annotations

import math
from collections import Counter
from pathlib import Path

from .outline_shape import (
    OutlineEdge,
    Pt,
    check_simple,
    circle_polygon,
    flatten,
    parse_cutouts,
    point_in_polygon,
)

#: ``$INSUNITS`` code → (name, mm per unit).
_INSUNITS = {1: ("in", 25.4), 4: ("mm", 1.0), 5: ("cm", 10.0), 6: ("m", 1000.0),
             8: ("uin", 25.4e-6), 9: ("mil", 0.0254), 13: ("um", 0.001)}
UNITS = dict(_INSUNITS.values())
_DRAWN = frozenset({"LINE", "ARC", "CIRCLE", "LWPOLYLINE", "POLYLINE"})
_REFUSED = frozenset({"SPLINE", "ELLIPSE", "INSERT", "REGION", "3DSOLID", "BODY", "HELIX",
                      "MLINE", "SOLID", "TRACE", "3DFACE", "RAY", "XLINE"})
#: Ends closer than this (mm) are one corner: CAD exports meet to a few um.
JOIN_MM = 0.01
_ROUND = 5


class DxfOutlineError(ValueError):
    """The drawing is not one closed board outline."""


Tags = list[tuple[int, str]]


def _refuse(msg: str) -> DxfOutlineError:
    return DxfOutlineError(f"DXF outline: {msg}")


def _tags(text: str) -> Tags:
    lines = text.splitlines()
    try:
        return [(int(lines[i]), lines[i + 1].strip()) for i in range(0, len(lines) - 1, 2)]
    except ValueError as exc:
        msg = "not an ASCII DXF file (a group code is not a number)"
        raise _refuse(msg) from exc


def _section(tags: Tags, name: str) -> Tags:
    start = next((i + 2 for i, t in enumerate(tags[:-1])
                  if t == (0, "SECTION") and tags[i + 1] == (2, name)), None)
    if start is None:
        return []
    end = next((i for i in range(start, len(tags)) if tags[i] == (0, "ENDSEC")), len(tags))
    return tags[start:end]


def _scale(header: Tags, units: str | None) -> tuple[str, float]:
    if units is not None:
        if units not in UNITS:
            msg = f"units must be one of {', '.join(sorted(UNITS))}, got {units!r}"
            raise _refuse(msg)
        return units, UNITS[units]
    at = next((i for i, t in enumerate(header) if t == (9, "$INSUNITS")), None)
    code = int(header[at + 1][1]) if at is not None and at + 1 < len(header) else 0
    if code not in _INSUNITS:
        msg = (f"the drawing does not say its unit ($INSUNITS is {code}); pass units="
               f"{'/'.join(sorted(UNITS))}")
        raise _refuse(msg)
    return _INSUNITS[code]


def _entities(section: Tags) -> list[tuple[str, Tags]]:
    """``(type, tags)`` per entity; a ``POLYLINE`` carries its vertices' tags."""
    out: list[tuple[str, Tags]] = []
    for code, value in section:
        if code == 0 and value == "VERTEX" and out and out[-1][0] == "POLYLINE":
            out[-1][1].append((0, value))
        elif (code, value) == (0, "SEQEND"):               # the end of a POLYLINE
            continue
        elif code == 0:
            out.append((value, []))
        elif out:
            out[-1][1].append((code, value))
    return out


def _get(tags: Tags, code: int, default: float | None = None) -> float:
    value = next((v for c, v in tags if c == code), None)
    if value is None:
        if default is None:
            msg = f"an entity has no group code {code}"
            raise _refuse(msg)
        return default
    return float(value)


def _on_circle(cx: float, cy: float, r: float, deg: float) -> Pt:
    return (cx + r * math.cos(math.radians(deg)), cy + r * math.sin(math.radians(deg)))


def _bulged(points: list[tuple[float, float, float]], closed: bool) -> list[OutlineEdge]:
    """A polyline's sides. A bulge is tan(a quarter of the arc's angle), positive for
    an arc that runs counter-clockwise."""
    pairs = list(zip(points, points[1:] + points[:1], strict=True))
    out = []
    for (x1, y1, bulge), (x2, y2, _b) in (pairs if closed else pairs[:-1]):
        mid = None
        if abs(bulge) > 1e-9:
            mid = ((x1 + x2) / 2.0 + bulge * (y2 - y1) / 2.0,
                   (y1 + y2) / 2.0 - bulge * (x2 - x1) / 2.0)
        out.append(OutlineEdge((x1, y1), (x2, y2), mid))
    return out


def _polyline(kind: str, tags: Tags) -> list[OutlineEdge]:
    if kind == "POLYLINE":
        cut = next((i for i, t in enumerate(tags) if t == (0, "VERTEX")), len(tags))
        flags = int(_get(tags[:cut], 70, 0))
        if flags & ~(1 | 128):                 # 1 closed, 128 linetype: the rest are
            msg = "a POLYLINE is a mesh, a 3D or a fitted curve"       # not 2D arcs
            raise _refuse(msg)
        body = tags[cut:]
        starts = [i for i, t in enumerate(body) if t == (0, "VERTEX")]
    else:
        flags, body = int(_get(tags, 70, 0)), tags
        starts = [i for i, (code, _v) in enumerate(body) if code == 10]
    points = [(_get(v, 10), _get(v, 20), _get(v, 42, 0.0)) for v in (
        body[a:b] for a, b in zip(starts, [*starts[1:], len(body)], strict=True))]
    return _bulged(points, bool(flags & 1)) if len(points) > 1 else []


def _edges(kind: str, tags: Tags) -> list[OutlineEdge]:
    if kind == "LINE":
        return [OutlineEdge((_get(tags, 10), _get(tags, 20)), (_get(tags, 11), _get(tags, 21)))]
    if kind == "ARC":
        cx, cy, r, a, b = (_get(tags, c) for c in (10, 20, 40, 50, 51))
        b = a + ((b - a) % 360.0 or 360.0)                 # always counter-clockwise
        return [OutlineEdge(_on_circle(cx, cy, r, a), _on_circle(cx, cy, r, b),
                            _on_circle(cx, cy, r, (a + b) / 2.0))]
    return _polyline(kind, tags)


def _moved(edge: OutlineEdge, move) -> OutlineEdge:
    return OutlineEdge(move(edge.start), move(edge.end), None if edge.mid is None
                       else move(edge.mid))


def _loops(edges: list[OutlineEdge]) -> list[list[OutlineEdge]]:
    """The edges joined end to end into closed runs."""
    todo, seen = [], set()
    for e in edges:
        if math.dist(e.start, e.end) < JOIN_MM and e.mid is None:
            continue
        ends = sorted((_key(e.start), _key(e.end)))
        same = (*ends, _key(e.mid or _middle(e)))          # drawn twice, either way round
        if same not in seen:
            seen.add(same)
            todo.append(e)
    loops = []
    while todo:
        run = [todo.pop(0)]
        while math.dist(run[0].start, run[-1].end) >= JOIN_MM:
            at = run[-1].end
            near = [(i, e) for i, e in enumerate(todo)
                    if min(math.dist(at, e.start), math.dist(at, e.end)) < JOIN_MM]
            if len(near) != 1:
                what = ("the outline does not close" if not near
                        else f"{len(near) + 1} lines meet")
                msg = f"{what} at ({at[0]:.3f}, {at[1]:.3f}) mm"
                raise _refuse(msg)
            i, e = near[0]
            todo.pop(i)
            if math.dist(at, e.start) >= JOIN_MM:
                e = OutlineEdge(e.end, e.start, e.mid)
            run.append(e._replace(start=at))
        run[-1] = run[-1]._replace(end=run[0].start)
        loops.append(run)
    return loops


def _key(p: Pt) -> tuple[float, float]:
    return (round(p[0], 3), round(p[1], 3))


def _middle(e: OutlineEdge) -> Pt:
    return ((e.start[0] + e.end[0]) / 2.0, (e.start[1] + e.end[1]) / 2.0)


def _path(run: list[OutlineEdge]) -> list:
    """The run as a spec writes it (:func:`outline_shape.parse_path`)."""
    def xy(p: Pt) -> list[float]:
        return [round(p[0], _ROUND) + 0.0, round(p[1], _ROUND) + 0.0]

    out = [xy(run[0].start), *(xy(e.end) if e.mid is None else
                               {"mid": xy(e.mid), "end": xy(e.end)} for e in run)]
    return out[:-1] if run[-1].mid is None else out


def _area(polygon: list[Pt]) -> float:
    return abs(sum(a[0] * b[1] - b[0] * a[1]
                   for a, b in zip(polygon, polygon[1:] + polygon[:1], strict=True))) / 2.0


def _collect(entities, layer: str | None, scale: float):
    """``(edges, circles, ignored)`` in mm, of the model-space entities on ``layer``."""
    edges: list[OutlineEdge] = []
    circles: list[tuple[Pt, float]] = []
    ignored: Counter = Counter()
    for kind, tags in entities:
        on = next((v for c, v in tags if c == 8), "0")
        if _get(tags, 67, 0) == 1 or (layer is not None and on.lower() != layer.lower()):
            continue
        if kind in _REFUSED:
            msg = (f"{kind} on layer {on!r}: explode it to lines and arcs, or name the "
                   "outline's own layer")
            raise _refuse(msg)
        if kind not in _DRAWN:
            ignored[kind] += 1
            continue
        # an entity drawn from below (extrusion 0, 0, -1) has its x mirrored
        flip = -scale if kind != "LINE" and _get(tags, 230, 1.0) < 0 else scale

        def move(p: Pt, sx: float = flip) -> Pt:
            return (p[0] * sx, p[1] * scale)

        if kind == "CIRCLE":
            circles.append((move((_get(tags, 10), _get(tags, 20))), _get(tags, 40) * 2 * scale))
        else:
            edges += [_moved(e, move) for e in _edges(kind, tags)]
    return edges, circles, dict(ignored)


def dxf_board_outline(path: Path | str, *, layer: str | None = None,
                      units: str | None = None) -> dict:
    """``{board, size_mm, units, layers, ignored}`` from the DXF at ``path``.

    ``board`` is ``{"outline_polygon": …, "cutouts": […]}`` for a circuit spec.
    ``layer`` takes one layer of the drawing (any case), ``units`` (``mm``, ``in``,
    ``mil``, …) replaces the unit the file states. ``layers`` counts what each layer
    of the drawing holds, to choose from."""
    tags = _tags(Path(path).read_text(encoding="utf-8-sig", errors="replace"))
    entities = _entities(_section(tags, "ENTITIES"))
    if not entities:
        msg = "no ENTITIES section with anything in it (a binary DXF is not read)"
        raise _refuse(msg)
    layers = Counter(next((v for c, v in t if c == 8), "0") for k, t in entities if k in _DRAWN)
    unit, scale = _scale(_section(tags, "HEADER"), units)
    edges, circles, ignored = _collect(entities, layer, scale)
    if not edges and not circles:
        msg = f"nothing drawn on layer {layer!r}; the layers are {sorted(layers)}"
        raise _refuse(msg)
    shapes = [(flatten(run), run, None) for run in _loops(edges)]
    shapes += [(circle_polygon(*c), None, c) for c in circles]
    shapes.sort(key=lambda s: -_area(s[0]))
    outer = shapes[0][0]
    outside = [s for s in shapes[1:] if not point_in_polygon(s[0][0], outer)]
    if outside:
        x, y = outside[0][0][0]
        msg = (f"{len(outside) + 1} shapes lie side by side (one at ({x:.3f}, {y:.3f}) mm): "
               f"name the layer with the board outline, of {sorted(layers)}")
        raise _refuse(msg)
    x0, y1 = min(p[0] for p in outer), max(p[1] for p in outer)

    def place(p: Pt) -> Pt:
        return (p[0] - x0, y1 - p[1])

    def written(shape) -> dict:
        _polygon, run, circle = shape
        if circle is not None:
            (x, y), dia = place(circle[0]), circle[1]
            return {"at_mm": [round(x, _ROUND) + 0.0, round(y, _ROUND) + 0.0],
                    "diameter_mm": round(dia, _ROUND)}
        return {"polygon": _path([_moved(e, place) for e in run])}

    board: dict = {}
    if shapes[0][2] is None:
        board["outline_polygon"] = written(shapes[0])["polygon"]
    else:                                                  # a round board: two half circles
        d = round(shapes[0][2][1], _ROUND)
        board["outline_polygon"] = [[0.0, d / 2], {"mid": [d / 2, 0.0], "end": [d, d / 2]},
                                    {"mid": [d / 2, d], "end": [0.0, d / 2]}]
    polygon = [place(p) for p in outer]
    check_simple(polygon, "DXF outline")
    if shapes[1:]:
        board["cutouts"] = [{"name": f"cutout{i + 1}", **written(s)}
                            for i, s in enumerate(shapes[1:])]
        parse_cutouts(board["cutouts"], polygon, None)     # refuses nested or touching ones
    return {"board": board,
            "size_mm": [round(max(p[k] for p in polygon), 4) for k in (0, 1)],
            "units": unit, "layers": dict(sorted(layers.items())), "ignored": ignored}
