"""Board thermal analysis — issue SR-592.

The via-stitching family's *thermal* flavour (a via array under an exposed pad)
was deferred for want of an **oracle**. openEMS closed the other three flavours,
but it is an electromagnetic solver and cannot answer a thermal question. This
module is the oracle, built as a closed-form thermal-resistance network and
gated against the ``mcp__driftpin`` thermal screens (see
``tests/test_thermal.py`` and ``design/thermal_592_oracle_2026-07-26.md``).

Why a network and not a solver
------------------------------
The decisive measurement (driftpin ``thermal_composite_wall``, 1.6 mm FR-4 stack,
h = 10.9 W/m²K): the *through-stack* conduction is **5.2 %** of the
junction-to-ambient budget and surface convection is **94.8 %**. So the naive
reading of "vias punch heat through the FR-4" is wrong — a 1-D composite wall
would report that vias barely matter.

What actually gates a PCB is **spreading resistance**: a 3 mm exposed pad has to
deliver its heat to a ~50 mm board before the board can convect it away. Vias
matter because they let the *bottom* copper participate in that spreading, not
because they shorten a 1.6 mm path. driftpin has no spreading model — that is
the gap this module fills. driftpin supplies the pieces it does have: the
convection correlation (``h_estimate``), the series-stack oracle
(``thermal_composite_wall``), and Elmer FEM (``thermal_transient_submit``) for
3-D validation.

The model
---------
Per dissipating part, steady state::

    T_j = T_amb + P_total*R_conv_board            (board bulk rise, all sources)
              + P_i*(R_jc + R_local_i + R_spread_i)   (this part's own rise)

* ``R_jc`` — junction-to-case, from the part's thermal data (issue SR-593 will
  source this from datasheets). Caller-supplied; 0.0 when unknown, in which
  case the result is a *board* temperature, not a junction temperature.
* ``R_local`` — through the stack directly under the thermal pad, with the via
  array shunting the dielectric in parallel.
* ``R_spread`` — the flux-tube spreading resistance from the pad out to the
  board, solved in an orthotropic effective medium.
* ``R_conv_board`` — 1/(h_total * A_convecting).

Spreading uses the exact axisymmetric eigenfunction solution for an isoflux
circular source of radius ``a`` on a coaxial flux tube of radius ``b`` and
thickness ``t``, adiabatic side walls, film coefficient ``h`` on the far face::

    R_sp = sum_n  4*J1(d_n*eps)^2 / (pi*a^2*d_n^2*J0(d_n)^2) * Z_n

with ``J1(d_n) = 0``, ``eps = a/b``, ``lam_n = d_n/b`` and the per-mode
through-thickness impedance::

    Z_n = 1/(k*lam_n) * (1 + beta_n*tanh(lam_n*t)) / (tanh(lam_n*t) + beta_n)
    beta_n = h/(k*lam_n)

A PCB is strongly orthotropic (in-plane ~17 W/m·K from the copper, through-plane
~0.31 W/m·K from the FR-4), so the isotropic solution is applied under the
standard affine map ``z -> z*sqrt(k_r/k_z)``, which turns the orthotropic
Laplacian into an isotropic one with ``k_eff = sqrt(k_r*k_z)`` and thickness
``t_eff = t*sqrt(k_r/k_z)``.

Modeling assumptions, stated because they bound the result
----------------------------------------------------------
1. **Both faces convect, one sink.** The flux tube has one convective face. We
   apply ``h_total = h_top + h_bottom`` there. This makes the 1-D term
   ``1/(h_total*A)`` exact and the spreading term approximate.
2. **Isoflux, not isothermal, source.** Gives the *mean* pad temperature. An
   isothermal source would read ~8 % lower; for a metal pad the truth is between.
3. **Copper by distance, not by shape (#706).** A part is credited with the copper
   on its own nets, ring by ring around it (:mod:`.thermal_copper`): pads, tracks
   and pours as filled. Within a ring the copper is spread evenly, so a pour cut
   off on one side reads a little better than it is. Copper of other nets counts
   for nothing, which reads warm. With about no copper near it a part is
   ``not_assessed``: the model was only ever checked on boards with planes.
4. **Natural convection, vertical plate.** Horizontal boards run cooler on the
   upward face and hotter on the downward one; the correlation does not resolve
   orientation.

These make the tool a **ranking** instrument — "does this via array beat that
one" — which is what SR-592 asked to ship first. Absolute theta-JA prediction
carries the band above (roughly +/-25 %) and should be reported with it.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path

from silkrein.analysis.analysis import pdn as _pdn
from silkrein.core import sexpr
from silkrein.core.analysis.board_stackup import copper_thickness_map_m
from silkrein.core.analysis.net_lookup import roll_up
from silkrein.core.analysis.pdn_parse import pad_rect_of
from silkrein.core.copper_geometry import trapezoid_corners
from silkrein.core.inputs import number
from silkrein.core.pad_copper import PadCopper
from silkrein.core.pad_outline import copper_polygons, union_area_perimeter
from silkrein.core.pad_rect import PadRect

from . import thermal_copper as _cu
from .thermal_inputs import check_surroundings, resolve_dissipation

# --- physical constants / defaults ---------------------------------------

STEFAN_BOLTZMANN = 5.670374419e-8          # W/m^2K^4
K_COPPER = 385.0                            # W/m.K
K_FR4_THROUGH = 0.30                        # W/m.K, through-plane (z)
K_FR4_INPLANE = 0.81                        # W/m.K, in-plane (x,y) — woven glass
K_SOLDER_SAC = 58.0                         # W/m.K, SAC305
# Synthetic-stack defaults (``rank_via_arrays``). A real board reads its copper
# off its stackup instead (SR-2554) — the board-path default used to be 0.5 oz
# inner copper whatever the board declared.
DEFAULT_OUTER_CU_UM = 35.0                  # 1 oz
DEFAULT_INNER_CU_UM = 17.5                  # 0.5 oz
DEFAULT_EMISSIVITY = 0.90                   # solder mask
DEFAULT_VIA_PLATING_UM = 25.0               # matches pdn.DEFAULT_VIA_PLATING_UM
_AIR_CP = 1005.0                            # J/kg.K
_G = 9.80665


# --- air properties + convection correlation ------------------------------
# Self-contained so the tool has no driftpin runtime dependency. Cross-checked
# against driftpin `h_estimate` to ~0.1 % (test_h_matches_driftpin_h_estimate).

def air_properties(t_film_c: float) -> dict:
    """Dry-air properties at 1 atm and film temperature ``t_film_c`` (degC).

    Conductivity is the standard cubic fit (valid 100-1600 K); viscosity is
    Sutherland's law; density is the ideal gas law. Returns SI
    ``{k, mu, rho, nu, alpha, pr, beta}``."""
    t_k = t_film_c + 273.15
    k = (1.5207e-11 * t_k ** 3 - 4.8574e-8 * t_k ** 2
         + 1.0184e-4 * t_k - 3.9333e-4)
    mu = 1.458e-6 * t_k ** 1.5 / (t_k + 110.4)
    rho = 101325.0 / (287.058 * t_k)
    nu = mu / rho
    alpha = k / (rho * _AIR_CP)
    return {
        "k": k, "mu": mu, "rho": rho, "nu": nu, "alpha": alpha,
        "pr": mu * _AIR_CP / k, "beta": 1.0 / t_k,
    }


def h_natural_vertical_plate(
    t_surface_c: float, t_ambient_c: float, characteristic_mm: float,
) -> dict:
    """Churchill-Chu natural convection on a vertical plate.

    ``Nu = {0.825 + 0.387*Ra^(1/6) / [1+(0.492/Pr)^(9/16)]^(8/27)}^2`` — valid
    over the whole Ra range. Returns ``{h_conv_w_m2k, nusselt, rayleigh,
    prandtl, film_temp_c}``. A zero/negative temperature difference returns
    h = 0 rather than raising, so a caller sweeping toward equilibrium is safe."""
    dt = t_surface_c - t_ambient_c
    length_m = characteristic_mm / 1000.0
    if dt <= 0 or length_m <= 0:
        return {"h_conv_w_m2k": 0.0, "nusselt": 0.0, "rayleigh": 0.0,
                "prandtl": 0.0, "film_temp_c": (t_surface_c + t_ambient_c) / 2}
    t_film = (t_surface_c + t_ambient_c) / 2.0
    p = air_properties(t_film)
    ra = (_G * p["beta"] * dt * length_m ** 3) / (p["nu"] * p["alpha"])
    denom = (1.0 + (0.492 / p["pr"]) ** (9.0 / 16.0)) ** (8.0 / 27.0)
    nu_num = (0.825 + 0.387 * ra ** (1.0 / 6.0) / denom) ** 2
    return {
        "h_conv_w_m2k": nu_num * p["k"] / length_m,
        "nusselt": nu_num, "rayleigh": ra, "prandtl": p["pr"],
        "film_temp_c": t_film,
    }


def h_radiation(t_surface_c: float, t_ambient_c: float,
                emissivity: float = DEFAULT_EMISSIVITY) -> float:
    """Linearized radiative film coefficient
    ``h_r = eps*sigma*(Ts^2+Ta^2)*(Ts+Ta)`` in W/m^2K, temperatures in K.

    On a naked PCB in still air this is comparable to natural convection
    (~6 W/m^2K at 60 degC) — dropping it overestimates temperature rise by
    nearly 2x, so it is on by default."""
    ts = t_surface_c + 273.15
    ta = t_ambient_c + 273.15
    return emissivity * STEFAN_BOLTZMANN * (ts * ts + ta * ta) * (ts + ta)


# --- spreading resistance -------------------------------------------------

_J1_ZEROS_CACHE: dict[int, list[float]] = {}


def _j1_zeros(n: int) -> list[float]:
    """Zeros of J1 (the adiabatic-side-wall eigenvalues). Cached: scipy's
    ``jn_zeros`` is not cheap and the spreading solve calls it per part."""
    if n not in _J1_ZEROS_CACHE:
        from scipy.special import jn_zeros
        _J1_ZEROS_CACHE[n] = [float(z) for z in jn_zeros(1, n)]
    return _J1_ZEROS_CACHE[n]


def flux_tube_spreading_resistance(
    source_radius_m: float,
    tube_radius_m: float,
    thickness_m: float,
    k_through: float,
    h_sink: float,
    k_inplane: float | None = None,
    n_terms: int = 400,
) -> dict:
    """Spreading resistance of an isoflux circular source on a coaxial flux tube.

    Exact axisymmetric eigenfunction solution (see module docstring). Side walls
    adiabatic, film coefficient ``h_sink`` on the face opposite the source.
    ``k_inplane`` (when given and different from ``k_through``) applies the
    orthotropic affine map, which is what a PCB needs.

    Returns ``{r_spreading_k_w, r_1d_k_w, r_total_k_w, epsilon, tau, biot,
    k_effective, thickness_effective_m, n_terms, converged}``. ``r_1d_k_w`` is
    the uniform-flux part ``t/(k*A) + 1/(h*A)``; the two sum to the source's
    mean temperature rise per watt."""
    a, b, t = source_radius_m, tube_radius_m, thickness_m
    if a <= 0 or b <= 0 or t <= 0:
        raise ValueError("source radius, tube radius and thickness must be > 0")
    if a >= b:
        raise ValueError(f"source radius {a} must be < tube radius {b}")
    if k_through <= 0 or h_sink <= 0:
        raise ValueError("k_through and h_sink must be > 0")

    # Orthotropic -> isotropic affine map: z' = z*sqrt(k_r/k_z) makes the
    # governing equation Laplace with k_eff = sqrt(k_r*k_z).
    if k_inplane is not None and k_inplane > 0 and k_inplane != k_through:
        ratio = math.sqrt(k_inplane / k_through)
        k_eff = math.sqrt(k_inplane * k_through)
        t_eff = t * ratio
    else:
        k_eff, t_eff = k_through, t

    from scipy.special import j0, j1

    eps = a / b
    area = math.pi * b * b
    r_1d = t / (k_through * area) + 1.0 / (h_sink * area)

    zeros = _j1_zeros(n_terms)
    total = 0.0
    tail = 0.0
    for i, d_n in enumerate(zeros):
        lam = d_n / b
        # Per-mode through-thickness impedance with convective far face.
        beta = h_sink / (k_eff * lam)
        th = math.tanh(min(lam * t_eff, 700.0))   # guard cosh overflow
        z_n = (1.0 / (k_eff * lam)) * (1.0 + beta * th) / (th + beta)
        term = (4.0 * j1(d_n * eps) ** 2
                / (math.pi * a * a * d_n * d_n * j0(d_n) ** 2)) * z_n
        total += term
        if i >= n_terms - 20:
            tail += abs(term)

    return {
        "r_spreading_k_w": total,
        "r_1d_k_w": r_1d,
        "r_total_k_w": total + r_1d,
        "epsilon": eps,
        "tau": t_eff / b,
        "biot": h_sink * b / k_eff,
        "k_effective": k_eff,
        "thickness_effective_m": t_eff,
        "n_terms": n_terms,
        # Series is converged when the last 20 terms contribute negligibly.
        "converged": bool(total > 0 and tail / total < 1e-4),
    }


# --- board stack ----------------------------------------------------------

@dataclass
class ThermalStack:
    """Homogenized orthotropic properties of the board stack.

    ``copper_coverage`` maps layer name to the fraction of the board area that
    layer's copper actually covers — a ground plane is ~0.9, a sparse signal
    layer ~0.05. Crediting every layer as solid copper would overstate in-plane
    conduction by an order of magnitude on a 2-layer board."""
    copper_layers: list[str]
    copper_thickness_m: dict[str, float]
    copper_coverage: dict[str, float]
    board_thickness_m: float
    k_dielectric_through: float = K_FR4_THROUGH
    k_dielectric_inplane: float = K_FR4_INPLANE
    #: Where the copper came from (SR-2554): ``stackup_source`` /
    #: ``copper_source`` / ``stackup_note`` from the board-stackup accessor.
    provenance: dict = field(default_factory=dict)

    @property
    def total_copper_m(self) -> float:
        return sum(self.copper_thickness_m.values())

    @property
    def dielectric_m(self) -> float:
        return max(self.board_thickness_m - self.total_copper_m, 1e-6)

    def k_inplane(self) -> float:
        """Area-weighted parallel conduction: copper layers carry lateral heat
        in proportion to their coverage, the dielectric carries the rest."""
        cu = sum(self.copper_thickness_m[ly] * self.copper_coverage.get(ly, 0.0)
                 * K_COPPER for ly in self.copper_layers)
        die = self.dielectric_m * self.k_dielectric_inplane
        return (cu + die) / self.board_thickness_m

    def k_through(self) -> float:
        """Series conduction through the stack. Copper is ~1e-4 of the thermal
        length here, so this is essentially the dielectric value — which is
        exactly why the via array matters."""
        r = self.dielectric_m / self.k_dielectric_through
        r += sum(self.copper_thickness_m[ly] / K_COPPER
                 for ly in self.copper_layers)
        return self.board_thickness_m / r

    def summary(self) -> dict:
        return {
            "copper_layers": list(self.copper_layers),
            "copper_thickness_um": {ly: round(t * 1e6, 2) for ly, t
                                    in self.copper_thickness_m.items()},
            "copper_coverage": {ly: round(c, 4) for ly, c
                                in self.copper_coverage.items()},
            "board_thickness_mm": round(self.board_thickness_m * 1e3, 3),
            "k_inplane_w_mk": round(self.k_inplane(), 4),
            "k_through_w_mk": round(self.k_through(), 4),
            "anisotropy_ratio": round(self.k_inplane() / self.k_through(), 2),
        }


def _polygon_area_mm2(poly: list[tuple[float, float]]) -> float:
    """Shoelace area, unsigned."""
    if len(poly) < 3:
        return 0.0
    s = 0.0
    for i in range(len(poly)):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % len(poly)]
        s += x1 * y2 - x2 * y1
    return abs(s) / 2.0


def _board_outline_area_mm2(pcb_path: Path | str) -> tuple[float, dict]:
    """Board area from Edge.Cuts. Uses the true polygon when the outline is a
    closed run of ``gr_line``s, else the bounding box of every Edge.Cuts item
    (``gr_rect`` boards land on the exact answer either way).

    Returns ``(area_mm2, {method, bbox_mm, ring})``; ``ring`` is the outline the
    area was taken from."""
    doc = sexpr.load(pcb_path)
    xs: list[float] = []
    ys: list[float] = []
    segs: list[tuple[tuple[float, float], tuple[float, float]]] = []
    rect_area = 0.0
    rect_ring: list[tuple[float, float]] = []

    for tag in ("gr_line", "gr_rect", "gr_arc", "gr_poly", "gr_circle"):
        for node in sexpr.find_all(doc, tag):
            if str(sexpr.value_of(node, "layer", "")) != "Edge.Cuts":
                continue
            pts: list[tuple[float, float]] = []
            for key in ("start", "end", "mid", "center"):
                sub = sexpr.first(node, key)
                if sub and len(sub) >= 3:
                    pts.append((_pdn._num(sub[1]), _pdn._num(sub[2])))
            poly = sexpr.first(node, "pts")
            if poly:
                for xy in sexpr.find_all(poly, "xy"):
                    if len(xy) >= 3:
                        pts.append((_pdn._num(xy[1]), _pdn._num(xy[2])))
            if tag == "gr_rect" and len(pts) >= 2:
                (rx0, ry0), (rx1, ry1) = pts[0], pts[1]
                if abs(rx1 - rx0) * abs(ry1 - ry0) > rect_area:
                    rect_area = abs(rx1 - rx0) * abs(ry1 - ry0)
                    rect_ring = [(rx0, ry0), (rx1, ry0), (rx1, ry1), (rx0, ry1)]
            if tag == "gr_line" and len(pts) >= 2:
                segs.append((pts[0], pts[1]))
            for x, y in pts:
                xs.append(x)
                ys.append(y)

    if not xs:
        return 0.0, {"method": "none", "bbox_mm": None, "ring": None}

    bbox = (max(xs) - min(xs)) * (max(ys) - min(ys))
    ring = [(min(xs), min(ys)), (max(xs), min(ys)), (max(xs), max(ys)), (min(xs), max(ys))]
    info = {"ring": ring, "bbox_mm": [round(max(xs) - min(xs), 3), round(max(ys) - min(ys), 3)]}

    # Walk the gr_line segments into a closed ring when possible.
    if len(segs) >= 3:
        ring = _walk_ring(segs)
        if ring is not None:
            area = _polygon_area_mm2(ring)
            if area > 0:
                info.update(method="outline_polygon", ring=ring)
                return area, info
    if rect_area > 0:
        info.update(method="gr_rect", ring=rect_ring)
        return rect_area, info
    info["method"] = "bounding_box"
    return bbox, info


def _walk_ring(segs, tol: float = 0.01) -> list[tuple[float, float]] | None:
    """Chain segments end-to-end into one closed ring; None if they don't close."""
    def key(p):
        return (round(p[0] / tol), round(p[1] / tol))

    adj: dict = {}
    for s, e in segs:
        adj.setdefault(key(s), []).append((s, e))
        adj.setdefault(key(e), []).append((e, s))
    start = segs[0][0]
    ring = [start]
    cur = start
    used = set()
    for _ in range(len(segs) + 1):
        nxt = None
        for i, (p, q) in enumerate(adj.get(key(cur), [])):
            eid = (key(p), key(q))
            rid = (key(q), key(p))
            if eid in used or rid in used:
                continue
            used.add(eid)
            nxt = q
            break
        if nxt is None:
            return None
        if key(nxt) == key(start):
            return ring if len(ring) >= 3 else None
        ring.append(nxt)
        cur = nxt
    return None


