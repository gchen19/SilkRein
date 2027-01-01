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
values. They depend on the inside of the part, which no vendor publishes. Start from the
vendor's and settle them on a VNA (``tune_antenna_match``).

**How well.** The field model has no fitted number. :func:`bench_rows` lists what it reads
against the efficiency each vendor publishes for its own evaluation board, misses included;
``scripts/chip_element_bench.py`` measures it again. The record is
``design/ceramic_antenna_element_1086_2026-12-29.md``.
"""
from __future__ import annotations

import json
import math
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np

__all__ = ["EPS_BLOCK", "Q_PARTS", "bench_error_db", "bench_rows", "element_model", "figures",
           "load_rigs", "not_drawn", "rig_model", "solve_rig"]

#: Quality of the reactance that tunes the part, its own winding and the matching inductor
#: together. A stock 0402 inductor has 30 to 90 here. The model's one free number, a round one
#: taken with the first boards in view; the bench itself would take a higher (0.82 dB rms at
#: 300 against 1.11 at 100, 1.72 at 50).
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


def element_model(ground_mm: list, strip_mm: float, body_mm: list, *, place: str = "corner",
                  clear_mm: float | None = None, clear_at_mm: float = 0.0,
                  at_mm: float | None = None, feed: str = "side", edge_mm: float = 1.0,
                  laminate: dict | None = None, metal: bool = False) -> dict:
    """The board and the part for :func:`~.antenna_estimate.emerge_solve`.

    ``x`` runs along the board to the part, ``y`` across it; the ground is ``[along, across]``
    and the strip without copper lies beyond it, ``clear_mm`` of its width, ``clear_at_mm``
    from one corner. The part lies at the outer edge, its length along ``y``, in the corner or
    the middle of what is clear, fed at the end toward the board's middle. ``at_mm`` puts its
    near end that far from the board's corner instead, and what is clear moves along with it.
    ``ValueError`` when it does not fit."""
    (g, width), (length, across, height) = ground_mm, body_mm
    lam = {**VENDOR_LAMINATE, **(laminate or {})}
    h, x_end = lam["thickness_mm"], g + strip_mm
    clear = width if clear_mm is None else min(clear_mm, width)
    offset = edge_mm if place == "corner" else (clear - length) / 2
    first = min(clear_at_mm if at_mm is None else max(at_mm - offset, 0.0), width - clear)
    y0, last = first + offset if at_mm is None else at_mm, first + clear
    y1, xc = y0 + length, x_end - min(edge_mm, 1.0) - across / 2
    if y0 < first or y1 + 0.5 > last or xc - across / 2 < g + _GAP_MM:
        msg = (f"a {length:g} x {across:g} mm part does not fit a strip {strip_mm:g} mm deep and "
               f"{clear:g} mm wide")
        raise ValueError(msg)
    grounds = [(0.0, 0.0, g, width)]
    if beside := last < width - 0.5:
        grounds.append((g, last, x_end, width))
    if first > 0.5:
        grounds.append((g, 0.0, x_end, first))
    top = [_rect(xc - across / 2, y1 - _LAND_MM, xc + across / 2, y1 + _LAND_MM)]
    t = _TRACE_MM
    if feed == "inline" and beside:
        top.append(_rect(xc - t / 2, y1, xc + t / 2, last - _GAP_MM))
        port = {"at": [xc, last - _GAP_MM / 2], "origin_mm": [xc - t / 2, last - _GAP_MM, h],
                "u_mm": [t, 0.0, 0.0], "v_mm": [0.0, _GAP_MM, 0.0], "axis": "y"}
    else:
        yf = y1 - _LAND_MM + t / 2
        top.append(_rect(g + _GAP_MM, yf - t / 2, xc, yf + t / 2))
        port = {"at": [g + _GAP_MM / 2, yf], "origin_mm": [g, yf - t / 2, h],
                "u_mm": [0.0, t, 0.0], "v_mm": [_GAP_MM, 0.0, 0.0], "axis": "x"}
    copper = [_rect(*r) for r in grounds]
    face = _rect(xc - 0.45 * across, y0 + 0.05, xc + 0.45 * across, y1 - 0.05)
    layers = [{"name": "B.Cu", "z_mm": 0.0, "base": copper, "carve": [], "top": [], "pads": []},
              {"name": "F.Cu", "z_mm": h, "base": copper, "carve": [], "top": top, "pads": []}]
    vias = _stitches(grounds, h, max(6.0, g / 8))
    body: dict[str, Any] = {
        "shape": "box", "x_mm": [xc - across / 2, xc + across / 2], "y_mm": [y0, y1],
        "z_mm": [h, h + height]}
    if metal:
        layers[1]["top"].append(face)
        body["metal"] = True
    else:
        # the conductor on top of the block, as high as it can be, and its drop to the land
        layers.append({"name": "element", "z_mm": h + height, "base": [], "carve": [],
                       "top": [face], "pads": []})
        vias.append({"at": [xc, y1 - 0.25], "r_mm": 0.12, "z_mm": [h, h + height]})
        body |= {"eps_r": EPS_BLOCK, "tan_delta": 0.0}
    return {"layers": layers, "vias": vias, "bodies": [body],
            "dielectrics": [{"shape": "box", "x_mm": [0.0, x_end], "y_mm": [0.0, width],
                             "z_mm": [0.0, h], "eps_r": lam["eps_r"],
                             "tan_delta": lam["loss_tangent"]}],
            "bbox_mm": [0.0, 0.0, x_end, width], "warnings": [], "drawn": [], "omitted": [],
            "port": {"z0_ohm": 50.0, "gap": True, "signal_layer": "F.Cu", **port}}


def rig_model(rig: dict, ground_mm: list | None = None, laminate: dict | None = None) -> dict:
    """``rig``'s part on its vendor's board, or on another ground and laminate."""
    own = {k: rig[k] for k in ("eps_r", "loss_tangent") if k in rig}
    return element_model(ground_mm or rig["ground_mm"], rig["strip_mm"], rig["body_mm"],
                         place=rig["place"], clear_mm=rig["clear_mm"],
                         clear_at_mm=rig.get("clear_at_mm", 0.0), feed=rig["feed"],
                         edge_mm=rig["edge_mm"], laminate=laminate or own or None,
                         metal=bool(rig.get("metal")))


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
