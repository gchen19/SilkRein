"""#596 — a buck or boost converter as a peak-current-mode switcher.

A behavioural model, not a part: a clock, a latch, a current comparator with slope
compensation, and a proportional-integral voltage loop. The switch node is a source whose
voltage is that of the switch that conducts, so there are no ideal switches to upset the
solver, and every joule that leaves the supply is in the inductor, the load, a resistance or
the quiescent current.

* **Forced PWM**: one pulse per clock at every load; the inductor current may go negative.
* **Pulse skipping**: the low side (boost: the rectifier) opens when the inductor current
  reaches zero, no pulse is shorter than the one that reaches ``light_load_peak_a``, and a
  clock whose pulse is not needed is left out.

The clamped integrator uses back-calculation. A conditional one (stop integrating while
clamped) slides along the clamp, and ngspice then takes a million steps.
"""
from __future__ import annotations

import math

from .request import Param, Values, refuse

BUCK, BOOST = "buck", "boost"
MODES = ("pulse_skipping", "forced_pwm")


def duty(kind: str, vin: float, vout: float) -> float:
    return vout / vin if kind == BUCK else 1 - vin / vout


def _ripple_a(b: dict) -> float:
    d = duty(b["kind"], b["vin_v"], b["vout_v"])
    across = b["vin_v"] - b["vout_v"] if b["kind"] == BUCK else b["vin_v"]
    return across * d / (b["l_h"] * b["switching_frequency_hz"])


def _inductor_a(b: dict) -> float:
    """The mean inductor current at the high load."""
    if b["kind"] == BUCK:
        return b["load_high_a"]
    return b["load_high_a"] / (1 - duty(BOOST, b["vin_v"], b["vout_v"]))


def _slope(b: dict) -> float:
    down = b["vout_v"] if b["kind"] == BUCK else b["vout_v"] - b["vin_v"]
    return 0.75 * down / b["l_h"]


def _crossover(b: dict) -> float:
    top = b["switching_frequency_hz"] / 10
    if b["kind"] == BUCK:
        return top
    d = duty(BOOST, b["vin_v"], b["vout_v"])
    zero = (1 - d) ** 2 * b["vout_v"] / (2 * math.pi * b["l_h"] * max(b["load_high_a"], 1e-6))
    return min(top, zero / 5)


_DYNAMIC = ("droop_v", "overshoot_v", "settling_s", "startup_overshoot_v")
_LIGHT = ("ripple_low_load_v", "switching_frequency_low_load_hz", "efficiency_low_load")
_HIGH = ("ripple_high_load_v", "switching_frequency_high_load_hz")
_EFFICIENCY = ("efficiency_low_load", "efficiency_high_load")

PARAMS: tuple[Param, ...] = (
    Param("switching_frequency_hz", lambda _b: 1e6, "a common value, not this part's", (
        *_DYNAMIC, *_HIGH, *_LIGHT, "efficiency_high_load")),
    Param("min_on_time_s", lambda b: min(50e-9, 0.05 / b["switching_frequency_hz"]),
          "short enough to matter little", or_equal=True),
    Param("min_off_time_s", lambda b: min(50e-9, 0.05 / b["switching_frequency_hz"]),
          "short enough to matter little", or_equal=True),
    Param("rds_on_high_ohm", lambda _b: 0.1, "a common value, not this part's",
          (*_DYNAMIC, *_EFFICIENCY), or_equal=True),
    Param("rds_on_low_ohm", lambda _b: 0.1, "a common value, not this part's",
          (*_DYNAMIC, *_EFFICIENCY), or_equal=True),
    Param("peak_current_limit_a", lambda b: 1.5 * (_inductor_a(b) + _ripple_a(b)),
          "1.5 times what the high load takes: whether the part can carry it is not checked"),
    Param("negative_current_limit_a", lambda b: 0.5 * b["peak_current_limit_a"],
          "half the peak limit; forced PWM only"),
    Param("light_load_peak_a", lambda b: min(_ripple_a(b), 0.5 * b["peak_current_limit_a"]),
          "the ripple current at the edge of continuous conduction; pulse skipping only",
          (*_DYNAMIC, *_LIGHT)),
    Param("quiescent_current_a", lambda _b: 20e-6, "a common value, not this part's",
          ("efficiency_low_load",), or_equal=True),
    Param("switching_charge_c", lambda _b: 0.0, "none: gate-drive and switching losses are "
          "left out, so the efficiency is better than the part's",
          _EFFICIENCY, or_equal=True),
    Param("crossover_hz", _crossover, "a tenth of the switching frequency, for the output "
          "capacitor of this bench (boost: at most a fifth of the right-half-plane zero)",
          _DYNAMIC),
    Param("loop_zero_hz", lambda b: b["crossover_hz"] / 10, "a tenth of crossover_hz",
          _DYNAMIC),
    Param("slope_compensation_a_per_s", _slope, "three quarters of the inductor's down slope",
          _DYNAMIC, or_equal=True),
    Param("soft_start_s", lambda _b: 0.5e-3, "a common value, not this part's",
          ("startup_time_s", "startup_overshoot_v")),
)
#: What an assumed mode decides.
OF_MODE = (*_DYNAMIC, *_LIGHT)
#: Given instead of the frequency by a constant-on-time part.
ON_TIME = Param("on_time_s")


