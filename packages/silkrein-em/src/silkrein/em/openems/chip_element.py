"""A ceramic antenna as what it does on a board: a small element that drives the ground (#1086).

The surrogate of :mod:`.chip_antenna` is a resonant block with a wire inside. Four studies of
it (SR-2270, 2325, 2363) closed negative: its radiation Q stays at 500 and more where the real
part's is near 27, because a resonator inside a small block does not reach the ground that
radiates. A solve took 33 minutes.

Here the part is a conductor of its own outline in its own dielectric, joined to the feed and
**not resonant**. That is how the coupling elements of phones are analysed, and what the
ceramic does below its own size's resonance: the ground's far end is the antenna, and the
element sets how hard it is driven. What the inside of the part adds, the inductance that
brings it to resonance and its loss, is then a circuit at the terminal: a series reactance of
quality :data:`Q_PARTS`. EMerge solves it in one to two minutes.

**What it answers**: the Q a board leaves the part, how much of the accepted power is
radiated, and what is left in the band once it is tuned. **What it cannot**: the matching
values. They depend on the inside of the part, which no vendor publishes; taken as one
inductance it failed the test of a second board. Start from the vendor's network and settle it
on a VNA (``tune_antenna_match``).

**How well.** The field model has no fitted number. :func:`bench_rows` lists what it reads
against the efficiency each vendor publishes for its own evaluation board, misses included;
``scripts/chip_element_bench.py`` measures it again. The record is
``design/ceramic_antenna_match_1086_2027-01-01.md``.
"""
from __future__ import annotations

import json
import math
from functools import lru_cache
from itertools import pairwise
from pathlib import Path
from typing import Any

import numpy as np

__all__ = ["EPS_BLOCK", "Q_PARTS", "bandwidth_hz", "bench_error_db", "bench_rows",
           "bench_width", "element_model", "figures", "load_rigs", "not_drawn", "rig_model",
           "solve_rig"]

#: Quality of the reactance that tunes the part, its own winding and the matching inductor
#: together. A stock 0402 inductor has 30 to 90 here. The model's one free number, a round one
#: taken with the first boards in view; the bench hardly asks for another (1.63 / 1.31 / 1.27 /
#: 1.28 dB rms at 50 / 100 / 200 / 300).
Q_PARTS = 100.0
#: The block's permittivity. LTCC is 6 to 8; with 20 in its place two parts moved by 0.2 dB.
EPS_BLOCK = 7.0
#: The vendor boards' laminate, which no datasheet states.
VENDOR_LAMINATE = {"thickness_mm": 1.0, "eps_r": 4.4, "loss_tangent": 0.02}
_GAP_MM, _TRACE_MM, _LAND_MM = 0.4, 1.0, 0.4
_DATA = Path(__file__).resolve().parents[1] / "footprints" / "data" / "chip_element_rigs.json"
#: Under this a small board's error is several times that above it (:func:`bench_error_db`).
SUB_GHZ = 1.2e9


@lru_cache(maxsize=1)
def _doc() -> dict:
    return json.loads(_DATA.read_text())


def load_rigs(*, reference: bool = False) -> list[dict]:
    """The parts that can be drawn, a row a vendor board; ``reference`` adds the test boards
    of an antenna that is not in the catalog."""
    return [r for r in _doc()["rigs"] if reference or not r.get("reference_only")]


def has_far_pad_trace(id_: str) -> bool:
    """Whether the vendor's board has a printed trace on the part's far pad, as far as drawn."""
    return any(r["id"] == id_ and "stub" in r for r in load_rigs())


def fed_at_the_corner(id_: str) -> bool:
    """Whether the vendor feeds the part at its end in the board's corner, as far as drawn."""
    return any(r["id"] == id_ and r["feed"] == "outer" for r in load_rigs())


def not_drawn(id_: str) -> str:
    """Why a catalog part has no rig."""
    return _doc()["not_drawn"].get(id_, "nobody has drawn it for this model yet")


# --- the drawing -------------------------------------------------------------------


