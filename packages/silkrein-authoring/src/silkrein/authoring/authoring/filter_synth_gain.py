"""What :func:`synthesize_filter` was asked for: the request's keys and its passband gain.

``gain`` is the magnitude of the whole filter's passband gain, not one stage's (#863).
Only the MFB stages can amplify; they share it equally. Where it is measured is where
each stage's own gain is defined: at d.c. for a low-pass, well above the corner for a
high-pass, at the centre for a band-pass.
"""
from __future__ import annotations

import difflib
import math
from collections.abc import Callable

import numpy as np

#: How far the realized passband gain may be from the one asked.
GAIN_TOL_DB = 0.5
#: How much of its 2 Q^2 limit a band-pass stage is asked to carry.
_MOST_OF_2Q2 = 0.95

_REQUEST_KEYS = frozenset({
    "kind", "family", "topology", "cutoff_hz", "center_hz", "bandwidth_hz", "order",
    "stopband_hz", "stopband_atten_db", "ripple_db", "impedance_ohm", "gain", "e_series",
    "include_terminations", "corner_tol", "signal", "opamp", "supply", "design"})
_NESTED_KEYS = {
    "e_series": frozenset({"r", "c", "l"}),
    "signal": frozenset({"v_peak", "bias_v", "f_max_hz"}),
    "supply": frozenset({"vcc", "vee"}),
    "design": frozenset({"snr_db", "offset_budget_v", "gain_error", "supply_ripple_vpp",
                         "power_budget_w", "load_ohm"}),
}


def _refuse_unknown(given: dict, known: frozenset, what: str) -> None:
    unknown = sorted(str(k) for k in given if k not in known)
    if not unknown:
        return
    named = []
    for key in unknown:
        near = difflib.get_close_matches(key.lower(), sorted(known), 1, 0.6)
        named.append(f"{key} (did you mean {near[0]}?)" if near else key)
    msg = f"unknown {what} key(s): {', '.join(named)}; known: {', '.join(sorted(known))}"
    raise ValueError(msg)


def check_request_keys(req: dict) -> None:
    """A misspelt key read as its default is a wrong filter with no warning.
    ``opamp`` has its own check: a key nothing reads is named in ``warnings``."""
    _refuse_unknown(req, _REQUEST_KEYS, "request")
    for name, known in _NESTED_KEYS.items():
        if isinstance(req.get(name), dict):
            _refuse_unknown(req[name], known, name)


def asked_gain(req: dict, kind: str, topology: str, order: int) -> float | None:
    """The passband gain asked for. A band-pass that names none is asked for unity at its
    centre (#1287); for any other kind that is ``None``. Refuses one the topology cannot
    build."""
    if req.get("gain") is None:
        return 1.0 if kind == "bandpass" else None
    gain = float(req["gain"])
    if not math.isfinite(gain) or gain <= 0:
        msg = (f"gain must be a magnitude above 0, got {req['gain']!r}: each mfb stage "
               "inverts, so the sign follows from the number of stages")
        raise ValueError(msg)
    if math.isclose(gain, 1.0, rel_tol=1e-9):
        return gain
    if topology != "mfb":
        way_out = ("Use topology 'mfb', or add a gain stage."
                   if kind in ("lowpass", "bandpass") else "Add a gain stage.")
        msg = (f"gain = {gain:g} is not available with topology {topology!r} "
               f"(unity gain). {way_out}")
        raise ValueError(msg)
    if kind == "lowpass" and order == 1:
        msg = (f"gain = {gain:g} is not available with a first-order mfb: its one real "
               "pole is a passive RC stage. Use order 2 or more, or add a gain stage.")
        raise ValueError(msg)
    return gain


def lowpass_stage_gain(gain: float | None, order: int) -> float:
    """Each MFB low-pass stage's share: one stage per pole pair, all at d.c."""
    return (gain or 1.0) ** (1.0 / max(order // 2, 1))


def default_gain_missed(req: dict, kind: str, ver: dict) -> list[str]:
    """The warning for a band-pass that named no gain and cannot have the default."""
    missed = [c for c in ver["checks"] if c["check"] == "passband_gain" and not c["ok"]]
    if kind != "bandpass" or req.get("gain") is not None or not missed:
        return []
    less = ": give request['gain'] to accept less" if req.get("topology") == "mfb" else ""
    said = ("no gain was asked, so unity at the centre is the target, and the band-pass has "
            f"{missed[0]['measured_db']:+.2f} dB there{less}")
    return [said]


def bandpass_stage_gains(gain: float, pairs: list, w0: float) -> list[float]:
    """Each MFB band-pass stage's own centre gain, for ``(w0, q)`` pairs.

    The stages are tuned to different centres, so at ``w0`` their product is below that
    of their centre gains; the shares make up for it. A stage carries less than 2 Q^2
    (its R3 is infinite there), so a low-Q stage gives its share to the others, and
    what none can carry shows in the gain check.
    """
    s = 1j * w0
    at_centre = math.prod(
        abs((s / (q * w)) / ((s / w) ** 2 + s / (q * w) + 1)) for w, q in pairs)
    left = gain / at_centre
    shares = [1.0] * len(pairs)
    order = sorted(range(len(pairs)), key=lambda i: pairs[i][1])
    for n, i in enumerate(order):
        shares[i] = min(left ** (1.0 / (len(pairs) - n)), _MOST_OF_2Q2 * 2 * pairs[i][1] ** 2)
        left /= shares[i]
    return shares


def nearest_gain(design: Callable, gain: float | None, *, can_trim: bool) -> tuple[list, dict]:
    """``design(gain)`` as ``(stages, verification)``. Where only the passband gain is
    out of tolerance, the preferred values are what missed it (E24 resistors, or a
    narrow band-pass whose stages moved apart): aim a little beside it and keep the
    closest result."""
    best = design(gain)
    failed = [c for c in best[1]["checks"] if not c["ok"]]
    if not can_trim or [c["check"] for c in failed] != ["passband_gain"]:
        return best

    def miss(got: tuple[list, dict]) -> tuple[bool, float]:
        checks = got[1]["checks"]
        return (any(not c["ok"] for c in checks if c["check"] != "passband_gain"),
                max(abs(c["measured_db"] - c["target_db"]) for c in checks
                    if c["check"] == "passband_gain"))
    tries = [design((gain or 1.0) * 10 ** (sign * step / 10 / 20))
             for step in range(1, 31) for sign in (1, -1)]
    return min([best, *tries], key=miss)


def check_passband_gain(ver: dict, mag_getter: Callable, kind: str, req: dict, *,
                        judge: bool = True) -> dict:
    """Measure the passband gain of ``mag_getter`` (|H|, not normalized) into ``ver``
    and, with ``judge``, hold it to the gain asked (unity when none was)."""
    if kind == "bandpass":
        at_hz = ver.get("center_hz") or req["center_hz"]
    elif kind == "highpass":
        at_hz = req["cutoff_hz"] * 30
    else:
        at_hz = (req.get("cutoff_hz") or req["center_hz"]) * 1e-3
    measured = 20 * math.log10(max(float(mag_getter(np.array([at_hz]))[0]), 1e-30))
    ver["passband_gain_db"] = measured
    if judge:
        target = 20 * math.log10(req.get("gain") or 1.0)
        ver["checks"].append({
            "check": "passband_gain", "at_hz": at_hz, "target_db": target,
            "measured_db": measured, "tolerance_db": GAIN_TOL_DB,
            "ok": bool(abs(measured - target) <= GAIN_TOL_DB)})
        ver["meets_spec"] = all(c["ok"] for c in ver["checks"])
    return ver
