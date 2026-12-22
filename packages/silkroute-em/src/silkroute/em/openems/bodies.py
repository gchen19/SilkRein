"""What surrounds the board: 3-D bodies in the solve (housing, battery, display, hand).

Every antenna verdict in this package was read in free space, and the gate said
so. A product is not in free space: a plastic wall 1 mm from an antenna pulls it
down in frequency, a battery beside it takes its ground clearance away, a hand
absorbs what it radiates. This module draws those bodies into the board's own
model, so :func:`~.run_ports.simulate_ports` and
:func:`~.antenna_gate.antenna_gate` can solve the board where it will be used.

**Body spec** — a list of dicts, all mm, in the board's own ``.kicad_pcb`` x/y:

* ``{"shape": "box", "x_mm": [x0, x1], "y_mm": [...], "z_mm": [...]}``
* ``{"shape": "cylinder", "center_mm": [x, y], "diameter_mm": d, "z_mm": [...]}``
* ``{"shape": "housing", "wall_mm": 1.5, "gap_xy_mm": 0.5, "gap_top_mm": 3,
  "gap_bottom_mm": 1}`` — a closed box around the whole board, six walls.
  ``gap_xy_mm`` may be ``[west, east, y_min, y_max]``; ``open_faces`` names
  walls to leave out (``"x_min"``, ``"x_max"``, ``"y_min"``, ``"y_max"``,
  ``"top"``, ``"bottom"``) and ``windows`` cuts holes in side walls:
  ``[{"face": "x_max", "along_mm": [lo, hi], "z_mm": [lo, hi]}]``, ``along_mm``
  in the board's x or y, ``z_mm`` from the top of the board (absent: full height).

``z_ref`` says where a body's ``z_mm`` is measured from: ``"top"`` (default) is
the top of the board, ``"bottom"`` its underside; z is up in both, so a battery
1 to 5 mm under the board is ``{"z_ref": "bottom", "z_mm": [-5, -1]}``.

``material`` is a name from :data:`MATERIALS` or
``{"eps_r", "tan_delta"}`` / ``{"eps_r", "sigma_s_per_m"}`` / ``{"kind": "pec"}``.

**What is drawn.** Dielectrics go in at a negative CSXCAD priority, so the board
always wins where a body overlaps it: a potted board is one box over everything.
Where two dielectrics overlap, the one listed first wins; metal wins over both.
A *metal* body that overlaps the board is refused unless it says
``"touches_board": true``, because metal through a board is a short.
``"ghost": true`` gives a body its mesh lines and its room in the air box and
draws nothing: two cases that each hold the other's bodies as ghosts are solved
on one mesh, so the shift between them is the material's and not the mesher's.
Loss is a constant conductivity, exact at the band centre, as the laminate's is.

**What it is not.** The library's plastics are typical handbook values and vary
by grade and filler by about ±10 % in ``eps_r``; pass the resin's own data when
you have it. Metal is lossless. Bodies are boxes and cylinders, not your CAD.
"""
from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field, fields
from typing import Any

__all__ = [
    "MATERIALS",
    "BodyReport",
    "add_bodies",
    "bodies_digest",
    "bodies_from_enclosure",
    "parse_bodies",
    "resolve_material",
]

_EPS0 = 8.854187817e-12
_C_MM = 299_792_458e3
#: Under the laminate (0): the board wins every overlap with a body.
PRIO_DIELECTRIC_BODY = -10
PRIO_METAL_BODY = -5
#: Cells through a dielectric wall, and per wavelength inside a body.
MIN_WALL_CELLS = 2
#: Cells across a cylinder: a metal one with lines on its four tangents alone holds
#: no mesh edge and is not in the solve.
CYLINDER_CELLS = 8
CELLS_PER_LAMBDA = 12
#: Two coordinates this close are one: the engine tests a metal face against its
#: mesh line exactly, and a face a last bit off its line loses a whole cell.
_SAME_MM = 1e-6
FACES = ("x_min", "x_max", "y_min", "y_max", "bottom", "top")

#: IEEE Std 1528 head-tissue-equivalent liquid: f MHz -> (eps_r, sigma S/m).
#: The accepted stand-in for a head; for a hand it is somewhat too lossy, which
#: errs on the side of a worse antenna.
IEEE1528_HEAD = {
    300: (45.3, 0.87), 450: (43.5, 0.87), 835: (41.5, 0.90), 900: (41.5, 0.97),
    1450: (40.5, 1.20), 1800: (40.0, 1.40), 2450: (39.2, 1.80),
    3000: (38.5, 2.40), 5200: (36.0, 4.66), 5800: (35.3, 5.27),
}

