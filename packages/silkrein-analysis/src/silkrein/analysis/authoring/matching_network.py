"""Impedance-matching network synthesis: L / Pi / T → component values.

The standalone slice of SR-95 (RF/distributed design): lumped matching-network
synthesis is closed-form Smith-chart math and needs no field solver, so it
ships ahead of the distributed-element work.

- **L networks** match arbitrary *complex* source/load exactly, by the
  absorption method solved analytically: for each orientation (shunt element
  at the load / at the source side) the shunt susceptance B and series
  reactance X follow from requiring ``Zin = conj(Zs)`` — up to four exact
  solutions, each realized with an L or C per arm depending on sign.
- **Pi / T networks** match *real* terminations with a chosen loaded Q
  (bandwidth knob) via the standard virtual-resistance construction:
  Pi: R_v = R_hi/(1+Q²) (< both ends), T: R_v = R_lo·(1+Q²) (> both ends),
  two back-to-back L sections. Q must exceed the L-match minimum
  ``sqrt(R_hi/R_lo − 1)`` — reported in the error when it doesn't.
  ``variant`` picks lowpass (series L / shunt C — also blocks DC) or
  highpass (series C / shunt L — passes DC around the shunt).

Every solution is E-series snapped and verified by computing the input
impedance from the *snapped* components and the power-wave reflection
coefficient Γ = (Zin − conj(Zs))/(Zin + Zs) (Kurokawa; reduces to the
standard Γ for real Zs). ``return_loss_db`` at f0 and the 10-dB-RL
fractional bandwidth are reported per solution.

Reality gating (no "works virtually"): ideal L/C is only half the story —
real parts have finite Q (loss detunes the match and burns power, badly
for high loaded-Q pi/T networks), a self-resonant frequency (an inductor
near SRF stops being an inductor), a tolerance band (high-Q networks are
tolerance-fragile), and V/I ratings while the loaded Q multiplies arm
stress above the terminal levels. ``component_requirements`` (min Q and
min SRF bisected on the lossy curves, loosest passing tolerance class,
arm stress at the drive power) is always emitted as the part-selection
handoff; ``request["components"]`` runs ``component_check`` (lossy
response + transducer insertion loss, SRF margin, worst tolerance
corner, stress vs ratings), re-ranks solutions by *realized* return
loss, and gates ``meets_spec``.
"""

from __future__ import annotations

import math
from typing import Optional

import numpy as np

from .filter_synth_values import format_value, snap_e_series

__all__ = ["synthesize_matching_network"]

_REQUEST_KEYS = frozenset({
    "frequency_hz", "source", "load", "topology", "q", "variant", "e_series",
    "min_return_loss_db", "max_insertion_loss_db", "components", "power_w",
    "touchstone", "touchstone_ref_ohms"})
_COMPONENT_KEYS = frozenset({
    "l_q", "c_q", "l_srf_hz", "c_srf_hz", "l_tol_pct", "c_tol_pct",
    "c_v_rating_v", "l_i_rating_a"})


def _refuse_unknown(given: dict, known: frozenset, what: str) -> None:
    """A misspelt key read as its default is a wrong network with no warning."""
    unknown = sorted(str(k) for k in given if k not in known)
    if unknown:
        msg = f"unknown {what} key(s): {', '.join(unknown)}; known: {', '.join(sorted(known))}"
        raise ValueError(msg)


def _check_request_keys(req: dict) -> None:
    _refuse_unknown(req, _REQUEST_KEYS, "request")
    for name, known in (("source", frozenset("rx")), ("load", frozenset("rx")),
                        ("e_series", frozenset("cl")), ("components", _COMPONENT_KEYS)):
        if isinstance(req.get(name), dict):
            _refuse_unknown(req[name], known, name)


def _parse_z(raw, name: str) -> complex:
    if isinstance(raw, (int, float)):
        z = complex(float(raw), 0.0)
    elif isinstance(raw, dict):
        z = complex(float(raw.get("r", 0.0)), float(raw.get("x", 0.0)))
    else:
        raise ValueError(f"{name} must be a number or {{'r':, 'x':}} dict")
    if z.real <= 0:
        raise ValueError(f"{name} needs a positive real part, got {z}")
    return z


