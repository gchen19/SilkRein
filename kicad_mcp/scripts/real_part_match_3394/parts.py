"""Real-part models for the two L-match elements (SR-3394) — a STUDY script.

Not product code. Each model maps (kind, nominal value, f) to the part's
two-terminal impedance Z(f):

* ``ideal``     — jwL / 1/(jwC), what ``ifa_lumped_match`` uses today.
* ``cc_hp``     — Coilcraft 0402HP equivalent circuit (Document 158-22,
                  wirewound, high Q — the LQW15AN class) for L; GJM15-class
                  C + ESL + ESR for C.
* ``cc_cs``     — Coilcraft 0402CS equivalent circuit (Document 158) for L;
                  same capacitor model.
* ``bracket``   — a pessimistic bracket: L with flat Q = 20 and 0.1 pF across
                  it, C with ESL 0.5 nH and ESR 0.3 ohm.
* ``s2p_lqw``   — Murata measured S2P: LQW15AN (>= 1.5 nH; below that the
                  LQG15HS file) + GJM15 nearest value.
* ``s2p_lqg``   — Murata measured S2P: LQG15HS (multilayer) + GJM15.

Coilcraft topology (Document 158-1 figure): Z = R2 + [C || (RVAR + (R1 || jwL))],
RVAR = k*sqrt(f). R1 is tabulated in kilo-ohm (the PDF's unit glyph is
mangled); with that reading the model's Q at 0.9 / 1.7 GHz sits 5-30 % below
the datasheet's typical Q and its SRF within ~15 % of the datasheet's, which is
the spread Coilcraft itself warns of (de-embedded model vs production fixture).

The Murata S2P files are NOT in the repo (Murata's terms forbid
redistribution); point ``MURATA_S2P_DIR`` at a directory holding the unpacked
``lqw15an/``, ``lqg15hs/`` and ``gjm/Temperature_compensating/1005_0402/``
libraries from murata.com/tool/data/sparameterdata.
"""
from __future__ import annotations

import glob
import os

import numpy as np

# Coilcraft 0402HP / 0402CS SPICE rows: L nH -> (R1 kohm, R2 ohm, C pF, k).
# Transcribed from coilcraft.com/pdfs/spice_0402hp.pdf (Doc 158-22, rev
# 04/29/26) and spice_0402cs.pdf (Doc 158, rev 10/13/17) — only the rows near
# the values the matches use.
CC_HP = {
    1.0: (6, 0.038, 0.030, 2.70e-6), 2.0: (5, 0.038, 0.050, 5.22e-6),
    2.2: (4, 0.038, 0.040, 5.70e-6), 2.4: (13, 0.042, 0.044, 6.20e-6),
    2.7: (11, 0.056, 0.044, 6.46e-6), 3.3: (15, 0.045, 0.032, 7.80e-6),
    5.6: (1, 0.048, 0.032, 1.27e-5), 6.2: (15, 0.050, 0.047, 1.43e-5),
    6.8: (15, 0.055, 0.049, 1.65e-5), 7.5: (12, 0.080, 0.051, 2.04e-5),
    22.0: (22, 0.160, 0.035, 6.28e-5),
}
CC_CS = {
    1.0: (6.0, 0.045, 0.166, 1.00e-6), 1.2: (5.78, 0.090, 0.014, 5.90e-6),
    1.8: (7.3, 0.070, 0.027, 9.42e-6), 2.2: (12, 0.002, 0.044, 7.40e-6),
    2.7: (13, 0.003, 0.036, 1.38e-5), 3.3: (14, 0.003, 0.043, 1.21e-5),
    5.6: (20, 0.004, 0.039, 1.85e-5), 6.2: (18, 0.005, 0.041, 2.23e-5),
    6.8: (18, 0.005, 0.048, 2.81e-5), 7.5: (18, 0.005, 0.036, 2.68e-5),
    22.0: (21, 0.011, 0.034, 7.81e-5),
}

# GJM15 capacitor parasitics, fitted to Murata's own GJM1555C1H S2P files
# (fit_gjm15() below reproduces them): ESL from the series-mode SRF, ESR the
# median real part over 0.7-6 GHz. Both are near-flat over 0.5-47 pF in 0402.
GJM15_ESL_NH = 0.32
GJM15_ESR_OHM = 0.22