def extract_stack(
    pcb_path: Path | str,
    parsed: dict | None = None,
    outer_cu_um: float | None = None,
    inner_cu_um: float | None = None,
    board_area_mm2: float | None = None,
) -> tuple[ThermalStack, float, dict]:
    """Build the :class:`ThermalStack` from a ``.kicad_pcb``.

    Copper coverage per layer = the union of its pours (as filled), tracks and pads,
    of every net, / board area, clipped to 1.0. Copper thickness per layer comes from
    the board's stackup (SR-2554); ``outer_cu_um`` / ``inner_cu_um`` override the outer /
    inner layers. Returns ``(stack, board_area_mm2, outline_info)``; ``outline_info["copper"]``
    is the :class:`~.thermal_copper.CopperMap` it was measured on."""
    parsed = parsed or _pdn._parse_pcb(pcb_path)
    copper_layers = parsed["copper_layers"] or ["F.Cu", "B.Cu"]

    drawn_area, outline_info = _board_outline_area_mm2(pcb_path)
    if board_area_mm2 is None:
        board_area_mm2 = drawn_area
    else:
        outline_info.update(method="caller_supplied", bbox_mm=None)
    if board_area_mm2 <= 0:
        raise ValueError(
            "could not determine board area — no Edge.Cuts outline found and "
            "no board_area_mm2 supplied")

    cu_map, cu_prov = copper_thickness_map_m(
        pcb_path,
        outer_m=round(outer_cu_um * 1e-6, 12) if outer_cu_um is not None else None,
        inner_m=round(inner_cu_um * 1e-6, 12) if inner_cu_um is not None else None)
    thickness = {ly: cu_map.get(ly, DEFAULT_OUTER_CU_UM * 1e-6)
                 for ly in copper_layers}

    copper = outline_info["copper"] = _cu.CopperMap(parsed, outline_info["ring"])
    coverage = {ly: min(copper.area_mm2(ly) / board_area_mm2, 1.0)
                for ly in copper_layers}
    stack = ThermalStack(
        copper_layers=copper_layers,
        copper_thickness_m=thickness,
        copper_coverage=coverage,
        board_thickness_m=parsed["board_thickness_mm"] / 1000.0,
        provenance=cu_prov,
    )
    return stack, board_area_mm2, outline_info


