"""Phase 7b-acpdn — AC PDN impedance profile (target-impedance method).

The frequency-domain counterpart to the DC IR-drop analyzer, and the close on
the decoupling-placement arc: the repo can *place* decoupling caps well, but
nothing verified they actually keep the power net quiet. The target-impedance
method does:

    Keep the rail's small-signal impedance |Z(f)| below
        Z_target = V_ripple_allowed / I_transient
    across the band the load switches in. Anti-resonance peaks — where a cap
    has gone inductive and rings against another cap's capacitance or the plane
    / VRM inductance — are where real boards fail.

Pure lumped RLC + a numpy frequency sweep. No field solver, no openEMS. See
``design/phase_7b_ac_pdn_scope.md`` for the full rationale + decisions.

**Cap model (Decision #1 / the data-source question):** each capacitor is a
series **R-L-C** (ESR, ESL, C). ``C`` comes from the part value; ESR + ESL come
from a **per-package default table** (option A) — coarse (±2–3×) but it captures
the self-resonant-frequency ordering that sets the impedance *shape* — and a
**caller override** (``cap_models={ref: {esr, esl, c}}``, option C) when the
exact part is known. MPN tables / vendor S-params are deferred.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import numpy as np
from silkrein.analysis.analysis import ac_pdn_inputs, ac_pdn_sweep
from silkrein.analysis.analysis.annotate import classify_net
from silkrein.analysis.analysis.pdn import _parse_pcb
from silkrein.analysis.analysis.pdn_inputs import rail_voltage
from silkrein.analysis.analysis.plane_pairs import find_plane_pairs
from silkrein.core import sexpr
from silkrein.core.analysis.board_stackup import safe_resolve_board_stackup
from silkrein.core.analysis.pdn_parse import (
    _extract_net_id,
    _net_tables,
    zone_copper_polygons,
)
from silkrein.core.kicad_files import KiCadFileError

# --- physics constants -----------------------------------------------------

_EPS0_F_PER_M = 8.8541878128e-12   # vacuum permittivity

# Per-package typical *mounted* equivalent series inductance (H) — body ESL
# plus a short, typical pad/via mount. The dominant knob: ESL sets the
# self-resonant frequency f0 = 1/(2π√(ESL·C)) and the +20 dB/dec inductive rise
# above it. Coarse but captures the shape; override per-ref for accuracy.
CAP_ESL_BY_PACKAGE: dict[str, float] = {
    "0201": 0.3e-9, "0402": 0.4e-9, "0603": 0.7e-9, "0805": 1.0e-9,
    "1206": 1.4e-9, "1210": 1.5e-9, "1812": 2.0e-9, "2010": 2.2e-9,
    "2512": 2.5e-9,
}

# Per-package typical MLCC (X7R/X5R) equivalent series resistance (Ω) near the
# self-resonant frequency — sets the impedance floor at resonance.
CAP_ESR_BY_PACKAGE: dict[str, float] = {
    "0201": 60e-3, "0402": 40e-3, "0603": 25e-3, "0805": 15e-3,
    "1206": 10e-3, "1210": 8e-3, "1812": 8e-3, "2010": 6e-3, "2512": 5e-3,
}

# Unknown footprint → assume a small package (conservative: higher ESL/ESR,
# worse HF performance) and warn.
_DEFAULT_PACKAGE = "0402"

# Default VRM / bulk-source output impedance when the caller gives none: a few
# mΩ of flat resistance with a few nH of output inductance (the regulator's
# loop runs out of gain at HF and looks inductive). Override via ``vrm=``.
_DEFAULT_VRM_R_OHM = 2e-3
_DEFAULT_VRM_L_H = 2e-9

# Near-ideal parasitics for the plane-capacitance branch (a plane is a very
# low-ESR, low-ESL capacitor — its job is the top of the band).
_PLANE_ESR_OHM = 1e-3
_PLANE_ESL_H = 5e-12


# --- closed-form branch impedances -----------------------------------------


def cap_impedance(f: np.ndarray, c: float, esr: float, esl: float) -> np.ndarray:
    """Complex impedance of a real capacitor (series R-L-C) over ``f`` (Hz).

    ``Z = ESR + j(2πf·ESL − 1/(2πf·C))``. ``|Z|`` bottoms at ESR at the
    self-resonant frequency ``f0 = 1/(2π√(ESL·C))`` and rises inductively above.
    """
    w = 2.0 * math.pi * f
    return esr + 1j * (w * esl - 1.0 / (w * c))


def vrm_impedance(f: np.ndarray, r: float, l: float) -> np.ndarray:
    """Complex impedance of a first-order VRM / bulk source: ``R + jωL``."""
    w = 2.0 * math.pi * f
    return r + 1j * w * l


def plane_capacitance(area_mm2: float, eps_r: float, d_mm: float) -> float:
    """Parallel-plate capacitance (F) of a power/return plane pair:
    ``C = ε₀·εr·A/d``."""
    if area_mm2 <= 0 or d_mm <= 0:
        return 0.0
    return _EPS0_F_PER_M * eps_r * (area_mm2 * 1e-6) / (d_mm * 1e-3)


_C0_M_PER_S = 299_792_458.0   # speed of light in vacuum

#: The warning a sweep carries when it runs past the plane pair's first cavity
#: mode (#240). The lumped ``ε·A/d`` branch shows a |Z| minimum where the field
#: solution peaks above f10 (SR-91), so those points are not graded.
OUT_OF_MODEL_WARNING = (
    "above the first plane cavity mode — lumped plane model invalid; "
    "field-solve this band (openEMS)")


def plane_cavity_modes(lx_mm: float, ly_mm: float, eps_r: float) -> tuple[float, float]:
    """First two cavity modes ``(f10, f01)`` (Hz) of a rectangular plane pair.

    The open-edge (magnetic side-wall) rectangular cavity: ``f_mn =
    (c/2√εr)·hypot(m/Lx, n/Ly)``, so ``f10 = c/(2√εr·Lx)`` and ``f01 =
    c/(2√εr·Ly)``. ``Lx`` / ``Ly`` are the pair's extents in mm; the lumped
    plane-capacitance branch is faithful only below ``min(f10, f01)`` — SR-91,
    ``design/openems_ac_pdn_cavity_2026-07-13.md`` (FDTD agrees with this closed
    form to 1 % on the first three modes of a 50 × 30 mm pair)."""
    if lx_mm <= 0 or ly_mm <= 0 or eps_r <= 0:
        return float("inf"), float("inf")
    v_half = _C0_M_PER_S / (2.0 * math.sqrt(eps_r))
    return v_half / (lx_mm * 1e-3), v_half / (ly_mm * 1e-3)


def self_resonant_freq(c: float, esl: float) -> float:
    """Series-RLC self-resonant frequency ``f0 = 1/(2π√(L·C))`` (Hz)."""
    if c <= 0 or esl <= 0:
        return float("inf")
    return 1.0 / (2.0 * math.pi * math.sqrt(esl * c))


# --- per-package cap-model defaults (option A) -----------------------------


def default_cap_model(package: Optional[str]) -> tuple[float, float, str]:
    """(ESR Ω, ESL H, package_used) for a package code, falling back to a small
    package when unknown."""
    pkg = (package or "").strip()
    if pkg in CAP_ESL_BY_PACKAGE:
        return CAP_ESR_BY_PACKAGE[pkg], CAP_ESL_BY_PACKAGE[pkg], pkg
    return (CAP_ESR_BY_PACKAGE[_DEFAULT_PACKAGE],
            CAP_ESL_BY_PACKAGE[_DEFAULT_PACKAGE], _DEFAULT_PACKAGE)


# --- placement-dependent mounting inductance (Phase 16 B1) -----------------
#
# ``CAP_ESL_BY_PACKAGE`` is the *body* ESL plus a typical short mount. The
# *placement*-dependent part — the mounting loop ``IC power pin → trace → cap →
# cap ground pad → ground via → reference plane → IC ground pin`` — is what a
# decap-placement objective gets to move. At high frequency the cap's effective
# series inductance is ``ESL_body + L_mount`` and the branch impedance there is
# ``≈ ω·(ESL_body + L_mount)``, so a tighter loop lowers the PDN impedance.
#
# ``mounting_loop_inductance`` is the fast closed form that a placement inner
# loop would call. It is the *proxy*; ``analyze_pdn_impedance`` (the analytic
# PDN oracle) and openEMS (the field oracle) are what it is validated against —
# see ``tests/test_loop_inductance_pdn.py`` for the proxy-vs-oracle ρ gate.

MU0_H_PER_M = 4.0e-7 * math.pi   # vacuum permeability


def mounting_loop_inductance(
    pin_to_cap_mm: float,
    cap_to_via_mm: float,
    *,
    plane_depth_mm: float = 0.2,
    trace_width_mm: float = 0.3,
    via_radius_mm: float = 0.15,
    n_return_vias: int = 1,
) -> float:
    """Closed-form mounting-loop inductance (H) of a decap's connection.

    The loop is the current path above the reference plane: a horizontal run
    from the IC power pin to the cap (``pin_to_cap_mm``) and from the cap ground
    pad to its ground via (``cap_to_via_mm``), closed by the via(s) dropping to
    the plane at ``plane_depth_mm``. Two physically-grounded terms:

    * **Horizontal trace over a plane** — external (loop) inductance of a track
      at height ``plane_depth_mm`` above its return image, width
      ``trace_width_mm``: ``L = μ₀·h·ℓ/w`` (microstrip loop, ℓ = the horizontal
      run). This is the dominant, *placement*-sensitive term.
    * **Via to the plane** — partial inductance of each return via of length
      ``plane_depth_mm``, radius ``via_radius_mm``:
      ``L_via ≈ (μ₀·h/2π)·ln(2h/r)``. Small on a thin (≈0.2 mm to an inner
      plane) stackup; large on a 2-layer board whose return is the far copper —
      pass the board thickness as ``plane_depth_mm`` there.

    A proxy, not a field solve: it captures *how placement moves L_mount*, which
    is what a placement objective needs. Validate it against the PDN/EM oracle
    before letting it drive placement (the kickoff's non-negotiable)."""
    h = max(0.0, plane_depth_mm) * 1e-3
    w = max(1e-6, trace_width_mm) * 1e-3
    r = max(1e-6, via_radius_mm) * 1e-3
    horiz = max(0.0, pin_to_cap_mm + cap_to_via_mm) * 1e-3
    l_horiz = MU0_H_PER_M * h * horiz / w
    ln_arg = max(1.0, 2.0 * h / r)   # clamp so the via term is never negative
    l_via = max(0, n_return_vias) * (MU0_H_PER_M * h / (2.0 * math.pi)) * math.log(ln_arg)
    return l_horiz + l_via


# --- where the loop actually closes (SR-1144) ---------------------------------
#
# ``mounting_loop_inductance``'s ``plane_depth_mm`` is the single most leveraged
# number in the loop model: L scales ~linearly with it. Callers used to pass a
# hard-coded 0.2 mm — "the F.Cu → In1.Cu prepreg of a typical 4-layer" — which is
# wrong twice over. On a **2-layer** board the commutation loop closes through
# B.Cu at the full board thickness (~1.5 mm), understating L by ~8x. And even on
# a 4-layer board the first inner copper is only the return plane **if it
# actually carries a ground pour** — an unpoured In1.Cu pushes the return down to
# the next ground layer.
#
# ``resolve_return_plane`` derives the depth from the board instead: the emitted
# stackup gives the true dielectric + copper thicknesses, and the board's own
# zones say which layers carry ground. Every result carries a ``provenance``
# string naming what it was derived from, so a fallback can never masquerade as
# a measurement.

_NO_STACKUP_PLANE_DEPTH_MM = 0.2
"""Last-resort loop height (mm) when the board carries **no stackup at all**.

Not a physical claim about any particular board — it is the pre-SR-1144 constant,
kept only so a stackup-less board (a minimal spec-emitted fixture) still yields a
number instead of raising. Any :class:`ReturnPlane` built from it is stamped
``derived=False`` and says so in ``provenance``; callers that care must check.
"""


@dataclass(frozen=True)
class ReturnPlane:
    """Where a top-layer loop's return current closes, and how we know.

    ``depth_mm``   — copper-to-copper separation from the signal layer.
    ``layer``      — the return layer's name (``None`` when nothing was found).
    ``derived``    — True when read off the board's stackup, False for the
                     no-stackup fallback. A grader should surface this.
    ``ground_pour``— True when the chosen layer actually carries a ground pour;
                     False when we fell back to the nearest copper layer.
    ``provenance`` — one human-readable line naming the derivation.
    """
    depth_mm: float
    layer: str | None = None
    derived: bool = False
    ground_pour: bool = False
    provenance: str = ""


def resolve_return_plane(
    stackup,
    ground_pour_layers=(),
    *,
    signal_layer: str = "F.Cu",
) -> ReturnPlane:
    """Depth from ``signal_layer`` to the layer its return current closes through.

    ``stackup`` is the ordered copper+dielectric layer list from
    :func:`analysis.impedance.parse_stackup` (anything with ``.name``, ``.kind``
    and ``.thickness_mm`` will do). ``ground_pour_layers`` is the set of layer
    names carrying a ground pour on the board being graded — typically
    ``{layer for (net, layer) in zones if net is a ground net}``.

    Preference order, walking **down** from ``signal_layer``:

    1. the nearest copper layer below it that carries a ground pour — the real
       image plane for the loop (``ground_pour=True``);
    2. failing that, the nearest copper layer below it — a structural return
       (no pour found, so this is a bound, not a measurement);
    3. failing that (no stackup, or the signal layer is the bottom copper), the
       ``_NO_STACKUP_PLANE_DEPTH_MM`` fallback, stamped ``derived=False``.

    The signal layer's *own* coplanar ground pour is deliberately **not** a
    candidate: this depth is the height of the loop above its image plane, and a
    same-layer pour would read as zero height and zero inductance.

    Depth is the physical copper-to-copper separation — the intervening
    dielectrics **plus** any copper layers passed through on the way down.
    """
    layers = list(stackup or [])
    pours = {str(ly) for ly in (ground_pour_layers or ())}

    start = next((i for i, la in enumerate(layers)
                  if getattr(la, "kind", None) == "copper"
                  and getattr(la, "name", None) == signal_layer), None)
    if start is None:
        return ReturnPlane(
            depth_mm=_NO_STACKUP_PLANE_DEPTH_MM, layer=None, derived=False,
            provenance=(
                f"no {signal_layer} in the board stackup "
                f"({len(layers)} stackup layers) — assumed "
                f"{_NO_STACKUP_PLANE_DEPTH_MM} mm loop height"))

    # Walk down accumulating separation; record every copper layer below.
    below: list[tuple[str, float]] = []
    depth = 0.0
    for la in layers[start + 1:]:
        thick = float(getattr(la, "thickness_mm", 0.0) or 0.0)
        if getattr(la, "kind", None) == "copper":
            below.append((str(getattr(la, "name", "")), depth))
        depth += thick

    grounded = next(((nm, d) for nm, d in below if nm in pours), None)
    if grounded is not None:
        nm, d = grounded
        return ReturnPlane(
            depth_mm=d, layer=nm, derived=True, ground_pour=True,
            provenance=(f"{signal_layer}→{nm} = {d:.3f} mm from the board "
                        f"stackup; {nm} carries a ground pour"))

    if below:
        nm, d = below[0]
        return ReturnPlane(
            depth_mm=d, layer=nm, derived=True, ground_pour=False,
            provenance=(
                f"{signal_layer}→{nm} = {d:.3f} mm from the board stackup; "
                f"NO ground pour on any layer below {signal_layer} "
                f"({len(below)} copper layer(s) checked) — nearest copper "
                f"used as the structural return"))

    return ReturnPlane(
        depth_mm=_NO_STACKUP_PLANE_DEPTH_MM, layer=None, derived=False,
        provenance=(
            f"{signal_layer} is the bottom copper — no return layer below it; "
            f"assumed {_NO_STACKUP_PLANE_DEPTH_MM} mm loop height"))


def mounted_cap_esl(
    package: Optional[str],
    pin_to_cap_mm: float,
    cap_to_via_mm: float,
    **geom,
) -> float:
    """Effective ESL (H) = package body ESL + placement ``mounting_loop_inductance``.
    Convenience for building a placement-aware cap branch / ``cap_models`` esl."""
    _esr, esl_body, _pkg = default_cap_model(package)
    return esl_body + mounting_loop_inductance(pin_to_cap_mm, cap_to_via_mm, **geom)


# --- the solve --------------------------------------------------------------


def pdn_impedance_profile(branches: list[dict], f: np.ndarray) -> np.ndarray:
    """``|Z(f)|`` of every branch in parallel: ``Y = Σ 1/Zᵢ``, ``Z = 1/Y``.

    One array expression over the branches' series R-L-C (a VRM has no C), the
    same impedances as :func:`cap_impedance` / :func:`vrm_impedance`."""
    r, ind, inv_c = np.array([
        (b["r"], b["l"], 0.0) if b["kind"] == "vrm" else (b["esr"], b["esl"], 1.0 / b["c"])
        for b in branches], float).T[:, :, None]
    w = 2.0 * math.pi * f
    return np.abs(1.0 / np.sum(1.0 / (r + 1j * (w * ind - inv_c / w)), axis=0))


def analyze_pdn_impedance(
    *,
    caps: list[dict],
    v_ripple_v: float,
    i_transient_a: float,
    vrm: Optional[dict] = None,
    plane_cap_f: float = 0.0,
    f_start_hz: float = 1e4,
    f_stop_hz: float = 1e9,
    points_per_decade: int = 50,
    warnings: Optional[list[str]] = None,
    model_ceiling_hz: float | None = None,
    z_target_points: list | None = None,
) -> dict:
    """Compute |Z(f)| for an explicit branch set and grade it vs Z_target.

    ``caps`` is a list of ``{c, esr, esl, [ref], [package], [source]}``. ``vrm``
    is ``{r, l}`` or ``None`` (omit the VRM branch). ``plane_cap_f`` adds a
    near-ideal plane-capacitance branch. The pure engine behind
    :func:`analyze_ac_pdn`; testable against hand-computed RLC math.

    ``Z_target = v_ripple_v / i_transient_a`` (flat), unless ``z_target_points``
    (``[[freq_hz, ohm], ...]``, rising frequencies) gives a target that moves
    with frequency: straight lines on log-log axes, level outside the list. Then
    ``z_target_ohm`` is the list's lowest target and the verdict compares each
    frequency with its own.

    Returns the downsampled ``Z(f)`` curve, the global ``peak``, the
    anti-resonance peaks, the ``worst`` point against the target, and the
    within-target verdict + margin there. Every peak is refined (#285), so its
    height does not depend on ``points_per_decade``, and every reported peak is
    a point of the returned curve.

    ``model_ceiling_hz`` (#240) is the highest frequency the lumped model can
    grade — the plane pair's first cavity mode. Sweep points above it are
    ``out_of_model``: still swept and returned (``out_of_model`` is a per-point
    flag aligned with ``freq_hz``), but left out of ``peak``,
    ``within_target``, ``margin`` and ``anti_resonances`` (those above it go in
    ``anti_resonances_out_of_model``), and the result warns. ``None`` grades
    every point, as before.
    """
    warnings = list(warnings or [])
    ac_pdn_inputs.check_target(v_ripple_v, i_transient_a, z_target_points)
    ac_pdn_inputs.check_sweep(f_start_hz, f_stop_hz, points_per_decade)
    z_flat = v_ripple_v / i_transient_a if i_transient_a else float("inf")
    try:
        points = ac_pdn_sweep.target_points(z_target_points)
    except (TypeError, ValueError) as exc:
        return {"ok": False, "error": f"z_target_points: {exc}", "warnings": warnings}

    branches: list[dict] = []
    if vrm is not None:
        branches.append({"kind": "vrm", "r": vrm["r"], "l": vrm["l"]})
    for cap in caps:
        branches.append({"kind": "cap", "c": cap["c"],
                         "esr": cap["esr"], "esl": cap["esl"]})
    if plane_cap_f > 0:
        branches.append({"kind": "plane_cap", "c": plane_cap_f,
                         "esr": _PLANE_ESR_OHM, "esl": _PLANE_ESL_H})

    if not branches:
        return {"ok": False, "error": "no branches — need at least one cap, "
                "VRM, or plane capacitance", "warnings": warnings}

    grid = ac_pdn_sweep.sweep_grid(f_start_hz, f_stop_hz, points_per_decade)
    n_points = int(grid.size)
    ceiling = float("inf") if model_ceiling_hz is None else float(model_ceiling_hz)
    graded = ac_pdn_sweep.graded_sweep(
        branches, lambda f: pdn_impedance_profile(branches, f),
        lambda f: ac_pdn_sweep.target_curve(z_flat, points, f), grid, ceiling,
        [f for f, _z in points])
    n_oom = graded["n_oom"]
    if n_oom:
        warnings.append(
            f"{n_oom} of {n_points} sweep points (> {ceiling / 1e9:.3g} GHz) "
            f"are {OUT_OF_MODEL_WARNING}; they are excluded from the verdict")

    cap_report = []
    for cap in caps:
        cap_report.append({
            "ref": cap.get("ref"),
            "value_f": cap["c"],
            "package": cap.get("package"),
            "esr_ohm": cap["esr"],
            "esl_h": cap["esl"],
            "srf_hz": round(self_resonant_freq(cap["c"], cap["esl"]), 1),
            "source": cap.get("source", "default"),
            **{k: cap[k] for k in ("return_net", "load_sep_mm", "spreading_l_h")
               if k in cap},
        })

    return {
        "ok": True,
        "z_target_ohm": min(z for _f, z in points) if points else z_flat,
        "z_target_points": [list(p) for p in points] or None,
        "v_ripple_v": v_ripple_v,
        "i_transient_a": i_transient_a,
        "f_start_hz": f_start_hz,
        "f_stop_hz": f_stop_hz,
        "points": n_points,
        "peak": graded["peak"],
        "worst": graded["worst"],
        "within_target": graded["within_target"],
        "margin": graded["margin"],
        "anti_resonances": graded["anti"],
        "anti_resonances_out_of_model": graded["anti_oom"],
        "model_ceiling_hz": None if model_ceiling_hz is None else ceiling,
        "out_of_model_points": n_oom,
        **graded["curve"],
        "branches": {
            "caps": cap_report,
            "vrm": vrm,
            "plane_cap_f": plane_cap_f if plane_cap_f > 0 else None,
        },
        "warnings": warnings,
    }


# --- board / spec discovery -------------------------------------------------


_PACKAGE_RE = re.compile(r"(0201|0402|0603|0805|1206|1210|1812|2010|2512)")


def parse_capacitance(value: str) -> Optional[float]:
    """Parse a capacitor value string to farads. Handles ``100nF``, ``4.7uF``,
    ``0.1uF``, ``22pF``, RKM ``4u7``/``100n``. Returns ``None`` if unparseable.

    Read by the repo's one value parser (``component_values.parse``, SR-2615),
    so ``m`` is milli and ``M`` is mega — and a capacitance written with a
    kilo-or-larger prefix (``1M``, ``2M2``) or a non-farad unit is ``None``
    rather than a number: this used to lower-case first and return 1 mF for
    ``1M``."""
    from silkrein.core.component_values import parse
    got = parse(str(value)) if value is not None else None
    if got is None or got.unit not in ("", "f") or got.prefix in ("k", "Meg", "G", "T"):
        return None
    return got.value


def package_from_footprint(footprint: str) -> Optional[str]:
    """Extract the package size code (``0402`` …) from a footprint lib name."""
    if not footprint:
        return None
    m = _PACKAGE_RE.search(footprint)
    return m.group(1) if m else None


def _footprint_value_and_lib(fp: list) -> tuple[Optional[str], Optional[str], str]:
    """(reference, value, footprint_lib_name) for a ``(footprint …)`` block."""
    ref = value = None
    for prop in sexpr.find_all(fp, "property"):
        if len(prop) >= 3:
            if str(prop[1]) == "Reference":
                ref = str(prop[2])
            elif str(prop[1]) == "Value":
                value = str(prop[2])
    lib = str(fp[1]) if len(fp) > 1 else ""
    return ref, value, lib


def _resolve_net_id(name_to_id: dict[str, int], net: str) -> Optional[int]:
    if net in name_to_id:
        return name_to_id[net]
    for alt in (f"/{net}", net.lstrip("/")):
        if alt in name_to_id:
            return name_to_id[alt]
    return None


def _discover_decoupling_caps(
    pcb_path: Path | str, rail_net_id: int, return_net_ids: set[int],
) -> tuple[list[dict], list[str]]:
    """Find C* parts with one pad on the rail and one on a return net.

    Returns ``([{ref, value_f, package, footprint, return_net}], warnings)``.
    """
    doc = sexpr.load(pcb_path)
    # The SAME tables ``_parse_pcb`` hands the caller its rail / return ids
    # from, so a name-only pad ``(net "+3V3")`` (KiCad 10's save — no net
    # table) resolves to the id the caller is asking about. Reading the
    # declared table alone found zero caps on every such board (SR-1931).
    net_names, name_to_id = _net_tables(doc)

    caps: list[dict] = []
    warnings: list[str] = []
    for fp in sexpr.find_all(doc, "footprint"):
        ref, value, lib = _footprint_value_and_lib(fp)
        if not ref or not ref.upper().startswith("C"):
            continue
        pad_nets: set[int] = set()
        for pad in fp:
            if not isinstance(pad, list) or sexpr.tag_of(pad) != "pad":
                continue
            nid = _extract_net_id(pad, name_to_id)
            if nid is not None:
                pad_nets.add(nid)
        if rail_net_id not in pad_nets or not (pad_nets & return_net_ids):
            continue
        c = parse_capacitance(value)
        if c is None:
            warnings.append(f"cap {ref}: unparseable value {value!r} — skipped")
            continue
        caps.append({
            "ref": ref, "value_f": c,
            "package": package_from_footprint(lib), "footprint": lib,
            "return_net": net_names[min(pad_nets & return_net_ids)],
        })
    return caps, warnings


def _polygon_area_mm2(pts: list[tuple[float, float]]) -> float:
    """Shoelace area (mm²) of a closed polygon."""
    n = len(pts)
    if n < 3:
        return 0.0
    area = 0.0
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        area += x1 * y2 - x2 * y1
    return abs(area) / 2.0


def _rail_plane_area_mm2(rail_zones) -> float:
    """Copper area (mm²) of the rail's pours: each on its fullest layer, filled
    copper where the file has it, its outline otherwise (#238)."""
    return sum(max((sum(_polygon_area_mm2(p) for p in zone_copper_polygons(z, layer)[0])
                    for layer in z.layers), default=0.0)
               for z in rail_zones)


def _plane_pair_report(pairs) -> list[dict]:
    """The result's ``plane_pairs`` rows, largest capacitance first (#273)."""
    return [{"layers": [p.rail_layer, p.return_layer],
             "overlap_mm2": round(p.overlap_mm2, 4), "gap_mm": round(p.gap_mm, 6),
             "eps_r": round(p.eps_r, 4),
             "capacitance_f": plane_capacitance(p.overlap_mm2, p.eps_r, p.gap_mm)}
            for p in pairs]


def _plane_fields(pcb: dict, rail_id: int, board_geo: dict, include: bool,
                  warnings: list[str]) -> tuple[float, dict]:
    """``(plane capacitance F, result keys)``: every rail / return layer pair in
    parallel (#273), with a warning where a poured rail has none or an upper
    bound."""
    rail_zones = [z for z in pcb.get("zones", []) if z.net_id == rail_id]
    if not include:
        rail_zones = []
    pairs = _plane_pair_report(board_geo["pairs"]) if rail_zones else []
    basis = board_geo["pair_basis"] if rail_zones else None
    if rail_zones:
        warnings.extend(board_geo["pair_warnings"])
        if not pairs:
            warnings.append(
                "include_plane_cap: no return-net pour faces the rail's pour across "
                "a known dielectric — plane capacitance omitted")
        elif basis != "filled":
            warnings.append(
                "include_plane_cap: a rail or return pour has no filled copper in "
                "the file — its outline area was used, an upper bound on the plane "
                "capacitance; refill the zones")
    return sum(p["capacitance_f"] for p in pairs), {
        "plane_area_mm2": _rail_plane_area_mm2(rail_zones),    # the rail's own copper
        "plane_overlap_mm2": round(sum(p["overlap_mm2"] for p in pairs), 4),
        "plane_pairs": pairs,
        "plane_copper_basis": basis,        # "filled" | "outline" | "mixed" (#238)
    }


def rail_plane_cavity(rail_zones, gap: tuple[float, float] | None) -> dict | None:
    """The rail's plane-pair cavity: extent, εr and first modes (#240).

    ``rail_zones`` are the rail's pours (anything with an ``outline`` of
    ``(x, y)`` mm points); ``gap`` is ``(thickness_mm, eps_r)`` of the plane
    pair's dielectric. The cavity extent is the **bounding box of every rail
    pour outline** — exact for one rectangular pour, an approximation otherwise
    (``approximate: True`` with the reason). The box is never smaller than the
    copper, so its ``f10`` is never above the true one: the ceiling errs
    toward grading fewer points. ``lx_mm`` is the longer side, so ``f10_hz`` is
    the first (lowest) mode and ``f01_hz`` the second. ``None`` with no pour or
    no plane-pair dielectric — a plane-less rail has no cavity to bound it.
    """
    pts = [p for z in rail_zones for p in (z.outline or ())]
    if gap is None or len(pts) < 3:
        return None
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    wx, wy = max(xs) - min(xs), max(ys) - min(ys)
    if wx <= 0 or wy <= 0:
        return None
    lx, ly = max(wx, wy), min(wx, wy)
    eps_r = float(gap[1])
    f10, f01 = plane_cavity_modes(lx, ly, eps_r)
    reasons = []
    if len(rail_zones) > 1:
        reasons.append(f"{len(rail_zones)} rail pours bounded by one box")
    fill = sum(_polygon_area_mm2(z.outline) for z in rail_zones) / (wx * wy)
    if fill < 0.98:
        reasons.append(f"pour outline fills {fill:.0%} of its bounding box")
    return {
        "f10_hz": round(f10, 1), "f01_hz": round(f01, 1),
        "lx_mm": round(lx, 3), "ly_mm": round(ly, 3),
        "long_axis": "x" if wx >= wy else "y",
        "eps_r": eps_r, "gap_mm": float(gap[0]),
        "extent_source": "pour_outline_bbox",
        "approximate": bool(reasons), "approximation": "; ".join(reasons) or None,
    }


def _cavity_fields(cavity: dict | None) -> dict:
    """The result keys :func:`analyze_ac_pdn` reports the cavity under (#240)."""
    return {"plane_cavity": cavity,
            "plane_cavity_f10_hz": cavity["f10_hz"] if cavity else None,
            "plane_cavity_f01_hz": cavity["f01_hz"] if cavity else None}


def _board_loop_geometry(pcb_path, pcb: dict, return_ids: set,
                         rail_id: int | None = None) -> dict:
    """The stackup facts the AC PDN solve reads off the board (SR-2554).

    One accessor for the plane pairs and the cap mounting-loop height: the
    board's stackup, or the emitter's default stack marked assumed. ``gap`` is
    the ``(thickness_mm, eps_r)`` of the rail's **main** plane pair, the one
    with the most capacitance (#273); the cavity and the spreading inductance
    use it. It was the thinnest dielectric anywhere in the stack. The loop
    height is :func:`resolve_return_plane` from F.Cu over the return net's own
    pours — it used to be ``mounting_loop_inductance``'s 0.2 mm default even on
    a board whose stackup said otherwise.
    """
    stack = safe_resolve_board_stackup(pcb_path)
    pours = {ly for z in pcb.get("zones", []) if z.net_id in return_ids
             for ly in z.layers}
    plane = resolve_return_plane(list(stack.layers), pours)
    notes: list[str] = []
    pairs, basis = find_plane_pairs(pcb.get("zones", []), rail_id, return_ids,
                                    stack.layers, notes)
    gap = (pairs[0].gap_mm, pairs[0].eps_r) if pairs else None
    # #240: the rail's plane-pair cavity bounds the band the lumped model grades.
    cavity = rail_plane_cavity(
        [z for z in pcb.get("zones", []) if z.net_id == rail_id], gap)
    return {"stack": stack, "gap": gap, "return_plane": plane, "cavity": cavity,
            "pairs": pairs, "pair_basis": basis, "pair_warnings": notes}


# --- plane spreading inductance to the load (#242) ---------------------------
#
# Every cap used to sit at one node, so a 100 nF cap 40 mm from the IC and the
# same cap 2 mm away gave the same |Z(f)| apart from their mounting loops. The
# current from a cap to the load spreads through the plane pair between them;
# for two vertical vias (radii r_a, r_b) a distance s apart in a plane pair of
# separation d that path has the inductance
#
#     L = (μ0·d / 2π) · ln(s² / (r_a·r_b))  =  (μ0·d / π) · ln(s / r)   (r_a = r_b)
#
# — the via-to-via loop, each via contributing (μ0·d/2π)·ln(s/r). openEMS on the
# SR-91 bare plane pair agrees within the band recorded in LIMITATIONS.md.

_DEFAULT_SPREAD_VIA_RADIUS_MM = 0.15
"""Via radius (mm) the spreading term assumes at a cap and at the load when
``cap_geometry`` gives none — the same 0.3 mm drill ``mounting_loop_inductance``
assumes."""


def plane_spreading_inductance(
    sep_mm: float,
    gap_mm: float,
    *,
    via_radius_mm: float = _DEFAULT_SPREAD_VIA_RADIUS_MM,
    load_via_radius_mm: float | None = None,
) -> float:
    """Plane-pair spreading inductance (H) between a cap's via and the load's.

    ``L = (μ0·d/2π)·ln(s²/(r_cap·r_load))`` for vias ``sep_mm`` apart in a pair
    of separation ``gap_mm`` — the infinite-plane, below-f10 closed form. The
    log is clamped at 0 (two vias closer than their radii share one node).
    Far from an edge it is what a plane-pair two-port measures; near an open
    edge the real figure is higher (the edge confines the spreading)."""
    r_a = max(1e-6, via_radius_mm)
    r_b = max(1e-6, via_radius_mm if load_via_radius_mm is None else load_via_radius_mm)
    if sep_mm <= 0 or gap_mm <= 0:
        return 0.0
    ln_arg = max(1.0, (sep_mm * sep_mm) / (r_a * r_b))
    return MU0_H_PER_M * (gap_mm * 1e-3) / (2.0 * math.pi) * math.log(ln_arg)


def _rail_pad_points(pcb: dict, ref: str, rail_id: int) -> list[tuple[float, float]]:
    """World positions (mm) of ``ref``'s pads on the rail net."""
    return [p.world_at for (r, _n), p in pcb.get("pads", {}).items()
            if r == ref and p.net_id == rail_id]


def _load_points(pcb: dict, rail_id: int, load_ref: str | None,
                 load_at_mm, warnings: list[str]) -> tuple[list, str] | None:
    """The load's rail-pin positions and how they were found, or ``None``."""
    if load_at_mm is not None:
        return [(float(load_at_mm[0]), float(load_at_mm[1]))], "load_at_mm"
    pts = _rail_pad_points(pcb, load_ref, rail_id)
    if pts:
        return pts, f"{load_ref}: {len(pts)} pad(s) on the rail"
    warnings.append(f"load_ref {load_ref!r}: no pad on the rail — plane "
                    f"spreading inductance not added")
    return None


def _apply_load_spreading(pcb: dict, rail_id: int, board_geo: dict, caps: list[dict],
                          cap_geometry: dict, load_ref: str | None, load_at_mm,
                          warnings: list[str]) -> dict | None:
    """Add each cap's plane spreading inductance to the load into its ESL (#242).

    The load is ``load_at_mm`` or ``load_ref``'s pads on the rail; a cap's
    separation is from its own rail pad to the **nearest** load rail pad (a
    pad stands in for its via). The pair's separation is the main plane pair's
    gap (``board_geo["gap"]``); a rail with no plane cavity gets no term and a
    warning — its current runs in traces, which this does not model. Each cap
    gains ``load_sep_mm`` and ``spreading_l_h``. Returns the ``load`` report,
    or ``None`` when no load was named."""
    if load_ref is None and load_at_mm is None:
        return None
    cavity = board_geo.get("cavity")
    if cavity is None:
        warnings.append("load given but the rail has no plane pair (no pour facing "
                        "a return pour) — plane spreading inductance not added")
        return {"ref": load_ref, "applied": False, "reason": "no plane pair"}
    found = _load_points(pcb, rail_id, load_ref, load_at_mm, warnings)
    if found is None:
        return {"ref": load_ref, "applied": False, "reason": "load has no rail pad"}
    pts, source = found
    gap_mm = cavity["gap_mm"]
    for cap in caps:
        own = _rail_pad_points(pcb, cap["ref"], rail_id)
        if not own:
            continue
        sep = min(math.dist(a, b) for a in own for b in pts)
        r_via = (cap_geometry.get(cap["ref"]) or {}).get(
            "via_radius_mm", _DEFAULT_SPREAD_VIA_RADIUS_MM)
        l_sp = plane_spreading_inductance(sep, gap_mm, via_radius_mm=r_via)
        cap["esl"] += l_sp
        cap["load_sep_mm"] = round(sep, 3)
        cap["spreading_l_h"] = l_sp
    return {"ref": load_ref, "at_mm": [list(p) for p in pts], "source": source,
            "applied": True, "gap_mm": gap_mm,
            "via_radius_mm": _DEFAULT_SPREAD_VIA_RADIUS_MM,
            "model": "(mu0*d/2pi)*ln(s^2/(r_cap*r_load)), infinite plane, below f10"}


def _cap_branches(discovered: list[dict], cap_models: dict, cap_geometry: dict,
                  board_geo: dict, warnings: list[str]) -> list[dict]:
    """The R-L-C branch of every discovered cap: per-package defaults, the
    caller's ``cap_models`` override, and the Phase 16 B1 mounting loop."""
    caps: list[dict] = []
    for d in discovered:
        override = cap_models.get(d["ref"], {})
        esr_d, esl_d, pkg_used = default_cap_model(d["package"])
        if d["package"] is None:
            warnings.append(
                f"cap {d['ref']}: package unknown from footprint "
                f"{d['footprint']!r} — assumed {pkg_used}")
        # Phase 16 B1: fold placement mounting-loop inductance into ESL (unless
        # the caller pinned esl via cap_models). esl = body ESL + L_mount(geom).
        esl_val = override.get("esl")
        source = "override" if override else "default"
        if esl_val is None:
            esl_val = esl_d
            geom = cap_geometry.get(d["ref"]) or {}
            # A geometry with only a via radius is for the spreading term.
            if "pin_to_cap_mm" in geom:
                loop_kw = {k: geom[k] for k in (
                    "plane_depth_mm", "trace_width_mm", "via_radius_mm",
                    "n_return_vias") if k in geom}
                loop_kw.setdefault("plane_depth_mm",
                                   board_geo["return_plane"].depth_mm)
                l_mount = mounting_loop_inductance(
                    geom["pin_to_cap_mm"], geom["cap_to_via_mm"], **loop_kw)
                esl_val = esl_d + l_mount
                source = "mounted"
        caps.append({
            "ref": d["ref"],
            "c": override.get("c", d["value_f"]),
            "esr": override.get("esr", esr_d),
            "esl": esl_val,
            "package": d["package"] or pkg_used,
            "source": source,
            "return_net": d["return_net"],
        })
    return caps


_CAP_GEOMETRY_KEYS = frozenset({
    "pin_to_cap_mm", "cap_to_via_mm", "plane_depth_mm", "trace_width_mm",
    "via_radius_mm", "n_return_vias"})


def _cap_geometry_error(cap_geometry: dict) -> str | None:
    """What is wrong with a caller's ``cap_geometry``, or ``None``."""
    for ref, geom in cap_geometry.items():
        if not isinstance(geom, dict):
            return f"cap_geometry[{ref!r}] must be an object"
        unknown = sorted(set(geom) - _CAP_GEOMETRY_KEYS)
        if unknown:
            return (f"cap_geometry[{ref!r}]: unknown {unknown}; "
                    f"known: {sorted(_CAP_GEOMETRY_KEYS)}")
        if ("pin_to_cap_mm" in geom) != ("cap_to_via_mm" in geom):
            return (f"cap_geometry[{ref!r}] needs both pin_to_cap_mm and "
                    "cap_to_via_mm for the mounting loop")
    return None


def _return_net_ids(name_to_id: dict[str, int], rail_id: int, return_net: str | None,
                    return_nets: list[str] | None,
                    warnings: list[str]) -> dict[str, int]:
    """``{name: id}`` of the rail's return nets (#285).

    The named nets when the caller gives any; otherwise every net the power
    tree's own name rule (:func:`classify_net`) calls ground."""
    asked = [n for n in (return_net, *(return_nets or ())) if n]
    if not asked:
        found = {n: i for n, i in sorted(name_to_id.items())
                 if i != rail_id and classify_net(n) == "ground"}
        if len(found) > 1:
            warnings.append(
                f"return nets {', '.join(found)} (every ground-named net) are taken "
                "as one node — pass return_nets to choose")
        return found
    id_to_name = {i: n for n, i in name_to_id.items()}
    found = {}
    for name in asked:
        nid = _resolve_net_id(name_to_id, name)
        if nid is None:
            warnings.append(f"return net {name!r} not found in pcb — ignored")
        elif nid != rail_id:
            found[id_to_name[nid]] = nid
    return found


def analyze_ac_pdn(
    pcb_path: Path | str,
    rail: str,
    *,
    v_ripple_v: float,
    i_transient_a: float,
    return_net: str | None = None,
    cap_models: Optional[dict[str, dict]] = None,
    cap_geometry: Optional[dict[str, dict]] = None,
    vrm: Optional[dict] = None,
    include_plane_cap: bool = True,
    f_start_hz: float = 1e4,
    f_stop_hz: float = 1e9,
    points_per_decade: int = 50,
    load_ref: str | None = None,
    load_at_mm: tuple[float, float] | None = None,
    return_nets: list[str] | None = None,
    z_target_points: list | None = None,
) -> dict:
    """AC PDN impedance profile for one power rail on a routed board.

    Discovers the rail's decoupling caps from the PCB (a ``C*`` part with a pad
    on ``rail`` and a pad on a return net), models each as a series R-L-C
    using per-package ESR/ESL defaults — overridable per ref via
    ``cap_models={ref: {esr, esl, c}}`` — adds the plane capacitance and a VRM
    branch (``{r, l}``), and sweeps ``|Z(f)|`` against ``Z_target = v_ripple_v /
    i_transient_a``, or against ``z_target_points`` (see
    :func:`analyze_pdn_impedance`).

    **Return nets (#285).** ``return_net`` and / or ``return_nets`` name them.
    With neither, every net the power tree calls ground counts (``GND``,
    ``AGND``, ``PGND`` …), all as one node; the result lists ``return_nets``,
    each cap names its own, and more than one adds a warning.

    **Plane capacitance (#273).** Each rail pour is paired with the return
    copper it faces on the layers above and below: ``C = ε·A/d`` with ``A`` the
    overlap of the two fills and ``d`` / ``ε`` that layer pair's dielectric.
    The pairs add in parallel and are listed in ``plane_pairs``. A rail pour
    that faces no return pour has no plane capacitance and no cavity, and the
    result warns.

    **VRM (#285).** Without ``vrm`` the branch is 2 mΩ + 2 nH whatever the
    regulator; ``vrm_model`` then reads ``"default"`` (else ``"caller"``) and
    the result warns. No part data carries a regulator's output impedance.

    Returns the :func:`analyze_pdn_impedance` report plus the discovered cap
    list, or a structured ``{ok: False, error}`` (rail not found, no caps).

    ``cap_geometry`` (Phase 16 B1) maps a cap ref → ``{pin_to_cap_mm,
    cap_to_via_mm, [plane_depth_mm, trace_width_mm, via_radius_mm,
    n_return_vias]}`` — an omitted ``plane_depth_mm`` is the board's F.Cu →
    return-plane depth (SR-2554, ``return_plane`` on the result); each such
    cap's ESL gains its placement
    :func:`mounting_loop_inductance` on top of the package body ESL, so the
    profile reflects *where the cap sits*, not just its package. ``None`` ⇒ the
    historical package-only ESL (byte-identical). An explicit ``cap_models``
    ``esl`` override still wins (the caller pinned it exactly).

    **Validity band (#240).** A rail with a pour facing a return pour gets
    ``plane_cavity`` (:func:`rail_plane_cavity`) and
    ``plane_cavity_f10_hz`` / ``plane_cavity_f01_hz``; sweep points above f10
    are ``out_of_model`` and left out of the verdict (see
    :func:`analyze_pdn_impedance`). This holds with ``include_plane_cap=False``
    too: dropping the branch does not remove the cavity from the board. A rail
    with no plane pair has ``plane_cavity: None`` and is graded across the whole
    sweep.

    **Distance to the load (#242).** ``load_ref`` (the load's reference — its
    pads on the rail are the load) or ``load_at_mm`` (one ``(x, y)``) adds to
    every cap's ESL the plane spreading inductance between the cap and the
    load, :func:`plane_spreading_inductance` over the main pair's gap, so moving
    a cap away from the load raises its branch inductance and shows in
    ``|Z(f)|``. Each cap reports ``load_sep_mm`` and ``spreading_l_h`` (already
    inside ``esl_h``), and the result carries ``load``. Unset ⇒ no term, the
    result is as before. A rail with no plane pair gets no term and a warning.
    """
    cap_models = cap_models or {}
    cap_geometry = cap_geometry or {}
    ac_pdn_inputs.check_target(v_ripple_v, i_transient_a, z_target_points)
    ac_pdn_inputs.check_sweep(f_start_hz, f_stop_hz, points_per_decade)
    ac_pdn_inputs.check_models(cap_models, vrm)
    pcb = _parse_pcb(pcb_path)
    net_names = pcb["net_names"]
    name_to_id = {name: nid for nid, name in net_names.items()}

    rail_id = _resolve_net_id(name_to_id, rail)
    if rail_id is None:
        return {"ok": False, "rail": rail,
                "error": f"rail {rail!r} not found in pcb "
                         f"(available: {sorted(name_to_id)[:10]}…)"}
    geometry_error = _cap_geometry_error(cap_geometry)
    if geometry_error:
        return {"ok": False, "rail": rail, "error": geometry_error}
    net_warnings: list[str] = []
    returns = _return_net_ids(name_to_id, rail_id, return_net, return_nets, net_warnings)
    if not returns:
        asked = [n for n in (return_net, *(return_nets or ())) if n]
        return {"ok": False, "rail": rail,
                "error": f"return net {', '.join(map(repr, asked))} not found in pcb"
                         if asked else
                         "no ground-named net in pcb — pass return_nets"}
    return_ids = set(returns.values())

    discovered, warnings = _discover_decoupling_caps(pcb_path, rail_id, return_ids)
    warnings = net_warnings + warnings
    found_refs = {d["ref"] for d in discovered}
    for what, given in (("cap_geometry", cap_geometry), ("cap_models", cap_models)):
        if stray := sorted(set(given) - found_refs):
            warnings.append(f"{what} for {', '.join(stray)}: not a decoupling cap of "
                            "this rail — ignored")
    try:
        rail_v = rail_voltage(pcb_path, rail, None, name_to_id)[0]
    except KiCadFileError as exc:       # #1046: only the ripple's size is judged by it
        rail_v = None
        warnings.append(f"the rail's voltage is not known: {exc}")
    warnings += ac_pdn_inputs.unusual(rail_v, v_ripple_v, f_stop_hz, z_target_points)
    board_geo = _board_loop_geometry(pcb_path, pcb, return_ids, rail_id)
    warnings.extend(board_geo["stack"].warnings)

    caps = _cap_branches(discovered, cap_models, cap_geometry, board_geo, warnings)
    load = _apply_load_spreading(pcb, rail_id, board_geo, caps, cap_geometry,
                                 load_ref, load_at_mm, warnings)

    plane_cap_f, plane = _plane_fields(pcb, rail_id, board_geo, include_plane_cap,
                                       warnings)

    if not caps and plane_cap_f <= 0:
        return {"ok": False, "rail": rail,
                "error": f"no decoupling caps found on {rail!r}↔{'/'.join(returns)} "
                         f"and no plane capacitance — nothing to analyze",
                "warnings": warnings}

    vrm_model = "default" if vrm is None else "caller"
    if vrm is None:
        vrm = {"r": _DEFAULT_VRM_R_OHM, "l": _DEFAULT_VRM_L_H}
        warnings.append(
            f"no vrm given — the regulator is a generic {_DEFAULT_VRM_R_OHM * 1e3:g} mΩ "
            f"+ {_DEFAULT_VRM_L_H * 1e9:g} nH, not this board's part; pass vrm={{r, l}}")

    result = analyze_pdn_impedance(
        caps=caps,
        v_ripple_v=v_ripple_v,
        i_transient_a=i_transient_a,
        vrm=vrm,
        plane_cap_f=plane_cap_f,
        f_start_hz=f_start_hz,
        f_stop_hz=f_stop_hz,
        points_per_decade=points_per_decade,
        warnings=warnings,
        model_ceiling_hz=(board_geo["cavity"] or {}).get("f10_hz"),
        z_target_points=z_target_points,
    )
    if not result["ok"]:
        return {**result, "rail": rail}
    result["rail"] = rail
    result["return_net"] = return_net or "/".join(returns)
    result["return_nets"] = list(returns)
    result["vrm_model"] = vrm_model
    result["cap_count"] = len(caps)
    result.update(plane, **board_geo["stack"].provenance(), **_cavity_fields(board_geo["cavity"]),
                  load=load)
    result["return_plane"] = {"depth_mm": board_geo["return_plane"].depth_mm,
                              "layer": board_geo["return_plane"].layer,
                              "provenance": board_geo["return_plane"].provenance}
    return result