def _component(kind_sign: float, *, series: bool, w0: float, e_c: str,
               e_l: str) -> Optional[dict]:
    """One arm from its reactance X (series) or susceptance B (shunt) at ω0.

    Series: X>0 → L, X<0 → C. Shunt: B>0 → C, B<0 → L. Near-zero arms
    return None (the arm is omitted — a straight-through connection).
    """
    v = kind_sign
    if abs(v) < 1e-12:
        return None
    if series:
        if v > 0:
            kind, exact = "L", v / w0
        else:
            kind, exact = "C", 1.0 / (-v * w0)
    else:
        if v > 0:
            kind, exact = "C", v / w0
        else:
            kind, exact = "L", 1.0 / (-v * w0)
    snapped = snap_e_series(exact, e_c if kind == "C" else e_l)
    return {"kind": kind, "exact_si": exact, "value_si": snapped,
            "value": format_value(snapped, "F" if kind == "C" else "H")}


def _arm_impedance(sec: dict, w: np.ndarray) -> np.ndarray:
    if sec["kind"] == "L":
        return 1j * w * sec["value_si"]
    return -1j / (w * sec["value_si"])


def _zin(sections: list, zl: complex, freq: np.ndarray) -> np.ndarray:
    """Input impedance looking into the network (source side) toward ZL.

    ``sections`` is ordered source→load; each is
    ``{"position": "series"|"shunt", ...component}``.
    """
    w = 2 * np.pi * freq
    z = np.full_like(w, zl, dtype=complex)
    for sec in reversed(sections):
        if sec["position"] == "shunt":
            z = 1.0 / (1.0 / z + 1.0 / _arm_impedance(sec, w))
        else:
            z = z + _arm_impedance(sec, w)
    return z


def _sweep(f0: float) -> np.ndarray:
    """Log frequency sweep f0/10 .. f0*10, 1601 points — shared by the
    verifier and the Touchstone (.s2p) export so they describe one curve."""
    return np.logspace(math.log10(f0) - 1, math.log10(f0) + 1, 1601)


def _verify(sections: list, zs: complex, zl: complex, f0: float,
            min_rl_db: float) -> dict:
    freq = _sweep(f0)
    zin = _zin(sections, zl, freq)
    gamma = (zin - zs.conjugate()) / (zin + zs)  # power-wave Γ (Kurokawa)
    rl_db = -20 * np.log10(np.maximum(np.abs(gamma), 1e-12))
    at_f0 = float(np.interp(math.log10(f0), np.log10(freq), rl_db))
    above = freq[rl_db >= 10.0]
    bw_frac = float((above.max() - above.min()) / f0) if above.size >= 2 else 0.0
    return {
        "return_loss_db_at_f0": round(at_f0, 2),
        "bandwidth_10db_rl_fractional": round(bw_frac, 4),
        "meets_spec": bool(at_f0 >= min_rl_db),
    }


def _l_solutions(zs: complex, zl: complex, w0: float) -> list:
    """All exact L-network (X, B) solutions for Zin = conj(Zs).

    Returns section lists (source→load) of raw reactance/susceptance pairs:
    orientation A = shunt at load (series arm at source), orientation B =
    shunt at source (series arm at load).
    """
    rs, xs = zs.real, zs.imag
    out = []
    # Orientation A: series X (source side), then shunt B across the load.
    yl = 1.0 / zl
    gl, bl = yl.real, yl.imag
    disc = gl / rs - gl * gl
    if disc >= 0:
        for b in (-bl + math.sqrt(disc), -bl - math.sqrt(disc)):
            z1 = 1.0 / (yl + 1j * b)
            x = -xs - z1.imag          # jX + Z1 = Rs − jXs
            out.append([("series", x), ("shunt", b)])
    # Orientation B: series X at the load, shunt B across the source side.
    ys_conj = 1.0 / zs.conjugate()
    gs = ys_conj.real
    rl_, xl_ = zl.real, zl.imag
    disc = rl_ / gs - rl_ * rl_
    if disc >= 0:
        for x in (-xl_ + math.sqrt(disc), -xl_ - math.sqrt(disc)):
            z1 = zl + 1j * x
            b = -ys_conj.imag - (1.0 / z1).imag   # jB + 1/Z1 = conj(Ys)
            out.append([("shunt", b), ("series", x)])
    return out


