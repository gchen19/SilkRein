"""What every entry point reads off the board and the backend: constants, dielectric / stripline
gaps, net ids, microstrip extraction, copper thickness, the dielectric model, the analytic loss,
and the shared backend / FDTD scaffolding.

Split out of :mod:`run` (SR-1832); re-exported there.
"""
from __future__ import annotations

import math
from typing import Optional

from silkroute.analysis.analysis.pdn import _parse_pcb
from silkroute.core.analysis.board_stackup import safe_resolve_board_stackup

from .backend import OpenEMSBackend
from .conductor_loss import NP_TO_DB, wheeler_alpha_c_np
from .debye import (
    DIELECTRIC_MODELS,
    DebyeParams,
    debye_params_from_dk_df,
    djordjevic_sarkar_params,
    resolve_df_band,
)

# Physical constants (avoid importing openEMS at module level) — Phase 7c D1.
_EPS0 = 8.854187817620389e-12   # F/m
_C0 = 299792458.0               # m/s — matches openEMS.physical_constants.C0
_COPPER_SIGMA = 5.8e7           # S/m — standard IACS copper
_FR4_TAN_DELTA = 0.02           # typical FR4 loss tangent at 1 GHz
_NEED_HEIGHT = "_analytic_alpha: conductor loss needs the dielectric height h_m"


def _dielectric_gap(pcb_path, signal_layer: str | None = None) -> tuple[float, float]:
    """(εr, thickness_mm) of the signal→plane dielectric (the microstrip gap).

    With ``signal_layer`` (SR-2886) it is the dielectric between that outer layer
    and its adjacent copper, as :func:`~kicad_mcp.analysis.impedance.layer_geometry`
    picks it — the same height ``analyze_impedance`` uses, so the two tools
    agree on an asymmetric stack. Without one (or when the layer is not an
    outer microstrip layer of the stackup) it is the thinnest inter-layer
    dielectric anywhere, the historical rule.

    A board with no stackup reads the emitter's default stack through the
    board-stackup accessor (SR-2554) — 1.53 mm FR4 εr 4.5 on a 2-layer board —
    where it used to guess 0.2 mm / εr 4.4, a substrate no other tool assumed.
    :func:`_stackup_source` says which one a result was computed on."""
    layers = list(safe_resolve_board_stackup(pcb_path).layers)
    geo = _outer_layer_geometry(layers, signal_layer)
    if geo is not None:
        return geo["eps_r"], geo["height_mm"]
    diels = [(ly.eps_r, ly.thickness_mm) for ly in layers
             if ly.kind == "dielectric" and ly.eps_r and ly.thickness_mm > 0]
    if diels:
        return min(diels, key=lambda d: d[1])
    return 4.5, 1.53     # unreadable board: the default 2-layer core


def _outer_layer_geometry(layers: list, signal_layer: str | None) -> dict | None:
    """``layer_geometry`` for an outer (microstrip) ``signal_layer``, else None."""
    if not signal_layer:
        return None
    from silkroute.analysis.analysis.impedance import layer_geometry
    geo = layer_geometry(layers, signal_layer)
    return geo if geo is not None and geo["kind"] == "microstrip" else None


def _stackup_source(pcb_path) -> str:
    """``"board"`` or ``"assumed_default"`` — what :func:`_dielectric_gap` read."""
    return safe_resolve_board_stackup(pcb_path).source