def from_on_time(raw: dict, bench: dict, where: str) -> tuple[dict, str | None]:
    """``raw`` with ``on_time_s`` turned into the frequency and light-load pulse it means."""
    if raw.get("on_time_s") is None:
        return {k: v for k, v in raw.items() if k != "on_time_s"}, None
    if raw.get("switching_frequency_hz") is not None:
        refuse(f"{where}: give switching_frequency_hz or on_time_s, not both")
    out = {k: v for k, v in raw.items() if k != "on_time_s"}
    given = raw["on_time_s"]
    source = given.get("source") if isinstance(given, dict) else None
    ton = given.get("value") if isinstance(given, dict) else given
    if isinstance(ton, bool) or not isinstance(ton, (int, float)) or not 0 < ton < 1:
        refuse(f"{where}: on_time_s must be a time in s above 0, not {ton!r}")
    keep = (lambda v: {"value": v, "source": source}) if source else (lambda v: v)
    out["switching_frequency_hz"] = keep(duty(bench["kind"], bench["vin_v"], bench["vout_v"])
                                         / ton)
    note = (f"{where}: on_time_s {ton:g} s was turned into a switching frequency for this "
            "input and output; the model runs from a clock, not from a constant on-time")
    if raw.get("light_load_peak_a") is None:
        across = bench["vin_v"] - (bench["vout_v"] if bench["kind"] == BUCK else 0)
        out["light_load_peak_a"] = keep(across * ton / bench["l_h"])
        note += "; the light-load pulse is one on-time long"
    return out, note


#: What an assumed value of these leaves unchecked: whether the part can carry the load.
UNCHECKED = ("peak_current_limit_a",)


def for_mode(p: Values, mode: str) -> None:
    """Forget what the mode does not use: a figure does not hang on it."""
    unused = "light_load_peak_a" if mode == "forced_pwm" else "negative_current_limit_a"
    p.assumed.pop(unused, None)


