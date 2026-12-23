"""Planar antennas other than the inverted-F: the copper, the board file, the solver's copy.

The inverted-F (:mod:`.ifa`) is one antenna on one kind of board. This module
draws the others a product uses, all fed ACROSS A GAP in one copper layer, so
one emitter serves a sticker on a plastic housing and a corner of an FR4 board:

* ``dipole`` — two arms and no ground plane: the flex antenna. ``max_length_mm``
  folds the arms into a meander.
* ``monopole`` — one arm against a printed ground plane, straight or folded.
* ``slot`` — a half-wave slot in a copper sheet, fed near one end.

A layout is a plain dict of rectangles. :func:`emit_planar_antenna_board` writes
it as a ``.kicad_pcb`` and the solver reads that file's copper, so what is tuned
is what ships. **The feed is always at** :data:`FEED_AT`, whatever the length,
so the coordinates of a body placed beside the antenna survive a retune.

**Thin film.** A 25 um polyimide core gets z cells of 8 um and the time step
follows the smallest cell. :func:`solver_substrate` replaces a film thinner than
:data:`TWIN_MM` by a slab that thick with the same ``sum((eps_r - 1) * t)``: the
first-order effect of a thin sheet on a field along it. The copper is untouched.
The two agree within 1 % in frequency: see :func:`solver_substrate`.

Not modelled: the cable. A dipole has no balun, and the coax shield it is
soldered to carries current and moves the resonance.
"""
from __future__ import annotations

import itertools
import math
import uuid
from pathlib import Path
from typing import Any

from silkrein.core import sexpr

__all__ = [
    "FEED_AT",
    "STRUCTURES",
    "SUBSTRATES",
    "antenna_layout",
    "emit_planar_antenna_board",
    "expand_environment",
    "gap_port_from_board",
    "resolve_substrate",
    "solver_substrate",
    "start_length_mm",
    "wall_contrast_mm",
]

STRUCTURES = ("dipole", "monopole", "slot")
FEEDS = ("coax_pads", "ufl")
ANTENNA_REF = "AE1"
#: Where the feed gap's centre lands on the page, always.
FEED_AT = (100.0, 100.0)
_C_MM = 299_792_458e3
_NS = uuid.UUID("7c000000-0000-0000-0000-0000000002aa")

#: Copper to board edge: KiCad's default rule; JLCPCB's flex floor is 0.3 mm
#: (jlcpcb.com/capabilities/flex-pcb-capabilities).
#: The 50 um core is the thicker of their two; ``coverlay`` is a mask dict, the one
#: they put on it: 25 um PI + 25 um adhesive, er 2.9. With 18 um of copper that is
#: their 0.12 mm finished, single-sided. (A 25 um core gets 12.5 + 15 um.)
SUBSTRATES: dict[str, dict[str, Any]] = {
    "flex": {"material": "Polyimide", "eps_r": 3.3, "loss_tangent": 0.003,
             "thickness_mm": 0.05, "copper_mm": 0.018, "edge_mm": 0.5,
             "coverlay": {"thickness_mm": 0.05, "epsilon_r": 2.9}},
    "fr4": {"material": "FR4", "eps_r": 4.5, "loss_tangent": 0.02,
            "thickness_mm": 1.53, "copper_mm": 0.035, "edge_mm": 0.5,
            "coverlay": None},
}
_FILM_COVERLAY_TAN_D = 0.02          # acrylic/epoxy adhesive dominates; typical
#: Slab thickness a thinner film is solved as; four z lines through it.
TWIN_MM = 0.3
_TWIN_COPPER_MM = 0.1

#: A fold's cross limb counts for this much of its length: measured on the
#: inverted-F's meander (``ifa_geometry._MEANDER_LIMB_ETA``). A start value only.
_LIMB_ETA = 0.448
_MIN_FOLD_GAP_MM = 0.3
#: Copper on the netless radiator is a polygon, which DRC does not measure.
_MIN_TRACE_MM = 0.1
#: What a fold must hold over the length needed, so the tuner can lengthen it.
_FOLD_SPARE = 1.12
_COAX_GAP_MM = 1.0
_COAX_PAD_MM = 2.5

# Hirose U.FL-R-SMT land pattern (KiCad's own footprint), with +u toward the
# signal pad. No copper may sit between the lands, so the shield side is joined
# behind them and the gap the port spans is 1.9 mm.
_UFL_SIGNAL = (1.0, 2.05, -0.5, 0.5)
_UFL_GROUND = ((-1.1, 1.1, 0.95, 2.0), (-1.1, 1.1, -2.0, -0.95))
# The antenna's own pads overlap the connector's by a sliver: a copy of a land under
# the land is geometry openEMS drops, and a dropped primitive fails the run's health.
_UFL_BRIDGE = (-1.9, -0.9, -2.0, 2.0)


def _positive(name: str, value: Any) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        v = float("nan")
    if not (math.isfinite(v) and v > 0):
        msg = f"{name} must be a positive number, got {value!r}"
        raise ValueError(msg)
    return v


# --- the laminate ------------------------------------------------------------