def _rect(x0: float, y0: float, x1: float, y1: float) -> dict:
    x0, x1, y0, y1 = min(x0, x1), max(x0, x1), min(y0, y1), max(y0, y1)
    return {"outer": [(x0, y0), (x1, y0), (x1, y1), (x0, y1)], "holes": []}


def _stitches(grounds: list, h: float, step: float) -> list[dict]:
    """Vias round each ground rectangle: the two layers are one ground."""
    out = []
    for x0, y0, x1, y1 in grounds:
        if min(x1 - x0, y1 - y0) < 0.8:
            continue                               # no room for a via
        xs, ys = (np.linspace(a + 0.7, b - 0.7, max(2, int((b - a) / step) + 1)).tolist()
                  if b - a > 2 else [(a + b) / 2] for a, b in ((x0, x1), (y0, y1)))
        out += [{"at": [x, y], "r_mm": 0.2, "z_mm": [0.0, h]} for x in xs for y in ys
                if x in (xs[0], xs[-1]) or y in (ys[0], ys[-1])]
    return out


def _fed_end(feed: str, near: float, length: float, xc: float) -> tuple:
    """Where the body is fed, and which way it runs from there and which way is its side:
    toward the ground for a body lying across, toward the board's middle for one standing out."""
    if feed == "along":
        return (xc, near), (1.0, 0.0), (0.0, 1.0)
    if feed == "outer":
        return (xc, near), (0.0, 1.0), (-1.0, 0.0)
    return (xc, near + length), (0.0, -1.0), (-1.0, 0.0)