# --- via arrays -----------------------------------------------------------

def via_barrel_area_m2(drill_mm: float,
                       plating_um: float = DEFAULT_VIA_PLATING_UM) -> float:
    """Copper cross-section of one plated barrel (annulus), m^2."""
    r_out = drill_mm / 2000.0 + plating_um * 1e-6
    r_in = drill_mm / 2000.0
    return math.pi * (r_out * r_out - r_in * r_in)


def _point_in_rect(px, py, cx, cy, w, h, rot_deg) -> bool:
    """Is (px,py) inside the rectangle centred at (cx,cy), size (w,h), rotated
    ``rot_deg``? KiCad pad angles are absolute in saved files.

    The rectangle's corners are ``centre + R(-A)·local`` (SR-3442), so a board
    point goes into the pad's frame by ``R(+A)``. This used ``R(-A)``: the same
    answer at a multiple of 90°, the pad's mirror image at any other angle
    (SR-3460)."""
    dx, dy = PadRect(cx, cy, w, h, rot_deg or 0.0).to_local(px, py)
    return abs(dx) <= w / 2.0 and abs(dy) <= h / 2.0


def vias_under_pad(pad: "_pdn._Pad", vias: list, margin_mm: float = 0.0) -> list:
    """Vias whose centre falls inside ``pad``'s rectangle (grown by ``margin_mm``).

    This is the thermal-pad via array — the object SR-592 needs to rank. A
    ``custom`` pad's array is the vias on its copper (anchor ∪ primitives, #310),
    not in its bounding box; so is a trapezoid's (#311): its four corners, laid
    round the centre :func:`pad_rect_of` gives, not the file's ``(size …)``
    rectangle round it."""
    w, h = pad.size_mm
    if w <= 0 or h <= 0:
        return []
    if getattr(pad, "copper", None) is not None:
        return [v for v in vias if pad.copper.distance(v.at[0], v.at[1]) <= margin_mm]
    rect = pad_rect_of(pad)           # centred on the SHAPE (drill offset, SR-3503)
    cx, cy = rect.cx, rect.cy
    delta = getattr(pad, "rect_delta_mm", None) or (0.0, 0.0)
    if delta[0] or delta[1]:
        trap = PadCopper(rect, "trapezoid", outline=tuple(trapezoid_corners(
            cx, cy, w, h, delta, rect.angle_deg)))
        return [v for v in vias if trap.distance(v.at[0], v.at[1]) <= margin_mm]
    return [v for v in vias
            if _point_in_rect(v.at[0], v.at[1], cx, cy,
                              w + 2 * margin_mm, h + 2 * margin_mm, pad.rot_deg)]