def _stripline_gap(pcb_path, signal_layer: str):
    """(εr, b_mm, z_strip_mm) when ``signal_layer`` is a BURIED strip, else None.

    Issue SR-609. A layer is stripline when the stackup has copper both above and
    below it; ``b`` is then the plane-to-plane separation — the sum of every
    dielectric between the nearest copper above and the nearest copper below —
    and ``z_strip_mm`` is the strip's height above the lower plane.

    This exists because :func:`_dielectric_gap` returns the *thinnest*
    dielectric, which on a symmetric stripline board is **b/2**. Silently
    handing that to a model expecting the plane separation halves s/b, i.e. a
    2× error in the independent variable of the whole calibration. Detection is
    from the stackup rather than a caller flag so the mistake is unavailable.

    εr is thickness-weighted across the two halves (equal for a symmetric
    board). Returns None for an edge layer, a missing stackup, or a signal
    layer with no dielectric on one side.
    """
    layers = [ly for ly in safe_resolve_board_stackup(pcb_path).layers
              if ly.kind in ("copper", "dielectric")]
    idx = next((i for i, ly in enumerate(layers)
                if ly.kind == "copper" and ly.name == signal_layer), None)
    if idx is None:
        return None
    above = [i for i in range(idx) if layers[i].kind == "copper"]
    below = [i for i in range(idx + 1, len(layers)) if layers[i].kind == "copper"]
    if not above or not below:
        return None                      # outer layer ⇒ microstrip
    hi, lo = above[-1], below[0]         # nearest plane each way

    upper = [ly for ly in layers[hi + 1:idx] if ly.kind == "dielectric"]
    lower = [ly for ly in layers[idx + 1:lo] if ly.kind == "dielectric"]
    if not upper or not lower:
        return None                      # adjacent copper with no dielectric
    t_up = sum(ly.thickness_mm for ly in upper)
    t_lo = sum(ly.thickness_mm for ly in lower)
    if t_up <= 0.0 or t_lo <= 0.0:
        return None
    weighted = [(ly.eps_r, ly.thickness_mm) for ly in upper + lower if ly.eps_r]
    eps_r = (sum(e * t for e, t in weighted) / sum(t for _, t in weighted)
             if weighted else 4.4)
    return eps_r, t_up + t_lo, t_lo


def _resolve_net_id(net_names: dict, net: str):
    """Net name → id, tolerating KiCad's leading-slash hierarchical prefix.
    Returns ``None`` if unresolvable."""
    name_to_id = {n: i for i, n in net_names.items()}
    if net in name_to_id:
        return name_to_id[net]
    for alt in (f"/{net}", net.lstrip("/")):
        if alt in name_to_id:
            return name_to_id[alt]
    return None


def _dominant_layer(segs) -> str:
    """The copper layer carrying most of a net's routed length."""
    by_layer: dict[str, float] = {}
    for t in segs:
        length = math.hypot(t.end[0] - t.start[0], t.end[1] - t.start[1])
        by_layer[t.layer] = by_layer.get(t.layer, 0.0) + length
    return max(by_layer, key=by_layer.get)


def _extract_microstrip(pcb_path, signal_net: str):
    """Pull the microstrip geometry from the board: trace span/width/axis,
    dielectric height + εr, and the substrate extent. Returns a dict or raises
    ValueError if the board isn't a recognizable single straight microstrip."""
    pcb = _parse_pcb(pcb_path)
    net_names = pcb["net_names"]
    sig_id = _resolve_net_id(net_names, signal_net)
    if sig_id is None:
        raise ValueError(f"signal net {signal_net!r} not found in board")

    segs = [t for t in pcb["tracks"] if t.net_id == sig_id and t.width_mm > 0]
    if not segs:
        raise ValueError(f"no routed trace on {signal_net!r}")
    width = segs[0].width_mm
    xs = [c for s in segs for c in (s.start[0], s.end[0])]
    ys = [c for s in segs for c in (s.start[1], s.end[1])]
    span_x, span_y = max(xs) - min(xs), max(ys) - min(ys)
    if span_x >= span_y:
        axis, x0, x1, t_center = "x", min(xs), max(xs), (min(ys) + max(ys)) / 2.0
    else:
        raise ValueError("only x-propagating traces handled in V1; rotate the board")

    signal_layer = _dominant_layer(segs)
    eps_r, h = _dielectric_gap(pcb_path, signal_layer)

    # Substrate extent: the union bbox of pours + tracks (the board copper).
    bxs, bys = list(xs), list(ys)
    for z in pcb["zones"]:
        for px, py in z.outline:
            bxs.append(px); bys.append(py)
    return {
        "axis": axis, "x0": x0, "x1": x1, "y_center": t_center,
        "width_mm": width, "eps_r": eps_r, "h_mm": h,
        "signal_layer": signal_layer,
        "stackup_source": _stackup_source(pcb_path),
        "sub_xmin": min(bxs), "sub_xmax": max(bxs),
        "sub_ymin": min(bys), "sub_ymax": max(bys),
    }