#: name -> spec. ``basis`` travels into the result: a typical value must not
#: read as the caller's resin.
MATERIALS: dict[str, dict[str, Any]] = {
    "abs": {"eps_r": 2.8, "tan_delta": 0.008, "basis": "typical, varies by grade"},
    "pc": {"eps_r": 2.8, "tan_delta": 0.006, "basis": "typical, varies by grade"},
    "pc_abs": {"eps_r": 2.85, "tan_delta": 0.007, "basis": "typical, varies by grade"},
    "nylon_gf30": {"eps_r": 3.7, "tan_delta": 0.014,
                   "basis": "typical, rises with moisture"},
    "silicone": {"eps_r": 3.0, "tan_delta": 0.01, "basis": "typical, varies by filler"},
    "glass": {"eps_r": 7.0, "tan_delta": 0.012, "basis": "typical cover glass"},
    "tissue": {"tissue": True, "basis": "IEEE Std 1528 head liquid, by frequency"},
    "metal": {"kind": "pec", "basis": "lossless metal"},
    "battery": {"kind": "pec", "basis": "pouch or can as lossless metal"},
}


def _interp_tissue(f_hz: float) -> tuple[float, float]:
    """The IEEE 1528 liquid at ``f_hz`` (linear in f, held at the table's ends)."""
    f = min(max(f_hz / 1e6, min(IEEE1528_HEAD)), max(IEEE1528_HEAD))
    pts = sorted(IEEE1528_HEAD)
    hi = next(p for p in pts if p >= f)
    lo = max((p for p in pts if p <= f), default=hi)
    t = 0.0 if hi == lo else (f - lo) / (hi - lo)
    a, b = IEEE1528_HEAD[lo], IEEE1528_HEAD[hi]
    return a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])


def _number(raw: Any, what: str, least: float = -math.inf) -> float:
    try:
        v = float(raw)
    except (TypeError, ValueError):
        v = math.nan
    if not (math.isfinite(v) and v >= least):
        msg = f"{what} must be a finite number{'' if least < 0 else f' >= {least:g}'}, got {raw!r}"
        raise ValueError(msg)
    return v


_LOSS_KEYS = {"tan_delta", "sigma_s_per_m"}


def _caller_material(material: dict) -> dict:
    """A caller's own material, or a refusal: ``loss_tangent`` for ``tan_delta``
    would solve as a lossless plastic."""
    kind = material.get("kind", "dielectric")
    if kind not in ("pec", "dielectric"):
        msg = f"material kind must be 'pec' or 'dielectric', got {kind!r}"
        raise ValueError(msg)
    known = {"kind", "basis"} | (set() if kind == "pec" else {"eps_r", *_LOSS_KEYS})
    if extra := set(material) - known:
        msg = f"material {material!r}: unknown {sorted(extra)}; known: {sorted(known)}"
        raise ValueError(msg)
    if set(material) >= _LOSS_KEYS:
        msg = f"material {material!r}: give tan_delta or sigma_s_per_m, not both"
        raise ValueError(msg)
    return {"basis": "caller", **material}


def resolve_material(material: Any, f_hz: float) -> dict:
    """``{kind, eps_r, sigma_s_per_m, tan_delta, basis, name}`` at ``f_hz``."""
    name = material if isinstance(material, str) else None
    if name is not None:
        if name not in MATERIALS:
            msg = f"unknown material {name!r}; known: {', '.join(sorted(MATERIALS))}"
            raise ValueError(msg)
        spec = MATERIALS[name]
    elif isinstance(material, dict):
        spec = _caller_material(material)
    else:
        msg = "a body needs a material: a name or {'eps_r': …, 'tan_delta': …}"
        raise ValueError(msg)
    if spec.get("kind") == "pec":
        return {"kind": "pec", "name": name or "metal", "basis": spec["basis"]}
    if spec.get("tissue"):
        eps, sigma = _interp_tissue(f_hz)
    else:
        if "eps_r" not in spec:
            msg = f"material {material!r} needs 'eps_r' (or kind='pec')"
            raise ValueError(msg)
        eps = _number(spec["eps_r"], "material eps_r", 1.0)
        sigma = (_number(spec["sigma_s_per_m"], "material sigma_s_per_m", 0.0)
                 if "sigma_s_per_m" in spec else 2 * math.pi * f_hz * _EPS0 * eps
                 * _number(spec.get("tan_delta", 0.0), "material tan_delta", 0.0))
    return {"kind": "dielectric", "name": name or "custom", "eps_r": round(eps, 4),
            "sigma_s_per_m": sigma,
            "tan_delta": round(sigma / (2 * math.pi * f_hz * _EPS0 * eps), 5),
            "basis": spec["basis"]}