def _pi_t_sections(topology: str, rs: float, rl: float, q: float,
                   variant: str) -> list:
    r_hi, r_lo = max(rs, rl), min(rs, rl)
    q_min = math.sqrt(r_hi / r_lo - 1.0) if r_hi > r_lo else 0.0
    if q <= q_min:
        raise ValueError(
            f"{topology} network needs q > the L-match minimum "
            f"{q_min:.3f} for {rs:g}Ω→{rl:g}Ω; got {q}")
    sign = 1.0 if variant == "lowpass" else -1.0
    if topology == "pi":
        rv = r_hi / (1.0 + q * q)
        q_s = math.sqrt(rs / rv - 1.0)
        q_l = math.sqrt(rl / rv - 1.0)
        # shunt at source, series arm (two L-sections' series arms summed),
        # shunt at load. Lowpass: shunt Cs (B>0), series L (X>0).
        return [
            ("shunt", sign * q_s / rs),
            ("series", sign * rv * (q_s + q_l)),
            ("shunt", sign * q_l / rl),
        ]
    # T network
    rv = r_lo * (1.0 + q * q)
    q_s = math.sqrt(rv / rs - 1.0)
    q_l = math.sqrt(rv / rl - 1.0)
    return [
        ("series", sign * q_s * rs),
        ("shunt", sign * (q_s + q_l) / rv),
        ("series", sign * q_l * rl),
    ]


# --- real component model (finite Q / SRF / tolerance / V-I stress) -------------
#
# The synthesis above is exact for ideal L/C. Real parts have finite Q
# (series loss detunes the match and burns power — badly for high
# loaded-Q pi/T networks), a self-resonant frequency (an inductor near
# SRF stops being an inductor: model the parallel C_par = 1/(ω_srf²·L);
# capacitor ESL likewise), a tolerance band, and finite V/I ratings while
# the loaded Q multiplies arm stress above the terminal levels. This
# section recomputes the network with those parameters so a design can't
# claim ``meets_spec`` while only working virtually.


def _norm_components(raw: dict) -> dict:
    return {
        "l_q": float(raw["l_q"]) if raw.get("l_q") is not None else None,
        "c_q": float(raw["c_q"]) if raw.get("c_q") is not None else None,
        "l_srf_hz": (float(raw["l_srf_hz"])
                     if raw.get("l_srf_hz") is not None else None),
        "c_srf_hz": (float(raw["c_srf_hz"])
                     if raw.get("c_srf_hz") is not None else None),
        "l_tol_pct": float(raw.get("l_tol_pct", 5.0)),
        "c_tol_pct": float(raw.get("c_tol_pct", 5.0)),
        "c_v_rating_v": (float(raw["c_v_rating_v"])
                         if raw.get("c_v_rating_v") is not None else None),
        "l_i_rating_a": (float(raw["l_i_rating_a"])
                         if raw.get("l_i_rating_a") is not None else None),
    }


def _real_arm_impedance(sec: dict, w, cp: Optional[dict], scale: float = 1.0):
    """Arm impedance with loss + SRF parasitics (``cp=None`` → ideal).

    Q is taken at its stated value across the analysis band (component Q
    varies with frequency; the datasheet value at/near f0 is the honest
    single number available). Works on scalars and numpy arrays alike.
    """
    v = sec["value_si"] * scale
    if sec["kind"] == "L":
        z = 1j * w * v
        if cp and cp["l_q"]:
            z = z + w * v / cp["l_q"]          # series R = ωL/Q
        if cp and cp["l_srf_hz"]:
            c_par = 1.0 / ((2 * math.pi * cp["l_srf_hz"]) ** 2 * v)
            z = 1.0 / (1.0 / z + 1j * w * c_par)
        return z
    z = -1j / (w * v)
    if cp and cp["c_q"]:
        z = z + 1.0 / (w * v * cp["c_q"])      # ESR = 1/(ωCQ)
    if cp and cp["c_srf_hz"]:
        esl = 1.0 / ((2 * math.pi * cp["c_srf_hz"]) ** 2 * v)
        z = z + 1j * w * esl
    return z


def _abcd(sections: list, zl: complex, w, cp: Optional[dict],
          scales: Optional[list] = None):
    """(Zin, V_L/V_no-source-impedance chain terms) via ABCD at ``w``."""
    a, b, c, d = 1.0 + 0 * w, 0.0 * w, 0.0 * w, 1.0 + 0 * w
    for i, sec in enumerate(sections):
        z = _real_arm_impedance(sec, w, cp, scales[i] if scales else 1.0)
        if sec["position"] == "series":
            b = b + a * z
            d = d + c * z
        else:
            y = 1.0 / z
            a = a + b * y
            c = c + d * y
    return a, b, c, d