# The 0402 range the emitter will place (ifa_lumped_match.BUILDABLE_0402), pF / nH.
BUILD_RANGE = {"C": (0.2, 100.0), "L": (0.5, 120.0)}


def _coilcraft(table: dict, l_nh: float, f: np.ndarray) -> np.ndarray:
    key = min(table, key=lambda k: abs(np.log(k / l_nh)))   # nearest row
    r1k, r2, c_pf, k = table[key]
    w = 2 * np.pi * f
    zl = 1j * w * l_nh * 1e-9
    r1 = r1k * 1e3
    zb = k * np.sqrt(f) + r1 * zl / (r1 + zl)
    zc = 1 / (1j * w * c_pf * 1e-12)
    return r2 + zb * zc / (zb + zc)


def _cap_rlc(c: float, f: np.ndarray, esl: float, esr: float) -> np.ndarray:
    w = 2 * np.pi * f
    return esr + 1j * w * esl + 1 / (1j * w * c)


# ---------------------------------------------------------------- S2P
_S2P_CACHE: dict = {}


def _s2p_dir() -> str:
    return os.environ.get("MURATA_S2P_DIR", "")


def _l_code(l_nh: float) -> str:
    if l_nh >= 100:
        return f"R{int(round(l_nh / 10)):02d}"            # 100 nH -> R10
    if l_nh >= 10:
        return f"{int(round(l_nh))}N"
    a, b = divmod(int(round(l_nh * 10)), 10)
    return f"{a}N{b}"


def _series_z_from_s2p(path: str):
    """(f, Z) of a series-mode two-port measurement: S21 = 2Z0 / (2Z0 + Z)."""
    if path in _S2P_CACHE:
        return _S2P_CACHE[path]
    import skrf
    n = skrf.Network(path)
    z0 = float(np.real(n.z0[0, 0]))
    s21 = n.s[:, 1, 0]
    out = (n.f, 2 * z0 * (1 / s21 - 1))
    _S2P_CACHE[path] = out
    return out


def _interp(fq, f, z):
    return np.interp(fq, f, z.real) + 1j * np.interp(fq, f, z.imag)


def nearest_values(kind: str, value_si: float, family: str) -> list:
    """Candidate catalogue codes, nearest first (the libraries are not E24-
    complete: GJM15 steps 0.1 pF below 10 pF, LQW15AN starts at 1.5 nH)."""
    if kind == "C":
        c = value_si * 1e12
        if c < 1:
            grid = [round(x, 1) for x in np.arange(0.1, 1.0, 0.1)]
        elif c < 10:
            grid = [round(x, 1) for x in np.arange(1.0, 10.0, 0.1)]
        else:
            grid = [10, 11, 12, 13, 15, 16, 18, 20, 22, 24, 27, 30, 33, 36, 39, 43, 47]
        grid = sorted(grid, key=lambda g: abs(np.log(g / c)))
        return [(g, _cap_code(g)) for g in grid[:3]]
    l_nh = value_si * 1e9
    grid = [1.0, 1.1, 1.2, 1.3, 1.5, 1.6, 1.7, 1.8, 2.0, 2.2, 2.4, 2.7, 3.0, 3.3,
            3.6, 3.9, 4.3, 4.7, 5.1, 5.6, 6.2, 6.8, 7.5, 8.2, 9.1, 10, 12, 15, 18,
            22, 27, 33]
    grid = sorted(grid, key=lambda g: abs(np.log(g / l_nh)))
    return [(g, _l_code(g)) for g in grid[:3]]


def _cap_code(c_pf: float) -> str:
    if c_pf < 1:
        return f"R{int(round(c_pf * 10))}0"
    if c_pf < 10:
        a, b = divmod(int(round(c_pf * 10)), 10)
        return f"{a}R{b}"
    n = int(round(c_pf))
    s = str(n)
    return f"{s[:2]}{len(s) - 2}"


