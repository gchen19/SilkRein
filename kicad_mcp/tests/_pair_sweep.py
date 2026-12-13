"""The grid SR-3156 sweeps both modes of an edge-coupled pair over, against the
2-D oracle: every distinct catalog cross-section (each outer layer, each inner
layer of the top half of a stackup) and a set of corner boards, at widths and
gaps that reach each end of ``line_models.LIMITS`` a board can reach.

Shared by ``test_pair_sweep_surface_3156.py`` and ``test_pair_modes_3156.py``
(two files, so the two sweeps can run on two workers).
"""
from __future__ import annotations

import itertools

from kicad_mcp.analysis import line_models as lm
from kicad_mcp.analysis.impedance import StackLayer, layer_geometry
from kicad_mcp.authoring.fab_stackup_catalog import load_catalog
from tests._fd_line_oracle import fd_line

#: width over the dielectric height (surface) or over the plane spacing
#: (inner), and gap over the nearer plane's dielectric height.
W_OVER_H = (0.03, 0.1, 0.3, 1.0, 3.0, 10.0, 40.0)
W_OVER_B = (0.01, 0.05, 0.2, 1.0, 5.0)
S_OVER_H = (0.05, 0.2, 1.0, 5.0, 20.0)

#: Boards the catalog does not have, at the ends of ``LIMITS``:
#: ``(height, copper, eps_r)``.
SURFACE_CORNERS = {
    "air": (0.2, 0.035, 1.0),
    "eps_r 10.2, thick": (0.5, 0.035, 10.2),
    "eps_r 10.2, thin": (0.1, 0.035, 10.2),
    "t/h = 1": (0.07, 0.07, 4.4),
    "t/h = 1, eps_r 10.2": (0.07, 0.07, 10.2),
    "t/h = 0.005": (1.6, 0.008, 4.4),
}
#: ``(h1, h2, copper, eps_r1, eps_r2)``.
INNER_CORNERS = {
    "air, centred": (0.3, 0.3, 0.0152, 1.0, 1.0),
    "centred": (0.2, 0.2, 0.035, 4.4, 4.4),
    "20:1 cavity, contrast 1.19": (0.06, 1.2, 0.0152, 3.6, 4.3),
    "20:1 cavity, contrast 1 / 1.19": (0.06, 1.2, 0.035, 4.3, 3.6),
    "t/b = 0.25": (0.15, 0.15, 0.1, 4.2, 4.2),
    "t/b = 0.002, eps_r 10.2": (1.0, 1.0, 0.0041, 10.2, 10.2),
}


def _catalog_boards() -> tuple[dict, dict]:
    """``{board: label}`` of every distinct catalog cross-section, surface and
    inner (the top half of each stackup: the bottom half mirrors it)."""
    surface, inner = {}, {}
    catalog = load_catalog()
    for name in sorted(catalog):
        stack = [StackLayer(name=ly.name, kind=ly.kind, thickness_mm=ly.thickness_mm,
                            eps_r=ly.epsilon_r) for ly in catalog[name].to_layers()]
        copper = [ly.name for ly in stack if ly.kind == "copper"]
        for layer in copper[:len(copper) // 2]:
            geo = layer_geometry(stack, layer)
            t = geo["copper_thickness_mm"]
            if geo["kind"] == "microstrip":
                surface.setdefault((geo["height_mm"], t, geo["eps_r"]), f"{name} {layer}")
            else:
                (h1, h2), (e1, e2) = geo["heights_mm"], geo["eps_r_sides"]
                inner.setdefault((h1, h2, t, e1, e2), f"{name} {layer}")
    return surface, inner


def boards(kind: str) -> list[tuple[str, tuple[float, ...]]]:
    catalog = _catalog_boards()[kind == "stripline"]
    corners = INNER_CORNERS if kind == "stripline" else SURFACE_CORNERS
    return ([(label, board) for board, label in catalog.items()]
            + [(f"corner: {label}", board) for label, board in corners.items()])


def bad(kind: str, board: tuple[float, ...], width: float, gap: float) -> list[str]:
    if kind == "microstrip":
        h, t, er = board
        return lm.out_of_range("microstrip", width, h, t, er, gap_mm=gap)
    h1, h2, t, e1, e2 = board
    return lm.out_of_range("stripline", width, h1, t, e1, h2, e2, gap_mm=gap)


def grid(kind: str, board: tuple[float, ...]) -> list[tuple[float, float]]:
    """The ``(width, gap)`` points of the sweep on one board: the grid, less
    what ``LIMITS`` excludes (``t/w``, ``s/w``), plus on a surface board the
    narrowest trace ``t/w`` allows."""
    if kind == "microstrip":
        h, t, _ = board
        widths = [r * h for r in W_OVER_H] + [t / 1.5]
        near = h
    else:
        h1, h2, t, _, _ = board
        widths = [r * (h1 + t + h2) for r in W_OVER_B]
        near = min(h1, h2)
    return [(w, r * near) for w, r in itertools.product(widths, S_OVER_H)
            if not bad(kind, board, w, r * near)]


def ratios(kind: str, board: tuple[float, ...], width: float, gap: float) -> dict:
    if kind == "microstrip":
        h, t, er = board
        return lm.model_ratios("microstrip", width, h, t, er, gap_mm=gap)
    h1, h2, t, e1, e2 = board
    return lm.model_ratios("stripline", width, h1, t, e1, h2, e2, gap_mm=gap)


def read_point(kind: str, board: tuple[float, ...], width: float, gap: float,
               n: int = 6) -> dict:
    """The model and the oracle at one point: ``even_pct`` / ``odd_pct`` (Z0)
    and ``eps_even_pct`` / ``eps_odd_pct``, model over oracle."""
    if kind == "microstrip":
        h, t, er = board
        model = lm.microstrip_pair_modes(width, gap, h, t, er)
        args: tuple = ("microstrip", width, h, t, er)
    else:
        h1, h2, t, e1, e2 = board
        model = lm.offset_stripline_pair_modes(width, gap, h1, h2, t, e1, e2)
        args = ("stripline", width, h1, t, e1, h2, e2)
    z_even, eps_even = fd_line(*args, gap=gap, mode="even", n=n)
    z_odd, eps_odd = fd_line(*args, gap=gap, n=n)
    return {"even_pct": 100.0 * (model["z0e_ohm"] / z_even - 1.0),
            "odd_pct": 100.0 * (model["z0o_ohm"] / z_odd - 1.0),
            "eps_even_pct": 100.0 * (model["eps_eff_even"] / eps_even - 1.0),
            "eps_odd_pct": 100.0 * (model["eps_eff_odd"] / eps_odd - 1.0)}


def swept(kind: str, model: str, label: str, board: tuple) -> None:
    """Hold both modes of ``model`` to the oracle at every grid point of ``board``."""
    points = grid(kind, board)
    assert len(points) >= 8, (label, len(points))
    for width, gap in points:
        got = read_point(kind, board, width, gap)
        where = (label, round(width, 5), round(gap, 5), got)
        assert abs(got["even_pct"]) < lm.ACCURACY_PCT[model], where
        assert abs(got["odd_pct"]) < lm.ACCURACY_PCT[model], where
        assert abs(got["eps_even_pct"]) < lm.PAIR_EPS_EFF_ACCURACY_PCT[model], where
        assert abs(got["eps_odd_pct"]) < lm.PAIR_EPS_EFF_ACCURACY_PCT[model], where