# --- 2-port S-parameters / Touchstone (SR-95 network half) ------------------------
#
# The ABCD chain above is the same one the RL/IL verifier uses, so the S-matrix
# is exact for the synthesized (and snapped) values — no field solver, no
# separate model to drift out of sync. Distributed-element geometry and
# solver-sourced S-parameters remain research (the SR-91 track); this covers the
# lumped network's scattering response.


def _s_params(a, b, c, d, z01: float, z02: float):
    """Generalized ABCD -> S with real port reference impedances.

    ``z01`` references port 1 (source side), ``z02`` port 2 (load side).
    Standard conversion (Frickey/Pozar); reduces to the equal-Z0 textbook
    form when z01 == z02. A reciprocal network (A·D − B·C = 1) yields
    S12 == S21 identically. Works on scalars and numpy arrays alike.
    """
    root = math.sqrt(z01 * z02)
    denom = a * z02 + b + c * z01 * z02 + d * z01
    s11 = (a * z02 + b - c * z01 * z02 - d * z01) / denom
    s21 = 2.0 * root / denom
    s12 = 2.0 * (a * d - b * c) * root / denom
    s22 = (-a * z02 + b - c * z01 * z02 + d * z01) / denom
    return s11, s21, s12, s22


def _cnum(z) -> dict:
    """A complex S-parameter as re/im plus polar magnitude (dB) and phase."""
    z = complex(z)
    mag = abs(z)
    return {
        "re": round(z.real, 9),
        "im": round(z.imag, 9),
        "mag": round(mag, 9),
        "mag_db": round(20.0 * math.log10(mag), 4) if mag > 1e-12 else -240.0,
        "deg": round(math.degrees(math.atan2(z.imag, z.real)), 4),
    }


def _s_at_f0(sections: list, zs: complex, zl: complex, f0: float,
             cp: Optional[dict] = None) -> dict:
    """S11/S21/S12/S22 at f0, port 1 referenced to Re(Zs), port 2 to Re(Zl).

    Those port-matched references are what expose the design intent: a
    perfect match reads S11 ≈ S22 ≈ 0 and (lossless) |S21| ≈ 0 dB.
    """
    w = 2 * math.pi * f0
    a, b, c, d = _abcd(sections, zl, w, cp)
    s11, s21, s12, s22 = _s_params(a, b, c, d, zs.real, zl.real)
    return {
        "z0_port1_ohms": round(zs.real, 4),
        "z0_port2_ohms": round(zl.real, 4),
        "s11": _cnum(s11), "s21": _cnum(s21),
        "s12": _cnum(s12), "s22": _cnum(s22),
    }


def _parts_comments(sections: list, cp: dict | None) -> list[str]:
    values = ", ".join(f"{s['position']} {s['kind']} {s['value']}" for s in sections)
    lossy = {k: v for k, v in (cp or {}).items()
             if v is not None and k in ("l_q", "c_q", "l_srf_hz", "c_srf_hz")}
    model = ("lossy: " + ", ".join(f"{k}={v:g}" for k, v in lossy.items())
             if lossy else "ideal L/C (no loss, no self-resonance)")
    return [f"! Network, source to load, snapped values: {values}", f"! Parts: {model}"]


def _touchstone_s2p(sections: list, zs: complex, zl: complex, f0: float,
                    cp: Optional[dict], z0_ref: float) -> str:
    """Touchstone 1.1 .s2p text for the sweep, single reference ``z0_ref``.

    Touchstone v1 carries one real reference impedance for both ports, so
    this is the physical z0-referenced S-matrix (distinct from the
    port-renormalized ``s_params`` at f0). Real/imaginary format, and the
    2-port column order convention (S11 S21 S12 S22).

    ``cp`` is the part model the network was graded with: the file is that
    curve, losses and self-resonance included, and says so in its header.
    """
    freq = _sweep(f0)
    w = 2 * np.pi * freq
    a, b, c, d = _abcd(sections, zl, w, cp)
    s11, s21, s12, s22 = _s_params(a, b, c, d, z0_ref, z0_ref)
    lines = [
        "! Touchstone 1.1 2-port S-parameters",
        "! Generated by kicad_mcp synthesize_matching_network",
        f"! Reference impedance R = {z0_ref:g} ohm (single-ref Touchstone)",
        "! Sweep: f0/10 .. f0*10, 1601 log points",
        *_parts_comments(sections, cp),
        "! Column order (2-port convention): freq S11 S21 S12 S22",
        f"# HZ S RI R {z0_ref:g}",
    ]
    for i in range(freq.size):
        lines.append(
            f"{freq[i]:.6e} "
            f"{s11[i].real:.9e} {s11[i].imag:.9e} "
            f"{s21[i].real:.9e} {s21[i].imag:.9e} "
            f"{s12[i].real:.9e} {s12[i].imag:.9e} "
            f"{s22[i].real:.9e} {s22[i].imag:.9e}")
    return "\n".join(lines) + "\n"


