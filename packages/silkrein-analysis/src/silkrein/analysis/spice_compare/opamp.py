"""#596 — an op-amp with limits.

A behavioural model, not a part: an integrator with a slew limit, a second pole from the phase
margin, an output that stops short of the rails and gives no more than its limit current.
What it cannot show it does not hide: supply voltage and common-mode range are not in the
circuit, they are checked against the run (:func:`violations`), and a run outside them has no
figures.
"""
from __future__ import annotations

import math

import numpy as np

from .request import Param, Values, refuse

OPAMP = "opamp"
#: V beyond a rail that an input range may be said to reach. More is a sign the wrong way round.
_BEYOND = 0.5
_STEP = ("overshoot_v", "settling_s", "slew_rate_v_per_s")

PARAMS: tuple[Param, ...] = (
    Param("gbw_hz", lambda _b: 1e6, "a common value, not this part's",
          _STEP),
    Param("slew_v_per_s", lambda _b: None, "no slew limit in the model",
          _STEP),
    Param("phase_margin_deg", lambda _b: 60.0, "a common value, not this part's",
          _STEP, high=89.0),
    Param("open_loop_gain_db", lambda _b: 100.0, "a common value, not this part's",
          ("gain_error_v",)),
    Param("input_offset_v", lambda _b: 0.0, "no offset", ("gain_error_v",), low=-math.inf),
    Param("output_low_from_vee_v", lambda _b: 0.0, "swings to the negative rail", or_equal=True),
    Param("output_high_from_vcc_v", lambda _b: 0.0, "swings to the positive rail",
          low=-math.inf, high=0.0),
    Param("output_current_limit_a", lambda _b: None, "no output current limit in the model"),
    Param("output_resistance_ohm", lambda _b: 10.0, "a common value, not this part's"),
    Param("supply_current_a", lambda _b: None, "not known, so not reported", or_equal=True),
    Param("supply_min_v", limit=True),
    Param("supply_max_v", limit=True),
    Param("common_mode_from_vee_v", limit=True, low=-_BEYOND, or_equal=True, hint=(
        "It counts from VEE upwards: 1.5 means that the inputs work from VEE + 1.5 V, -0.1 "
        "from VEE - 0.1 V")),
    Param("common_mode_from_vcc_v", limit=True, low=-math.inf, high=_BEYOND, hint=(
        "It counts from VCC upwards: -1.5 means that the inputs work up to VCC - 1.5 V, 0.1 "
        "up to VCC + 0.1 V. Leave it out for inputs that may go far above VCC")),
)
LIMITS = ("supply_min_v", "supply_max_v", "common_mode_from_vee_v", "common_mode_from_vcc_v",
          "output_low_from_vee_v", "output_high_from_vcc_v", "output_current_limit_a")
#: A limit the caller did not give, though the model runs with a value for it.
UNCHECKED = ("output_low_from_vee_v", "output_high_from_vcc_v", "output_current_limit_a")


def check(p: Values, bench: dict) -> None:
    lo, hi = p["supply_min_v"], p["supply_max_v"]
    if lo is not None and hi is not None and lo > hi:
        refuse(f"{p.where}: supply_min_v is above supply_max_v")
    if bench["load_f"] > 0 and "output_resistance_ohm" in p.assumed:
        p.assumed["output_resistance_ohm"]["decides"] = list(_STEP)
    swing = bench["gain"] * (bench["input_high_v"] - bench["input_low_v"])
    fastest = swing * 2 * math.pi * p["gbw_hz"] / (bench["gain"] + bench["inverting"])
    if p["slew_v_per_s"] is not None and p["slew_v_per_s"] < 0.2 * fastest:
        # the slew limit alone sets the rate: the step asks for five times as much
        for a in p.assumed.values():
            a["decides"] = [k for k in a["decides"] if k != "slew_rate_v_per_s"]


def supply_violations(p: Values, bench: dict) -> list[str]:
    """What the bench asks of the supply that the part does not allow. Known before a run."""
    span = bench["vcc_v"] - bench["vee_v"]
    out = []
    if p["supply_min_v"] is not None and span < p["supply_min_v"] * (1 - 1e-9):
        out.append(f"supply of {span:g} V is below the minimum of {p['supply_min_v']:g} V")
    if p["supply_max_v"] is not None and span > p["supply_max_v"] * (1 + 1e-9):
        out.append(f"supply of {span:g} V is above the maximum of {p['supply_max_v']:g} V")
    return out


