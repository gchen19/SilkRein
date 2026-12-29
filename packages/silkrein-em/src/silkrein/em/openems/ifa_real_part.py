"""#82 (SR-3398) — the L match's two 0402 parts graded as real parts, beside ideal.

:mod:`.ifa_lumped_match` and the gate's ``match: "lumped"`` cascade IDEAL
elements: no ESR, no SRF, no pad or via parasitics. SR-3394
(``design/openems_real_part_match_2026-12-08.md``) graded the 12 emitted
matches of rounds 3-9 through real-part models: below 2.5 GHz the models are
worth 0.5-3.9 Ω of antenna-plane error and flip nothing that was not already
inside the noise, while at 5.5 GHz they are worth 21-72 Ω and every wifi5
board flips PASS→REFUSED under a realistic 0.04 pF pad alone.

``parts_model="typical_0402"`` is that study's ``cc_hp`` model plus the board
parasitics, in numpy (the cascade matched scikit-rf to 3e-12 Ω; no new
dependency):

* **L** — the Coilcraft 0402HP equivalent circuit (Doc 158-22),
  Z = R2 + [C ∥ (k√f + (R1 ∥ jωL))], the nearest tabulated row with L set to
  the nominal value. R1 is read in kΩ (the PDF's unit glyph is mangled; on
  that reading Q and SRF sit within Coilcraft's own model-vs-fixture spread).
* **C** — C + 0.32 nH ESL + 0.22 Ω ESR, fitted to Murata's GJM15 S2P files.
* **Pads** — a shunt C per signal pad at the node it lands on (two for a
  series part, one for a shunt part), from the stackup: a 0.6 mm square pad
  over the ground, parallel plate × :data:`PAD_FRINGE` — 0.04 pF on the
  reference 1.0 mm FR4 stack. The antenna-side pads may already be partly in
  the gate's FDTD copper, so this is an upper bound.
* **Via** — the shunt part's ground via in series with it,
  0.2·h·(ln(4h/d) + 1) nH — 0.7 nH for a 0.3 mm drill through 1.0 mm.

**On the gate it is report-only**: ``passed`` stays the ideal grade, and
:func:`real_part_report` puts the typical one beside it with the ``REAL-PART
SENSITIVE`` flag (raised on a verdict flip, on an antenna-plane |ΔZ(f0)| over
the tuner's robustness radius, or on a part whose SRF is below 1.5 × the band's
top). On a tune the pick and ``emit_match`` read it since #150
(:mod:`.ifa_match_search`).
"""
from __future__ import annotations

import math

import numpy as np

__all__ = [
    "PARTS_MODELS",
    "cascade_real",
    "check_parts_model",
    "equivalent_z_error",
    "network_loss_db",
    "parasitics_for_stack",
    "part_srf_hz",
    "part_z",
    "real_part_report",
]

PARTS_MODELS = ("ideal", "typical_0402")

#: Coilcraft 0402HP SPICE rows: L nH → (R1 kΩ, R2 Ω, C pF, k). Transcribed
#: from Doc 158-22 (rev 04/29/26), the rows near the values L matches use.
CC_HP = {
    1.0: (6, 0.038, 0.030, 2.70e-6), 2.0: (5, 0.038, 0.050, 5.22e-6),
    2.2: (4, 0.038, 0.040, 5.70e-6), 2.4: (13, 0.042, 0.044, 6.20e-6),
    2.7: (11, 0.056, 0.044, 6.46e-6), 3.3: (15, 0.045, 0.032, 7.80e-6),
    5.6: (1, 0.048, 0.032, 1.27e-5), 6.2: (15, 0.050, 0.047, 1.43e-5),
    6.8: (15, 0.055, 0.049, 1.65e-5), 7.5: (12, 0.080, 0.051, 2.04e-5),
    22.0: (22, 0.160, 0.035, 6.28e-5),
}
#: GJM15 (0402 C0G) parasitics fitted to Murata's S2P files over 0.5-47 pF:
#: ESL 0.29-0.36 nH, median ESR 0.17-0.30 Ω over 0.7-6 GHz.
GJM15_ESL_NH = 0.32
GJM15_ESR_OHM = 0.22
#: The emitted 0402 land (``ifa_lumped_match._PAD``) and the shunt via's drill.
PAD_SIDE_MM = 0.6
VIA_DRILL_MM = 0.3
#: Fringing over the parallel-plate C of a 0.6 mm pad: SR-3394 put it at
#: "roughly 2.5×, about 0.04 pF" on 1.0 mm FR4 εr 4.4; 2.85 lands that stack on
#: the 0.04 pF its tables were graded with.
PAD_FRINGE = 2.85
#: A part whose self-resonance is below this × the band's top edge is flagged.
SRF_MARGIN = 1.5
_EPS0 = 8.854187817e-12
REPORT_ONLY = "report-only (#82): the gate's verdict is the ideal grade"