def _copper_thickness_mm(pcb_path, signal_layer: str | None = None) -> float:
    """Copper thickness (mm) of ``signal_layer`` (SR-2886; default: the top
    copper) from the board-stackup accessor (SR-2554): the board's own, else the
    emitter default's 0.035 (1 oz)."""
    copper = [ly for ly in safe_resolve_board_stackup(pcb_path).layers
              if ly.kind == "copper" and ly.thickness_mm > 0]
    named = [ly for ly in copper if ly.name == signal_layer]
    pick = named or copper
    return pick[0].thickness_mm if pick else 0.035


def _resolve_dielectric(
    *,
    eps_r: float,
    loss_tangent: float | None,
    dielectric_model: str,
    df_f0_hz: float | None,
    df_band_hz: tuple | None,
    n_poles: int,
    f_fit_default_hz: float,
) -> tuple[float, DebyeParams | None, float, tuple[float, float] | None]:
    """Map ``(loss_tangent, dielectric_model)`` onto substrate material params.

    Returns ``(sub_kappa, debye_params, df_fit_hz, df_band)``:

    * lossless (``loss_tangent`` unset or 0) → ``(0.0, None, df_fit, None)``
      whatever the model is — the model only selects how a *loss* is realised.
    * ``"constant_kappa"`` → the frequency-independent bulk κ exact at
      ``df_fit_hz`` (the shipped default; unchanged).
    * ``"debye"`` → single-pole :func:`~.debye.debye_params_from_dk_df`.
    * ``"djordjevic"`` → multi-pole
      :func:`~.debye.djordjevic_sarkar_params` over the resolved band
      (issue SR-593).

    Raises ``ValueError`` with a caller-ready message for an unknown model, a
    malformed ``df_band_hz``, or a fit that goes non-physical. Split out so the
    model selection is testable without standing up the FDTD engine.
    """
    if dielectric_model not in DIELECTRIC_MODELS:
        msg = (f"dielectric_model must be one of "
               f"{', '.join(repr(m) for m in DIELECTRIC_MODELS)}, "
               f"got {dielectric_model!r}")
        raise ValueError(msg)
    # tan δ fit frequency for every model (defaults to mid-band — the single
    # frequency all three models reproduce (Dk, tan δ) at exactly).
    df_fit_hz = df_f0_hz if df_f0_hz else f_fit_default_hz
    lossy_diel = loss_tangent is not None and loss_tangent > 0
    if not lossy_diel:
        return 0.0, None, df_fit_hz, None
    if dielectric_model == "debye":
        return (0.0, debye_params_from_dk_df(eps_r, loss_tangent, df_fit_hz),
                df_fit_hz, None)
    if dielectric_model == "djordjevic":
        band = resolve_df_band(df_band_hz, df_fit_hz)
        try:
            params = djordjevic_sarkar_params(
                eps_r, loss_tangent, band[0], band[1], n_poles=n_poles)
        except ValueError as exc:
            msg = f"djordjevic fit failed: {exc}"
            raise ValueError(msg) from exc
        return 0.0, params, df_fit_hz, band
    sub_kappa = 2.0 * math.pi * df_fit_hz * _EPS0 * eps_r * loss_tangent
    return sub_kappa, None, df_fit_hz, None


# --- the scaffolding the entry points share, VERBATIM (SR-1671) -------------------------------
# Measured before extracting: ``simulate_microstrip``, ``simulate_ports`` (through
# ``_prepare_sim``) and ``simulate_coupled_lines`` share under 21 % of their lines pairwise,
# and every larger identical block is a docstring. What IS identical is here; what differs
# (the frequency floor, the geometry source, the mesh, the ports, the run, the loss
# handling, the post-processing) stays in each entry point on purpose — see the SR-1671 PR
# for the list. A difference between them may be load-bearing; none was unified.