def via_array_through_conductance(
    pad_area_mm2: float,
    n_vias: int,
    drill_mm: float,
    board_thickness_m: float,
    k_dielectric: float = K_FR4_THROUGH,
    plating_um: float = DEFAULT_VIA_PLATING_UM,
    filled: bool = False,
) -> dict:
    """Through-stack conductance under a thermal pad, dielectric and via barrels
    in parallel.

    ``filled=True`` treats the barrel as solid copper (filled-and-capped vias)
    instead of a plated annulus. Returns ``{g_total_w_k, g_dielectric_w_k,
    g_vias_w_k, r_total_k_w, via_fraction, copper_area_mm2}``."""
    if board_thickness_m <= 0 or pad_area_mm2 <= 0:
        raise ValueError("pad area and board thickness must be > 0")
    a_pad = pad_area_mm2 * 1e-6
    if filled:
        a_barrel = math.pi * (drill_mm / 2000.0) ** 2
    else:
        a_barrel = via_barrel_area_m2(drill_mm, plating_um)
    # Hole area removed from the dielectric (the whole drill, not just copper).
    a_hole = math.pi * (drill_mm / 2000.0 + plating_um * 1e-6) ** 2
    a_cu = min(n_vias * a_barrel, a_pad)
    a_die = max(a_pad - n_vias * a_hole, 0.0)

    g_die = k_dielectric * a_die / board_thickness_m
    g_via = K_COPPER * a_cu / board_thickness_m
    g_tot = g_die + g_via
    return {
        "g_total_w_k": g_tot,
        "g_dielectric_w_k": g_die,
        "g_vias_w_k": g_via,
        "r_total_k_w": (1.0 / g_tot) if g_tot > 0 else float("inf"),
        "via_fraction": (g_via / g_tot) if g_tot > 0 else 0.0,
        "copper_area_mm2": a_cu * 1e6,
        "n_vias": n_vias,
    }


# --- axisymmetric radial network -----------------------------------------
# The analytic flux tube above is homogeneous: it cannot express a via array,
# which raises k_z *locally* under one pad. (Trying to bolt the via array on as
# a lumped correction double-counts the lateral spreading the flux tube already
# solved — one via then appears to cancel the whole spreading resistance, which
# is nonsense.) So the production model is a small axisymmetric finite-volume
# network: every copper layer is a radially-discretized sheet, adjacent layers
# are coupled through the dielectric, and the via array adds copper to that
# coupling only inside its own radius. The flux tube stays as the known-answer
# control (test_radial_network_matches_flux_tube).


def _radial_grid(source_radius_m: float, board_radius_m: float,
                 n_inner: int = 24, n_outer: int = 120) -> list[float]:
    """Ring edges 0 -> b, with the source radius an exact edge.

    Uniform inside the source, geometrically graded outside — the temperature
    gradient collapses within a few source radii, so uniform outer rings would
    waste nodes where nothing happens."""
    edges = [source_radius_m * i / n_inner for i in range(n_inner)]
    ratio = (board_radius_m / source_radius_m) ** (1.0 / n_outer)
    r = source_radius_m
    for _ in range(n_outer):
        edges.append(r)
        r *= ratio
    edges.append(board_radius_m)
    return edges


def _ring_sheet_k(layer: dict, n_rings: int, laminate_w_k: float) -> list[float]:
    """In-plane sheet conductance (k·t, W/K) of one layer in each ring."""
    cov = layer.get("coverage", 1.0)
    rings = cov if isinstance(cov, (list, tuple)) else [cov] * n_rings
    if len(rings) != n_rings:
        msg = f"{len(rings)} ring coverages for {n_rings} rings"
        raise ValueError(msg)
    return [max(K_COPPER * layer["t_cu_m"] * c + laminate_w_k, 1e-12) for c in rings]


def solve_radial_network(
    layers: list[dict],
    gaps_m: list[float],
    board_radius_m: float,
    source_radius_m: float,
    power_w: float,
    h_top: float,
    h_bottom: float,
    ambient_c: float = 25.0,
    k_dielectric: float = K_FR4_THROUGH,
    via_array: dict | None = None,
    n_inner: int = 24,
    n_outer: int = 120,
    k_dielectric_inplane: float = 0.0,
) -> dict:
    """Steady axisymmetric conduction on a layered disc, solved as a network.

    ``layers`` is top->bottom, each ``{name, t_cu_m, coverage}``; ``coverage`` is one
    share, or one per ring of :func:`_radial_grid` (#706). ``gaps_m`` are
    the ``len(layers)-1`` dielectric thicknesses between them. Power enters the
    top layer uniformly over ``source_radius_m``. The outer rim is adiabatic
    (a flux tube), the top and bottom faces convect with ``h_top`` / ``h_bottom``.

    ``via_array`` is ``{radius_m, n_vias, drill_mm, plating_um, filled,
    span}`` — ``span`` is the ``(i, j)`` layer index pair the barrels connect
    (default: all layers). Barrel copper is spread over the array's own area, so
    it stiffens only the rings it actually covers.

    ``k_dielectric_inplane`` lets the laminate spread heat too, each gap shared by the
    two layers beside it. It is nothing beside a plane (0, the default, leaves it out)
    and everything where a ring has no copper.

    Returns ``{theta_ja_k_w, t_source_mean_c, t_source_max_c, t_board_mean_c,
    n_nodes, r_source_to_ambient_k_w}``."""
    import numpy as np
    from scipy.sparse import lil_matrix
    from scipy.sparse.linalg import spsolve

    if not layers:
        raise ValueError("at least one copper layer is required")
    if len(gaps_m) != len(layers) - 1:
        raise ValueError("gaps_m must have len(layers)-1 entries")
    if source_radius_m <= 0 or source_radius_m >= board_radius_m:
        raise ValueError("need 0 < source_radius_m < board_radius_m")
    if power_w < 0:
        raise ValueError("power_w must be >= 0")

    edges = _radial_grid(source_radius_m, board_radius_m, n_inner, n_outer)
    nr = len(edges) - 1
    nl = len(layers)
    r_c = [0.5 * (edges[j] + edges[j + 1]) for j in range(nr)]
    area = [math.pi * (edges[j + 1] ** 2 - edges[j] ** 2) for j in range(nr)]

    n = nl * nr
    A = lil_matrix((n, n))
    rhs = np.zeros(n)

    def idx(i, j):
        return i * nr + j

    # Radial conduction inside each copper sheet.
    for i, ly in enumerate(layers):
        sheet_k = _ring_sheet_k(ly, nr, k_dielectric_inplane * 0.5 * (
            sum(gaps_m[max(i - 1, 0):i + 1])))
        for j in range(nr - 1):
            dr = r_c[j + 1] - r_c[j]
            k_edge = 2.0 * sheet_k[j] * sheet_k[j + 1] / (sheet_k[j] + sheet_k[j + 1])
            g = 2.0 * math.pi * edges[j + 1] * k_edge / dr
            a, b = idx(i, j), idx(i, j + 1)
            A[a, a] += g; A[a, b] -= g
            A[b, b] += g; A[b, a] -= g

    # Vertical coupling: dielectric everywhere, via copper inside the array.
    via_span = None
    barrel_per_area = 0.0
    if via_array and via_array.get("n_vias", 0) > 0:
        drill = float(via_array["drill_mm"])
        plating = float(via_array.get("plating_um", DEFAULT_VIA_PLATING_UM))
        if via_array.get("filled"):
            a_barrel = math.pi * (drill / 2000.0) ** 2
        else:
            a_barrel = via_barrel_area_m2(drill, plating)
        va_r = float(via_array["radius_m"])
        if va_r > 0:
            barrel_per_area = via_array["n_vias"] * a_barrel / (math.pi * va_r * va_r)
        via_span = via_array.get("span", (0, nl - 1))

    for gi, gap in enumerate(gaps_m):
        i0, i1 = gi, gi + 1
        in_via_span = (via_span is not None
                       and via_span[0] <= i0 and i1 <= via_span[1])
        for j in range(nr):
            cu_frac = 0.0
            if in_via_span and r_c[j] <= float(via_array["radius_m"]):
                cu_frac = min(barrel_per_area, 1.0)
            g = (k_dielectric * (1.0 - cu_frac) + K_COPPER * cu_frac) * area[j] / gap
            a, b = idx(i0, j), idx(i1, j)
            A[a, a] += g; A[a, b] -= g
            A[b, b] += g; A[b, a] -= g

    # Convection off the two outer faces.
    for j in range(nr):
        gt = h_top * area[j]
        A[idx(0, j), idx(0, j)] += gt
        rhs[idx(0, j)] += gt * ambient_c
        gb = h_bottom * area[j]
        A[idx(nl - 1, j), idx(nl - 1, j)] += gb
        rhs[idx(nl - 1, j)] += gb * ambient_c

    # Isoflux source into the top layer.
    src_area = math.pi * source_radius_m ** 2
    src_rings = [j for j in range(nr) if r_c[j] <= source_radius_m]
    for j in src_rings:
        rhs[idx(0, j)] += power_w * area[j] / src_area

    t = spsolve(A.tocsr(), rhs)

    src_a = sum(area[j] for j in src_rings) or 1.0
    t_src = sum(t[idx(0, j)] * area[j] for j in src_rings) / src_a
    t_max = max(t[idx(0, j)] for j in src_rings)
    total_a = sum(area) * nl
    t_avg = sum(t[idx(i, j)] * area[j] for i in range(nl) for j in range(nr)) / total_a

    # Coerce out of numpy: these values travel through MCP tool results as
    # JSON, and a np.float64 is not JSON-serialisable.
    return {
        "theta_ja_k_w": float((t_src - ambient_c) / power_w) if power_w > 0 else 0.0,
        "t_source_mean_c": float(t_src),
        "t_source_max_c": float(t_max),
        "t_board_mean_c": float(t_avg),
        "n_nodes": n,
        "n_rings": nr,
        "n_layers": nl,
    }