def element_model(ground_mm: list, strip_mm: float, body_mm: list, *, place: str = "corner",
                  clear_mm: float | None = None, clear_at_mm: float = 0.0,
                  at_mm: float | None = None, feed: str = "side", edge_mm: float = 1.0,
                  out_mm: float | None = None, stub: dict | None = None,
                  laminate: dict | None = None, metal: bool = False) -> dict:
    """The board and the part for :func:`~.antenna_estimate.emerge_solve`.

    ``x`` runs along the board to the part, ``y`` across it; the ground is ``[along, across]``
    and the strip without copper lies beyond it, ``clear_mm`` of its width, ``clear_at_mm``
    from one corner. The part is in the corner of what is clear, ``edge_mm`` in, or in its
    middle, and ``out_mm`` in from the board's outer edge. ``at_mm`` puts its near end that far
    from the board's corner instead, and what is clear moves along with it.

    ``feed``: ``"side"`` and ``"outer"`` for a body lying along the edge and fed from the ground
    behind it, at the end toward the board's middle or at the corner; ``"inline"`` from the
    ground beside what is clear; ``"along"`` for a body that stands out from the ground.
    ``stub``, ``{width_mm, path_mm}``, is a printed trace on the far pad, its centre line from
    the body's far end: outward along the body, then to its side (:func:`_fed_end`).
    ``ValueError`` when it does not fit."""
    (g, width), (length, across, height) = ground_mm, body_mm
    lam = {**VENDOR_LAMINATE, **(laminate or {})}
    h, x_end, along = lam["thickness_mm"], g + strip_mm, feed == "along"
    spans, deep = (across, length) if along else (length, across)     # along the edge, off it
    clear = width if clear_mm is None else min(clear_mm, width)
    offset = edge_mm if place == "corner" else (clear - spans) / 2
    first = min(clear_at_mm if at_mm is None else max(at_mm - offset, 0.0), width - clear)
    near, last = first + offset if at_mm is None else at_mm, first + clear
    out = min(edge_mm, 1.0) if out_mm is None else out_mm
    out = max(min(out, strip_mm - deep - 1.0), min(out, 0.3))         # a thin strip: further out
    gap = strip_mm - out - deep
    if along:
        end, run, side = _fed_end(feed, near + across / 2, length, g + gap)
    else:
        end, run, side = _fed_end(feed, near, length, x_end - out - across / 2)

    def at(u: float, v: float) -> tuple:
        """From the fed end: ``u`` along the body, ``v`` to its side."""
        return end[0] + u * run[0] + v * side[0], end[1] + u * run[1] + v * side[1]

    def box(u0: float, v0: float, u1: float, v1: float) -> dict:
        return _rect(*at(u0, v0), *at(u1, v1))

    half = across / 2
    trace = [] if stub is None else _stub(stub, length, half, box)
    beside = last < width - 0.5
    inline = feed == "inline" and beside
    window = (first + (0.3 if first > 0.5 else 0.0), last - (0.3 if beside else 0.0))
    past = _TRACE_MM - _LAND_MM                             # how far the line goes past the fed end
    fed = {"along": (0.0, 0.0), "outer": (past, 0.0)}.get(
        feed, (0.0, _LAND_MM + _GAP_MM if inline else past))
    if (near - fed[0] < (window[0] if fed[0] else first) - 1e-6
            or near + spans + fed[1] > last + 1e-6
            or gap < _GAP_MM + (_LAND_MM if along else 0.0) - 1e-6
            or not _inside(trace, (g + 0.3, x_end), window)):
        msg = (f"a {length:g} x {across:g} mm part{' with its trace' if trace else ''} does not "
               f"fit a strip {strip_mm:g} mm deep and {clear:g} mm wide, its near end "
               f"{near:.4g} mm from the board's corner")
        raise ValueError(msg)
    grounds = [(0.0, 0.0, g, width)]
    if beside:
        grounds.append((g, last, x_end, width))
    if first > 0.5:
        grounds.append((g, 0.0, x_end, first))
    line, port = _line(end, run, h, g, last if inline else None, along=along)
    top = [box(-_LAND_MM, -half, _LAND_MM, half), *trace, line]
    copper = [_rect(*r) for r in grounds]
    face = box(0.05, -0.45 * across, length - 0.05, 0.45 * across)
    layers = [{"name": "B.Cu", "z_mm": 0.0, "base": copper, "carve": [], "top": [], "pads": []},
              {"name": "F.Cu", "z_mm": h, "base": copper, "carve": [], "top": top, "pads": []}]
    vias = _stitches(grounds, h, max(6.0, g / 8))
    (xa, ya), (xb, yb) = at(0.0, -half), at(length, half)
    body: dict[str, Any] = {
        "shape": "box", "x_mm": [min(xa, xb), max(xa, xb)], "y_mm": [min(ya, yb), max(ya, yb)],
        "z_mm": [h, h + height]}
    if metal:
        layers[1]["top"].append(face)
        body["metal"] = True
    else:
        # the conductor on top of the block, as high as it can be, and its drop to each land
        layers.append({"name": "element", "z_mm": h + height, "base": [], "carve": [],
                       "top": [face], "pads": []})
        vias += [{"at": list(at(u, 0.0)), "r_mm": 0.12, "z_mm": [h, h + height]}
                 for u in ((0.25, length - 0.25) if trace else (0.25,))]
        body |= {"eps_r": EPS_BLOCK, "tan_delta": 0.0}
    return {"layers": layers, "vias": vias, "bodies": [body],
            "dielectrics": [{"shape": "box", "x_mm": [0.0, x_end], "y_mm": [0.0, width],
                             "z_mm": [0.0, h], "eps_r": lam["eps_r"],
                             "tan_delta": lam["loss_tangent"]}],
            "bbox_mm": [0.0, 0.0, x_end, width], "warnings": [], "drawn": [], "omitted": [],
            "port": {"z0_ohm": 50.0, "gap": True, "signal_layer": "F.Cu", **port}}


def _inside(shapes: list[dict], x_mm: tuple, y_mm: tuple) -> bool:
    return all(x_mm[0] - 1e-6 <= x <= x_mm[1] + 1e-6 and y_mm[0] - 1e-6 <= y <= y_mm[1] + 1e-6
               for q in shapes for x, y in q["outer"])