def resolve_substrate(spec: str | dict) -> dict:
    """A substrate by name (``"flex"``, ``"fr4"``) or as a dict: ``{"base":
    "flex", ...overrides}``. Keys: ``material, eps_r, loss_tangent,
    thickness_mm, copper_mm, edge_mm, coverlay`` (``None`` or
    ``{"thickness_mm", "epsilon_r"}``). Without ``base`` the first five are
    required. An unknown key is refused."""
    if isinstance(spec, str):
        if spec not in SUBSTRATES:
            msg = (f"unknown substrate {spec!r}; known: {sorted(SUBSTRATES)}, "
                   "or a dict")
            raise ValueError(msg)
        return {"name": spec, **SUBSTRATES[spec]}
    if not isinstance(spec, dict):
        msg = "substrate must be 'flex', 'fr4' or a dict"
        raise TypeError(msg)
    known = set(SUBSTRATES["flex"])
    if extra := set(spec) - known - {"base"}:
        msg = f"substrate: unknown {sorted(extra)}; known: {sorted(known | {'base'})}"
        raise ValueError(msg)
    base = resolve_substrate(spec["base"]) if spec.get("base") else {
        "name": "custom", "edge_mm": 0.5, "coverlay": None}
    out = {**base, **{k: v for k, v in spec.items() if k != "base"}}
    needed = ("material", "eps_r", "loss_tangent", "thickness_mm", "copper_mm")
    if missing := [k for k in needed if out.get(k) is None]:
        msg = f"substrate: missing {missing} (or give 'base')"
        raise ValueError(msg)
    for k in ("eps_r", "thickness_mm", "copper_mm", "edge_mm"):
        out[k] = _positive(f"substrate.{k}", out[k])
    try:
        out["loss_tangent"] = float(out["loss_tangent"])
    except (TypeError, ValueError):
        out["loss_tangent"] = float("nan")
    if out["eps_r"] < 1 or not 0 <= out["loss_tangent"] < 1:
        msg = "substrate: eps_r must be >= 1 and loss_tangent in [0, 1)"
        raise ValueError(msg)
    from silkrein.core.analysis.mask_declared import mask_of
    try:
        mask_of(out["coverlay"])
    except TypeError as exc:
        msg = f"substrate.coverlay: {exc}"
        raise ValueError(msg) from exc
    return out


def expand_environment(environment: list | None, outline: tuple) -> list[dict]:
    """The :mod:`.bodies` list for this board size. ``{"shape": "wall",
    "material", "thickness_mm", "side": "bottom"|"top", "gap_mm": 0,
    "margin_mm": 5}`` is a housing wall the antenna is stuck to: it becomes a box
    that follows the outline from one length to the next. Everything else passes
    through (absolute x/y: the feed is at :data:`FEED_AT`)."""
    out = []
    for i, b in enumerate(environment or []):
        if not isinstance(b, dict) or b.get("shape") != "wall":
            out.append(b)
            continue
        known = {"shape", "name", "material", "thickness_mm", "side", "gap_mm", "margin_mm"}
        if extra := set(b) - known:
            msg = f"environment[{i}] (wall): unknown {sorted(extra)}"
            raise ValueError(msg)
        t = _positive(f"environment[{i}].thickness_mm", b.get("thickness_mm"))
        side = b.get("side", "bottom")
        try:
            gap, m = float(b.get("gap_mm", 0.0)), float(b.get("margin_mm", 5.0))
        except (TypeError, ValueError):
            gap = m = -1.0
        if side not in ("top", "bottom") or not (0 <= gap < math.inf and 0 <= m < math.inf):
            msg = (f"environment[{i}] (wall): side is 'top' or 'bottom', gap_mm "
                   "and margin_mm are >= 0")
            raise ValueError(msg)
        x0, y0, x1, y1 = outline
        out.append({"name": b.get("name", f"wall{i}"), "shape": "box",
                    "material": b.get("material"), "z_ref": side,
                    "x_mm": [x0 - m, x1 + m], "y_mm": [y0 - m, y1 + m],
                    "z_mm": [gap, gap + t] if side == "top" else [-gap - t, -gap]})
    return out


def wall_contrast_mm(bodies: list[dict], outline: tuple, f0_hz: float) -> float:
    """``sum((eps_r - 1) * t)`` of the dielectric walls that cover the board and
    touch it (within 0.5 mm), for the start length."""
    from .bodies import resolve_material
    total = 0.0
    for b in bodies:
        if b.get("shape", "box") != "box" or not _covers(b, outline):
            continue
        lo, hi = map(float, b["z_mm"])
        mat = resolve_material(b.get("material"), f0_hz)
        gap = lo if b.get("z_ref", "top") == "top" else -hi
        if mat["kind"] == "dielectric" and gap <= 0.5:
            total += (mat["eps_r"] - 1.0) * (hi - lo)
    return total


def _covers(b: dict, outline: tuple) -> bool:
    x0, y0, x1, y1 = outline
    return (b.get("shape", "box") == "box" and b["x_mm"][0] <= x0 and b["x_mm"][1] >= x1
            and b["y_mm"][0] <= y0 and b["y_mm"][1] >= y1)