#: How near to a limit counts as at it: a share of the supply, and of the limit current.
_NEAR, _FULL = 1e-3, 0.98
#: The bench's numbers that say where the op-amp rests.
_LEVELS = ("vref_v", "gain", "load_ohm", "feedback_ohm")


def _at_rest(p: Values, bench: dict) -> list[list[tuple[float, float, float]]]:
    """``(value, lowest, highest)`` at both input levels for the input, the output and its
    current. Each value is a straight line in any one of :data:`_LEVELS`, a resistance taken by
    its inverse."""
    ref, gain, vcc, vee = (bench[k] for k in ("vref_v", "gain", "vcc_v", "vee_v"))
    turned, near = bench["inverting"], _NEAR * (vcc - vee)
    offset = (gain + turned) * (p.values.get("input_offset_v") or 0.0)
    low, high, most = (p[k] for k in ("common_mode_from_vee_v", "common_mode_from_vcc_v",
                                      "output_current_limit_a"))
    most = math.inf if most is None else _FULL * most
    span = (-math.inf if low is None else vee + low - 1e-6,
            math.inf if high is None else vcc + high + 1e-6)
    swing = (vee + (p["output_low_from_vee_v"] or 0.0) + near,
             vcc + (p["output_high_from_vcc_v"] or 0.0) - near)
    inputs, outputs, currents = [], [], []
    for level in (bench["input_low_v"], bench["input_high_v"]):
        rise = (-gain if turned else gain) * (level - ref) + offset     # above the reference
        back = rise if turned else (gain - 1) * (level - ref)           # across feedback_ohm
        inputs.append((ref if turned else level, *span))
        outputs.append((ref + rise, *swing))
        currents.append((rise / bench["load_ohm"] + back / bench["feedback_ohm"], -most, most))
    return [inputs, outputs, currents]


def _another_would_do(p: Values, bench: dict, key: str, kinds: list[int]) -> bool:
    """Is there a value of the bench's ``key`` that keeps the op-amp inside its limits of
    ``kinds``? For the reference that is one between the supply rails."""
    turn = (lambda x: 1 / x) if key.endswith("_ohm") else (lambda x: x)
    least = 0.0 if key != "gain" or bench["inverting"] else 1.0
    low, high = (bench["vee_v"], bench["vcc_v"]) if key == "vref_v" else (least, math.inf)
    one, two = (_at_rest(p, {**bench, key: turn(x)}) for x in (1.0, 2.0))
    for kind in kinds:
        for (a, least, most), (b, *_) in zip(one[kind], two[kind], strict=True):
            slope, base = b - a, 2 * a - b
            if abs(slope) < 1e-12:
                if not least <= base <= most:
                    return False
                continue
            ends = sorted(((least - base) / slope, (most - base) / slope))
            low, high = max(low, ends[0]), min(high, ends[1])
    return low <= high


def hangs_on(p: Values, bench: dict, assumed: dict) -> tuple[list[str], bool]:
    """``(the bench's assumed numbers, is it all?)`` that put the op-amp outside its limits at
    rest: with another value of one of them it would keep all of its limits, or else at least
    one that it breaks."""
    broken = [n for n, some in enumerate(_at_rest(p, bench))
              if any(not low <= x <= high for x, low, high in some)]
    names = [k for k in _LEVELS if k in assumed]
    if not broken:
        return [], False
    if some := [k for k in names if _another_would_do(p, bench, k, [0, 1, 2])]:
        return some, True
    return [k for k in names if any(_another_would_do(p, bench, k, [n]) for n in broken)], False