def _line(end: tuple, run: tuple, h: float, g: float, side_ground: float | None, *,
          along: bool) -> tuple[dict, dict]:
    """The strip from the fed end to the port at the ground's edge: behind the part at ``g``,
    or beside it at ``side_ground``."""
    t = _TRACE_MM
    if side_ground is not None:
        x, y = end[0], side_ground
        return _rect(x - t / 2, end[1], x + t / 2, y - _GAP_MM), {
            "at": [x, y - _GAP_MM / 2], "origin_mm": [x - t / 2, y - _GAP_MM, h],
            "u_mm": [t, 0.0, 0.0], "v_mm": [0.0, _GAP_MM, 0.0], "axis": "y"}
    y = end[1] if along else end[1] + run[1] * (_LAND_MM - t / 2)
    return _rect(g + _GAP_MM, y - t / 2, end[0], y + t / 2), {
        "at": [g + _GAP_MM / 2, y], "origin_mm": [g, y - t / 2, h],
        "u_mm": [0.0, t, 0.0], "v_mm": [_GAP_MM, 0.0, 0.0], "axis": "x"}


def _stub(stub: dict, length: float, half: float, box: Any) -> list[dict]:
    """The far land and the trace on it, a rectangle a leg."""
    w, path = stub["width_mm"] / 2, stub["path_mm"]
    out = [box(length - _LAND_MM, -half, length + max(_LAND_MM, path[0][0] + w), half)]
    for (u0, v0), (u1, v1) in pairwise(path):
        out.append(box(length + min(u0, u1) - w, min(v0, v1) - w,
                       length + max(u0, u1) + w, max(v0, v1) + w))
    return out


def rig_model(rig: dict, ground_mm: list | None = None, laminate: dict | None = None) -> dict:
    """``rig``'s part on its vendor's board, or on another ground and laminate."""
    own = {k: rig[k] for k in ("eps_r", "loss_tangent") if k in rig}
    return element_model(ground_mm or rig["ground_mm"], rig["strip_mm"], rig["body_mm"],
                         place=rig["place"], clear_mm=rig["clear_mm"],
                         clear_at_mm=rig.get("clear_at_mm", 0.0), feed=rig["feed"],
                         edge_mm=rig["edge_mm"], out_mm=rig.get("out_mm"), stub=rig.get("stub"),
                         laminate=laminate or own or None, metal=bool(rig.get("metal")))


def solve_rig(rig: dict, band_hz: list, ground_mm: list | None = None,
              laminate: dict | None = None, *, threads: int | None = None) -> dict:
    """:func:`~.antenna_estimate.emerge_solve` of :func:`rig_model`, round ``band_hz``."""
    from .antenna_estimate import emerge_solve
    return emerge_solve(rig_model(rig, ground_mm, laminate), f0_hz=sum(band_hz) / 2,
                        threads=threads)


# --- the reading -------------------------------------------------------------------


def figures(sweep: dict, band_hz: list, q_parts: float = Q_PARTS) -> dict[str, float]:
    """What the solved element is worth over ``band_hz`` once tuned: one series reactance and
    an ideal transformer, the two set for the lowest worst |S11| of the band. That is about
    what two matching parts do; a longer ladder holds a wide band better.

    ``q`` is the element's own on this board; ``efficiency_pct`` the mean over the band of
    radiated over available power, the tuning's loss and the mismatch in it."""
    f = np.asarray(sweep["freq_hz"], float)
    z = np.asarray(sweep["re"], float) + 1j * np.asarray(sweep["im"], float)
    lo, hi = band_hz
    mid, eta = (lo + hi) / 2, float(sweep["efficiency"]["radiation_efficiency"])

    def at(v: Any) -> Any:
        return np.interp(v, f, z.real) + 1j * np.interp(v, f, z.imag)

    grid = np.linspace(lo, hi, 21)
    za, zm, d = at(grid), complex(at(mid)), 0.03 * mid
    slope = complex(at(mid + d) - at(mid - d)) / (2 * d)
    q = mid / (2 * zm.real) * abs(slope + 1j * abs(zm.imag) / mid)
    best = (math.inf, 0.0)
    for off in np.linspace(-0.6, 0.6, 25):
        x = -zm.imag + off * zm.real
        r_loss = abs(x) / q_parts
        load = za + 1j * (x * grid / mid if x > 0 else x * mid / grid) + r_loss
        ref = (np.geomspace(0.4, 2.5, 31) * (zm.real + r_loss))[:, None]
        gamma = np.abs((load - ref) / (load + ref))
        k = int(np.argmin(gamma.max(axis=1)))
        if (worst := float(gamma[k].max())) < best[0]:
            share = za.real / (za.real + r_loss)
            best = (worst, float(np.mean((1 - gamma[k] ** 2) * share)))
    return {"q": round(q, 1), "radiation_efficiency": round(eta, 3),
            "efficiency_pct": round(100 * eta * best[1], 1),
            "s11_worst_db": round(20 * math.log10(max(best[0], 1e-3)), 1),
            "z_mid_ohm": [round(zm.real, 2), round(zm.imag, 1)]}