def check_parts_model(parts_model: str) -> str:
    """The model name, or ``ValueError`` naming the ones there are."""
    if parts_model not in PARTS_MODELS:
        msg = f"parts_model must be one of {PARTS_MODELS}, got {parts_model!r}"
        raise ValueError(msg)
    return parts_model


def part_z(el: dict, f_hz, model: str = "typical_0402") -> np.ndarray:
    """The two-terminal impedance of one element (``kind`` L / C,
    ``value_si``) under ``model``. ``row_si`` is the inductance the circuit is
    taken for when it is not ``value_si``: the nominal one of a part off its value."""
    f = np.asarray(f_hz, dtype=float)
    w = 2.0 * np.pi * f
    v = float(el["value_si"])
    if model == "ideal":
        return 1j * w * v if el["kind"] == "L" else 1.0 / (1j * w * v)
    if el["kind"] == "C":
        return GJM15_ESR_OHM + 1j * w * GJM15_ESL_NH * 1e-9 + 1.0 / (1j * w * v)
    l_nh = float(el.get("row_si") or v) * 1e9
    r1k, r2, c_pf, k = CC_HP[min(CC_HP, key=lambda row: abs(math.log(row / l_nh)))]
    zl = 1j * w * v
    zb = k * np.sqrt(f) + r1k * 1e3 * zl / (r1k * 1e3 + zl)
    zc = 1.0 / (1j * w * c_pf * 1e-12)
    return r2 + zb * zc / (zb + zc)


def part_srf_hz(el: dict, model: str = "typical_0402",
                f_max_hz: float = 40e9) -> float | None:
    """The part's self-resonance (where Im Z changes sign), or ``None`` when
    it is above ``f_max_hz`` or the model is ideal."""
    if model == "ideal":
        return None
    f = np.linspace(0.1e9, f_max_hz, 4000)
    x = part_z(el, f, model).imag
    flip = np.where(np.diff(np.sign(x)) != 0)[0]
    return float(f[flip[0]]) if flip.size else None


def parasitics_for_stack(h_mm: float, eps_r: float) -> dict:
    """Pad C (pF per pad) and shunt-via L (nH) for a pad ``h_mm`` over its
    ground in a dielectric of ``eps_r``."""
    area = (PAD_SIDE_MM * 1e-3) ** 2
    pad_pf = _EPS0 * eps_r * area / (h_mm * 1e-3) * PAD_FRINGE * 1e12
    via_nh = 0.2 * h_mm * (math.log(4.0 * h_mm / VIA_DRILL_MM) + 1.0)
    return {"pad_pf": round(pad_pf, 4), "via_nh": round(via_nh, 3),
            "h_mm": h_mm, "eps_r": eps_r}


def _par(a, b):
    return a * b / (a + b)


def cascade_real(f_hz, z_load, elements: list, *, model: str = "typical_0402",
                 pad_pf: float = 0.0, via_nh: float = 0.0) -> np.ndarray:
    """``Z_in(f)`` through ``elements`` (source → antenna) with each part under
    ``model``, ``pad_pf`` at every signal pad's node and ``via_nh`` in series
    with a shunt part. ``model="ideal"`` with no pad / via is
    :func:`~.chip_matching.cascade_input_impedance`."""
    f = np.asarray(f_hz, dtype=float)
    w = 2.0 * np.pi * f
    z = np.asarray(z_load, dtype=complex) * np.ones_like(f)
    pads = 0          # pads waiting at the node being walked (antenna → source)

    def node(z, n):
        return _par(z, 1.0 / (1j * w * n * pad_pf * 1e-12)) if pad_pf and n else z

    for el in reversed(elements):
        ze = part_z(el, f, model)
        pads += 1
        if el["role"] == "shunt":
            z = _par(z, ze + 1j * w * via_nh * 1e-9)
        else:
            z = node(z, pads) + ze
            pads = 1
    return node(z, pads)


def equivalent_z_error(f0_hz: float, z_ant_f0: complex, z_in_f0: complex,
                       elements: list) -> float:
    """The antenna-plane impedance error a real-part network is worth: the
    IDEAL network peeled off ``z_in_f0`` (source → antenna) against the
    antenna's own ``Z(f0)``. Comparable with ``ROBUST_Z_OHM``."""
    w = 2.0 * math.pi * f0_hz
    z = complex(z_in_f0)
    for el in elements:
        ze = (1j * w * el["value_si"] if el["kind"] == "L"
              else 1.0 / (1j * w * el["value_si"]))
        z = 1.0 / (1.0 / z - 1.0 / ze) if el["role"] == "shunt" else z - ze
    return abs(z - complex(z_ant_f0))