def solver_substrate(sub: dict, bodies: list[dict], outline: tuple, f0_hz: float,
                     ) -> tuple[dict, list[dict], dict]:
    """``(substrate, bodies, note)`` to solve on: the same board without the
    layers that only cost time steps.

    The copper is solved as a sheet, so its foil only adds a thin z cell: it
    becomes 0.1 mm. A film under :data:`TWIN_MM`, with its coverlay, becomes a
    slab of :data:`TWIN_MM` holding the same ``sum((eps_r - 1) * t)``. Each body
    keeps its distance from the copper, and a dielectric wall that reaches into
    the slab's depth is folded into that sum, which needs it to cover the whole
    outline. A body that reaches in and does not, or is metal, leaves the board
    as drawn; ``note`` says which was done.

    Measured on a 57 mm dipole at 2.45 GHz on 0.1 mm of polyimide: resolved film
    2.3272 GHz, 80.6 + 24.5j ohm at f0, 33 600 steps; slab 2.3272 GHz,
    80.7 + 24.8j ohm, 11 934 steps. A 46 mm one on 0.05 mm stuck to 1.5 mm of ABS:
    film 2.539 GHz, 48.9 - 20.7j ohm, 181 s; slab with the wall folded in 2.524 GHz,
    49.2 - 17.7j ohm, 44 s (one step of the sweep, 0.6 % low)."""
    from .bodies import resolve_material
    t, cov, cu = float(sub["thickness_mm"]), sub.get("coverlay"), float(sub["copper_mm"])
    if cu >= _TWIN_COPPER_MM or (cov and t >= TWIN_MM):
        return sub, bodies, {"how": "as drawn"}
    depth, tc = max(t, TWIN_MM), float(cov["thickness_mm"]) if cov else 0.0
    up, down = max(tc, cu) - _TWIN_COPPER_MM, depth + _TWIN_COPPER_MM - t
    plies = [(sub["eps_r"], float(sub["loss_tangent"]), t)]
    if cov:
        plies.append((float(cov.get("epsilon_r", cov.get("eps_r"))),
                      _FILM_COVERLAY_TAN_D, tc))
    moved = []
    for b in bodies:
        if b.get("shape") == "housing":
            top, bottom = float(b.get("gap_top_mm", 3.0)), float(b.get("gap_bottom_mm", 1.0))
            moved.append({**b, "gap_top_mm": top + up, "gap_bottom_mm": bottom - down})
            blocked = min(top + up, bottom - down) < 0
        else:
            lo, hi = map(float, b["z_mm"])
            mat = resolve_material(b.get("material"), f0_hz)
            on_top = b.get("z_ref", "top") == "top"
            dz = up if on_top else down
            moved.append({**b, "z_mm": [lo + dz, hi + dz]})
            into = -(lo + dz) if on_top else hi + dz          # past the outer copper's face
            if mat["kind"] == "pec":
                blocked = into > 0
            else:
                blocked = into > _TWIN_COPPER_MM + 1e-9 and (on_top or not _covers(b, outline))
                if into > _TWIN_COPPER_MM and not on_top:
                    # what of it lies between the film's underside and the slab's
                    plies.append((mat["eps_r"], mat["tan_delta"],
                                  max(0.0, min(depth, t - lo) - (t - hi))))
        if blocked:
            return sub, bodies, {"how": "as drawn", "why": (
                f"{b.get('name', 'a body')} is within the equivalent slab's depth of the "
                "board, and is metal, a housing, or does not cover the outline")}
    eps = 1.0 + sum((e - 1.0) * h for e, _d, h in plies) / depth
    tan_d = sum(e * d * h for e, d, h in plies) / (eps * depth)
    slab = {**sub, "eps_r": round(eps, 4), "loss_tangent": round(tan_d, 6),
            "thickness_mm": depth, "copper_mm": _TWIN_COPPER_MM, "coverlay": None}
    return slab, moved, {"how": "equivalent slab" if t < TWIN_MM else "thicker foil",
                         "slab_mm": depth,
                         "slab_eps_r": slab["eps_r"], "core_mm": t}


# --- lengths -----------------------------------------------------------------

#: ``sqrt(eps_eff) = 1 + a c / (c + b)`` for ``c = sum((eps_r - 1) t)`` on one side
#: of the copper, fitted to two quick solves of a 2 mm strip dipole at 2.45 GHz:
#: 1.035 at c = 0.23 (0.1 mm polyimide), 1.224 at c = 2.87 (film on 1.5 mm ABS).
#: A slot's field is IN the sheet's gap, so it feels the laminate more.
_LOADING = {"dipole": (0.42, 2.55), "monopole": (0.42, 2.55), "slot": (0.62, 2.55)}


def start_length_mm(structure: str, f0_hz: float, sub: dict, wall_mm: float = 0.0) -> float:
    """The closed-form ELECTRICAL length of the tuned part: one arm of a dipole
    from the feed's centre, a monopole's arm from the ground edge, a whole slot.
    ``wall_mm`` is the ``sum((eps_r - 1) * t)`` of what the board is stuck to. A
    start value: the tuner measures the rest."""
    lam = _C_MM / float(f0_hz)
    frac = {"dipole": 0.23, "monopole": 0.28, "slot": 0.47}[structure]
    a, b = _LOADING[structure]
    c = (sub["eps_r"] - 1.0) * sub["thickness_mm"] + wall_mm
    return frac * lam / (1.0 + a * c / (c + b))


def _arm_path(length: float, u0: float, fold: dict | None) -> list[tuple[float, float]]:
    """The centreline of one arm from ``(u0, 0)``, ``length`` mm of copper long."""
    if not fold:
        return [(u0, 0.0), (u0 + length, 0.0)]
    amp, pitch = fold["amplitude_mm"], fold["pitch_mm"]
    pts, left, side = [(u0, 0.0)], length, 1
    moves = [(fold["lead_mm"], 0.0), (0.0, amp / 2)]
    while left > 1e-9:
        du, dv = moves.pop(0)
        step = abs(du) + abs(dv)
        k = min(1.0, left / step)
        pts.append((pts[-1][0] + du * k, pts[-1][1] + dv * k))
        left -= step
        if not moves:
            moves = [(pitch, 0.0), (0.0, -side * amp)]
            side = -side
    return pts


