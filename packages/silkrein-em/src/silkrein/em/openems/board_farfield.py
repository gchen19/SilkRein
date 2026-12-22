"""The far field of a board file: gain and efficiency, not only |S11|.

:func:`~.run_ports.simulate_ports` returned S-parameters, so every verdict on a
real board graded the match alone. That is the one figure a lossy surrounding
*improves*: a hand or a glass cover damps the resonance, |S11| gets deeper and
the antenna radiates less. Bodies around a board (:mod:`.bodies`) are only
honest beside the efficiency, so the same solve can record both.

The near-field box sits on the mesh boundary inside the absorber, so it encloses
the bodies: power they absorb is lost to ``radiation_efficiency``, as it is to a
range antenna.
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np

from .absorber import absorber_cells
from .farfield import MM_TO_M, farfield_metrics, pattern_cut

__all__ = ["board_farfield", "ecc_from_fields", "link_figures", "open_farfield"]

#: File of the complex pattern kept beside a solve's port dumps, for the ECC.
FIELDS_FILE = "farfield_port{port}.npz"
N_THETA, N_PHI = 37, 73                       # 5 degrees both ways


def open_farfield(fdtd: Any, farfield_hz: list | None, boundary: str, *,
                  window_hz: tuple = (0.0, math.inf)) -> tuple:
    """``(nf2ff box or None, refusal or None)``. After meshing, before the run: a
    frequency outside ``window_hz``, the swept band, was hardly excited, and its
    efficiency is a ratio of two nothings."""
    if farfield_hz is None or (isinstance(farfield_hz, (list, tuple)) and not farfield_hz):
        return None, None
    try:
        ok = all(window_hz[0] <= float(f) <= window_hz[1] for f in farfield_hz)
    except (TypeError, ValueError):
        ok = False
    if not ok:
        return None, {"ok": False, "refused": "farfield_hz", "error": (
            f"farfield_hz must be a list of frequencies in Hz inside the sweep "
            f"{window_hz[0]:g} to {window_hz[1]:g}, got {farfield_hz!r}")}
    if not absorber_cells(boundary):
        return None, {"ok": False, "refused": "farfield_needs_pml", "error": (
            f"farfield_hz needs a PML boundary, got {boundary!r}: MUR reflects a "
            "radiator's own field back and the efficiency read there is not one")}
    return fdtd.CreateNF2FFBox(), None


def _port_terms(port: Any, path: str, f_hz: float, z_ref_ohm: float) -> tuple:
    f = np.atleast_1d(float(f_hz))
    port.CalcPort(path, f, ref_impedance=z_ref_ohm)
    s11 = float(np.abs(port.uf_ref / port.uf_inc)[0])
    return s11, float(np.real(0.5 * port.uf_inc * np.conj(port.if_inc))[0])


def board_farfield(nf2ff: Any, port: Any, path: str, farfield_hz: list | None,
                   model: Any, *, z_ref_ohm: float = 50.0) -> list[dict]:
    """One block per frequency: :func:`~.farfield.farfield_metrics`, the two
    principal cuts and :func:`link_figures` at 0 dBm. ⚠ Overwrites ``port``'s
    cached sweep, so call it after the sweep has been read."""
    if nf2ff is None or not farfield_hz:
        return []
    theta, phi = np.linspace(0, 180, N_THETA), np.linspace(0, 360, N_PHI)
    x0, y0, x1, y1 = model.board_bbox_mm
    centre = [0.5 * (x0 + x1) * MM_TO_M, 0.5 * (y0 + y1) * MM_TO_M,
              0.5 * model.total_height_mm * MM_TO_M]
    freqs = np.array([float(f) for f in farfield_hz])
    ff = nf2ff.CalcNF2FF(path, freqs, theta, phi, center=centre)
    out = []
    for i, f in enumerate(freqs):
        s11, p_inc = _port_terms(port, path, f, z_ref_ohm)
        m = farfield_metrics(ff, freq_index=i, p_incident_w=p_inc, s11_lin=s11)
        out.append({**m, "freq_hz": float(f), "s11_db": round(20 * math.log10(max(s11, 1e-9)), 2),
                    "cut_phi0": pattern_cut(ff, freq_index=i, phi_deg=0.0),
                    "cut_phi90": pattern_cut(ff, freq_index=i, phi_deg=90.0),
                    "at_0_dbm": link_figures(m, 0.0)})
    np.savez(Path(path) / FIELDS_FILE.format(port=getattr(port, "number", 0)),
             freq_hz=freqs, theta=np.radians(theta), phi=np.radians(phi),
             e_theta=np.asarray(ff.E_theta), e_phi=np.asarray(ff.E_phi))
    return out


def link_figures(metrics: dict, p_tx_dbm: float) -> dict:
    """TRP and peak EIRP for ``p_tx_dbm`` offered to the feed. Both include the
    mismatch; both are the antenna's alone, with no cable or front end."""
    eff, gain = metrics.get("total_efficiency"), metrics.get("realized_gain_dbi")
    ok = eff is not None and eff > 0
    return {"p_tx_dbm": p_tx_dbm,
            "trp_dbm": round(p_tx_dbm + 10 * math.log10(eff), 2) if ok else None,
            "eirp_dbm": round(p_tx_dbm + gain, 2) if gain is not None else None}


def ecc_from_fields(a: dict, b: dict, *, freq_index: int = 0) -> float:
    """Envelope correlation of two antennas from their complex far fields, for
    an isotropic, polarisation-balanced channel:
    ``|∬(E1·E2*)dΩ|² / (∬|E1|²dΩ · ∬|E2|²dΩ)``. Both must be about one phase
    centre. Exact whatever the loss, unlike the S-parameter formula, which holds
    only for lossless antennas."""
    th, ph = np.asarray(a["theta"], float), np.asarray(a["phi"], float)
    e1 = (np.asarray(a["e_theta"])[freq_index], np.asarray(a["e_phi"])[freq_index])
    e2 = (np.asarray(b["e_theta"])[freq_index], np.asarray(b["e_phi"])[freq_index])

    def integral(u: np.ndarray) -> complex:
        return np.trapezoid(np.trapezoid(u * np.sin(th)[:, None], ph, axis=1), th)

    cross = integral(e1[0] * np.conj(e2[0]) + e1[1] * np.conj(e2[1]))
    p1 = integral(np.abs(e1[0]) ** 2 + np.abs(e1[1]) ** 2).real
    p2 = integral(np.abs(e2[0]) ** 2 + np.abs(e2[1]) ** 2).real
    return float(abs(cross) ** 2 / (p1 * p2))