def _rl_il_at(sections: list, zs: complex, zl: complex, freq, cp,
              scales=None):
    """(return_loss_db, insertion_loss_db) at ``freq`` (scalar or array).

    RL from the power-wave Γ; IL from the transducer gain
    G_T = 4·Re(Zs)·Re(1/ZL)·|V_L/V_s|² (0 dB for an ideal matched
    lossless network — any positive IL is real dissipation/mismatch).
    """
    w = 2 * np.pi * np.asarray(freq, dtype=float)
    a, b, c, d = _abcd(sections, zl, w, cp, scales)
    zin = (a * zl + b) / (c * zl + d)
    h = zl / ((a * zl + b) + zs * (c * zl + d))
    gamma = (zin - zs.conjugate()) / (zin + zs)
    rl = -20 * np.log10(np.maximum(np.abs(gamma), 1e-12))
    g_t = 4 * zs.real * (1.0 / zl).real * np.abs(h) ** 2
    il = -10 * np.log10(np.maximum(g_t, 1e-12))
    return rl, il


def _verify_real(sections: list, zs: complex, zl: complex, f0: float,
                 min_rl_db: float, max_il_db: float, cp: dict) -> dict:
    freq = _sweep(f0)
    rl_db, _ = _rl_il_at(sections, zs, zl, freq, cp)
    rl0, il0 = _rl_il_at(sections, zs, zl, f0, cp)
    above = freq[rl_db >= 10.0]
    bw_frac = float((above.max() - above.min()) / f0) if above.size >= 2 else 0.0
    return {
        "return_loss_db_at_f0": round(float(rl0), 2),
        "insertion_loss_db_at_f0": round(float(il0), 3),
        "bandwidth_10db_rl_fractional": round(bw_frac, 4),
        "meets_spec": bool(float(rl0) >= min_rl_db
                           and float(il0) <= max_il_db),
    }


def _worst_tolerance_corner(sections: list, zs: complex, zl: complex,
                            f0: float, cp: dict) -> dict:
    """Exhaustive ±tol corners (2^n, n ≤ 3 arms) — worst realized RL."""
    tols = [cp["l_tol_pct"] / 100 if s["kind"] == "L" else
            cp["c_tol_pct"] / 100 for s in sections]
    worst_rl, worst_scales = None, None
    for mask in range(2 ** len(sections)):
        scales = [1 + t if mask & (1 << i) else 1 - t
                  for i, t in enumerate(tols)]
        rl, _ = _rl_il_at(sections, zs, zl, f0, cp, scales)
        if worst_rl is None or float(rl) < worst_rl:
            worst_rl, worst_scales = float(rl), scales
    return {"worst_rl_db": round(worst_rl, 2),
            "worst_corner_scales": [round(s, 3) for s in worst_scales]}


def _arm_stress(sections: list, zs: complex, zl: complex, f0: float,
                cp: Optional[dict], power_w: float) -> list:
    """Peak |V| across and |I| through each arm at f0 for ``power_w``
    available source power (loaded Q multiplies these above the terminal
    levels — the C voltage-rating / L current-rating numbers)."""
    w = 2 * math.pi * f0
    vs = math.sqrt(8 * zs.real * power_w)  # peak open-circuit source V
    # impedance looking toward the load at each section's source-side node
    looking = []
    z = complex(zl)
    for sec in reversed(sections):
        arm = _real_arm_impedance(sec, w, cp)
        if sec["position"] == "shunt":
            z = 1.0 / (1.0 / z + 1.0 / arm)
        else:
            z = z + arm
        looking.append(z)
    looking.reverse()
    i = vs / (zs + looking[0])
    v = vs - i * zs
    out = []
    for sec in sections:
        arm = _real_arm_impedance(sec, w, cp)
        if sec["position"] == "series":
            v_arm, i_arm = i * arm, i
            v = v - v_arm
        else:
            i_arm = v / arm
            v_arm = v
            i = i - i_arm
        out.append({"position": sec["position"], "kind": sec["kind"],
                    "value": sec["value"],
                    "v_peak": round(abs(v_arm), 3),
                    "i_peak_a": round(abs(i_arm), 4)})
    return out