# --- the network ----------------------------------------------------------

def _resolve_dissipation(dissipation) -> list[dict]:
    """Normalize ``{ref: watts}`` or ``[{ref, power_w, ...}]`` to a list of dicts.

    A key the model does not know was dropped and its part sat at ambient, so it is
    refused, as is a part with no power above 0 (:mod:`.thermal_inputs`, #845)."""
    return resolve_dissipation(dissipation)


def _resolve_theta_jc(entry: dict, warnings: list[str],
                      thermal_extractor=None) -> dict | None:
    """Fill ``theta_jc_k_w`` from a datasheet when the caller did not supply it.

    An explicit ``theta_jc_k_w`` always wins — the datasheet is the fallback,
    not an override. Returns the provenance dict (or None when no datasheet was
    given) so the result can show *where* the number came from and how much to
    trust it; a silently-substituted thermal resistance is exactly the kind of
    number that should never appear without a source.

    ``thermal_extractor`` reads the datasheet — in practice
    ``kicad_mcp.datasheets.thermal_table.extract_thermal_data``. It is passed
    in rather than imported because datasheet parsing lives in the parts
    package, which analysis may not import (SR-3092). Without one, a named
    datasheet is reported as unused, never silently skipped."""
    pdf = entry.get("datasheet_pdf")
    if not pdf:
        return None
    if entry["theta_jc_k_w"]:
        return {"source": str(pdf), "used": False,
                "reason": "caller supplied theta_jc_k_w explicitly; datasheet ignored"}
    if thermal_extractor is None:
        reason = ("datasheet_pdf given but no thermal_extractor was passed to "
                  "analyze_thermal; theta_jc not read from the datasheet")
        warnings.append(f"{entry['ref']}: {reason}")
        return {"source": str(pdf), "used": False, "reason": reason}
    try:
        data = thermal_extractor(pdf, part=entry.get("part") or entry["ref"],
                                 package_hint=entry.get("package"))
    except (FileNotFoundError, RuntimeError) as exc:
        warnings.append(f"{entry['ref']}: datasheet thermal extraction failed — {exc}")
        return {"source": str(pdf), "used": False, "reason": str(exc)}
    comp = data.composable_theta_jc(package=entry.get("package"))
    if comp["value_k_w"] is None:
        warnings.append(f"{entry['ref']}: {comp['reason']}")
        return {"source": str(pdf), "used": False, "reason": comp["reason"],
                "entries_found": len(data.entries)}
    entry["theta_jc_k_w"] = float(comp["value_k_w"])
    if not comp["confident"]:
        warnings.append(f"{entry['ref']}: low-confidence theta_jc — {comp['reason']}")
    return {"source": str(pdf), "used": True, "value_k_w": comp["value_k_w"],
            "kind": comp["kind"], "confident": comp["confident"],
            "reason": comp["reason"], "entries_found": len(data.entries)}


def solve_convection(
    power_w: float,
    board_area_mm2: float,
    ambient_c: float = 25.0,
    emissivity: float = DEFAULT_EMISSIVITY,
    top_face_blocked_frac: float = 0.25,
    h_conv_override: float | None = None,
    max_iter: int = 80,
) -> dict:
    """Self-consistent board-surface convection.

    h depends on surface temperature, which depends on h — so iterate to a fixed
    point (under-relaxed; the loop oscillates when driven hard). Both faces
    convect; the top is discounted by ``top_face_blocked_frac`` for component
    shadowing. Characteristic length is ``sqrt(board_area)``.

    Returns ``{h_conv_w_m2k, h_rad_w_m2k, h_total_w_m2k, h_top_w_m2k,
    h_bottom_w_m2k, area_convecting_m2, r_conv_k_w, t_surface_c, converged}``."""
    area_m2 = board_area_mm2 * 1e-6
    top_frac = max(0.0, min(1.0, 1.0 - top_face_blocked_frac))
    a_conv = area_m2 * (top_frac + 1.0)
    char_mm = math.sqrt(board_area_mm2)

    t_s = ambient_c + 20.0
    h_c = h_rad = 0.0
    converged = False
    it = 0
    for it in range(1, max_iter + 1):
        if h_conv_override is not None:
            h_c = float(h_conv_override)
        else:
            h_c = h_natural_vertical_plate(t_s, ambient_c, char_mm)["h_conv_w_m2k"]
        h_rad = h_radiation(t_s, ambient_c, emissivity)
        h_tot = h_c + h_rad
        t_new = (ambient_c + power_w / (h_tot * a_conv)) if h_tot > 0 else ambient_c
        if abs(t_new - t_s) < 1e-5:
            t_s, converged = t_new, True
            break
        t_s += 0.5 * (t_new - t_s)

    h_tot = h_c + h_rad
    return {
        "h_conv_w_m2k": round(h_c, 4),
        "h_rad_w_m2k": round(h_rad, 4),
        "h_total_w_m2k": round(h_tot, 4),
        "h_top_w_m2k": round(h_tot * top_frac, 4),
        "h_bottom_w_m2k": round(h_tot, 4),
        "area_convecting_m2": a_conv,
        "r_conv_k_w": (1.0 / (h_tot * a_conv)) if h_tot > 0 else float("inf"),
        "t_surface_c": round(t_s, 3),
        "characteristic_mm": round(char_mm, 3),
        "iterations": it,
        "converged": converged,
        "correlation": ("caller_override" if h_conv_override is not None
                        else "churchill_chu_vertical_plate"),
    }


