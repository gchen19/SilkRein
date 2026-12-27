"""What the AC PDN sweep takes from a caller, checked before the sweep (#845).

``Z_target = v_ripple_v / i_transient_a``: with 0 A it was infinite and every rail was
within it, and a ripple of "50" (mV) or a sweep that ends at 10 Hz passed as well.
"""
from __future__ import annotations

from silkrein.core.inputs import a_dict, number, refuse_unknown

_RIPPLE_WHY = "the unit is volts, 50 mV is 0.05"
#: A sweep that ends below this has reached no decoupling capacitor at all.
_STOP_HZ = 1e3
#: Below this it has reached the bulk capacitors only: graded, with a warning.
_USUAL_STOP_HZ = 1e6
_USUAL_RIPPLE = 0.2


def check_target(v_ripple_v, i_transient_a, points) -> None:
    """The flat target. ``z_target_points`` replaces it, and then it is not read."""
    if points:
        return
    number(i_transient_a, "i_transient_a", above=0, unit="A",
           why="the load step the rail must carry")
    number(v_ripple_v, "v_ripple_v", hi=10, above=0, unit="V", why=_RIPPLE_WHY)


def check_sweep(f_start_hz, f_stop_hz, points_per_decade) -> None:
    start = number(f_start_hz, "f_start_hz", above=0, unit="Hz")
    number(points_per_decade, "points_per_decade", 1, 10000)
    number(f_stop_hz, "f_stop_hz", _STOP_HZ, 1e12, "the sweep must reach the capacitors' "
           "band; the unit is Hz, not MHz", unit="Hz")
    number(f_stop_hz, "f_start_hz .. f_stop_hz: f_stop_hz", above=start, unit="Hz")


def check_models(cap_models: dict, vrm: dict | None) -> None:
    """The caller's own R, L and C: known keys, and no part has a negative one."""
    for ref, model in a_dict(cap_models, "cap_models", "{'C1': {'esr': 0.01}}").items():
        what = f"cap_models[{ref!r}]"
        refuse_unknown(a_dict(model, what, "{'esr': 0.01}"), ("esr", "esl", "c"), what)
        for key, unit in (("esr", "ohm"), ("esl", "H"), ("c", "F")):
            if model.get(key) is not None:
                number(model[key], f"{what}.{key}", above=0, unit=unit)
    if vrm is not None:
        refuse_unknown(a_dict(vrm, "vrm", "{'r': 0.002, 'l': 2e-9}"), ("r", "l"), "vrm")
        for key, unit in (("r", "ohm"), ("l", "H")):
            number(vrm.get(key), f"vrm.{key}", 0, unit=unit)


def unusual(rail_volts: float | None, v_ripple_v: float, f_stop_hz: float, points,
            ) -> list[str]:
    """Warnings for a target or a sweep that is possible and rarely meant; a ripple as
    large as the rail itself is refused."""
    out = []
    if not points:
        if rail_volts:
            number(v_ripple_v, "v_ripple_v", hi=rail_volts, above=0, unit="V",
                   why=f"the rail is {rail_volts:g} V; {_RIPPLE_WHY}")
        if v_ripple_v > _USUAL_RIPPLE * (rail_volts or 5.0):
            of = f"{v_ripple_v / rail_volts:.0%} of the rail" if rail_volts else "large"
            out.append(f"v_ripple_v = {v_ripple_v:g} V is {of} for an allowed ripple: "
                       f"{_RIPPLE_WHY}")
    if f_stop_hz < _USUAL_STOP_HZ:
        out.append(f"f_stop_hz = {f_stop_hz:g} Hz: the sweep ends below 1 MHz, so nothing is "
                   "said about the band the ceramic capacitors and the plane work in")
    return out