def _component_requirements(sections: list, zs: complex, zl: complex,
                            f0: float, min_rl: float, max_il: float,
                            power_w: Optional[float]) -> dict:
    """Derived minimum real-part parameters — the part-selection handoff.

    Min Q and min SRF are bisected on the realized lossy curves (×2
    safety), the tolerance class is the loosest standard band whose worst
    corner still meets ``min_rl`` — all measured, no folklore."""
    def q_ok(q):
        cp = _norm_components({"l_q": q, "c_q": q})
        rl, il = _rl_il_at(sections, zs, zl, f0, cp)
        return float(rl) >= min_rl and float(il) <= max_il

    min_q = None
    if q_ok(1e7):
        lo, hi = 1.0, 1e7
        for _ in range(50):
            mid = math.sqrt(lo * hi)
            if q_ok(mid):
                hi = mid
            else:
                lo = mid
        min_q = round(hi * 2, 1)

    def srf_ok(mult):
        cp = _norm_components({"l_srf_hz": mult * f0, "c_srf_hz": mult * f0})
        rl, _ = _rl_il_at(sections, zs, zl, f0, cp)
        return float(rl) >= min_rl

    min_srf = None
    if srf_ok(1e5):
        lo, hi = 1.001, 1e5
        for _ in range(50):
            mid = math.sqrt(lo * hi)
            if srf_ok(mid):
                hi = mid
            else:
                lo = mid
        min_srf = round(hi * 2 * f0, 1)

    tol_class = None
    for tol in (10.0, 5.0, 2.0, 1.0):
        cp = _norm_components({"l_tol_pct": tol, "c_tol_pct": tol})
        if _worst_tolerance_corner(sections, zs, zl, f0, cp)["worst_rl_db"] \
                >= min_rl:
            tol_class = tol
            break

    out = {
        "min_component_q": min_q,
        "min_q_note": ("bisected min unloaded Q (applied to every arm) "
                       "keeping RL/IL within spec on the lossy curves, x2 "
                       "safety"),
        "min_srf_hz": min_srf,
        "min_srf_note": "bisected min self-resonant frequency, x2 safety",
        "tolerance_class_pct": tol_class,
        "tolerance_note": ("loosest of 10/5/2/1% whose worst +/- corner "
                           "still meets min_return_loss_db; None = even 1% "
                           "fails — the network is tolerance-impractical"),
    }
    if power_w is not None:
        out["arm_stress_at_power"] = _arm_stress(
            sections, zs, zl, f0, None, power_w)
        out["stress_note"] = ("per-arm peak |V|/|I| at power_w — the C "
                              "voltage-rating / L current-rating floor")
    return out


def _check_components(sections: list, zs: complex, zl: complex, f0: float,
                      min_rl: float, max_il: float, cp: dict,
                      ideal_rl: float, power_w: Optional[float]) -> dict:
    ver = _verify_real(sections, zs, zl, f0, min_rl, max_il, cp)
    checks: dict = {"model": cp}
    checks["response"] = {
        "return_loss_db_ideal": ideal_rl,
        "return_loss_db_real": ver["return_loss_db_at_f0"],
        "insertion_loss_db": ver["insertion_loss_db_at_f0"],
        "verification": ver,
        "ok": ver["meets_spec"],
    }
    srf_margins = {}
    for kind, key in (("L", "l_srf_hz"), ("C", "c_srf_hz")):
        if cp[key] and any(s["kind"] == kind for s in sections):
            srf_margins[kind] = round(cp[key] / f0, 2)
    if srf_margins:
        checks["srf"] = {
            "margin_x_f0": srf_margins,
            "note": "parasitics are modeled in the response; margin < 2 "
                    "flags operation too close to self-resonance",
            "ok": bool(all(m >= 2.0 for m in srf_margins.values())),
        }
    else:
        checks["srf"] = {"ok": None, "note": "no SRF given — parasitics "
                                             "not modeled"}
    corner = _worst_tolerance_corner(sections, zs, zl, f0, cp)
    checks["tolerance"] = {
        **corner,
        "l_tol_pct": cp["l_tol_pct"], "c_tol_pct": cp["c_tol_pct"],
        "ok": bool(corner["worst_rl_db"] >= min_rl),
    }
    if power_w is not None:
        arms = _arm_stress(sections, zs, zl, f0, cp, power_w)
        ok = None
        if cp["c_v_rating_v"] is not None or cp["l_i_rating_a"] is not None:
            ok = True
            for arm in arms:
                if (arm["kind"] == "C" and cp["c_v_rating_v"] is not None
                        and arm["v_peak"] > cp["c_v_rating_v"]):
                    ok = False
                if (arm["kind"] == "L" and cp["l_i_rating_a"] is not None
                        and arm["i_peak_a"] > cp["l_i_rating_a"]):
                    ok = False
        checks["stress"] = {"power_w": power_w, "arms": arms, "ok": ok}
    else:
        checks["stress"] = {"ok": None, "note": "power_w not given — "
                                                "stress check skipped"}
    ran = [blk["ok"] for blk in (checks["response"], checks["srf"],
                                 checks["tolerance"], checks["stress"])
           if blk.get("ok") is not None]
    checks["ok"] = bool(ran and all(ran))
    checks["skipped"] = [n for n in ("srf", "stress")
                         if checks[n].get("ok") is None]
    return checks