def violations(p: Values, bench: dict, waves: dict[str, np.ndarray]) -> list[str]:
    """What the finished run did outside the limits."""
    out = []
    vcc, vee = bench["vcc_v"], bench["vee_v"]
    for key, rail, name, sign in (("common_mode_from_vee_v", vee, "VEE", -1),
                                  ("common_mode_from_vcc_v", vcc, "VCC", 1)):
        if p[key] is None:
            continue
        edge = rail + p[key]
        worst = waves["inp"].max() if sign > 0 else waves["inp"].min()
        if sign * (worst - edge) > 1e-6:
            out.append(f"input at {worst:.4g} V is outside the common-mode range, which ends "
                       f"at {edge:.4g} V ({name} {p[key]:+g} V)")
    span = vcc - vee
    top = vcc + (p["output_high_from_vcc_v"] or 0.0)
    bottom = vee + (p["output_low_from_vee_v"] or 0.0)
    near = _NEAR * span
    for hit, edge, word in ((waves["out"].max() >= top - near, top, "highest"),
                            (waves["out"].min() <= bottom + near, bottom, "lowest")):
        if hit:
            out.append(f"output reaches {edge:.4g} V, the {word} it can go")
    most, limit = float(np.abs(waves["iload"]).max()), p["output_current_limit_a"]
    if limit is not None and most >= _FULL * limit:
        out.append(f"output current reaches its limit of {limit:g} A")
    return out


def suspects(p: Values, bench: dict, edge_s: float) -> list[str]:
    """Which assumed numbers can be why the output passed a limit on its way from one level to
    the other. None where those that were given are reason enough: at half the rate that they
    allow, the load's capacitance alone takes the limit current."""
    names = ("gbw_hz", "slew_v_per_s", "phase_margin_deg",
             *(("output_resistance_ohm",) if bench["load_f"] > 0 else ()))
    limit = p.given.get("output_current_limit_a")
    if limit is not None and not {"gbw_hz", "slew_v_per_s"} & set(p.assumed):
        swing = bench["gain"] * (bench["input_high_v"] - bench["input_low_v"])
        rate = min(p["slew_v_per_s"], swing / edge_s,
                   swing * 2 * math.pi * p["gbw_hz"] / (bench["gain"] + bench["inverting"]))
        if 0.5 * rate * bench["load_f"] >= limit:
            return []
    return [k for k in names if k in p.assumed]


def subckt(name: str, p: Values, bench: dict) -> list[str]:
    """``.subckt <name> inp inn vcc vee out`` from checked numbers."""
    k = math.tan(math.radians(90 - p["phase_margin_deg"]))
    unity = p["gbw_hz"] / math.sqrt(1 + k * k)
    gm = 2 * math.pi * p["gbw_hz"] * 1e-9
    top = bench["vcc_v"] + p["output_high_from_vcc_v"]
    bottom = bench["vee_v"] + p["output_low_from_vee_v"]
    if bottom >= top:
        refuse(f"{p.where}: nothing is left between the output's lowest and highest level at "
               "this supply")
    drive = f"{gm:.9g}*(V(inp)-V(inn)+({p['input_offset_v']:.9g}))"
    if p["slew_v_per_s"] is not None:
        most = p["slew_v_per_s"] * 1e-9
        drive = f"min(max({drive},-{most:.9g}),{most:.9g})"
    amps = f"(V(z)-V(out))/{p['output_resistance_ohm']:.9g}"
    if p["output_current_limit_a"] is not None:
        lim = p["output_current_limit_a"]
        amps = f"min(max({amps},-{lim:.9g}),{lim:.9g})"
    r1 = 10 ** (p["open_loop_gain_db"] / 20) / gm
    return [
        f".subckt {name} inp inn vcc vee out",
        f"Vmid mid 0 DC {(bench['vcc_v'] + bench['vee_v']) / 2:.9g}",
        f"Bg 0 x I={drive}+{20 * gm:.9g}*(V(y)-V(x))",
        f"Rx x mid {r1:.9g}",
        "Cx x 0 1n",
        f"By y 0 V=min(max(V(x),{bottom:.9g}),{top:.9g})",
        "Rz y z 1k",
        f"Cz z 0 {k / (2 * math.pi * unity * 1e3):.9g}",
        f"Bio io 0 V={amps}",
        "Bhi vcc out I=max(V(io),0)",
        "Blo out vee I=max(-V(io),0)",
        f"Biq vcc vee I={p['supply_current_a'] or 0.0:.9g}",
        f".ends {name}",
    ]


__all__ = ["LIMITS", "OPAMP", "PARAMS", "UNCHECKED", "check", "hangs_on", "subckt",
           "supply_violations", "suspects", "violations"]