def _path_rects(pts: list, w: float) -> list[tuple]:
    """``(u0, u1, v0, v1)`` per segment, corners squared, both ends cut flush."""
    out = []
    n = len(pts) - 1
    for i, ((ua, va), (ub, vb)) in enumerate(itertools.pairwise(pts)):
        a = 0.0 if i == 0 else w / 2
        b = 0.0 if i == n - 1 else w / 2
        if abs(ub - ua) > abs(vb - va):
            out.append((ua - a, ub + b, va - w / 2, va + w / 2))
        else:
            s = 1 if vb >= va else -1
            lo, hi = sorted((va - s * a, vb + s * b))
            out.append((ua - w / 2, ua + w / 2, lo, hi))
    return out


def _fold_for(need_mm: float, room_mm: float, height_mm: float, w: float,
              u0: float) -> dict:
    """The widest-pitch meander whose electrical length reaches ``need_mm`` with
    12 % to spare inside ``room_mm`` x ``height_mm``."""
    amp, lead = round(height_mm - w, 3), 1.5 * w
    floor = w + max(_MIN_FOLD_GAP_MM, 0.5 * w)
    run = room_mm - u0 - lead - w / 2
    best = 0.0
    n = 1
    while amp > w and run / max(1, n - 1) >= floor:
        pitch = run / max(1, n - 1)
        reach = u0 + lead + (n - 1) * pitch + _LIMB_ETA * amp * (n - 0.5)
        best = max(best, reach)
        if reach >= _FOLD_SPARE * need_mm:
            return {"amplitude_mm": amp, "pitch_mm": math.floor(pitch * 1e3) / 1e3, "lead_mm": lead,
                    "n_limbs": n, "room_mm": room_mm}
        n += 1
    msg = (
           f"no fold fits: the arm needs an electrical length of {_FOLD_SPARE * need_mm:.1f} mm "
           f"(room to tune included) and the space given folds at most {best:.1f} mm; raise "
           "max_length_mm, max_width_mm or ground_mm's width, "
           f"or narrow trace_width_mm (now {w:g})")
    raise ValueError(msg)


def _fold_length(need_mm: float, fold: dict, u0: float) -> float:
    """Copper length whose u-travel plus ``_LIMB_ETA`` x cross-travel is ``need_mm``."""
    lo, hi = 0.0, 40.0 * need_mm
    for _ in range(60):
        mid = 0.5 * (lo + hi)
        pts = _arm_path(mid, u0, fold)
        cross = sum(abs(b[1] - a[1]) for a, b in itertools.pairwise(pts))
        lo, hi = (mid, hi) if pts[-1][0] + _LIMB_ETA * cross < need_mm else (lo, mid)
    return hi


# --- the layouts ---------------------------------------------------------------

def _feed_parts(feed: str, w: float) -> dict:
    """The feed in the local frame: gap faces, port width, pads, arm roots."""
    if feed == "ufl":
        # The copper reaches past the connector's lands, so that the netless arms
        # meet this footprint's pads and stay 0.25 mm off the connector's.
        sig = (_UFL_SIGNAL[1] - 0.2, _UFL_SIGNAL[1] + 0.5, _UFL_SIGNAL[2], _UFL_SIGNAL[3])
        return {"gap": (_UFL_BRIDGE[1], _UFL_SIGNAL[0]), "port_w": 1.0, "root": 2.3, "back": -1.6,
                "pads": [("1", sig), ("2", _UFL_BRIDGE)],
                "half_height": 2.0, "open_mask": False}
    g = _COAX_GAP_MM / 2
    hw = max(w, 2.0) / 2
    return {"gap": (-g, g), "port_w": 2 * hw, "root": g + _COAX_PAD_MM / 2,
            "back": -g - _COAX_PAD_MM / 2,
            "pads": [("1", (g, g + _COAX_PAD_MM, -hw, hw)),
                     ("2", (-g - _COAX_PAD_MM, -g, -hw, hw))],
            "half_height": hw, "open_mask": True}


def _placer(axis: str):
    """Local ``(u0, u1, v0, v1)`` to page ``[x0, y0, x1, y1]``."""
    cx, cy = FEED_AT

    def place(r: tuple) -> list[float]:
        u0, u1, v0, v1 = r
        box = (u0, v0, u1, v1) if axis == "x" else (v0, u0, v1, u1)
        return [round(box[0] + cx, 4), round(box[1] + cy, 4),
                round(box[2] + cx, 4), round(box[3] + cy, 4)]
    return place


