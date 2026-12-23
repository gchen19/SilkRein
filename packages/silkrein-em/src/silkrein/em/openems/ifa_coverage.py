"""Band coverage at a bar (SR-2192): the question a radio brief asks, computed
from the run's own |S11| sweep, shared by the IFA tuner and the SR-767 gate.

The 2026-10-21 eval's three cellular/LoRa briefs asked for "902–928 MHz at
−10 dB" and "1.710–2.170 GHz at −6 dB". The tuner reported only
``bw_10db_hz`` — a width around the dip at one fixed bar, with no edges —
and the gate reported ``in_band_max_db`` and a width without edges, so every
−6 dB number in the eval was computed outside the tools with a hand-written
DFT of ``port_ut_1`` / ``port_it_1``. This module is that arithmetic, once:

* :func:`band_coverage` — which spans of a declared band sit at or below a
  bar, which do not, the covered fraction, the worst in-band point and the
  contiguous span at the bar around the in-band minimum (the gate's
  ``bandwidth_at_bar_hz``, now with edges), read over the whole sweep: it
  runs past the band when the match does (#287).
* :func:`series_element_for_x` / :func:`with_series_element` — the only
  pure-arithmetic lever on the series reactance: an ideal series C or L at
  the port adds ``1/(jωC)`` or ``jωL`` to the measured ``Z(f)``, so the
  element that cancels ``X`` at f0 and the coverage it would buy can be read
  off a sweep without another solve. What moves ``X`` geometrically is a
  measured question (``scripts/openems_2192_x_sweep.py``).

Pure numpy; no solver. Edges are linearly interpolated between sweep points
so a bar crossing between two grid points is placed, not snapped — on the
tuner's default grid (0.4 % of f0, 9.8 MHz at 2.44 GHz) snapping would
mis-state a BLE edge by up to 5 MHz of an 83.5 MHz band.
"""
from __future__ import annotations

import math

import numpy as np

#: Below this fraction of the band uncovered the band counts as covered —
#: one interpolated edge sitting a hair inside the band is not a gap.
_COVERED_EPS = 1e-6
#: A band edge this close to an end of the sweep, relative to it, is swept: the
#: float noise of a sweep asked for exactly the band (#636).
_SWEEP_EDGE_TOL = 1e-9
#: What :func:`sweep_gap` always says; the gate reads "measure again" off it.
SWEEP_GAP_MARK = "does not cover the declared band"


def unswept_spans(sweep_hz, band_hz) -> list[list[float]]:
    """The parts of ``band_hz`` outside ``sweep_hz`` (#636), low part first."""
    s0, s1 = (float(v) for v in sweep_hz)
    lo, hi = float(min(band_hz)), float(max(band_hz))
    below = [lo, min(hi, s0)] if lo < s0 * (1.0 - _SWEEP_EDGE_TOL) else None
    above = [max(lo, s1), hi] if hi > s1 * (1.0 + _SWEEP_EDGE_TOL) else None
    return [span for span in (below, above) if span]


def sweep_gap(sweep_hz, band_hz) -> str | None:
    """One sentence naming the part of the declared band a sweep leaves out, or
    ``None`` when it holds all of it (#636)."""
    spans = unswept_spans(sweep_hz, band_hz)
    if not spans:
        return None
    lo, hi = float(min(band_hz)), float(max(band_hz))
    missed = " and ".join(f"{a / 1e9:.5g}-{b / 1e9:.5g}" for a, b in spans)
    return (f"the sweep {sweep_hz[0] / 1e9:.5g}-{sweep_hz[1] / 1e9:.5g} GHz {SWEEP_GAP_MARK} "
            f"{lo / 1e9:.5g}-{hi / 1e9:.5g} GHz: {missed} GHz not swept")


def _cross(f0: float, s0: float, f1: float, s1: float, bar: float) -> float:
    """Frequency where the segment ``(f0, s0)-(f1, s1)`` crosses ``bar``."""
    if s1 == s0:
        return f0
    return f0 + (bar - s0) / (s1 - s0) * (f1 - f0)