def _layers_from_stack(stack: ThermalStack) -> tuple[list[dict], list[float]]:
    """Copper layers (top->bottom) + the dielectric gaps between them.

    The gap between adjacent copper layers is the leftover dielectric split
    evenly — the board file does not carry per-prepreg thicknesses."""
    lys = list(stack.copper_layers)
    layers = [{"name": ly, "t_cu_m": stack.copper_thickness_m[ly],
               "coverage": stack.copper_coverage.get(ly, 0.0)} for ly in lys]
    n_gaps = max(len(lys) - 1, 1)
    gap = stack.dielectric_m / n_gaps
    return layers, [gap] * (len(lys) - 1)


#: Liquidus of SAC305, degC: past it the part comes off the board.
SOLDER_MELTS_C = 217.0

#: What a part whose copper says nothing has no value for.
_TEMPERATURE_KEYS = ("theta_pad_to_ambient_k_w", "theta_ja_k_w", "t_junction_c",
                     "t_rise_k", "t_pad_peak_c")


def _on_back(pads: list) -> bool:
    """Are these pads soldered on the bottom of the board?"""
    return all("B.Cu" in p.layers and "F.Cu" not in p.layers for p in pads)


def _pad_metal_mm2(pads: list) -> float:
    """Copper area of one pad number's apertures, overlaps counted once. The holes of a
    pad that also has a soldered land are its thermal vias, and a land on the far side
    is not where the heat enters: neither adds to it."""
    land = [p for p in pads if p.kind != "thru_hole"] or pads
    side = "B.Cu" if _on_back(land) else "F.Cu"
    near = [p for p in land if side in p.layers or "*.Cu" in p.layers] or land
    polys = [q for p in near for q in (
        copper_polygons(p.copper) if p.copper is not None else [pad_rect_of(p).corners()])]
    if len(near) == 1 and near[0].copper is None:
        return near[0].size_mm[0] * near[0].size_mm[1]
    return union_area_perimeter(polys)[0]


def _heat_source(ref: str, pads: list, warnings: list[str]) -> dict | None:
    """Where the heat enters the copper (SR-636): ``{verdict, pad, pads, area_mm2,
    centre, back}``, or ``None`` when no pad has a size.

    An exposed pad takes it all; a package *without* one delivers it through the whole
    lead frame, every pad in parallel. Picking the largest pad in that second case
    understates the source area — by 16x on a WQFN-HR18 — and hands the part a badly
    pessimistic theta-JA."""
    from silkrein.analysis.analysis.thermal_geometry import (
        _land_of,
        classify_thermal_source,
        pad_bbox_area_mm2,
        pad_outline_points,
    )
    by_number: dict[str, list] = {}
    for p in pads:
        if p.size_mm[0] > 0 and p.size_mm[1] > 0:
            by_number.setdefault(p.number, []).append(p)
    metal_of = {n: _pad_metal_mm2(aps) for n, aps in by_number.items()}
    metal_of = {n: a for n, a in metal_of.items() if a > 0}
    if not metal_of:
        return None

    def size(p) -> float:
        return p.size_mm[0] * p.size_mm[1]

    verdict = classify_thermal_source(metal_of)
    area = verdict["source_area_mm2"]
    if verdict["source"] == "exposed_pad":
        source_pads = by_number[verdict["exposed_pad_number"]]
        at = _land_of(source_pads) or source_pads
    else:
        # No exposed pad: the source is every lead, so vias under any of
        # them are thermal vias. SR-669 — the leads ring the package, so the
        # source is DISTRIBUTED over their bounding box, not concentrated
        # into a disc of summed pad metal; the same rule runs on the
        # footprint side, so a board result and a pre-layout estimate agree.
        source_pads = at = [p for n in metal_of for p in by_number[n]]
        # the envelope of the COPPER: a pad's drill offset moves it (SR-3531), and
        # it is the part's, whatever angle the part has on the board (#383)
        envelope = pad_bbox_area_mm2(
            (p.number, *p.size_mm, r.cx, r.cy, p.layers, size(p), pad_outline_points(
                r, shape=p.shape, copper=p.copper, part_deg=p.part_deg))
            for p, r in ((p, pad_rect_of(p)) for p in source_pads))
        metal = area
        area = max(envelope, metal)
        warnings.append(
            f"{ref}: no exposed pad — heat enters through the lead frame, "
            f"distributed over the {area:.2f} mm2 envelope of all "
            f"{verdict['n_pads']} pads ({metal:.2f} mm2 of it is metal), "
            f"not the largest ({verdict['largest_pad_area_mm2']:.2f} mm2)")
    boxes = [pad_rect_of(p).aabb() for p in at]
    centre = ((min(b[0] for b in boxes) + max(b[2] for b in boxes)) / 2.0,
              (min(b[1] for b in boxes) + max(b[3] for b in boxes)) / 2.0)
    return {"verdict": verdict, "pad": max(source_pads, key=size), "pads": source_pads,
            "area_mm2": area, "centre": centre,
            "back": _on_back([p for p in source_pads if p.kind != "thru_hole"] or source_pads)}


def _own_copper(copper, ref: str, centre, layers: list[dict], a_m: float, b_m: float,
                stack: ThermalStack) -> tuple[list[dict], dict]:
    """``layers`` with the coverage of the part's own copper in each ring, and
    :func:`.thermal_copper.near_copper` of it with the names of the nets."""
    edges = _radial_grid(a_m, b_m)
    radii = [500.0 * (r0 + r1) for r0, r1 in pairwise(edges)]
    nets = _cu.part_nets(copper.parsed, ref)
    cov = copper.ring_coverage([ly["name"] for ly in layers], nets, ref, centre, radii)
    near = _cu.near_copper(layers, cov, radii, a_m * 1e3,
                           stack.k_dielectric_inplane * stack.dielectric_m, K_COPPER)
    names = copper.parsed["net_names"]
    return ([{**ly, "coverage": cov[ly["name"]]} for ly in layers],
            {"nets": sorted(str(names.get(n, n)) for n in nets), **near})