def bandwidth_hz(sweep: dict, band_hz: list, bar_db: float, q_parts: float = Q_PARTS) -> float:
    """The widest range with the band's middle at its middle over which the tuned element
    holds ``bar_db``: the tuning of :func:`figures`, set for that range. 0 when the middle
    itself misses; at most what the sweep covers."""
    f = np.asarray(sweep["freq_hz"], float)
    z = np.asarray(sweep["re"], float) + 1j * np.asarray(sweep["im"], float)
    mid, bar = sum(band_hz) / 2, 10 ** (bar_db / 20)
    half = np.linspace(0, min(mid - f[0], f[-1] - mid), 401)
    at = np.concatenate([mid - half, mid + half])
    za = np.interp(at, f, z.real) + 1j * np.interp(at, f, z.imag)
    zm, widest = complex(za[0]), 0.0
    for off in np.linspace(-1, 1, 41):
        x = -zm.imag + off * zm.real
        r_loss = abs(x) / q_parts
        load = za + 1j * (x * at / mid if x > 0 else x * mid / at) + r_loss
        ref = (np.geomspace(0.3, 3.5, 61) * (zm.real + r_loss))[:, None]
        over = np.abs((load - ref) / (load + ref)) > bar
        over = over[:, :half.size] | over[:, half.size:]
        first = np.where(over.any(axis=1), over.argmax(axis=1), half.size)   # first that misses
        widest = max(widest, 2 * float(half[max(int(first.max()) - 1, 0)]))
    return widest


# --- how wrong it is ---------------------------------------------------------------


def bench_rows() -> list[dict]:
    """The committed comparison with the vendors' own boards: ``{id, variant, band_mhz,
    published_pct, model_pct, error_db, q, s11_model_db, s11_published_db, ...}``."""
    return list(_doc()["bench"].get("rows", []))


def bench_error_db(f0_hz: float) -> dict[str, Any]:
    """The span of ``model over published`` in dB on the ceramic boards of this frequency
    class: ``{low, high, n}``, negative where the model reads less than the vendor."""
    err = [r["error_db"] for r in bench_rows()
           if r["error_db"] is not None and not r["reference_only"]
           and (r["band_mhz"][0] * 1e6 < SUB_GHZ) == (f0_hz < SUB_GHZ)]
    if not err:
        return {"n": 0, "low": None, "high": None}
    return {"n": len(err), "low": min(err), "high": max(err)}


def bench_width(f0_hz: float) -> dict[str, Any]:
    """The model's width over the vendor's at the vendor's |S11| bar, on the boards of this
    frequency class: ``{low, high, n, n_short}``. Most vendor widths are read off their return
    loss plot: a ratio over 1 is a model too wide, one under 1 (``n_short``) too narrow. Where a
    row's ``width_is`` is "floor", only a ratio under 1 says anything."""
    got = [r["width_ratio"] for r in bench_rows()
           if r.get("width_ratio") is not None and not r["reference_only"]
           and (r["band_mhz"][0] * 1e6 < SUB_GHZ) == (f0_hz < SUB_GHZ)]
    return {"n": len(got), "low": min(got, default=None), "high": max(got, default=None),
            "n_short": sum(v < 1 for v in got)}