def check(p: Values, bench: dict) -> None:
    """Numbers that contradict each other."""
    period = 1 / p["switching_frequency_hz"]
    if p["min_on_time_s"] + p["min_off_time_s"] >= period:
        refuse(f"{p.where}: min_on_time_s and min_off_time_s fill the whole period of "
               f"{period:.3g} s")
    if p["light_load_peak_a"] >= p["peak_current_limit_a"]:
        refuse(f"{p.where}: light_load_peak_a must be below peak_current_limit_a")
    if p["crossover_hz"] > 0.35 * p["switching_frequency_hz"]:
        refuse(f"{p.where}: crossover_hz is above a third of the switching frequency; no loop "
               "of a switcher crosses over there")
    if p["loop_zero_hz"] > p["crossover_hz"]:
        refuse(f"{p.where}: loop_zero_hz must not be above crossover_hz")
    on = duty(bench["kind"], bench["vin_v"], bench["vout_v"]) * period
    for key, room in (("min_on_time_s", on), ("min_off_time_s", period - on)):
        if key in p.assumed and p[key] > 0.8 * room:
            p.assumed[key]["decides"] = [*_HIGH, *_LIGHT, "efficiency_high_load", *_DYNAMIC]
    # twice as high, the assumed pulse would reach the peak at the high load as well
    if "light_load_peak_a" in p.assumed and p["light_load_peak_a"] > 0.5 * (
            _inductor_a(bench) + _ripple_a({**bench, **p.values}) / 2):
        p.assumed["light_load_peak_a"]["decides"] += [*_HIGH, "efficiency_high_load"]


def _ceiling(bench: dict, high: float, low: float, off_share: float,
             limit: float = math.inf) -> float:
    """The highest mean output, in V, that these numbers let the bench reach at the high load.
    ``off_share``: the least share of the period that the main switch is off. ``limit``: the
    most inductor current. 0 where the current alone is not enough."""
    vin, load, dcr = bench["vin_v"], bench["load_high_a"], bench["l_dcr_ohm"]
    if limit < load:
        return 0.0
    if bench["kind"] == BUCK:
        return (1 - off_share) * (vin - high * load) - (off_share * low + dcr) * load
    # a boost: more current through the inductor lifts the output until the drops, which
    # grow with its square, take more than it brings
    lift, loss = vin - (high - low) * load, dcr + low
    amps = min(limit, load / off_share if off_share else math.inf,
               lift / (2 * loss) if loss else math.inf)
    return math.inf if math.isinf(amps) else (lift - loss * max(amps, load)) * max(
        amps, load) / load


def charging_s(p: Values, bench: dict) -> float:
    """How long the output capacitor takes to charge at start-up with the inductor current at
    its limit: a boost passes on only the rectifier's share of that, least at the end."""
    b = {**bench, **p.values}
    most = p["peak_current_limit_a"] - _ripple_a(b) / 2
    start = 0.0
    if bench["kind"] == BOOST:
        most, start = most * bench["vin_v"] / bench["vout_v"], bench["vin_v"]
    if most < bench["load_high_a"]:
        return 0.0                          # it does not regulate, however long it has
    return bench["cout_f"] * (bench["vout_v"] - start) / (most - bench["load_low_a"])


def certain(p: Values, bench: dict) -> str | None:
    """Why the output is too low whatever the assumed numbers really are: with each of them at
    its best, the given ones still do not let it reach the band."""
    given = p.given
    off = given.get("min_off_time_s", 0.0) * given.get("switching_frequency_hz", 0.0)
    limit = given.get("peak_current_limit_a", math.inf)
    if limit < bench["load_high_a"]:
        return (f"the given peak_current_limit_a of {limit:g} A is below the load of "
                f"{bench['load_high_a']:g} A")
    most = _ceiling(bench, given.get("rds_on_high_ohm", 0.0), given.get("rds_on_low_ohm", 0.0),
                    off, limit)
    if most >= bench["vout_v"] * (1 - bench["regulation_band_pct"] / 100):
        return None
    return (f"the numbers given for the part and the bench let the output reach at most "
            f"{max(most, 0):.4g} V at {bench['load_high_a']:g} A, whatever the others are")