def _span(raw: Any, what: str) -> tuple[float, float]:
    try:
        lo, hi = raw
    except (TypeError, ValueError):
        msg = f"{what} must be [lo, hi]"
        raise ValueError(msg) from None
    lo, hi = _number(lo, what), _number(hi, what)
    if not hi > lo:
        msg = f"{what} must have lo < hi, got {[lo, hi]}"
        raise ValueError(msg)
    return lo, hi


_KEYS = {
    "box": {"x_mm", "y_mm", "z_mm", "z_ref"},
    "cylinder": {"center_mm", "diameter_mm", "z_mm", "z_ref"},
    "housing": {"wall_mm", "gap_xy_mm", "gap_top_mm", "gap_bottom_mm", "open_faces",
                "windows"},
}
_COMMON = {"name", "shape", "material", "touches_board", "ghost"}


def _housing_boxes(b: dict, bbox: tuple, z_board: tuple) -> list[tuple]:
    """The housing's walls as ``(face, x, y, z)`` spans, not overlapping."""
    wall = _number(b.get("wall_mm", 1.5), "housing.wall_mm")
    gap = b.get("gap_xy_mm", 0.5)
    gaps = [_number(g, "housing.gap_xy_mm", 0.0)
            for g in (gap if isinstance(gap, (list, tuple)) else [gap] * 4)]
    if wall <= 0 or len(gaps) != 4:
        msg = "housing needs wall_mm > 0 and gap_xy_mm >= 0 (one number, or four)"
        raise ValueError(msg)
    unknown = set(b.get("open_faces") or ()) - set(FACES)
    if unknown:
        msg = f"housing.open_faces: unknown {sorted(unknown)}; faces are {FACES}"
        raise ValueError(msg)
    x0, x1 = bbox[0] - gaps[0], bbox[2] + gaps[1]
    y0, y1 = bbox[1] - gaps[2], bbox[3] + gaps[3]
    z0 = z_board[0] - _number(b.get("gap_bottom_mm", 1.0), "housing.gap_bottom_mm", 0.0)
    z1 = z_board[1] + _number(b.get("gap_top_mm", 3.0), "housing.gap_top_mm", 0.0)
    w = wall
    walls = [("x_min", (x0 - w, x0), (y0 - w, y1 + w), (z0, z1)),
             ("x_max", (x1, x1 + w), (y0 - w, y1 + w), (z0, z1)),
             ("y_min", (x0, x1), (y0 - w, y0), (z0, z1)),
             ("y_max", (x0, x1), (y1, y1 + w), (z0, z1)),
             ("bottom", (x0 - w, x1 + w), (y0 - w, y1 + w), (z0 - w, z0)),
             ("top", (x0 - w, x1 + w), (y0 - w, y1 + w), (z1, z1 + w))]
    kept = [w_ for w_ in walls if w_[0] not in set(b.get("open_faces") or ())]
    for i, win in enumerate(b.get("windows") or ()):
        kept = _cut_window(kept, win, i, z_board[1])
    return kept