def _spans_at_or_below(f: np.ndarray, s: np.ndarray, bar: float,
                       lo: float, hi: float) -> list[list[float]]:
    """Contiguous spans of ``[lo, hi]`` where ``s <= bar``, edges
    interpolated to the crossing and clipped to the band."""
    below = s <= bar
    spans: list[list[float]] = []
    n = f.size
    k = 0
    while k < n:
        if not below[k]:
            k += 1
            continue
        a = k
        while k + 1 < n and below[k + 1]:
            k += 1
        b = k
        left = f[a] if a == 0 else _cross(f[a - 1], s[a - 1], f[a], s[a], bar)
        right = f[b] if b == n - 1 else _cross(f[b], s[b], f[b + 1], s[b + 1], bar)
        left, right = max(float(left), lo), min(float(right), hi)
        if right > left:
            spans.append([left, right])
        k += 1
    return spans


def _gaps(spans: list[list[float]], lo: float, hi: float) -> list[list[float]]:
    out: list[list[float]] = []
    cursor = lo
    for a, b in spans:
        if a > cursor:
            out.append([cursor, a])
        cursor = max(cursor, b)
    if cursor < hi:
        out.append([cursor, hi])
    return out


def band_coverage(freq_hz, s11_db, *, bar_db: float,
                  band_hz: list | tuple | None = None,
                  f0_hz: float | None = None) -> dict:
    """Where a sweep sits at or below ``bar_db`` across ``band_hz``.

    ``band_hz=None`` means no band was declared: the spans are reported
    across the whole sweep window and ``covered_frac`` / ``worst_db`` are
    ``None`` (there is nothing to take a fraction or a maximum over), so a
    caller can still read the edges at its bar around f0. ``f0_hz`` picks
    which span is ``edges_at_bar_hz`` when the band's minimum is not the
    interesting one; the default is the span containing the in-band minimum,
    which is what the gate's ``bandwidth_at_bar_hz`` always was.

    ``covered_spans_hz`` / ``uncovered_spans_hz`` stop at the band.
    ``edges_at_bar_hz`` / ``bandwidth_at_bar_hz`` do NOT (#287): they are the
    antenna's own width at the bar, so ``edges - band`` is the margin against
    detuning. ``bandwidth_clipped_by_sweep`` is True when that span runs into
    an end of the sweep: the width is then a lower bound.

    Returns ``{band_hz, bar_db, declared, covered, covered_frac,
    covered_spans_hz, uncovered_spans_hz, worst_db, worst_f_hz, min_db,
    f_min_hz, edges_at_bar_hz, bandwidth_at_bar_hz,
    bandwidth_clipped_by_sweep, n_points_in_band, sweep_hz,
    band_clipped_by_sweep}``.
    """
    f = np.asarray(freq_hz, dtype=float)
    s = np.asarray(s11_db, dtype=float)
    if f.size < 2 or f.size != s.size:
        msg = "a sweep needs >= 2 matching frequency / |S11| samples"
        raise ValueError(msg)
    bar = float(bar_db)
    declared = band_hz is not None
    if declared:
        lo, hi = float(min(band_hz)), float(max(band_hz))
    else:
        lo, hi = float(f[0]), float(f[-1])
    out: dict = {
        "band_hz": [lo, hi] if declared else None,
        "bar_db": bar,
        "declared": declared,
        "sweep_hz": [float(f[0]), float(f[-1])],
        "band_clipped_by_sweep": bool(unswept_spans([f[0], f[-1]], [lo, hi])),
    }
    in_band = (f >= lo) & (f <= hi)
    n_in = int(np.count_nonzero(in_band))
    out["n_points_in_band"] = n_in
    if n_in == 0:
        out.update({"covered": None, "covered_frac": None,
                    "covered_spans_hz": [], "uncovered_spans_hz": [[lo, hi]],
                    "worst_db": None, "worst_f_hz": None, "min_db": None,
                    "f_min_hz": None, "edges_at_bar_hz": None,
                    "bandwidth_at_bar_hz": None,
                    "bandwidth_clipped_by_sweep": False,
                    "note": (f"the sweep {f[0]/1e9:.4g}-{f[-1]/1e9:.4g} GHz has "
                             f"no point inside {lo/1e9:.4g}-{hi/1e9:.4g} GHz")})
        return out
    spans = _spans_at_or_below(f, s, bar, lo, hi)
    gaps = _gaps(spans, lo, hi)
    width = hi - lo
    covered_hz = sum(b - a for a, b in spans)
    frac = (covered_hz / width) if width > 0 else (1.0 if spans else 0.0)
    kmin = int(np.argmin(np.where(in_band, s, np.inf)))
    kmax = int(np.argmax(np.where(in_band, s, -np.inf)))
    # The span at the bar around the in-band minimum (the gate's
    # `bandwidth_at_bar_hz`), or around f0 when asked and f0 is covered.
    anchor = float(f[kmin])
    if f0_hz is not None and any(a <= f0_hz <= b for a, b in spans):
        anchor = float(f0_hz)
    f_lo, f_hi = float(f[0]), float(f[-1])
    edges = next(([a, b] for a, b in _spans_at_or_below(f, s, bar, f_lo, f_hi)
                  if a - 1e-9 <= anchor <= b + 1e-9), None)
    out.update({
        "covered_spans_hz": spans,
        "uncovered_spans_hz": gaps,
        "min_db": round(float(s[kmin]), 2),
        "f_min_hz": float(f[kmin]),
        "edges_at_bar_hz": edges,
        "bandwidth_at_bar_hz": (edges[1] - edges[0]) if edges else None,
        "bandwidth_clipped_by_sweep": bool(
            edges and (edges[0] <= f_lo or edges[1] >= f_hi)),
    })
    if declared:
        out.update({
            "covered": bool(frac >= 1.0 - _COVERED_EPS),
            "covered_frac": round(frac, 4),
            "worst_db": round(float(s[kmax]), 2),
            "worst_f_hz": float(f[kmax]),
        })
    else:
        out.update({"covered": None, "covered_frac": None,
                    "worst_db": None, "worst_f_hz": None})
    return out