def suspects(p: Values, bench: dict, waves: dict, sides: frozenset[str]) -> list[str]:
    """Which assumed numbers can be why the output is ``low`` or ``high``."""
    off = p["min_off_time_s"] * p["switching_frequency_hz"]
    high, low = p["rds_on_high_ohm"], p["rds_on_low_ohm"]
    dropped = 0.98 * _ceiling(bench, high, low, off) < bench["vout_v"]
    met = float(waves["il"].max()) >= 0.98 * p["peak_current_limit_a"]
    # a given limit may be enough for the load and not for what assumed resistances take as well
    mean = p["peak_current_limit_a"] - _ripple_a({**bench, **p.values}) / 2
    starved = met and "peak_current_limit_a" in p.given and (
        0.98 * _ceiling(bench, high, low, off, mean) < bench["vout_v"]
        and _ceiling(bench, p.given.get("rds_on_high_ohm", 0.0),
                     p.given.get("rds_on_low_ohm", 0.0), off, mean)
        >= bench["vout_v"] * (1 - bench["regulation_band_pct"] / 100))
    hits = {"peak_current_limit_a": met, "rds_on_high_ohm": dropped or starved,
            "rds_on_low_ohm": dropped or starved,
            "min_off_time_s": dropped,
            # it sets what the off-time takes, and the ripple on top of a current that was given
            "switching_frequency_hz": (dropped and off > 0)
            or (met and "peak_current_limit_a" in p.given)} if "low" in sides else {}
    if "high" in sides:
        # one pulse is more than the capacitor takes; which of the two sets its length?
        vin, vout = bench["vin_v"], bench["vout_v"]
        across = vin - vout if bench["kind"] == BUCK else vin
        by_time = across * p["min_on_time_s"] / bench["l_h"] >= p["light_load_peak_a"]
        hits |= {"min_on_time_s": by_time, "light_load_peak_a": not by_time}
    return [k for k, hit in hits.items() if hit and k in p.assumed]


def pulse_period(p: Values, bench: dict, load_a: float) -> float:
    """The time between single light-load pulses, from the charge of one."""
    vi, vo, peak = bench["vin_v"], bench["vout_v"], p["light_load_peak_a"]
    k = 1 / (vi - vo) + 1 / vo if bench["kind"] == BUCK else 1 / (vo - vi)
    return 0.5 * peak ** 2 * bench["l_h"] * k / load_a


def loop_gains(p: Values, bench: dict) -> tuple[float, float]:
    """``(A/V, A/V/s)`` of the voltage loop, for the bench's output capacitor."""
    kp = 2 * math.pi * p["crossover_hz"] * bench["cout_f"]
    if bench["kind"] == BOOST:
        kp /= 1 - duty(BOOST, bench["vin_v"], bench["vout_v"])
    return kp, kp * 2 * math.pi * p["loop_zero_hz"]


def _n(x: float) -> str:
    return f"{x:.9g}"