def antenna_layout(structure: str, f0_hz: float, sub: dict, *,
                   length_mm: float | None = None, fold: dict | None = None,
                   feed: str = "coax_pads", trace_width_mm: float | None = None,
                   max_length_mm: float | None = None, max_width_mm: float | None = None,
                   ground_mm: list | None = None, feed_frac: float | None = None,
                   wall_mm: float = 0.0) -> dict:
    """The copper of one antenna as rectangles, at a tuned length or the
    closed-form one. ``length_mm`` is copper length: per arm from its root for a
    dipole or monopole, end to end for a slot. ``max_length_mm`` bounds the whole
    board along the antenna; ``fold`` pins a meander already chosen, so a tuner
    moves one number; ``wall_mm`` as in :func:`start_length_mm`."""
    if structure not in STRUCTURES:
        msg = f"structure must be one of {STRUCTURES}, got {structure!r}"
        raise ValueError(msg)
    if feed not in FEEDS:
        msg = f"feed must be one of {FEEDS}, got {feed!r}"
        raise ValueError(msg)
    f0_hz = _positive("f0_hz", f0_hz)
    lam = _C_MM / f0_hz
    if ground_mm is not None and structure == "dipole":
        msg = "a dipole has no ground plane: ground_mm is for 'monopole' and 'slot'"
        raise ValueError(msg)
    if feed_frac is not None and structure != "slot":
        msg = "feed_frac is the slot's feed position; it does nothing here"
        raise ValueError(msg)
    if structure == "slot":
        if feed == "ufl" or any(
                v is not None for v in (max_length_mm, trace_width_mm, max_width_mm)):
            msg = ("a slot takes f0_hz, ground_mm and feed_frac; it does not fold, has "
                   "no trace, and a u.FL's lands would bridge it (feed='coax_pads')")
            raise ValueError(msg)
        return _slot_layout(f0_hz, lam, sub, length_mm, ground_mm, feed_frac, wall_mm)
    w = (round(lam / (120.0 if max_length_mm else 60.0), 2) if trace_width_mm is None
         else _positive("trace_width_mm", trace_width_mm))
    if w < _MIN_TRACE_MM:
        msg = f"trace_width_mm {w:g} is under the {_MIN_TRACE_MM:g} mm a fab etches"
        raise ValueError(msg)
    parts = _feed_parts(feed, w)
    gnd = _ground(ground_mm, lam) if structure == "monopole" else None
    room, height = _arm_space(structure, lam, sub["edge_mm"], w, parts, gnd,
                              max_length_mm, max_width_mm)
    need, root = start_length_mm(structure, f0_hz, sub, wall_mm), parts["root"]
    # A monopole's electrical length starts at the ground edge, a dipole's at the
    # centre of the gap; both are measured from u = 0 here.
    if structure == "monopole":
        need += parts["gap"][0]
    if fold is None and room is not None and need > room:
        fold = _fold_for(need, room, height, w, root)
    if length_mm is None:
        length_mm = _fold_length(need, fold, root) if fold else need - root
    if length_mm < 2 * w:
        msg = (f"at {f0_hz / 1e6:.0f} MHz the arm beyond the feed would be "
               f"{length_mm:.1f} mm: too short for a {w:g} mm trace and this feed")
        raise ValueError(msg)
    rects = _path_rects(_arm_path(length_mm, root, fold), w)
    tip = max(r[1] for r in rects)
    if room is not None and tip > room + 1e-6:
        msg = f"the tuned arm reaches {tip:.1f} mm and max_length_mm leaves {room:.1f}"
        raise ValueError(msg)
    return {"structure": structure, "feed": feed, "f0_hz": f0_hz,
            "length_mm": round(length_mm, 4), "trace_width_mm": w, "fold": fold,
            "electrical_start_mm": round(need, 2), "root_mm": root,
            "tip_mm": round(tip, 3), "room_mm": room, "open_mask": parts["open_mask"],
            **_place_arms(structure, rects, parts, sub["edge_mm"], tip, gnd)}


def _arm_space(structure: str, lam: float, edge: float, w: float, parts: dict,
               gnd: tuple | None, max_length_mm: float | None,
               max_width_mm: float | None) -> tuple[float | None, float]:
    """``(how far out an arm may reach or None, the copper height a fold may use)``."""
    room = None
    if max_length_mm is not None:
        full = _positive("max_length_mm", max_length_mm)
        room = (full / 2 if structure == "dipole" else full + parts["gap"][0]) - edge
    feed_height = 2 * parts["half_height"]
    if max_width_mm is not None:
        height = _positive("max_width_mm", max_width_mm) - 2 * edge
    elif gnd is not None:
        height = min(gnd[0] - 2 * edge, max(0.1 * lam, feed_height))
    else:
        height = max(0.08 * lam, feed_height)
    if height < max(w, feed_height) - 1e-9:
        what = "max_width_mm" if max_width_mm is not None else "ground_mm's width"
        msg = (f"{what} leaves {max(height, 0.0):.2f} mm of copper height; the trace and "
               f"feed need {max(w, feed_height):.2f} mm")
        raise ValueError(msg)
    return room, height