def s2p_part(kind: str, value_si: float, family: str):
    """``(Z(f) function, catalogue value, file name)`` or ``(None, …)``. An
    exact nominal in the preferred family first, then an exact nominal in the
    other Murata 0402 inductor family, then the nearest preferred value."""
    if kind == "C":
        libs = [("gjm/Temperature_compensating/1005_0402", "GJM1555C1H")]
    else:
        lqw, lqg = ("lqw15an", "LQW15AN"), ("lqg15hs", "LQG15HS")
        libs = [lqw, lqg] if family == "lqw" else [lqg, lqw]
    cands = nearest_values(kind, value_si, family)
    nominal = value_si * (1e12 if kind == "C" else 1e9)
    exact = [(v, c) for v, c in cands if abs(v / nominal - 1) < 0.01]
    order = [(lib, vc) for lib in libs for vc in exact] + \
            [(libs[0], vc) for vc in cands] + [(libs[-1], vc) for vc in cands]
    for (sub, prefix), (val, code) in order:
        hits = sorted(glob.glob(os.path.join(_s2p_dir(), sub, f"{prefix}{code}*.s2p")))
        if hits:
            f, z = _series_z_from_s2p(hits[0])
            return (lambda fq, f=f, z=z: _interp(fq, f, z)), val, os.path.basename(hits[0])
    return None, None, None


# ---------------------------------------------------------------- models
MODELS = ("ideal", "cc_hp", "cc_cs", "bracket", "s2p_lqw", "s2p_lqg")


def element_z(el: dict, f: np.ndarray, model: str, info: dict | None = None) -> np.ndarray:
    kind, v = el["kind"], float(el["value_si"])
    w = 2 * np.pi * f
    if model == "ideal":
        return 1j * w * v if kind == "L" else 1 / (1j * w * v)
    if model.startswith("s2p"):
        fn, val, name = s2p_part(kind, v, model.split("_")[1])
        if info is not None:
            info.setdefault("parts", []).append({"label": el.get("label"), "file": name,
                                                 "catalogue_value": val})
        if fn is None:
            raise LookupError(f"no S2P for {kind} {v}")
        return fn(f)
    if kind == "C":
        if model == "bracket":
            return _cap_rlc(v, f, 0.5e-9, 0.3)
        return _cap_rlc(v, f, GJM15_ESL_NH * 1e-9, GJM15_ESR_OHM)
    if model == "bracket":
        zl = 1j * w * v + w * v / 20.0
        zc = 1 / (1j * w * 0.1e-12)
        return zl * zc / (zl + zc)
    return _coilcraft(CC_HP if model == "cc_hp" else CC_CS, v * 1e9, f)


def fit_gjm15(values_pf=(0.5, 1.0, 1.1, 2.0, 5.1, 10, 22, 47)) -> list:
    """Reproduce GJM15_ESL_NH / GJM15_ESR_OHM from the S2P library."""
    rows = []
    for c in values_pf:
        fn, val, name = s2p_part("C", c * 1e-12, "lqw")
        if fn is None:
            continue
        f = np.linspace(0.3e9, 20e9, 4000)
        z = fn(f)
        sg = np.where(np.diff(np.sign(z.imag)) > 0)[0]
        srf = float(f[sg[0]]) if sg.size else None
        esl = 1 / ((2 * np.pi * srf) ** 2 * val * 1e-12) if srf else None
        band = (f > 0.7e9) & (f < 6e9)
        rows.append({"file": name, "c_pf": val, "srf_ghz": srf and round(srf / 1e9, 2),
                     "esl_nh": esl and round(esl * 1e9, 3),
                     "esr_ohm_median": round(float(np.median(z.real[band])), 3)})
    return rows


def l_part_card(l_nh: float, models=("cc_hp", "cc_cs", "bracket", "s2p_lqw", "s2p_lqg"),
                freqs=(0.9e9, 1.94e9, 5.5e9)) -> list:
    """Effective L and Q of each model at a few frequencies, plus the SRF."""
    out = []
    el = {"kind": "L", "value_si": l_nh * 1e-9}
    fs = np.linspace(0.3e9, 20e9, 6000)
    for m in models:
        info: dict = {}
        try:
            z = element_z(el, np.asarray(freqs), m, info)
            zz = element_z(el, fs, m)
        except LookupError:
            continue
        sg = np.where(np.diff(np.sign(zz.imag)) < 0)[0]
        out.append({"model": m, "file": (info.get("parts") or [{}])[0].get("file"),
                    "srf_ghz": round(float(fs[sg[0]]) / 1e9, 2) if sg.size else ">20",
                    **{f"L_eff_nH@{f / 1e9:g}": round(float(zi.imag / (2 * np.pi * f) * 1e9), 3)
                       for f, zi in zip(freqs, z)},
                    **{f"Q@{f / 1e9:g}": round(float(zi.imag / zi.real), 1)
                       for f, zi in zip(freqs, z)}})
    return out