def network_loss_db(f_hz, z_load, elements: list, *, model: str = "typical_0402",
                    via_nh: float = 0.0) -> np.ndarray:
    """What the two parts dissipate, P_in / P_load in dB, mismatch aside: the
    walk antenna → source carrying V and I. Pads are lossless and left out."""
    f = np.asarray(f_hz, dtype=float)
    w = 2.0 * np.pi * f
    v = np.asarray(z_load, dtype=complex) * np.ones_like(f)    # I_load = 1 A
    i = np.ones_like(v)
    p_load = np.real(v)
    for el in reversed(elements):
        ze = part_z(el, f, model)
        if el["role"] == "shunt":
            i = i + v / (ze + 1j * w * via_nh * 1e-9)
        else:
            v = v + i * ze
    return 10.0 * np.log10(np.real(v * np.conj(i)) / p_load)


def real_part_report(f_hz, z_ohm, elements: list, *, f0_hz: float, band_hz,
                     stack: tuple, judge, ideal: dict, z_tol_ohm: float | None,
                     model: str = "typical_0402", mode: str = REPORT_ONLY) -> dict:
    """The typical grading of ``elements`` beside the ``ideal`` one.

    ``judge(z_in)`` grades a matched sweep the way the caller's verdict does
    and returns ``{passed, covered_frac, worst_db, …}``; ``ideal`` is that
    grade of the ideal cascade. ``stack`` is ``(eps_r, h_mm)`` of the pads'
    dielectric. ``sensitive`` is raised on any of the three triggers and is never
    a refusal by itself; ``mode`` says who reads the typical grade.
    ``z_tol_ohm=None`` reports |ΔZ(f0)| and does not trigger on it: the values were
    picked with that shift in the cascade (#150)."""
    f = np.asarray(f_hz, dtype=float)
    z = np.asarray(z_ohm, dtype=complex)
    eps_r, h_mm = (float(v) for v in stack)
    par = parasitics_for_stack(h_mm, eps_r)
    zin = cascade_real(f, z, elements, model=model, pad_pf=par["pad_pf"],
                       via_nh=par["via_nh"])
    typ = judge(zin)
    k0 = int(np.argmin(np.abs(f - f0_hz)))
    dz = equivalent_z_error(f[k0], z[k0], zin[k0], elements)
    top = max(band_hz) if band_hz else f0_hz
    srf = [{"label": el.get("label"), "role": el["role"],
            "srf_hz": part_srf_hz(el, model)} for el in elements]
    low_srf = [s for s in srf if s["srf_hz"] is not None and s["srf_hz"] < SRF_MARGIN * top]
    triggers = []
    if bool(typ.get("passed")) != bool(ideal.get("passed")):
        triggers.append(f"verdict flips: ideal {'PASS' if ideal.get('passed') else 'REFUSED'}, "
                        f"{model} {'PASS' if typ.get('passed') else 'REFUSED'}")
    if z_tol_ohm is not None and dz > z_tol_ohm:
        triggers.append(f"antenna-plane |ΔZ(f0)| {dz:.1f} Ω > {z_tol_ohm:g} Ω")
    triggers += [f"{s['label']} SRF {s['srf_hz'] / 1e9:.2f} GHz < {SRF_MARGIN:g}x the "
                 f"band top {top / 1e9:.2f} GHz" for s in low_srf]
    loss = network_loss_db(f, z, elements, model=model, via_nh=par["via_nh"])
    inb = (f >= min(band_hz)) & (f <= max(band_hz)) if band_hz else f == f[k0]
    return {
        "parts_model": model,
        "mode": mode,
        "parasitics": {**par, "note": "pad C at every signal node, via L in series "
                                      "with the shunt part; the antenna-side pads may "
                                      "already be in the FDTD copper — an upper bound"},
        "ideal": {k: ideal.get(k) for k in ("passed", "covered_frac", "worst_db")},
        "typical": {k: typ.get(k) for k in ("passed", "covered_frac", "worst_db", "reasons")
                    if k in typ},
        "z_in_at_f0_ohm": [round(float(zin[k0].real), 2), round(float(zin[k0].imag), 2)],
        "z_error_ohm": round(dz, 2),
        "z_tol_ohm": z_tol_ohm,
        "srf": [{**s, "srf_hz": s["srf_hz"] and round(s["srf_hz"])} for s in srf],
        "loss_db_at_f0": round(float(loss[k0]), 3),
        "loss_db_max_in_band": round(float(loss[inb].max()), 3) if inb.any() else None,
        "sensitive": bool(triggers),
        "triggers": triggers,
    }