def analyze_thermal(
    pcb_path: Path | str,
    dissipation,
    ambient_c: float = 25.0,
    h_conv: float | None = None,
    emissivity: float = DEFAULT_EMISSIVITY,
    top_face_blocked_frac: float = 0.25,
    outer_cu_um: float | None = None,
    inner_cu_um: float | None = None,
    board_area_mm2: float | None = None,
    via_plating_um: float = DEFAULT_VIA_PLATING_UM,
    vias_filled: bool = False,
    max_junction_c: float | None = None,
    thermal_extractor=None,
) -> dict:
    """Steady-state junction temperatures for the dissipating parts on a board.

    ``dissipation`` is ``{ref: watts}`` or a list of
    ``{ref, power_w, theta_jc_k_w, pad}`` dicts. ``theta_jc_k_w`` is the part's
    junction-to-case resistance from its datasheet — when 0 (the default) the
    reported temperature is the **thermal-pad** temperature, not the junction.

    An entry may name a ``datasheet_pdf`` instead; ``thermal_extractor`` (pass
    ``kicad_mcp.datasheets.thermal_table.extract_thermal_data``) reads theta_jc
    from it. The MCP tool passes it; a direct caller that names a datasheet
    without one gets a warning and the pad temperature.

    Each part is solved as its own axisymmetric problem (:func:`solve_radial_network`)
    using the board's real layer stack, copper coverage, and the vias actually
    sitting under its thermal pad. Other parts' power is added as a board-wide
    bulk rise, so the result is a superposition::

        T_j = T_amb + (P_total - P_i)*R_conv + P_i*(theta_jc + theta_pad_i)

    A part gets the copper on its own nets, ring by ring around it (#706,
    :mod:`.thermal_copper`), described in its ``own_copper``. Where that is about none its
    ``status`` is ``not_assessed``, its temperatures are ``None`` and ``reason`` says why.

    Returns ``{parts, stack, convection, board, warnings, model}``."""
    check_surroundings(ambient_c=ambient_c, h_conv=h_conv, emissivity=emissivity,
                       top_face_blocked_frac=top_face_blocked_frac,
                       board_area_mm2=board_area_mm2, via_plating_um=via_plating_um,
                       outer_cu_um=outer_cu_um, inner_cu_um=inner_cu_um,
                       max_junction_c=max_junction_c)
    entries = _resolve_dissipation(dissipation)
    pcb_path = Path(pcb_path)
    parsed = _pdn._parse_pcb(pcb_path)
    stack, area_mm2, outline = extract_stack(
        pcb_path, parsed=parsed, outer_cu_um=outer_cu_um,
        inner_cu_um=inner_cu_um, board_area_mm2=board_area_mm2)

    p_total = sum(e["power_w"] for e in entries)
    warnings: list[str] = []
    if stack.provenance.get("stackup_note"):
        warnings.append(stack.provenance["stackup_note"])

    # Chip-side data (SR-617): a dissipation entry may name its datasheet instead
    # of hard-coding theta_jc. Resolved before the board solve so the provenance
    # travels with the per-part result.
    provenance: dict[str, dict] = {}
    for e in entries:
        prov = _resolve_theta_jc(e, warnings, thermal_extractor)
        if prov is not None:
            provenance[e["ref"]] = prov

    copper = outline["copper"]
    if copper.outline_sourced:
        warnings.append(
            f"no zone fill in the file on {', '.join(sorted(copper.outline_sourced))} — "
            "pours there are read from their outlines, without clearances and thermal "
            "reliefs, so spreading is optimistic (theta-JA is a lower bound); refill "
            "the zones and save")

    conv = solve_convection(
        p_total, area_mm2, ambient_c=ambient_c, emissivity=emissivity,
        top_face_blocked_frac=top_face_blocked_frac, h_conv_override=h_conv)
    if not conv["converged"]:
        warnings.append("convection fixed-point did not converge; h is approximate")

    layers, gaps = _layers_from_stack(stack)
    if len(layers) < 2:
        warnings.append("board declares <2 copper layers; vertical coupling ignored")
    b_m = math.sqrt(area_mm2 * 1e-6 / math.pi)
    r_conv = conv["r_conv_k_w"]

    # Every aperture that is copper: a split pad or a tab is several under one
    # number (#706), and a paste window or an unplated hole is none.
    pads_by_ref: dict[str, list] = {}
    for p in parsed["all_pads"]:
        pads_by_ref.setdefault(p.ref, [])
        if p.layers and p.kind != "np_thru_hole":
            pads_by_ref[p.ref].append(p)

    results = []
    for e in entries:
        ref = e["ref"]
        pads = pads_by_ref.get(ref)
        if pads is None:
            warnings.append(f"{ref}: not found on the board — skipped")
            continue
        sel = pads
        if e["pad"] is not None:
            match = [p for p in pads if p.number == str(e["pad"])]
            if match:
                sel = match
            else:
                warnings.append(f"{ref}: pad {e['pad']} not found; using largest")
        src = _heat_source(ref, sel, warnings)
        if src is None:
            warnings.append(f"{ref}: no pad in the file has a size — skipped")
            continue
        verdict, pad, source_pads = src["verdict"], src["pad"], src["pads"]
        pad_area = src["area_mm2"]

        vias = []
        seen_via = set()
        for sp in source_pads:
            for v in vias_under_pad(sp, parsed["vias"]):
                key = (round(v.at[0], 4), round(v.at[1], 4))
                if key not in seen_via:
                    seen_via.add(key)
                    vias.append(v)
        drill = (sum(v.drill_mm for v in vias) / len(vias)) if vias else 0.0
        a_m = math.sqrt(pad_area * 1e-6 / math.pi)
        if a_m >= b_m:
            warnings.append(f"{ref}: thermal pad is as large as the board — skipped")
            continue

        va = None
        if vias and drill > 0:
            va = {"radius_m": a_m, "n_vias": len(vias), "drill_mm": drill,
                  "plating_um": via_plating_um, "filled": vias_filled,
                  "span": (0, len(layers) - 1)}

        own, near = _own_copper(copper, ref, src["centre"], layers, a_m, b_m, stack)
        # The network heats its first layer: a part on the back sees the stack turned over
        # (the gaps are all equal, so they need no turning).
        faces = (conv["h_top_w_m2k"], conv["h_bottom_w_m2k"])
        if src["back"]:
            own, faces = own[::-1], faces[::-1]
        sol = solve_radial_network(
            layers=own, gaps_m=gaps, board_radius_m=b_m, source_radius_m=a_m,
            power_w=max(e["power_w"], 1e-9), h_top=faces[0],
            h_bottom=faces[1], ambient_c=ambient_c,
            k_dielectric=stack.k_dielectric_through, via_array=va,
            k_dielectric_inplane=stack.k_dielectric_inplane)

        theta_pad = sol["theta_ja_k_w"]
        theta_ja = e["theta_jc_k_w"] + theta_pad
        # Other sources heat the whole board; this part's own solve already
        # carries its own contribution. Both the mean and the peak get the
        # offset so they stay on one basis.
        bulk_offset = (p_total - e["power_w"]) * r_conv
        t_j = ambient_c + bulk_offset + e["power_w"] * theta_ja

        why_not = _cu.not_assessed_reason(ref, near, near["nets"])
        entry = {
            "ref": ref,
            "status": "not_assessed" if why_not else "assessed",
            "power_w": e["power_w"],
            "thermal_pad": pad.number,
            "heat_source": verdict["source"],
            "n_source_pads": verdict["n_pads"] if verdict["source"] == "lead_frame" else 1,
            "pad_area_mm2": round(pad_area, 4),
            "pad_equiv_radius_mm": round(a_m * 1e3, 3),
            "n_thermal_vias": len(vias),
            "via_drill_mm": round(drill, 4) if vias else None,
            "theta_jc_k_w": e["theta_jc_k_w"],
            "theta_pad_to_ambient_k_w": round(theta_pad, 3),
            "theta_ja_k_w": round(theta_ja, 3),
            "t_junction_c": round(t_j, 2),
            "t_rise_k": round(t_j - ambient_c, 2),
            "t_pad_peak_c": round(sol["t_source_max_c"] + bulk_offset, 2),
            "own_copper": near,
        }
        if why_not:
            warnings.append(why_not)
            entry |= dict.fromkeys(_TEMPERATURE_KEYS) | {"reason": why_not}
        elif t_j > SOLDER_MELTS_C:
            warnings.append(
                f"{ref}: {t_j:.0f} C is above the melting point of solder "
                f"({SOLDER_MELTS_C:g} C) — read it as far too hot, not as a temperature")
        if max_junction_c is not None and why_not:
            entry |= {"max_junction_c": max_junction_c, "margin_k": None,
                      "within_budget": None}
        elif max_junction_c is not None:
            entry |= _against_limit(ref, t_j, max_junction_c, e["theta_jc_k_w"], warnings)
        if ref in provenance:
            entry["theta_jc_source"] = provenance[ref]
        if e["theta_jc_k_w"] == 0.0:
            entry["note"] = PAD_TEMPERATURE_NOTE
        results.append(entry)

    results.sort(key=lambda r: (r["t_junction_c"] is None, -(r["t_junction_c"] or 0.0)))
    out = {
        "pcb_path": str(pcb_path),
        "parts": results,
        "stack": stack.summary(),
        "convection": conv,
        "board": {
            "area_mm2": round(area_mm2, 2),
            "outline_method": outline.get("method"),
            "bbox_mm": outline.get("bbox_mm"),
            "equivalent_radius_mm": round(b_m * 1e3, 3),
            "total_power_w": round(p_total, 4),
            "r_conv_k_w": round(r_conv, 4),
            "t_board_avg_c": round(ambient_c + p_total * r_conv, 2),
        },
        "warnings": warnings,
        "model": MODEL_NOTE,
        **stack.provenance,
    }
    if max_junction_c is not None:
        # A part the loop above skipped was not checked (#636), nor one with no copper.
        solved = {r["ref"] for r in results if r["status"] == "assessed"}
        out["not_checked"] = [{"ref": e["ref"], "why": "not assessed, see warnings"}
                              for e in entries if e["ref"] not in solved]
        out["not_checked"] += [{"ref": r["ref"], "why": PAD_ONLY} for r in results
                               if r["status"] == "assessed" and r["within_budget"] is None]
        out["all_within_budget"] = roll_up(
            (r["within_budget"] for r in results), complete=not out["not_checked"])
    return out


