"""Issue SR-2626 — the antenna region's DEPTH is bounded by the brief.

SR-2194 made the counterpoise EDGE a refusal: an arm that needs a longer edge
than ``gnd_width_mm`` is refused, never widened. Nothing did the same for the
other axis. The board is ``gnd_len_mm`` of ground plus the antenna region
above it, and that region's depth is

    ``height_mm + fold amplitude + trace_width_mm / 2 + edge_gap_mm``

(:func:`ifa_geometry._ifa_layout`'s ``board_w - y_gnd``). MEASURED in round 5
D (SR-2539): a 50 × 100 mm brief with 20 mm for the antenna, 10 limbs × 9 mm at
10 mm height and a 1 mm trace — 20.5 mm deep, a 100.5 mm board, and nothing
said so; the agent only saw it by measuring ``Edge.Cuts``.

``antenna_depth_max_mm`` is the brief's allowance. The depth does not depend
on the arm length, so a start that overruns it is refused before any solve,
and ``tune_height``'s ceiling is clamped so the search cannot walk out of it.
The layout re-checks every solve (the emitted board is the simulated layout),
so no path through the synthesizer can emit a deeper region than declared.
"""
from __future__ import annotations

__all__ = [
    "antenna_depth_mm",
    "antenna_depth_record",
    "check_layout_depth",
    "depth_capped_height_max",
]

_TOL_MM = 1e-6


def antenna_depth_mm(*, height_mm: float, trace_width_mm: float,
                     amplitude_mm: float = 0.0, edge_gap_mm: float = 1.0) -> float:
    """Depth of the antenna region above the ground edge, in mm — the same
    sum :func:`ifa_geometry._ifa_layout` builds the board outline from."""
    return (float(height_mm) + float(amplitude_mm) + float(trace_width_mm) / 2.0
            + float(edge_gap_mm))


def _amplitude(meander: dict | None) -> float:
    return float(meander["amplitude_mm"]) if meander else 0.0


def _refusal(need: float, limit: float, *, height_mm: float,
             amplitude_mm: float, trace_width_mm: float,
             edge_gap_mm: float) -> str:
    parts = (f"height_mm={height_mm:g} + fold amplitude {amplitude_mm:g} + "
             f"half the {trace_width_mm:g} mm trace + edge gap {edge_gap_mm:g}")
    return (f"the antenna region would be {need:.2f} mm deep ({parts}), and "
            f"antenna_depth_max_mm={limit:g} was declared ({need - limit:.2f} "
            f"mm over) — the board would be longer than the brief. "
            f"Lower height_mm or meander_amplitude_mm (add limbs to keep the "
            f"length), narrow the trace, or declare the depth the product has")


def depth_capped_height_max(height_max_mm: float | None, height_mm: float,
                            kw: dict) -> float | None:
    """``height_max_mm`` held inside the brief's depth, for :func:`tune_ifa`.

    With no ``kw["antenna_depth_max_mm"]`` the bound is returned unchanged.
    With one, a START that already overruns it raises ``ValueError`` (before
    any solve), and the ceiling becomes ``min(height_max_mm or 2 × start, the
    largest height that fits)`` so ``tune_height`` cannot leave the region.
    """
    limit = kw.get("antenna_depth_max_mm")
    if limit is None:
        return height_max_mm
    limit = float(limit)
    w = float(kw.get("trace_width_mm", 0.6))
    gap = float(kw.get("edge_gap_mm", 1.0))
    amp = _amplitude(kw.get("meander"))
    need = antenna_depth_mm(height_mm=height_mm, trace_width_mm=w,
                            amplitude_mm=amp, edge_gap_mm=gap)
    if need > limit + _TOL_MM:
        raise ValueError(_refusal(need, limit, height_mm=float(height_mm),
                                  amplitude_mm=amp, trace_width_mm=w,
                                  edge_gap_mm=gap))
    cap = limit - amp - w / 2.0 - gap
    hi = float(height_max_mm) if height_max_mm is not None else 2.0 * float(height_mm)
    return min(hi, cap)


def check_layout_depth(*, board_w_mm: float, y_gnd_mm: float,
                       antenna_depth_max_mm: float | None, height_mm: float,
                       amplitude_mm: float, trace_width_mm: float,
                       edge_gap_mm: float) -> None:
    """Refuse a layout whose antenna region is deeper than declared (SR-2626)."""
    if antenna_depth_max_mm is None:
        return
    need = float(board_w_mm) - float(y_gnd_mm)
    limit = float(antenna_depth_max_mm)
    if need > limit + _TOL_MM:
        raise ValueError(_refusal(need, limit, height_mm=height_mm,
                                  amplitude_mm=amplitude_mm,
                                  trace_width_mm=trace_width_mm,
                                  edge_gap_mm=edge_gap_mm))


def antenna_depth_record(result: dict, *, trace_width_mm: float,
                         meander: dict | None, edge_gap_mm: float = 1.0,
                         gnd_len_mm: float,
                         antenna_depth_max_mm: float | None) -> dict | None:
    """The ``antenna_depth`` block on a tune result: the depth ``best``'s
    region takes, the board length it makes, and the declared bound."""
    best = result.get("best") or {}
    height = (best.get("dims") or {}).get("height_mm")
    if height is None:
        return None
    depth = antenna_depth_mm(height_mm=height, trace_width_mm=trace_width_mm,
                             amplitude_mm=_amplitude(meander),
                             edge_gap_mm=edge_gap_mm)
    return {"depth_mm": round(depth, 4),
            "board_len_mm": round(float(gnd_len_mm) + depth, 4),
            "max_mm": antenna_depth_max_mm,
            "fits": (None if antenna_depth_max_mm is None
                     else depth <= float(antenna_depth_max_mm) + _TOL_MM)}