def _place_arms(structure: str, rects: list, parts: dict, edge: float, tip: float,
                gnd: tuple | None) -> dict:
    """One arm's rectangles as the antenna's page copper, ground, pads and outline."""
    half = max([parts["half_height"], *[max(abs(r[2]), abs(r[3])) for r in rects]])
    if gnd is None:
        put, ground = _placer("x"), None
        # The mirror image, but for its root: the shield side has its own pads.
        polys = [*rects, *[(-u1, parts["back"] if u0 == parts["root"] else -u0, v0, v1)
                           for u0, u1, v0, v1 in rects]]
        outline = keep = (-tip - edge, tip + edge, -half - edge, half + edge)
    else:
        (gw, gl), g, put, polys = gnd, parts["gap"][0], _placer("y"), rects
        if gw / 2 < half:
            msg = f"ground_mm is {gw:g} wide; the arm and feed need {2 * half:.1f}"
            raise ValueError(msg)
        ground = put((g - gl, g, -gw / 2, gw / 2))
        outline = (g - gl - edge, tip + edge, -gw / 2 - edge, gw / 2 + edge)
        keep = (g, tip + edge, outline[2], outline[3])
    pads = [{"number": n, "rect": put(r)} for n, r in parts["pads"]]
    connector = None if parts["open_mask"] else _connector(put)
    if gnd is not None:
        # The shield side lies on the ground, which is not the radiator: the
        # antenna rules read every pad of AE1 as copper that must stand clear.
        behind = [q for q, (n, r) in zip(pads, parts["pads"], strict=True)
                  if n == "2" and r[0] < parts["gap"][0] - 1e-9]
        pads = [q for q in pads if q not in behind]
        connector = connector or {"kind": "shield_pad", "pads": behind}
    return {"polys": [put(r) for r in polys], "ground": ground, "pads": pads,
            "connector": connector,
            "outline": put(outline), "keepout": put(keep),
            "port": _port(put, parts, "x" if structure == "dipole" else "y")}


def _ground(ground_mm: list | None, lam: float) -> tuple[float, float]:
    if ground_mm is None:
        return round(0.25 * lam, 1), round(0.33 * lam, 1)
    if not isinstance(ground_mm, (list, tuple)) or len(ground_mm) != 2:
        msg = "ground_mm is [width across the feed, length away from it]"
        raise ValueError(msg)
    return _positive("ground_mm[0]", ground_mm[0]), _positive("ground_mm[1]", ground_mm[1])


def _connector(put) -> dict:
    return {"kind": "ufl", "pads": [{"number": "1", "rect": put(_UFL_SIGNAL)},
                                    *[{"number": "2", "rect": put(g)} for g in _UFL_GROUND]]}


def _port(put, parts: dict, direction: str) -> dict:
    a, b = parts["gap"]
    x0, y0, x1, y1 = put((a, b, 0.0, 0.0))
    return {"at": [round((x0 + x1) / 2, 4), round((y0 + y1) / 2, 4)],
            "gap_mm": round(b - a, 4), "width_mm": parts["port_w"],
            "direction": direction, "signal_layer": "F.Cu"}


def _slot_layout(f0_hz: float, lam: float, sub: dict, length_mm: float | None,
                 ground_mm: list | None, feed_frac: float | None, wall_mm: float) -> dict:
    """A closed slot along x in a sheet, crossed by the feed at ``feed_frac`` of
    its length from one end."""
    start = start_length_mm("slot", f0_hz, sub, wall_mm)
    ls = float(length_mm or start)
    frac = 0.08 if feed_frac is None else float(feed_frac)
    if not 0.02 <= frac <= 0.5:
        msg = f"feed_frac must be in [0.02, 0.5], got {frac}"
        raise ValueError(msg)
    gw, gl = (_ground(ground_mm, lam) if ground_mm else
              (round(0.62 * lam, 1), round(0.33 * lam, 1)))
    s, edge = _COAX_GAP_MM, sub["edge_mm"]
    if gw < ls + 4.0:
        msg = f"ground_mm is {gw:g} wide; a {ls:.1f} mm slot needs {ls + 4:.1f}"
        raise ValueError(msg)
    parts = _feed_parts("coax_pads", 2.0)
    a, b = -frac * ls, (1 - frac) * ls              # the slot along x, feed at 0
    mid = (a + b) / 2
    x0, x1 = mid - gw / 2, mid + gw / 2
    put = _placer("y")
    # (u is y here): the sheet above and below the slot, then its two ends.
    polys = [(s / 2, gl / 2, x0, x1), (-gl / 2, -s / 2, x0, x1),
             (-gl / 2, gl / 2, x0, a), (-gl / 2, gl / 2, b, x1)]
    outline = (-gl / 2 - edge, gl / 2 + edge, x0 - edge, x1 + edge)
    return {"structure": "slot", "feed": "coax_pads", "f0_hz": f0_hz,
            "length_mm": round(ls, 4), "feed_frac": round(frac, 4), "slot_width_mm": s,
            "ground_mm": [gw, gl], "fold": None, "trace_width_mm": None,
            "room_mm": None, "root_mm": 0.0, "open_mask": True, "connector": None,
            "electrical_start_mm": round(start, 2),
            "polys": [put(r) for r in polys], "ground": None,
            "pads": [{"number": n, "rect": put(r)} for n, r in parts["pads"]],
            "outline": put(outline), "keepout": put(outline),
            "port": _port(put, parts, "y")}


# --- the board file ------------------------------------------------------------

_LAYERS = ((0, "F.Cu", "signal"), (2, "B.Cu", "signal"), (1, "F.Mask", "user"),
           (3, "B.Mask", "user"), (5, "F.SilkS", "user"), (13, "F.Paste", "user"),
           (17, "Dwgs.User", "user"), (25, "Edge.Cuts", "user"),
           (31, "F.CrtYd", "user"), (35, "F.Fab", "user"))


def _u(tag: str) -> str:
    return str(uuid.uuid5(_NS, tag))


def _xy(r: list) -> str:
    x0, y0, x1, y1 = r
    return f"(xy {x0} {y0}) (xy {x1} {y0}) (xy {x1} {y1}) (xy {x0} {y1})"