def _cut_window(walls: list, win: dict, i: int, z_top: float) -> list:
    """``walls`` with one rectangular hole: the wall it is in becomes up to four
    pieces around it."""
    if not isinstance(win, dict) or win.get("face") not in FACES[:4] or \
            set(win) - {"face", "along_mm", "z_mm", "name"}:
        msg = (f"housing.windows[{i}] is {{face, along_mm, z_mm?}} with face one of "
               f"{FACES[:4]}")
        raise ValueError(msg)
    lo, hi = _span(win.get("along_mm"), f"housing.windows[{i}].along_mm")
    along_x = win["face"].startswith("y")
    out, cut = [], False
    for face, x, y, z in walls:
        a = x if along_x else y
        zw = z if win.get("z_mm") is None else tuple(
            z_top + v for v in _span(win["z_mm"], f"housing.windows[{i}].z_mm"))
        hit = _overlaps(a, (lo, hi)) and _overlaps(z, zw)
        if face.partition("_w")[0] != win["face"] or not hit:
            out.append((face, x, y, z))
            continue
        cut = True
        l0, l1, zl, zh = max(lo, a[0]), min(hi, a[1]), max(zw[0], z[0]), min(zw[1], z[1])
        pieces = [((a[0], l0), z), ((l1, a[1]), z), ((l0, l1), (z[0], zl)),
                  ((l0, l1), (zh, z[1]))]
        out += [(f"{win['face']}_w{i}{k}", *((s, y) if along_x else (x, s)), zz)
                for k, (s, zz) in enumerate(pieces)
                if s[1] - s[0] > 1e-9 and zz[1] - zz[0] > 1e-9]
    if not cut:
        msg = f"housing.windows[{i}] ({win['face']}) cuts no wall: check along_mm and z_mm"
        raise ValueError(msg)
    return out


def parse_bodies(bodies: list, *, board_bbox_mm: tuple, z_board_mm: tuple,
                 f_hz: float) -> list[dict]:
    """The spec resolved to primitives in the model's frame. Unknown keys are
    refused: a misspelt ``materiel`` must not solve as something else."""
    out = []
    for i, b in enumerate(bodies or []):
        if not isinstance(b, dict) or b.get("shape", "box") not in _KEYS:
            msg = f"bodies[{i}].shape must be one of {sorted(_KEYS)}"
            raise ValueError(msg)
        shape, name = b.get("shape", "box"), str(b.get("name") or f"body{i}")
        extra = set(b) - _KEYS[shape] - _COMMON
        if extra:
            msg = f"bodies[{i}] ({shape}): unknown {sorted(extra)}"
            raise ValueError(msg)
        mat = resolve_material(b.get("material"), f_hz)
        base = {"name": name, "material": mat, "touches_board": bool(b.get("touches_board")),
                "ghost": bool(b.get("ghost"))}
        if shape == "housing":
            out += [{**base, "name": f"{name}.{face}", "shape": "box", "x": x, "y": y, "z": z}
                    for face, x, y, z in _housing_boxes(b, board_bbox_mm, z_board_mm)]
            continue
        ref = b.get("z_ref", "top")
        if ref not in ("top", "bottom"):
            msg = f"bodies[{i}].z_ref must be 'top' or 'bottom', got {ref!r}"
            raise ValueError(msg)
        z0 = z_board_mm[1] if ref == "top" else z_board_mm[0]
        z = tuple(z0 + v for v in _span(b.get("z_mm"), f"bodies[{i}].z_mm"))
        if shape == "box":
            out.append({**base, "shape": "box", "z": z,
                        "x": _span(b.get("x_mm"), f"bodies[{i}].x_mm"),
                        "y": _span(b.get("y_mm"), f"bodies[{i}].y_mm")})
            continue
        d = _number(b.get("diameter_mm", 0.0), f"bodies[{i}].diameter_mm")
        c = b.get("center_mm")
        if d <= 0 or not isinstance(c, (list, tuple)) or len(c) != 2:
            msg = f"bodies[{i}] (cylinder) needs center_mm [x, y] and diameter_mm > 0"
            raise ValueError(msg)
        cx, cy = (_number(v, f"bodies[{i}].center_mm") for v in c)
        out.append({**base, "shape": "cylinder", "z": z, "center": (cx, cy), "d": d,
                    "x": (cx - d / 2, cx + d / 2), "y": (cy - d / 2, cy + d / 2)})
    return out


def _overlaps(a: tuple, b: tuple) -> bool:
    return min(a[1], b[1]) - max(a[0], b[0]) > 1e-9


def _draw_body(csx: Any, p: dict, props: dict, rank: int) -> None:
    mat = p["material"]
    metal = mat["kind"] == "pec"
    key = json.dumps(mat, sort_keys=True)
    if key not in props:
        tag = f"body_{len(props)}_{mat['name']}"
        props[key] = (csx.AddMetal(tag) if metal else
                      csx.AddMaterial(tag, epsilon=mat["eps_r"],
                                      kappa=mat["sigma_s_per_m"]))
    # The engine's sort is not stable: equal priorities share an overlap at random.
    prio = PRIO_METAL_BODY if metal else PRIO_DIELECTRIC_BODY - rank
    if p["shape"] == "cylinder":
        cx, cy = p["center"]
        props[key].AddCylinder([cx, cy, p["z"][0]], [cx, cy, p["z"][1]],
                               p["d"] / 2, priority=prio)
    else:
        props[key].AddBox([p["x"][0], p["y"][0], p["z"][0]],
                          [p["x"][1], p["y"][1], p["z"][1]], priority=prio)