def coverage_of_resonance(resonance: dict | None) -> dict | None:
    """The coverage block a solve carries, or ``None`` (a stub, or a result
    recorded before SR-2192)."""
    if not resonance:
        return None
    return resonance.get("coverage")


def series_element_for_x(f_hz: float, x_ohm: float) -> dict:
    """The ideal series element at the port that cancels a series reactance
    ``x_ohm`` at ``f_hz``: a capacitor for ``X > 0`` (``C = 1/(2πf·X)``), an
    inductor for ``X < 0`` (``L = −X/(2πf)``). One element, one frequency:
    it cancels X at f0 only, and the sweep after it is what
    :func:`with_series_element` says. The eval's A board sat at
    50 + j35 Ω at 2.44 GHz — that is a 1.86 pF series C."""
    w = 2.0 * math.pi * float(f_hz)
    x = float(x_ohm)
    if abs(x) < 1e-9:
        return {"kind": None, "value": None, "x_ohm": x,
                "note": "X is already ~0 at this frequency"}
    if x > 0:
        return {"kind": "capacitor", "value": 1.0 / (w * x), "unit": "F",
                "x_ohm": x, "note": f"{1e12 / (w * x):.3g} pF in series"}
    return {"kind": "inductor", "value": -x / w, "unit": "H", "x_ohm": x,
            "note": f"{-x / w * 1e9:.3g} nH in series"}


def with_series_element(freq_hz, re_z_ohm, im_z_ohm, *, kind: str,
                        value: float, z0: float = 50.0) -> dict:
    """``Z(f)`` with an ideal series element at the port, and its |S11|.
    ``kind`` is ``"capacitor"`` (``value`` in F) or ``"inductor"`` (H)."""
    f = np.asarray(freq_hz, dtype=float)
    z = np.asarray(re_z_ohm, dtype=float) + 1j * np.asarray(im_z_ohm, dtype=float)
    w = 2.0 * np.pi * f
    if kind == "capacitor":
        z = z - 1j / (w * float(value))
    elif kind == "inductor":
        z = z + 1j * w * float(value)
    else:
        msg = f"kind must be 'capacitor' or 'inductor', got {kind!r}"
        raise ValueError(msg)
    s11 = (z - z0) / (z + z0)
    with np.errstate(divide="ignore"):
        s11_db = 20.0 * np.log10(np.maximum(np.abs(s11), 1e-12))
    return {"f_hz": f, "re_z_ohm": np.real(z), "im_z_ohm": np.imag(z),
            "s11_db": s11_db}