def synthesize_matching_network(request: dict) -> dict:
    """Synthesize an impedance-matching network at ``frequency_hz``.

    Request keys:
      frequency_hz: match frequency f0 (required)
      source / load: impedance — a real number or ``{"r":, "x":}`` (required)
      topology: "l" (default) | "pi" | "t"
      q: loaded Q for pi/t (bandwidth knob; must exceed the L-match minimum)
      variant: "lowpass" (default) | "highpass" — pi/t arm signs
      e_series: str for both, or {"c": "E24", "l": "E24"} (the default)
      min_return_loss_db: verification pass bar for the snapped network
        (default 15 dB)
      max_insertion_loss_db: pass bar for the realized transducer loss
        (default 1.0 dB; only evaluated when ``components`` is given)
      components: real part parameters — {"l_q", "c_q", "l_srf_hz",
        "c_srf_hz", "l_tol_pct" (5), "c_tol_pct" (5), "c_v_rating_v",
        "l_i_rating_a"}
      power_w: available source power for the per-arm V/I stress numbers
      touchstone: emit a Touchstone ``.s2p`` sweep for the best solution
        (``result["touchstone_s2p"]``) referenced to ``touchstone_ref_ohms``:
        the snapped values, with the ``components`` losses when those are given
      touchstone_ref_ohms: single .s2p reference impedance (default Re(source))

    Every solution carries ``s_params`` — S11/S21/S12/S22 at f0 (re/im +
    magnitude in dB + phase), port 1 referenced to Re(source) and port 2 to
    Re(load) so a match reads S11 ≈ 0 and |S21| ≈ 0 dB. These come from the
    same ABCD chain as the RL/IL verifier — no field solver; distributed
    geometry and solver-sourced S-params stay research (the SR-91 track).

    L networks accept complex source/load (reactance absorbed exactly);
    pi/t require real terminations. Returns every realizable solution with
    E-series-snapped values, each verified from the snapped components
    (``return_loss_db_at_f0``, 10-dB-RL fractional bandwidth); ``best`` is
    the solution with the highest snapped return loss at f0.

    Reality gating: ``component_requirements`` (min component Q and min
    SRF bisected on the lossy curves, loosest passing tolerance class,
    arm stress at ``power_w``) is always emitted for the best solution as
    the part-selection handoff. With ``components`` given, every solution
    gains ``verification_real`` (finite-Q loss + SRF parasitics →
    realized RL, transducer insertion loss, bandwidth), solutions are
    **re-ranked by realized return loss**, ``component_check`` runs the
    response / SRF-margin / worst-tolerance-corner / stress checks on the
    winner and **gates ``meets_spec``**. Without it a warning is attached.
    """
    req = dict(request)
    _check_request_keys(req)
    if "frequency_hz" not in req:
        raise ValueError("frequency_hz is required")
    f0 = float(req["frequency_hz"])
    if f0 <= 0:
        raise ValueError("frequency_hz must be > 0")
    zs = _parse_z(req.get("source", 50.0), "source")
    zl = _parse_z(req.get("load"), "load") if req.get("load") is not None else None
    if zl is None:
        raise ValueError("load is required")
    topology = req.get("topology", "l")
    if topology not in ("l", "pi", "t"):
        raise ValueError("topology must be 'l', 'pi' or 't'")
    variant = req.get("variant", "lowpass")
    if variant not in ("lowpass", "highpass"):
        raise ValueError("variant must be 'lowpass' or 'highpass'")
    es = req.get("e_series") or {}
    if isinstance(es, str):
        es = {"c": es, "l": es}
    e_c = es.get("c", "E24")
    e_l = es.get("l", "E24")
    min_rl = float(req.get("min_return_loss_db", 15.0))
    w0 = 2 * math.pi * f0

    result = {"ok": True, "request": {
        "frequency_hz": f0, "topology": topology, "variant": variant,
        "source": {"r": zs.real, "x": zs.imag},
        "load": {"r": zl.real, "x": zl.imag},
        "min_return_loss_db": min_rl,
    }}

    if abs(zl - zs.conjugate()) / abs(zs) < 1e-9:
        result["already_matched"] = True
        result["solutions"] = []
        result["best"] = None
        return result

    if topology == "l":
        raw = _l_solutions(zs, zl, w0)
        if not raw:
            raise ValueError(
                "no L-network solution exists for this source/load pair "
                "(neither orientation satisfies the resistance condition); "
                "use a pi or t topology")
    else:
        if abs(zs.imag) > 1e-9 or abs(zl.imag) > 1e-9:
            raise ValueError(
                f"{topology} synthesis needs real terminations; absorb the "
                "reactance with an L section first or use topology='l'")
        if req.get("q") is None:
            raise ValueError(f"{topology} network needs 'q' (loaded Q)")
        raw = [_pi_t_sections(topology, zs.real, zl.real, float(req["q"]),
                              variant)]

    solutions = []
    for arms in raw:
        sections = []
        for position, v in arms:
            comp = _component(v, series=position == "series", w0=w0,
                              e_c=e_c, e_l=e_l)
            if comp is None:
                continue  # near-zero arm: straight through
            sections.append({"position": position, **comp})
        if not sections:
            continue  # fully degenerate (already-matched corner)
        series_kinds = {s["kind"] for s in sections if s["position"] == "series"}
        shunt_kinds = {s["kind"] for s in sections if s["position"] == "shunt"}
        if series_kinds <= {"L"} and shunt_kinds <= {"C"}:
            character = "lowpass"
        elif series_kinds <= {"C"} and shunt_kinds <= {"L"}:
            character = "highpass"
        else:
            character = "mixed"
        exact_sections = [{**s, "value_si": s["exact_si"]} for s in sections]
        solutions.append({
            "sections": sections,
            "character": character,
            "verification_exact": _verify(exact_sections, zs, zl, f0, min_rl),
            "verification": _verify(sections, zs, zl, f0, min_rl),
            "s_params": _s_at_f0(sections, zs, zl, f0),
        })
    solutions.sort(
        key=lambda s: -s["verification"]["return_loss_db_at_f0"])

    max_il = float(req.get("max_insertion_loss_db", 1.0))
    power_w = float(req["power_w"]) if req.get("power_w") is not None else None
    meets = bool(solutions and solutions[0]["verification"]["meets_spec"])
    cp = None
    if solutions and req.get("components"):
        cp = _norm_components(dict(req["components"]))
        for sol in solutions:
            sol["verification_real"] = _verify_real(
                sol["sections"], zs, zl, f0, min_rl, max_il, cp)
        # the realizable winner can differ from the ideal one
        solutions.sort(
            key=lambda s: -s["verification_real"]["return_loss_db_at_f0"])
        best = solutions[0]
        result["component_check"] = _check_components(
            best["sections"], zs, zl, f0, min_rl, max_il, cp,
            best["verification"]["return_loss_db_at_f0"], power_w)
        result["component_model"] = "lossy"
        meets = bool(best["verification"]["meets_spec"]
                     and result["component_check"]["ok"])
    elif solutions:
        result["component_model"] = "ideal"
        result.setdefault("warnings", []).append(
            "verified with IDEAL L/C - pass request['components'] "
            "(l_q, c_q, srf, tolerances, ratings) to check real parts, or "
            "source ones meeting result['component_requirements']")
    if solutions:
        result["component_requirements"] = _component_requirements(
            solutions[0]["sections"], zs, zl, f0, min_rl, max_il, power_w)
    if solutions and req.get("touchstone"):
        z0_ref = float(req.get("touchstone_ref_ohms", zs.real))
        result["touchstone_ref_ohms"] = round(z0_ref, 4)
        result["touchstone_s2p"] = _touchstone_s2p(
            solutions[0]["sections"], zs, zl, f0, cp, z0_ref)
    result["solutions"] = solutions
    result["best"] = solutions[0] if solutions else None
    result["meets_spec"] = meets
    return result