def _prop(name: str, value: str, *, layer: str = "F.Fab", at: str = "0 0 0",
          hide: bool = True) -> str:
    return (f'\t\t(property {sexpr.quote(name)} {sexpr.quote(value)} (at {at}) '
            f'(layer "{layer}")' + (" (hide yes)" if hide else "")
            + f' (uuid "{_u("prop/" + name + at)}") '
            '(effects (font (size 1 1) (thickness 0.15))))')


def _pad(number: str, r: list, net: str, layers: str, tag: str) -> str:
    x0, y0, x1, y1 = r
    return (f'\t\t(pad {sexpr.quote(number)} smd rect (at {round((x0 + x1) / 2, 4)} '
            f'{round((y0 + y1) / 2, 4)}) (size {round(x1 - x0, 4)} {round(y1 - y0, 4)}) '
            f'(layers {layers}) {net} (zone_connect 2) (uuid "{_u(tag)}"))')


_NETS = {"1": '(net 1 "RF_ANT")', "2": '(net 2 "ANT_RETURN")'}


def _antenna_footprint(lay: dict, sub: dict) -> list[str]:
    x0, y0, x1, _y1 = lay["outline"]
    mask = '"F.Cu" "F.Mask"' if lay["open_mask"] else '"F.Cu"'
    p = lay["port"]
    props = {
        "Antenna_Structure": lay["structure"],
        "Antenna_Design_F0_Hz": f"{lay['f0_hz']:.0f}",
        "Antenna_Ref_Board_mm": f"{round(sub['thickness_mm'] + 2 * sub['copper_mm'], 4)}",
        "Antenna_Ref_Dielectric_mm": f"{sub['thickness_mm']}",
        "Antenna_Ref_Eps_R": f"{sub['eps_r']}",
        "Antenna_Ref_Stackup": "2-layer",
        "Antenna_Ref_Source": "openems_synthesize_antenna: drawn for this stackup",
        # Named apart from the vertical port's Antenna_Port_*: a reader that does
        # not know a gap port must find none, not a port of the wrong kind.
        "Antenna_GapPort_At_mm": f"{p['at'][0]:g} {p['at'][1]:g}",
        "Antenna_GapPort_Gap_mm": f"{p['gap_mm']:g}",
        "Antenna_GapPort_Width_mm": f"{p['width_mm']:g}",
        "Antenna_GapPort_Direction": p["direction"],
    }
    out = [f'\t(footprint "silkrein:Antenna_{lay["structure"]}_{lay["f0_hz"] / 1e6:.0f}MHz"',
           '\t\t(layer "F.Cu")', f'\t\t(uuid "{_u("antenna")}")', "\t\t(at 0 0)",
           "\t\t(attr exclude_from_bom allow_missing_courtyard)",
           # The netless copper between the pads is the antenna, not a short.
           f'\t\t(net_tie_pad_groups "{",".join(sorted({q["number"] for q in lay["pads"]}))}")',
           _prop("Reference", ANTENNA_REF, layer="F.Fab", hide=False,
                 at=f"{round((x0 + x1) / 2, 3)} {round(y0 - 2.0, 3)} 0"),
           _prop("Value", f"{lay['structure']} {lay['f0_hz'] / 1e6:.0f} MHz",
                 hide=False, at=f"{round((x0 + x1) / 2, 3)} {round(y0 - 4.0, 3)} 0"),
           *[_prop(k, v) for k, v in props.items()]]
    for i, r in enumerate(lay["polys"]):
        out.append(f'\t\t(fp_poly (pts {_xy(r)}) (stroke (width 0) (type solid)) '
                   f'(fill yes) (layer "F.Cu") (uuid "{_u(f"poly{i}")}"))')
    out += [_pad(q["number"], q["rect"], _NETS[q["number"]], mask, f"pad{i}")
            for i, q in enumerate(lay["pads"])]
    out += [(f'\t\t(fp_poly (pts {_xy(lay["keepout"])}) (stroke (width 0.1) (type solid)) '
            f'(fill no) (layer "Dwgs.User") (uuid "{_u("hint")}"))'),
            "\t\t(embedded_fonts no)", "\t)"]
    return out


def _connector_footprint(con: dict) -> list[str]:
    cx, cy = FEED_AT
    ufl = con["kind"] == "ufl"
    layers = '"F.Cu" "F.Mask" "F.Paste"' if ufl else '"F.Cu" "F.Mask"'
    box = [cx - 2.5, cy - 2.5, cx + 2.5, cy + 2.5]
    courtyard = (f'\t\t(fp_poly (pts {_xy(box)}) (stroke (width 0.05) (type solid)) (fill no) '
                 f'(layer "F.CrtYd") (uuid "{_u("ufl-crtyd")}"))')
    return [f'\t(footprint "silkrein:{"U.FL-R-SMT" if ufl else "Coax_shield_pad"}"',
            '\t\t(layer "F.Cu")', f'\t\t(uuid "{_u("j1")}")', "\t\t(at 0 0)",
            ("\t\t(attr smd)" if ufl else
             "\t\t(attr exclude_from_pos_files exclude_from_bom allow_missing_courtyard)"),
            _prop("Reference", "J1", hide=False, at=f"{cx} {cy - 3.2} 0"),
            _prop("Value", "U.FL-R-SMT-1(10)" if ufl else "coax shield", at=f"{cx} {cy + 3.2} 0"),
            *([_prop("Manufacturer", "Hirose")] if ufl else []),
            *[_pad(q["number"], q["rect"], _NETS[q["number"]], layers, f"j1-{i}")
              for i, q in enumerate(con["pads"])],
            *([courtyard] if ufl else []), "\t\t(embedded_fonts no)", "\t)"]


