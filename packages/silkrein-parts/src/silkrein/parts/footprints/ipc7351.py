"""IPC-7351 land-pattern calculator: pad size and spacing from a package drawing.

A datasheet that prints only the package outline (lead span, terminal length
and width, each with min / max) and no recommended land pattern still fixes the
footprint, given the IPC-7351 solder-fillet goals and the board's fabrication
and placement tolerances (issue #463). This module does that arithmetic and
nothing else; :mod:`silkrein.parts.extraction.land_pattern_calc` turns the
result into the pads the existing generators take.

The equations (IPC-7351B section 3, "profile tolerancing" with an RMS sum of the
tolerances, as published in the standard and reproduced in most land-pattern
calculators)::

    Zmax = Lmin + 2*Jt + sqrt(CL^2 + F^2 + P^2)     outer land edge to edge
    Gmin = Smax - 2*Jh - sqrt(CS^2 + F^2 + P^2)     inner land edge to edge
    Xmax = Wmin + 2*Js + sqrt(CW^2 + F^2 + P^2)     land width

where ``L`` is the lead span (toe to toe), ``S = L - 2*T`` the span between the
heels, ``W`` the terminal width, ``C*`` the tolerance (max - min) of each, ``F``
the board fabrication tolerance and ``P`` the placement tolerance. ``S`` is
derived when the drawing gives ``T`` instead: ``CS(RMS) = sqrt(CL^2 + 2*CT^2)``
and ``Smax(RMS) = Smax - (CS - CS(RMS)) / 2``. ``Jt`` / ``Jh`` / ``Js`` are the
toe, heel and side fillet goals for the lead form and density level. A J lead
curls under the body, so its heel is the outer edge and its toe the inner one:
there ``Zmax`` takes the heel goal and ``Gmin`` the toe goal.

Fillet goals (:data:`FILLET_GOALS`). The values are IPC-7351B's, as restated in
the public KiCad footprint generator that builds KiCad's stock library
(``kicad-footprint-generator``, files ``src/kilibs/config/ipc_configs/
ipc_7351b.yaml`` and ``ipc7351B_2terminal.yaml``); no table is copied from the
standard's text. F = 0.10 mm and P = 0.05 mm are that generator's defaults, and
Z / G / X are rounded to the same grid with the same nearest rounding, so a
density-B result is directly comparable with a stock KiCad footprint. J leads are
the exception: KiCad's PLCC generator (``src/generators/package/PLCC/footprint.py``)
puts the toe goal outside and the heel goal inside, the other way round from here.
For a PLCC-20 at B the outer and the inner span here are both 0.70 mm larger than
KiCad's stock land (Z 10.75 against 10.05, G 7.35 against 6.65). The viewer below
sides with this module on the outer span (10.80).

Levels A and C have no stock counterpart. They are checked against pads
extracted from PCB Libraries' IPC-7351 viewer of 2008, which has all three levels
(``kicad_mcp/tests/data/ipc7351_density_reference_463.json`` gives the source,
the inputs and the measured agreement). That viewer uses P = 0.10 mm, rounds the
land length and centre spacing instead of Z and G, pulls the heel back near the
body, and never makes a land wider than the pitch less 0.20 mm. This module does
not do the last two; see ``LIMITATIONS.md``.

Density levels: ``A`` = most material (IPC "Level A", low density, largest
lands), ``B`` = nominal, ``C`` = least material (high density).
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import Any

#: Board fabrication tolerance F (mm), the KiCad generator's default.
DEFAULT_FAB_TOL_MM = 0.10
#: Component placement tolerance P (mm), the KiCad generator's default.
DEFAULT_PLACE_TOL_MM = 0.05
#: Minimum copper gap between an exposed pad and a signal land (mm).
DEFAULT_EP_CLEARANCE_MM = 0.20
#: Gull-wing pitch at or below which the fine-pitch side goals apply (mm).
FINE_PITCH_MM = 0.625

_DENSITY_ALIASES = {
    "A": "A", "MOST": "A", "LOW": "A",
    "B": "B", "NOMINAL": "B", "N": "B",
    "C": "C", "LEAST": "C", "HIGH": "C",
}

DENSITY_NAMES = {"A": "most (level A)", "B": "nominal (level B)", "C": "least (level C)"}


@dataclass(frozen=True)
class Goals:
    """Toe / heel / side fillet goals (mm) and courtyard excess for one level."""
    toe: float
    heel: float
    side: float
    courtyard: float


@dataclass(frozen=True)
class GoalClass:
    """One lead form's goals at the three density levels, plus its round-off
    grid for (Z, G, X)."""
    name: str
    description: str
    A: Goals
    B: Goals
    C: Goals
    round_toe: float
    round_heel: float
    round_side: float
    source: str

    def at(self, density: str) -> Goals:
        return getattr(self, density)


_KICAD_GEN = "kicad-footprint-generator src/kilibs/config/ipc_configs/"
_SRC_7351B = _KICAD_GEN + "ipc_7351b.yaml"
_SRC_2TERM = _KICAD_GEN + "ipc7351B_2terminal.yaml"

#: The goal classes this calculator knows. Values in mm; see the module doc
#: for where each is publicly documented.
FILLET_GOALS: dict[str, GoalClass] = {
    "gull_wing": GoalClass(
        "gull_wing", "gull-wing (L) lead, pitch > 0.625 mm (SOIC, SOT, QFP)",
        A=Goals(0.55, 0.45, 0.05, 0.50), B=Goals(0.35, 0.35, 0.03, 0.25),
        C=Goals(0.15, 0.25, 0.01, 0.10),
        round_toe=0.05, round_heel=0.05, round_side=0.05,
        source=_SRC_7351B + " ipc_spec_gw_large_pitch (IPC-7351B table 3-2)",
    ),
    "gull_wing_fine_pitch": GoalClass(
        "gull_wing_fine_pitch", "gull-wing (L) lead, pitch <= 0.625 mm (TSSOP, QFP)",
        A=Goals(0.55, 0.45, 0.01, 0.50), B=Goals(0.35, 0.35, -0.02, 0.25),
        C=Goals(0.15, 0.25, -0.04, 0.10),
        round_toe=0.05, round_heel=0.05, round_side=0.05,
        source=_SRC_7351B + " ipc_spec_gw_small_pitch (IPC-7351B table 3-3)",
    ),
    "j_lead": GoalClass(
        "j_lead", "J lead (SOJ, PLCC); the heel is the outer edge",
        A=Goals(0.10, 0.55, 0.05, 0.50), B=Goals(0.0, 0.35, 0.03, 0.25),
        C=Goals(-0.10, 0.15, 0.01, 0.10),
        round_toe=0.05, round_heel=0.05, round_side=0.05,
        source=_SRC_7351B + " ipc_spec_j_lead (IPC-7351B table 3-4)",
    ),
    "no_lead": GoalClass(
        "no_lead", "flat no-lead, terminal flush with the body edge (QFN, DFN)",
        A=Goals(0.40, 0.0, -0.04, 0.50), B=Goals(0.30, 0.0, -0.04, 0.25),
        C=Goals(0.20, 0.0, -0.04, 0.10),
        round_toe=0.05, round_heel=0.05, round_side=0.05,
        source=_SRC_7351B + " ipc_spec_flat_no_lead (IPC-7351B table 3-15)",
    ),
    "no_lead_pull_back": GoalClass(
        "no_lead_pull_back", "flat no-lead, terminal pulled back from the body edge",
        A=Goals(0.05, 0.05, 0.05, 0.50), B=Goals(0.0, 0.0, 0.0, 0.25),
        C=Goals(-0.05, -0.05, -0.05, 0.10),
        round_toe=0.05, round_heel=0.05, round_side=0.05,
        source=_SRC_7351B + " ipc_spec_flat_no_lead_pull_back (IPC-7351B table 3-18)",
    ),
    "chip": GoalClass(
        "chip", "rectangular chip, 0603 (1608 metric) and larger",
        A=Goals(0.55, 0.0, 0.05, 0.50), B=Goals(0.35, 0.0, 0.0, 0.25),
        C=Goals(0.15, 0.0, -0.05, 0.10),
        round_toe=0.05, round_heel=0.05, round_side=0.05,
        source=_SRC_2TERM + " ipc_spec_larger_or_equal_0603",
    ),
    "chip_small": GoalClass(
        "chip_small", "rectangular chip smaller than 0603 (0402, 0201)",
        A=Goals(0.30, 0.0, 0.05, 0.20), B=Goals(0.20, 0.0, 0.0, 0.15),
        C=Goals(0.10, 0.0, -0.05, 0.10),
        round_toe=0.02, round_heel=0.02, round_side=0.02,
        source=_SRC_2TERM + " ipc_spec_smaller_0603",
    ),
}

#: Package kinds the calculator accepts, and the goal class each starts from.
LEAD_FORMS = ("gull_wing", "j_lead", "no_lead", "chip")


@dataclass(frozen=True)
class Dim:
    """A toleranced dimension (mm). ``nominal`` defaults to the midpoint."""
    min: float
    max: float
    nominal: float | None = None

    def __post_init__(self) -> None:
        if self.max < self.min:
            msg = f"dimension max {self.max} is below min {self.min}"
            raise ValueError(msg)
        if self.nominal is None:
            object.__setattr__(self, "nominal", (self.min + self.max) / 2)

    @property
    def tol(self) -> float:
        return self.max - self.min

    @classmethod
    def of(cls, value: Any) -> Dim:
        """Coerce ``Dim`` / ``(min, max)`` / ``(min, nom, max)`` / a dict with
        ``min``/``max`` (and optional ``nom``/``nominal``) / a bare number
        (zero tolerance)."""
        if isinstance(value, Dim):
            return value
        if isinstance(value, (int, float)):
            return cls(float(value), float(value))
        if isinstance(value, dict):
            nom = value.get("nom", value.get("nominal"))
            lo = value.get("min", nom)
            hi = value.get("max", nom)
            if lo is None or hi is None:
                msg = f"dimension needs min and max (or a nominal): {value!r}"
                raise ValueError(msg)
            return cls(float(lo), float(hi), None if nom is None else float(nom))
        seq = list(value)
        if len(seq) == 2:
            return cls(float(seq[0]), float(seq[1]))
        if len(seq) == 3:
            return cls(float(seq[0]), float(seq[2]), float(seq[1]))
        msg = f"cannot read a toleranced dimension from {value!r}"
        raise ValueError(msg)


def normalize_density(density: str) -> str:
    """``"A"|"B"|"C"`` (also ``most``/``nominal``/``least``) → ``"A"|"B"|"C"``."""
    key = str(density).strip().upper()
    if key not in _DENSITY_ALIASES:
        msg = f"unknown IPC-7351 density {density!r}; use A (most), B (nominal) or C (least)"
        raise ValueError(msg)
    return _DENSITY_ALIASES[key]


def goal_class_for(lead_form: str, *, pitch_mm: float | None = None,
                   lead_span: Dim | None = None, pull_back: bool = False) -> str:
    """Pick the goal class: gull-wing splits on pitch, chips on size, no-lead on
    whether the terminal is pulled back from the body edge."""
    if lead_form == "gull_wing":
        if pitch_mm is not None and pitch_mm <= FINE_PITCH_MM:
            return "gull_wing_fine_pitch"
        return "gull_wing"
    if lead_form == "no_lead":
        return "no_lead_pull_back" if pull_back else "no_lead"
    if lead_form == "chip":
        # 0603 is 1.6 mm long nominal; 0402 is 1.0 mm.
        if lead_span is not None and (lead_span.nominal or 0.0) < 1.5:
            return "chip_small"
        return "chip"
    if lead_form == "j_lead":
        return "j_lead"
    msg = f"unknown lead form {lead_form!r}; expected one of {LEAD_FORMS}"
    raise ValueError(msg)


@dataclass
class LandPattern:
    """One axis of a calculated land pattern (both rows facing each other).

    ``pad_length_mm`` runs along the lead, ``pad_width_mm`` across it, and
    ``pad_span_mm`` is centre-to-centre between the two opposing lands — the
    ``pad_span_mm`` / ``pad_pitch_mm`` the generators take. ``achieved`` holds
    each fillet the rounded land actually gives, from the same equations solved
    for J (comparable with ``goals``); ``fillet_range`` holds the geometric
    toe / heel / side overhang from the smallest to the largest part, with the
    board and placement tolerances left out.
    """
    density: str
    goal_class: str
    lead_form: str
    pad_length_mm: float
    pad_width_mm: float
    pad_span_mm: float
    z_max_mm: float
    g_min_mm: float
    x_max_mm: float
    goals: dict[str, float]
    achieved: dict[str, float]
    fillet_range: dict[str, list[float]]
    courtyard_excess_mm: float
    inputs: dict[str, Any]
    tolerances: dict[str, float]
    source: str
    heel_reduced_mm: float = 0.0
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["density_name"] = DENSITY_NAMES[self.density]
        return d


def _round_to(value: float, base: float) -> float:
    return round(round(value / base) * base, 6)


def _rss(*parts: float) -> float:
    return math.sqrt(sum(p * p for p in parts))


def _heel_span(lead_span: Dim, terminal_length: Dim | None,
               inner_span: Dim | None) -> tuple[float, float, float]:
    """(Smin, Smax_rms, CS_rms) of the heel-to-heel span."""
    if inner_span is not None:
        return inner_span.min, inner_span.max, inner_span.tol
    if terminal_length is None:
        msg = "give terminal_length (T) or inner_span (S)"
        raise ValueError(msg)
    s_min = lead_span.min - 2 * terminal_length.max
    s_max = lead_span.max - 2 * terminal_length.min
    cs = s_max - s_min
    cs_rms = min(cs, math.sqrt(lead_span.tol ** 2 + 2 * terminal_length.tol ** 2))
    return s_min, s_max - (cs - cs_rms) / 2, cs_rms


def calculate_land_pattern(
    lead_form: str,
    *,
    lead_span: Any,
    terminal_width: Any,
    terminal_length: Any = None,
    inner_span: Any = None,
    pitch_mm: float | None = None,
    density: str = "B",
    fab_tol_mm: float = DEFAULT_FAB_TOL_MM,
    place_tol_mm: float = DEFAULT_PLACE_TOL_MM,
    pull_back: Any = None,
    exposed_pad_mm: float | None = None,
    ep_clearance_mm: float = DEFAULT_EP_CLEARANCE_MM,
    goal_class: str | None = None,
    round_lands: bool = True,
) -> LandPattern:
    """Calculate one axis of an IPC-7351 land pattern.

    ``lead_form`` is ``gull_wing`` (SOIC, SOP, QFP, SOT), ``j_lead``,
    ``no_lead`` (QFN, DFN) or ``chip`` (two-terminal R / C / L). Dimensions are
    min / max (anything :meth:`Dim.of` reads):

    * ``lead_span`` — L: toe-to-toe lead span; the body length (or width) for a
      chip or a no-lead package.
    * ``terminal_length`` — T: the length of the solderable foot / end cap; or
      give ``inner_span`` — S, heel to heel — when the drawing prints that.
    * ``terminal_width`` — W: lead width; a chip's body width.
    * ``pull_back`` — no-lead only: the terminal's set-back from the body edge
      (switches to the pull-back goals).
    * ``exposed_pad_mm`` — the exposed pad's extent along this axis; the heel is
      pulled back until the lands clear it by ``ep_clearance_mm``.
    * ``goal_class`` — override the class :func:`goal_class_for` picks (a key of
      :data:`FILLET_GOALS`).
    """
    dens = normalize_density(density)
    L = Dim.of(lead_span)
    W = Dim.of(terminal_width)
    T = None if terminal_length is None else Dim.of(terminal_length)
    S = None if inner_span is None else Dim.of(inner_span)
    pb = None if pull_back is None else Dim.of(pull_back)
    if lead_form not in LEAD_FORMS:
        msg = f"unknown lead form {lead_form!r}; expected one of {LEAD_FORMS}"
        raise ValueError(msg)
    has_pull_back = pb is not None and pb.max > 0
    cls_name = goal_class or goal_class_for(
        lead_form, pitch_mm=pitch_mm, lead_span=L, pull_back=has_pull_back)
    if cls_name not in FILLET_GOALS:
        msg = f"unknown goal class {cls_name!r}; expected one of {sorted(FILLET_GOALS)}"
        raise ValueError(msg)
    gc = FILLET_GOALS[cls_name]
    g = gc.at(dens)
    F, P = fab_tol_mm, place_tol_mm
    # A J lead's heel is its outer edge; every other form's outer edge is the toe.
    outer_name, inner_name = ("heel", "toe") if cls_name == "j_lead" else ("toe", "heel")
    outer_goal, inner_goal = getattr(g, outer_name), getattr(g, inner_name)

    outer = L
    if has_pull_back:
        # The terminals' outer edges sit inside the body edge by the pull-back.
        outer = Dim(L.min - 2 * pb.max, L.max - 2 * pb.min)
    s_min, s_max_rms, cs_rms = _heel_span(outer, T, S)

    z_raw = outer.min + 2 * outer_goal + _rss(outer.tol, F, P)
    g_raw = s_max_rms - 2 * inner_goal - _rss(cs_rms, F, P)
    x_raw = W.min + 2 * g.side + _rss(W.tol, F, P)
    if round_lands:
        z = _round_to(z_raw, gc.round_toe)
        gm = _round_to(g_raw, gc.round_heel)
        x = _round_to(x_raw, gc.round_side)
    else:
        z, gm, x = round(z_raw, 6), round(g_raw, 6), round(x_raw, 6)

    warnings: list[str] = []
    heel_reduced = 0.0
    if exposed_pad_mm is not None and gm - 2 * ep_clearance_mm < exposed_pad_mm:
        new_g = round(exposed_pad_mm + 2 * ep_clearance_mm, 6)
        heel_reduced = round((new_g - gm) / 2, 6)
        gm = new_g
        warnings.append(
            f"heel pulled back {heel_reduced:.3f} mm per land so the lands clear "
            f"the {exposed_pad_mm} mm exposed pad by {ep_clearance_mm} mm"
        )
    if z <= gm:
        msg = (
            f"no land fits: outer edge Z={z} mm is not beyond inner edge G={gm} mm "
            f"(check lead span, terminal length and exposed pad)"
        )
        raise ValueError(msg)
    if pitch_mm is not None and pitch_mm - x < 0.1:
        warnings.append(
            f"land width {x} mm leaves {pitch_mm - x:.3f} mm between lands at "
            f"{pitch_mm} mm pitch (under 0.1 mm)"
        )

    achieved = {
        outer_name: round((z - outer.min - _rss(outer.tol, F, P)) / 2, 4),
        inner_name: round((s_max_rms - gm - _rss(cs_rms, F, P)) / 2, 4),
        "side": round((x - W.min - _rss(W.tol, F, P)) / 2, 4),
    }
    # Geometric (not RMS) widest heel span, for the overhang range.
    s_max_geom = S.max if S is not None else outer.max - 2 * T.min
    fillet_range = {
        outer_name: [round((z - outer.max) / 2, 4), round((z - outer.min) / 2, 4)],
        inner_name: [round((s_min - gm) / 2, 4), round((s_max_geom - gm) / 2, 4)],
        "side": [round((x - W.max) / 2, 4), round((x - W.min) / 2, 4)],
    }
    inputs: dict[str, Any] = {
        "lead_form": lead_form,
        "lead_span_mm": [L.min, L.max],
        "terminal_width_mm": [W.min, W.max],
        "terminal_length_mm": None if T is None else [T.min, T.max],
        "inner_span_mm": None if S is None else [S.min, S.max],
        "pull_back_mm": None if pb is None else [pb.min, pb.max],
        "pitch_mm": pitch_mm,
        "exposed_pad_mm": exposed_pad_mm,
    }
    return LandPattern(
        density=dens, goal_class=cls_name, lead_form=lead_form,
        pad_length_mm=round((z - gm) / 2, 6),
        pad_width_mm=x,
        pad_span_mm=round((z + gm) / 2, 6),
        z_max_mm=z, g_min_mm=gm, x_max_mm=x,
        goals={"toe": g.toe, "heel": g.heel, "side": g.side},
        achieved=achieved, fillet_range=fillet_range,
        courtyard_excess_mm=g.courtyard,
        inputs=inputs,
        tolerances={"fabrication_mm": F, "placement_mm": P},
        source=gc.source,
        heel_reduced_mm=heel_reduced,
        warnings=warnings,
    )