def _require_backend() -> dict | None:
    """The availability gate every entry point opens with: the ``{"ok": False, "error":
    reason}`` result when openEMS is not usable here, else ``None``."""
    backend = OpenEMSBackend()
    avail = backend.available()
    if not avail["available"]:
        return {"ok": False, "error": avail["reason"]}
    return None


def _new_fdtd(nr_timesteps: int, end_criteria: float, f_max_hz: float):
    """An FDTD engine with the Gaussian excitation every entry point uses: centre and width
    both ``f_max_hz / 2`` (DC to ``f_max``). The caller attaches its own structure."""
    from openEMS import openEMS
    FDTD = openEMS(NrTS=nr_timesteps, EndCriteria=end_criteria)
    FDTD.SetGaussExcite(f_max_hz / 2.0, f_max_hz / 2.0)
    return FDTD


# ---------------------------------------------------------------------------
# Closed-form microstrip attenuation (Phase 7c D1) — re-exported as
# ``analytic_microstrip_loss`` for the loss fixture / tests.
# ---------------------------------------------------------------------------


def _analytic_alpha(
    *,
    f_max_hz: float,
    z0: float,
    eps_r: float,
    eps_eff: float,
    w_m: float,
    t_m: float,
    sigma: Optional[float],
    tan_delta: Optional[float],
    h_m: float | None = None,
    ground_lossy: bool = True,
) -> list[dict]:
    """Closed-form attenuation constants at 1/2/5/10 GHz (clamped to f_max).

    * **Conductor loss α_c** (SR-1762): Wheeler's incremental-inductance rule on
      the Hammerstad–Jensen air-line impedance
      (:func:`~kicad_mcp.openems.conductor_loss.wheeler_alpha_c_np`), split into
      the strip and ground shares. Needs ``h_m`` (dielectric height) whenever
      ``sigma`` is set. ``alpha_c_db_per_m`` is strip + ground when
      ``ground_lossy`` (the physical line), strip only when not — which is what a
      model with a PEC ground (``simulate_microstrip``'s z-min boundary) can
      reproduce. The old ``1.5·Rs/(Z0·w)`` over-stated this coupon's α_c 3.3×.
    * **Dielectric loss α_d** (Pozar Eq 3.199):
      ``α_d = π·f·εr·(εeff−1)·tanδ / (c₀·√εeff·(εr−1))``.

    Returns ``[{freq_hz, alpha_c_db_per_m, alpha_c_strip_db_per_m,
    alpha_c_ground_db_per_m, alpha_d_db_per_m, alpha_total_db_per_m}]``.
    """
    # Closed-form only — no FDTD. Deliberately does NOT import openEMS: this
    # helper is reachable (and tested) on machines with no bindings, and the
    # sole constant it needed was the speed of light (SR-511).
    c0 = _C0
    lossy_cu = bool(sigma and sigma > 0)
    if lossy_cu and h_m is None:
        raise ValueError(_NEED_HEIGHT)

    spot = [f for f in (1e9, 2e9, 5e9, 10e9) if f <= f_max_hz * 1.05]
    out = []
    for f in spot:
        a_s = a_g = a_d = 0.0
        if lossy_cu:
            a_s, a_g = wheeler_alpha_c_np(f, z0=z0, w_m=w_m, h_m=h_m, t_m=t_m, sigma=sigma)
        if tan_delta and tan_delta > 0:
            a_d = (math.pi * f * eps_r * (eps_eff - 1) * tan_delta
                   / (c0 * math.sqrt(eps_eff) * (eps_r - 1)))
        a_c = a_s + (a_g if ground_lossy else 0.0)
        out.append({
            "freq_hz": f,
            "alpha_c_db_per_m": round(a_c * NP_TO_DB, 4),
            "alpha_c_strip_db_per_m": round(a_s * NP_TO_DB, 4),
            "alpha_c_ground_db_per_m": round(a_g * NP_TO_DB, 4),
            "alpha_d_db_per_m": round(a_d * NP_TO_DB, 4),
            "alpha_total_db_per_m": round((a_c + a_d) * NP_TO_DB, 4),
        })
    return out