@dataclass
class BodyReport:
    """What :func:`add_bodies` drew, and what the mesher needs to know of it."""

    extent: dict[str, tuple[float, float]]
    lines: dict[str, list[float]]
    summary: list[dict] = field(default_factory=list)
    #: Per axis, ``(face, opposite face)`` of each metal body.
    metal_faces: dict[str, list[tuple[float, float]]] = field(default_factory=dict)


def _on_known(p: dict, known: dict[str, list[float]]) -> dict:
    """``p`` with every face within ``_SAME_MM`` of a coordinate in ``known`` put on
    it, and the rest added there."""
    out = dict(p)
    for ax in "xyz":
        span = []
        for v in p[ax]:
            near = min(known[ax], key=lambda k, v=v: abs(k - v), default=math.inf)
            if abs(near - v) > _SAME_MM:
                near = float(v)
                known[ax].append(near)
            span.append(near)
        out[ax] = tuple(span)
    return out


def add_bodies(csx: Any, bodies: list, *, board_bbox_mm: tuple, z_board_mm: tuple,
               f_hz: float, edges_mm: dict | None = None) -> BodyReport:
    """Draw ``bodies`` into ``csx`` and return their extent and mesh lines.

    ``lines`` are the faces, plus enough lines through each dielectric that a
    thin wall has :data:`MIN_WALL_CELLS` cells and a high-permittivity body
    :data:`CELLS_PER_LAMBDA` per wavelength. The mesher adds them after its fine
    pass, so a wall 10 mm off the board does not drag the fine cell out to it.
    ``edges_mm`` is the board's own coordinates per axis: a face on one is drawn
    exactly there. ``csx=None`` draws nothing and only refuses what is wrong."""
    prims = parse_bodies(bodies, board_bbox_mm=board_bbox_mm,
                         z_board_mm=z_board_mm, f_hz=f_hz)
    board = {"x": (board_bbox_mm[0], board_bbox_mm[2]),
             "y": (board_bbox_mm[1], board_bbox_mm[3]), "z": tuple(z_board_mm)}
    extent = dict(board)
    known = {ax: [*board[ax], *map(float, (edges_mm or {}).get(ax, ()))] for ax in "xyz"}
    lines: dict[str, set] = {"x": set(), "y": set(), "z": set()}
    faces: dict[str, list] = {"x": [], "y": [], "z": []}
    props: dict[str, Any] = {}
    summary = []
    for rank, p in enumerate(_on_known(p, known) for p in prims):
        mat, metal = p["material"], p["material"]["kind"] == "pec"
        inside = all(_overlaps(p[ax], board[ax]) for ax in "xyz")
        if metal and inside and not p["touches_board"] and not p["ghost"]:
            msg = (f"metal body {p['name']!r} passes through the board "
                   f"(x {p['x']}, y {p['y']}, z {p['z']} mm; board z {board['z']}): "
                   "move it, or say touches_board=true if it really is bonded to it")
            raise ValueError(msg)
        if not p["ghost"] and csx is not None:
            _draw_body(csx, p, props, rank)
        pitch = (math.inf if metal else
                 _C_MM / f_hz / math.sqrt(mat["eps_r"]) / CELLS_PER_LAMBDA)
        for ax in "xyz":
            lo, hi = p[ax]
            curved = p["shape"] == "cylinder" and ax != "z"
            n = max(CYLINDER_CELLS if curved else 1 if metal else MIN_WALL_CELLS,
                    math.ceil((hi - lo) / pitch))
            lines[ax].update((lo, hi, *(round(lo + (hi - lo) * k / n, 6) for k in range(1, n))))
            if metal and not curved:
                faces[ax] += [(lo, hi), (hi, lo)]
            extent[ax] = (min(extent[ax][0], lo), max(extent[ax][1], hi))
        if p["ghost"]:
            continue
        summary.append({"name": p["name"], "shape": p["shape"],
                        **{f"{ax}_mm": [round(v, 4) for v in p[ax]] for ax in "xyz"},
                        "material": mat})
    return BodyReport(extent=extent, lines={a: sorted(v) for a, v in lines.items()},
                      summary=summary, metal_faces=faces)