#: Said wherever ``t_junction_c`` was computed without a junction-to-case value.
PAD_TEMPERATURE_NOTE = ("theta_jc not supplied — t_junction_c is the "
                        "thermal-pad temperature, not the junction")

#: Why a pad temperature under the junction limit is no verdict (#860).
PAD_ONLY = "no theta_jc_k_w: the temperature is the thermal pad's, not the junction's"


def _against_limit(ref: str, t_c: float, limit_c: float, theta_jc_k_w: float,
                   warnings: list[str]) -> dict:
    """The verdict fields of one part. Without theta_jc ``t_c`` is the pad's, and the
    junction is hotter: over the limit it fails, under it nothing can be said."""
    if theta_jc_k_w == 0.0 and t_c <= limit_c:
        warnings.append(
            f"{ref}: {t_c:.0f} C is the pad, not the junction; the limit of {limit_c:g} C cannot "
            "be judged. Pass theta_jc_k_w (datasheet, junction-to-case bottom) or datasheet_pdf")
        return {"max_junction_c": limit_c, "margin_k": None, "within_budget": None}
    return {"max_junction_c": limit_c, "margin_k": round(limit_c - t_c, 2),
            "within_budget": bool(t_c <= limit_c)}


MODEL_NOTE = {
    "spreading": "axisymmetric radial finite-volume network over the real layer "
                 "stack; via array as local vertical copper",
    "validated_against": "analytic flux-tube eigenfunction solution (<0.05 %) and "
                         "driftpin thermal_composite_wall (<0.01 %)",
    "band_pct": 25.0,
    "note": "ranking-grade; absolute theta-JA carries the band above",
}


def rank_via_arrays(
    pad_size_mm: tuple[float, float],
    power_w: float,
    via_counts: list[int],
    board_area_mm2: float = 2500.0,
    board_thickness_mm: float = 1.6,
    drill_mm: float = 0.3,
    plating_um: float = DEFAULT_VIA_PLATING_UM,
    filled: bool = False,
    copper_layers: int = 2,
    outer_cu_um: float = DEFAULT_OUTER_CU_UM,
    inner_cu_um: float = DEFAULT_INNER_CU_UM,
    plane_coverage: float = 0.85,
    ambient_c: float = 25.0,
    h_conv: float | None = None,
    emissivity: float = DEFAULT_EMISSIVITY,
    top_face_blocked_frac: float = 0.25,
    theta_jc_k_w: float = 0.0,
    k_dielectric: float = K_FR4_THROUGH,
) -> dict:
    """Issue SR-592's ranking question: does *this* via array beat *that* one?

    Sweeps ``via_counts`` under a thermal pad of ``pad_size_mm`` and returns
    theta-JA / junction temperature for each, the gain versus the first
    candidate, and the marginal gain per added via — which is what says where
    the array stops paying for itself.

    Board-independent by design (no ``.kicad_pcb`` needed) so it can be used at
    *layout-decision* time, before the vias exist. For a specific board, get the
    real stack from :func:`extract_stack` or just call :func:`analyze_thermal`.

    Returns ``{candidates, best, knee_n_vias, baseline, convection, model}``,
    plus ``note`` when ``theta_jc_k_w`` is 0: ``t_junction_c`` is then the
    pad temperature."""
    check_surroundings(ambient_c=ambient_c, h_conv=h_conv, emissivity=emissivity,
                       top_face_blocked_frac=top_face_blocked_frac,
                       board_area_mm2=board_area_mm2, via_plating_um=plating_um,
                       outer_cu_um=outer_cu_um,
                       inner_cu_um=inner_cu_um if copper_layers > 2 else None)
    number(power_w, "power_w", above=0, unit="W")
    number(theta_jc_k_w, "theta_jc_k_w", 0, unit="K/W")
    pad_area = pad_size_mm[0] * pad_size_mm[1]
    if pad_area <= 0:
        raise ValueError("pad_size_mm must be positive")
    if copper_layers < 2:
        raise ValueError("need at least 2 copper layers for a via array to matter")
    t_board = board_thickness_mm / 1000.0
    b_m = math.sqrt(board_area_mm2 * 1e-6 / math.pi)
    a_m = math.sqrt(pad_area * 1e-6 / math.pi)
    if a_m >= b_m:
        raise ValueError("thermal pad is not smaller than the board")

    layers = []
    for i in range(copper_layers):
        outer = i in (0, copper_layers - 1)
        layers.append({
            "name": "F.Cu" if i == 0 else ("B.Cu" if outer else f"In{i}.Cu"),
            "t_cu_m": (outer_cu_um if outer else inner_cu_um) * 1e-6,
            "coverage": plane_coverage,
        })
    cu_total = sum(ly["t_cu_m"] for ly in layers)
    gap = max(t_board - cu_total, 1e-6) / (copper_layers - 1)
    gaps = [gap] * (copper_layers - 1)

    conv = solve_convection(
        power_w, board_area_mm2, ambient_c=ambient_c, emissivity=emissivity,
        top_face_blocked_frac=top_face_blocked_frac, h_conv_override=h_conv)

    cands = []
    for n in sorted(set(int(c) for c in via_counts)):
        va = None
        if n > 0:
            va = {"radius_m": a_m, "n_vias": n, "drill_mm": drill_mm,
                  "plating_um": plating_um, "filled": filled,
                  "span": (0, copper_layers - 1)}
        sol = solve_radial_network(
            layers=layers, gaps_m=gaps, board_radius_m=b_m, source_radius_m=a_m,
            power_w=max(power_w, 1e-9), h_top=conv["h_top_w_m2k"],
            h_bottom=conv["h_bottom_w_m2k"], ambient_c=ambient_c,
            k_dielectric=k_dielectric, via_array=va)
        theta = theta_jc_k_w + sol["theta_ja_k_w"]
        arr = (via_array_through_conductance(
                   pad_area, n, drill_mm, t_board, k_dielectric=k_dielectric,
                   plating_um=plating_um, filled=filled) if n > 0 else None)
        cands.append({
            "n_vias": n,
            "theta_ja_k_w": round(theta, 3),
            "t_junction_c": round(ambient_c + power_w * theta, 2),
            "copper_area_mm2": round(arr["copper_area_mm2"], 4) if arr else 0.0,
            "via_fraction_of_through_path": round(arr["via_fraction"], 4) if arr else 0.0,
        })

    base = cands[0]["theta_ja_k_w"]
    for i, c in enumerate(cands):
        c["delta_vs_first_k_w"] = round(c["theta_ja_k_w"] - base, 3)
        c["marginal_k_w_per_via"] = None
        if i:
            dn = c["n_vias"] - cands[i - 1]["n_vias"]
            if dn:
                c["marginal_k_w_per_via"] = round(
                    (c["theta_ja_k_w"] - cands[i - 1]["theta_ja_k_w"]) / dn, 5)

    best = min(cands, key=lambda c: c["theta_ja_k_w"])
    total_gain = base - best["theta_ja_k_w"]
    # The knee: last step still buying >=5 % of the total available gain.
    knee = None
    for c in cands[1:]:
        m = c.get("marginal_k_w_per_via")
        if m is not None and total_gain > 0 and abs(m) >= 0.05 * total_gain:
            knee = c["n_vias"]
    return {
        "candidates": cands,
        "best": best,
        "knee_n_vias": knee,
        "total_available_gain_k_w": round(total_gain, 3),
        "baseline": {
            "pad_area_mm2": round(pad_area, 4),
            "pad_equiv_radius_mm": round(a_m * 1e3, 3),
            "board_equiv_radius_mm": round(b_m * 1e3, 3),
            "copper_layers": copper_layers,
            "plane_coverage": plane_coverage,
            "theta_ja_no_vias_k_w": base,
        },
        "convection": conv,
        "model": MODEL_NOTE,
        **({} if theta_jc_k_w else {"note": PAD_TEMPERATURE_NOTE}),
    }