def subckt(kind: str, name: str, p: Values, bench: dict, *, mode: str) -> list[str]:
    """``.subckt <name> vin sw out`` from checked numbers. The inductor is outside it."""
    t = 1 / p["switching_frequency_hz"]
    kp, ki = loop_gains(p, bench)
    pwm = mode == "forced_pwm"
    lim, se = p["peak_current_limit_a"], p["slope_compensation_a_per_s"]
    low = -p["negative_current_limit_a"] if pwm else 0.0
    # the clock's pulse, the shortest there is: well inside the on-time that the bench needs
    on = duty(kind, bench["vin_v"], bench["vout_v"]) * t
    wide = min(t / 50, on / 2)
    rise, slow = wide / 10, wide / 8 / 1e3
    ton, toff = max(p["min_on_time_s"], wide), p["min_off_time_s"]
    first = 0.0 if bench["startup"] else _inductor_a({**bench, "load_high_a":
                                                      bench["load_low_a"]})
    if pwm and not bench["startup"]:
        # the peak that the low load takes, in the terms of the comparator: at no load a loop
        # that starts at rest asks for no pulse, and stays there
        first += _ripple_a({**bench, **p.values}) / 2 + se * on
    ref = (f"PWL(0 0 {_n(p['soft_start_s'])} {_n(bench['vout_v'])})" if bench["startup"]
           else f"DC {_n(bench['vout_v'])}")
    floor = "" if pwm else f" && I(Vsen)>={_n(p['light_load_peak_a'])}"
    want = "" if pwm else f" && V(cmd)>{_n(p['light_load_peak_a'])}"
    maxed = (f"Vmax mxd 0 PULSE(0 1 {_n(2 * t - toff)} {_n(rise)} {_n(rise)} {_n(toff)} {_n(t)})"
             if toff > 0 else "Vmax mxd 0 DC 0")
    # the current into the switch node counts positive from the supply towards the output
    sense = "Vsen swi sw 0" if kind == BUCK else "Vsen sw swi 0"
    hi, lo = _n(p["rds_on_high_ohm"]), _n(p["rds_on_low_ohm"])
    rest = _n(20 * bench["l_h"] / t)            # brings the last of the current to zero
    node = (f"V(q)>0.5 ? V(vin)-{hi}*I(Vsen) : (V(z)>0.5 ? V(out)-{rest}*I(Vsen) : "
            f"-{lo}*I(Vsen))" if kind == BUCK else
            f"V(q)>0.5 ? {lo}*I(Vsen) : (V(z)>0.5 ? V(vin)+{rest}*I(Vsen) : "
            f"V(out)+{hi}*I(Vsen))")
    lines = [
        f".subckt {name} vin sw out",
        f"Vclk clk 0 PULSE(0 1 {_n(t)} {_n(rise)} {_n(rise)} {_n(wide)} {_n(t)})",
        f"Vblk blk 0 PULSE(0 1 {_n(t)} {_n(rise)} {_n(rise)} {_n(ton)} {_n(t)})",
        maxed,
        f"Vrmp rmp 0 PULSE(0 {_n(t)} {_n(t)} {_n(0.99 * t)} {_n(0.01 * t)} 0 {_n(t)})",
        f"Vref ref 0 {ref}",
        sense,
        "Berr err 0 V=V(ref)-V(out)",
        f"Braw raw 0 V={_n(kp)}*V(err)+V(x)",
        f"Bcmd cmd 0 V=min(max(V(raw),{_n(low)}),{_n(lim + se * t)})",
        f"Bint 0 x I=1n*({_n(ki)}*V(err)+(V(cmd)-V(raw))*{_n(0.5 / t)})",
        "Cx x 0 1n",
        f".ic v(x)={_n(first)}",
        f"Bset set 0 V=(V(clk)>0.5 && I(Vsen)<V(cmd){want}) ? 1 : 0",
        (f"Brst rst 0 V=(V(mxd)>0.5 || (V(blk)<0.5 && (I(Vsen)>={_n(lim)} || "
         f"(I(Vsen)+{_n(se)}*V(rmp)>=V(cmd){floor})))) ? 1 : 0"),
        "Bq q0 0 V=V(rst)>0.5 ? 0 : (V(set)>0.5 ? 1 : (V(q)>0.5 ? 1 : 0))",
        "Rq q0 q 1k",
        f"Cq q 0 {_n(slow)}",
        f"Bz z0 0 V=V(q)>0.5 ? 0 : (I(Vsen)<={_n(low)} ? 1 : (V(z)>0.5 ? 1 : 0))",
        "Rz z0 z 1k",
        f"Cz z 0 {_n(slow)}",
        ".ic v(z)=1",
        f"Bsw swi 0 V={node}",
    ]
    draw = _n(p["quiescent_current_a"])
    if p["switching_charge_c"] > 0:             # one charge from the supply at each turn-on
        lines += ["Rd q qd 1k", f"Cd qd 0 {_n(t / 50 / 1e3)}"]
        draw += f"+{_n(p['switching_charge_c'] * 50 / t)}*max(V(q)-V(qd),0)"
    if kind == BUCK:
        lines.append(f"Bin vin 0 I=(V(q)>0.5 ? I(Vsen) : 0)+{draw}")
    else:
        lines += [f"Bin vin 0 I={draw}",
                  "Bout 0 out I=(V(q)>0.5 || V(z)>0.5) ? 0 : I(Vsen)"]
    return [*lines, f".ends {name}"]


__all__ = ["BOOST", "BUCK", "MODES", "ON_TIME", "PARAMS", "UNCHECKED", "certain",
           "charging_s", "check", "duty", "for_mode", "from_on_time", "loop_gains", "pulse_period",
           "subckt", "suspects"]