def bodies_digest(bodies: list | None) -> str | None:
    """A stable hash of a body spec: a verdict read in one housing must not be
    taken for a verdict in another, or in free space."""
    if not bodies:
        return None
    return hashlib.sha256(json.dumps(bodies, sort_keys=True).encode()).hexdigest()


def bodies_from_enclosure(enclosure: dict, *, board_bbox_mm: tuple, z_board_mm: tuple,
                          material: Any = "pc_abs", wall_mm: float = 2.0,
                          keepout_materials: dict | None = None) -> list[dict]:
    """An ``EnclosureSpec`` dict (``check_enclosure_fit``'s input) as bodies.

    The cavity frame is y-up with its floor at z = 0; the board's file is
    y-down, so cavity y maps to ``y_max - (y - offset)``. The board sits on
    ``standoff_height_mm``. Port windows are cut. ``keepout_materials`` maps each
    keepout's name to what fills it (``{"battery": "battery"}``): the spec only
    says a volume is taken, and a rib and a battery are opposite things to an
    antenna, so one left out is refused. Bosses are not drawn."""
    from silkroute.core.enclosure_spec import EnclosureSpec, parse_enclosure_spec

    unknown = set(enclosure) - {f.name for f in fields(EnclosureSpec)}
    if unknown:
        msg = f"enclosure: unknown {sorted(unknown)}"
        raise ValueError(msg)
    fills = dict(keepout_materials or {})
    enc = parse_enclosure_spec(enclosure)
    ex, ey, ez = enc.internal_size_mm
    x0, y0, x1, y1 = board_bbox_mm
    bw, bh = x1 - x0, y1 - y0
    off = enc.board_offset_mm or ((ex - bw) / 2.0, (ey - bh) / 2.0)
    thick = z_board_mm[1] - z_board_mm[0]
    top_gap = ez - enc.standoff_height_mm - thick
    gaps = [off[0], ex - off[0] - bw, ey - off[1] - bh, off[1]]
    if min(gaps) < 0 or top_gap < 0 or enc.standoff_height_mm < 0:
        msg = (f"the {bw:g} x {bh:g} x {thick:g} mm board does not fit the "
               f"{ex:g} x {ey:g} x {ez:g} mm cavity at offset {list(off)}")
        raise ValueError(msg)
    named = {k.name for k in enc.keepouts}
    if named != set(fills):
        msg = (f"keepout_materials must name every keepout {sorted(named)} and nothing "
               f"else, got {sorted(fills)}: is it a rib (the housing's plastic) or a battery?")
        raise ValueError(msg)
    faces = {"west": "x_min", "east": "x_max", "south": "y_max", "north": "y_min"}
    windows = []
    for w in enc.port_windows:
        face = faces[w.wall]
        origin, sign = (x0 - off[0], 1) if face[0] == "y" else (y1 + off[1], -1)
        mid, z_floor = origin + sign * w.center_mm, enc.standoff_height_mm + thick
        windows.append({"face": face, "along_mm": [mid - w.width_mm / 2, mid + w.width_mm / 2],
                        **({"z_mm": [w.z_mm[0] - z_floor, w.z_mm[1] - z_floor]}
                           if w.z_mm else {})})
    out: list[dict] = [{
        "name": enc.name, "shape": "housing", "material": material, "wall_mm": wall_mm,
        "gap_xy_mm": gaps, "gap_top_mm": top_gap,
        "gap_bottom_mm": enc.standoff_height_mm, **({"windows": windows} if windows else {})}]
    for k in enc.keepouts:
        kx0, ky0, kx1, ky1 = k.rect_mm
        out.append({
            "name": k.name, "shape": "box", "material": fills[k.name],
            "z_ref": "bottom",
            "x_mm": [x0 + kx0 - off[0], x0 + kx1 - off[0]],
            "y_mm": [y1 - (ky1 - off[1]), y1 - (ky0 - off[1])],
            "z_mm": [k.z_mm[0] - enc.standoff_height_mm,
                     k.z_mm[1] - enc.standoff_height_mm]})
    return out