def _ground_zone(r: list) -> list[str]:
    from .ifa_geometry import _GND_ZONE_SETTINGS
    return [f'\t(zone (net 2) (net_name "ANT_RETURN") (layer "F.Cu") (uuid "{_u("gnd")}")',
            "\t\t(hatch edge 0.5)", *_GND_ZONE_SETTINGS,
            f"\t\t(polygon (pts {_xy(r)}))",
            f'\t\t(filled_polygon (layer "F.Cu") (pts {_xy(r)})))']


def _stackup(sub: dict) -> list[str]:
    from silkrein.analysis.analysis.impedance import dielectric_layer_sexpr
    from silkrein.core.analysis.mask_declared import mask_of, stackup_mask_lines
    top, _bottom = stackup_mask_lines(mask_of(sub.get("coverlay")))
    tan_d = float(sub["loss_tangent"]) or None
    cu = f'(type "copper") (thickness {sub["copper_mm"]}))'
    return ["\t(setup", "\t\t(stackup", *top, f'\t\t\t(layer "F.Cu" {cu}',
            dielectric_layer_sexpr("dielectric 1", thickness_mm=sub["thickness_mm"],
                                   epsilon_r=sub["eps_r"], loss_tangent=tan_d,
                                   material=sub["material"]),
            f'\t\t\t(layer "B.Cu" {cu}', "\t\t)", "\t)"]


def emit_planar_antenna_board(layout: dict, substrate: dict, out_path: Path | str) -> dict:
    """Write :func:`antenna_layout`'s copper as a ``.kicad_pcb`` on ``substrate``.

    The radiator is footprint ``AE1`` (filled ``fp_poly``, pads 1 = centre
    conductor, 2 = shield, tied so DRC does not call a slot's one sheet a short),
    with the gap port in its properties; a ``ufl`` feed adds ``J1``. A monopole's
    ground is a filled ``F.Cu`` zone. A rule area over the radiator refuses
    pours, tracks and vias. All copper is on ``F.Cu``: KiCad has no one-layer
    board, so ``B.Cu`` exists and is empty. Deterministic: same layout, same
    bytes. Returns ``{path, antenna_ref, board_mm, port, outline}``."""
    x0, y0, x1, y1 = layout["outline"]
    total = round(sub_thickness(substrate), 4)
    keep = layout["keepout"]
    lines = [
        "(kicad_pcb", "\t(version 20241229)", '\t(generator "silkrein_antenna")',
        f"\t(general (thickness {total}))", '\t(paper "A3")', "\t(layers",
        *[f'\t\t({n} "{name}" {kind})' for n, name, kind in _LAYERS], "\t)",
        *_stackup(substrate), '\t(net 0 "")', '\t(net 1 "RF_ANT")', '\t(net 2 "ANT_RETURN")',
        *_antenna_footprint(layout, substrate),
        *(_connector_footprint(layout["connector"]) if layout["connector"] else []),
        *(_ground_zone(layout["ground"]) if layout["ground"] else []),
        f'\t(zone (net 0) (net_name "") (layers "F.Cu" "B.Cu") (uuid "{_u("keepout")}")',
        "\t\t(hatch edge 0.5)",
        ("\t\t(keepout (tracks not_allowed) (vias not_allowed) (pads allowed) "
         "(copperpour not_allowed) (footprints allowed))"),
        f"\t\t(polygon (pts {_xy(keep)})))",
        (f'\t(gr_rect (start {x0} {y0}) (end {x1} {y1}) (stroke (width 0.1) (type solid)) '
        f'(fill no) (layer "Edge.Cuts") (uuid "{_u("edge")}"))'),
        ")"]
    out = Path(out_path)
    out.write_text("\n".join(lines) + "\n")
    return {"path": str(out), "antenna_ref": ANTENNA_REF,
            "board_mm": [round(x1 - x0, 3), round(y1 - y0, 3)],
            "outline": list(layout["outline"]), "port": dict(layout["port"])}


def sub_thickness(sub: dict) -> float:
    """Finished thickness: core, both copper layers, the coverlay on top."""
    cov = sub.get("coverlay")
    return (sub["thickness_mm"] + 2 * sub["copper_mm"]
            + (float(cov["thickness_mm"]) if cov else 0.0))


def gap_port_from_board(pcb_path: Path | str, antenna_ref: str = ANTENNA_REF) -> dict | None:
    """The gap port the board carries for ``antenna_ref`` (``None`` = none), as
    :func:`~.run_ports.simulate_ports` takes it."""
    from silkrein.analysis.analysis.antenna_substrate import footprint_declarations
    props = (footprint_declarations(Path(pcb_path)).get(antenna_ref) or {}).get("properties") or {}
    try:
        x, y = (float(v) for v in props["Antenna_GapPort_At_mm"].split())
        port = {"at": [x, y], "gap_mm": float(props["Antenna_GapPort_Gap_mm"]),
                "width_mm": float(props["Antenna_GapPort_Width_mm"]),
                "direction": props["Antenna_GapPort_Direction"], "signal_layer": "F.Cu"}
    except (KeyError, ValueError):
        return None
    return port if port["direction"] in ("x", "y") else None