def coverage_rank(coverage: dict | None) -> tuple:
    """The leading part of the tuner's ranking key when a band is declared
    (SR-2192): more of the band covered first, then the shallower worst point
    deeper. A solve with no coverage block (recorded before SR-2192, or a
    sweep that missed the band) ranks last on both."""
    if not coverage or coverage.get("covered_frac") is None:
        return (1.0, 0.0)
    return (round(1.0 - float(coverage["covered_frac"]), 4),
            round(float(coverage["worst_db"]), 2))


def describe_coverage(cov: dict | None) -> str:
    """One line for a reason string."""
    if not cov or not cov.get("declared"):
        return "no band declared"
    lo, hi = cov["band_hz"]
    if cov.get("covered_frac") is None:
        return f"the sweep did not reach {lo/1e9:.4g}-{hi/1e9:.4g} GHz"
    gaps = ", ".join(f"{a/1e6:.1f}-{b/1e6:.1f} MHz"
                     for a, b in cov["uncovered_spans_hz"])
    return (f"{cov['covered_frac'] * 100:.1f} % of {lo/1e9:.4g}-{hi/1e9:.4g} GHz "
            f"at or below {cov['bar_db']:g} dB (worst {cov['worst_db']:+.2f} dB at "
            f"{cov['worst_f_hz']/1e6:.1f} MHz"
            + (f"; uncovered {gaps}" if gaps else "") + ")")


#: The name of the declared-band control check (SR-2649).
BAND_CHECK_NAME = "band_covered_at_bar"


def band_coverage_check(cov: dict | None, *,
                        bar_declared: bool | None = None) -> dict | None:
    """The ``control.checks`` entry for a declared band (SR-2649), graded from
    the coverage block the solve already carries; ``None`` when no band was
    declared, so the check is absent rather than vacuously green.

    ``matched_at_f0`` grades one frequency: on the SR-2504 ladder the BLE arm
    × 0.90 resonated at 2.559 GHz, above the 2.400-2.4835 GHz band, and
    still read −11.09 dB at f0 because the shortened arm's skirt is wide. This
    grades every in-band point at the coverage block's own bar
    (``s11_max_db``, −10 dB when not given). A band the sweep does not
    reach, or reaches only in part, fails: an unseen span is not covered.

    ``bar_declared`` says whether the caller stated the bar (``False``: it is
    the −10 dB default, which is stricter than ``openems_antenna_gate``'s
    −6 dB default); ``None`` does not say.
    """
    if not cov or not cov.get("declared"):
        return None
    bar = cov.get("bar_db")
    src = {True: "declared s11_max_db", False: (
        "s11_max_db not given: the matched_at_f0 bar; openems_antenna_gate "
        "defaults to -6 dB"), None: "s11_max_db"}[bar_declared]
    clipped = (" — the sweep does not span the whole band, and an unswept "
               "span counts as uncovered" if cov.get("band_clipped_by_sweep")
               else "")
    return {"name": BAND_CHECK_NAME,
            "pass": cov.get("covered") is True,
            "detail": (f"{describe_coverage(cov)}; bar {bar:g} dB ({src}). "
                       f"Every in-band point is graded, not f0 alone: an "
                       f"out-of-band resonance whose skirt reaches f0 passes "
                       f"matched_at_f0 and fails this" + clipped)}


def single_frequency_note(cov: dict | None) -> str:
    """The suffix ``matched_at_f0``'s detail carries (SR-2649): one frequency,
    and where the band is graded — or that it is not."""
    if cov and cov.get("declared"):
        return f" | one frequency only; the declared band is {BAND_CHECK_NAME}"
    return (" | SINGLE FREQUENCY: no band_hz was declared, so nothing about a "
            "band is graded — a detuned arm whose resonance sits outside the "
            "band can pass this on its skirt (BLE arm x0.90, f_res "
            "2.559 GHz, -11.09 dB at f0). Declare band_hz (and s11_max_db) "
            f"for {BAND_CHECK_NAME}")
