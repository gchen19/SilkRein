"""Passive LC ladder: denormalization from the prototype and its frequency response.

Split out of :mod:`filter_synthesis` (SR-1681); re-exported there.
"""
from __future__ import annotations

import numpy as np

# --- passive LC ladders -------------------------------------------------------
#
# A ladder is a list of branch dicts:
#   {"position": "series"|"shunt",
#    "connection": "series"|"parallel",       # how elements combine in-branch
#    "elements": [{"type": "L"|"C", "value": <H|F>}, ...]}


def _ladder_denormalize(g: list, kind: str, r0: float,
                        wc: float, w0: float = 0.0, dw: float = 0.0) -> list:
    """Shunt-first LP prototype → denormalized LP/HP/BP/BS ladder."""
    out = []
    for k, gk in enumerate(g, start=1):
        shunt = k % 2 == 1
        if kind == "lowpass":
            if shunt:
                els, conn = [{"type": "C", "value": gk / (r0 * wc)}], "series"
            else:
                els, conn = [{"type": "L", "value": gk * r0 / wc}], "series"
        elif kind == "highpass":
            if shunt:
                els, conn = [{"type": "L", "value": r0 / (gk * wc)}], "series"
            else:
                els, conn = [{"type": "C", "value": 1.0 / (gk * r0 * wc)}], "series"
        elif kind == "bandpass":
            if shunt:  # shunt parallel-LC (resonant at ω0)
                els = [{"type": "C", "value": gk / (dw * r0)},
                       {"type": "L", "value": dw * r0 / (gk * w0 ** 2)}]
                conn = "parallel"
            else:      # series series-LC
                els = [{"type": "L", "value": gk * r0 / dw},
                       {"type": "C", "value": dw / (gk * r0 * w0 ** 2)}]
                conn = "series"
        elif kind == "bandstop":
            if shunt:  # shunt series-LC
                els = [{"type": "L", "value": r0 / (gk * dw)},
                       {"type": "C", "value": gk * dw / (r0 * w0 ** 2)}]
                conn = "series"
            else:      # series parallel-LC
                els = [{"type": "L", "value": gk * r0 * dw / w0 ** 2},
                       {"type": "C", "value": 1.0 / (gk * r0 * dw)}]
                conn = "parallel"
        else:
            raise ValueError(f"unknown kind {kind!r}")
        out.append({"position": "shunt" if shunt else "series",
                    "connection": conn, "elements": els})
    return out


def _ladder_response(branches: list, freq_hz: np.ndarray,
                     rs: float, rl: float) -> np.ndarray:
    """|H| via ABCD cascade; H = Vout/Vsource with source/load resistors.

    Normalized so the passband ideal (the rl/(rs+rl) divider) reads 0 dB.
    Evaluated marginally off the jω axis (σ = 1e-9·ω) so an ideal parallel
    LC hitting exact resonance on a grid point can't divide by zero.
    """
    s = (1e-9 + 1j) * 2 * np.pi * freq_hz
    a = np.ones_like(s)
    b = np.zeros_like(s)
    c = np.zeros_like(s)
    d = np.ones_like(s)
    for br in branches:
        zs = [s * el["value"] if el["type"] == "L" else 1.0 / (s * el["value"])
              for el in br["elements"]]
        if br["connection"] == "series":
            z = sum(zs)
        else:
            z = 1.0 / sum(1.0 / zi for zi in zs)
        if br["position"] == "series":
            b = b + a * z
            d = d + c * z
        else:
            y = 1.0 / z
            a = a + b * y
            c = c + d * y
    h = rl / ((a * rl + b) + rs * (c * rl + d))
    return np.abs(h) / (rl / (rs + rl))
