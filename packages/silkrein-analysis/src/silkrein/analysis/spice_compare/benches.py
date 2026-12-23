"""#596 — the test bench: what every candidate is put through, and for how long."""
from __future__ import annotations

import math
from dataclasses import dataclass

from . import linear, opamp, switchers
from .request import Param, Values, read_values, refuse

CONVERTERS = (switchers.BUCK, switchers.BOOST, linear.LDO)
KINDS = (*CONVERTERS, opamp.OPAMP)

_TIMES = (
    Param("settle_s", limit=True),          # before the step, at the low load
    Param("high_s", limit=True),            # at the high load / input
    Param("recover_s", limit=True),         # after it
)
_BANDS = (
    Param("settle_band_pct", lambda _b: 1.0, "1 % of the output", high=50.0),
    Param("regulation_band_pct", lambda _b: 3.0, "3 % of the output", high=50.0),
)
_COMMON: tuple[Param, ...] = (
    Param("vin_v", required=True), Param("vout_v", required=True),
    Param("load_low_a", required=True, or_equal=True), Param("load_high_a", required=True),
    Param("cout_f", required=True),
    Param("load_edge_s", lambda _b: 1e-6, "a bench load's edge"),
    Param("cout_esr_ohm", lambda _b: 5e-3, "a ceramic capacitor's order of size",
          ("droop_v", "ripple_high_load_v"), or_equal=True),
)
SWITCHER_BENCH = (*_COMMON, Param("l_h", required=True),
                  Param("l_dcr_ohm", lambda _b: 0.0, "no winding resistance, so the "
                        "efficiency is better than it will be",
                        ("efficiency_low_load", "efficiency_high_load"), or_equal=True),
                  *_BANDS, *_TIMES)
LDO_BENCH = (*_COMMON, *_BANDS, *_TIMES)
OPAMP_BENCH = (
    Param("vcc_v", required=True, low=-math.inf),
    Param("vee_v", required=True, low=-math.inf),
    Param("input_low_v", required=True, low=-math.inf),
    Param("input_high_v", required=True, low=-math.inf),
    Param("gain", lambda _b: 1.0, "a follower"),
    Param("vref_v", lambda b: (b["vcc_v"] + b["vee_v"]) / 2, "mid supply: where the gain "
          "network and the load go", low=-math.inf),
    Param("load_ohm", lambda _b: 10e3, "a light load", ("settling_s",)),
    Param("load_f", lambda _b: 0.0, "no capacitive load", ("overshoot_v",), or_equal=True),
    Param("feedback_ohm", lambda _b: 10e3, "a common value"),
    Param("input_edge_s", limit=True),
    _BANDS[0], *_TIMES,
)
#: A phase of a behavioural converter lasts at most this many switching periods.
MOST_PERIODS = 1500
MOST_POINTS = 1_500_000
#: How long a vendor converter gets to start when the caller does not say.
VENDOR_SETTLE_S = 2e-3


@dataclass(frozen=True)
class Times:
    """``start`` … ``step`` at the low level, ``step`` … ``back`` high, ``back`` … ``end`` low."""

    step: float
    back: float
    end: float
    max_step: float
    ready: float = 0.0      # the output is not expected to be there before this
    short: frozenset[str] = frozenset()     # the times given that are less than this part's own

    @property
    def points(self) -> float:
        return self.end / self.max_step


@dataclass(frozen=True)
class Bench:
    kind: str
    values: Values
    startup: bool = False
    mode: str | None = None
    inverting: bool = False

    def numbers(self) -> dict:
        """The bench as the model writers read it."""
        return {**self.values.values, "kind": self.kind, "startup": self.startup,
                "inverting": self.inverting}

    def describe(self) -> dict:
        out = {"kind": self.kind, **self.values.given}
        if self.kind == opamp.OPAMP:
            out["configuration"] = "inverting" if self.inverting else "noninverting"
        else:
            out["startup"] = self.startup
            if self.mode:
                out["mode"] = self.mode
        return {**out, "assumed": self.values.listed()}


def _flag(raw: dict, key: str) -> bool:
    value = raw.get(key, False)
    if not isinstance(value, bool):
        refuse(f"bench: {key} must be true or false")
    return value


def mode_of(value, where: str) -> str | None:
    if value is None or value in switchers.MODES:
        return value
    return refuse(f"{where}: mode must be one of {', '.join(switchers.MODES)}, not {value!r:.60}")


def _converter(kind: str, raw: dict) -> Bench:
    params = LDO_BENCH if kind == linear.LDO else SWITCHER_BENCH
    also = ("kind", "startup") if kind == linear.LDO else ("kind", "startup", "mode")
    v = read_values(raw, params, "bench", also=also)
    vin, vout = v["vin_v"], v["vout_v"]
    if kind == switchers.BOOST and vout <= vin:
        refuse(f"bench: a boost makes more than its input; vout_v {vout:g} is not above "
               f"vin_v {vin:g}")
    if kind != switchers.BOOST and vout >= vin:
        refuse(f"bench: a {kind} makes less than its input; vout_v {vout:g} is not below "
               f"vin_v {vin:g}")
    if v["load_high_a"] <= v["load_low_a"]:
        refuse("bench: load_high_a must be above load_low_a")
    return Bench(kind, v, startup=_flag(raw, "startup"), mode=mode_of(raw.get("mode"), "bench"))


def _opamp(raw: dict) -> Bench:
    v = read_values(raw, OPAMP_BENCH, "bench", also=("kind", "configuration"))
    how = raw.get("configuration", "noninverting")
    if how not in ("noninverting", "inverting"):
        refuse(f"bench: configuration must be noninverting or inverting, not {how!r:.60}")
    if v["vcc_v"] <= v["vee_v"]:
        refuse("bench: vcc_v must be above vee_v")
    if v["input_high_v"] <= v["input_low_v"]:
        refuse("bench: input_high_v must be above input_low_v")
    if how == "noninverting" and v["gain"] < 1:
        refuse("bench: a noninverting stage has a gain of 1 or more")
    return Bench(opamp.OPAMP, v, inverting=how == "inverting")


def read_bench(raw: dict) -> Bench:
    if not isinstance(raw, dict):
        refuse("bench must be a dict with a 'kind'")
    kind = raw.get("kind")
    if kind not in KINDS:
        refuse(f"bench: kind must be one of {', '.join(KINDS)}, not {kind!r:.60}")
    return _opamp(raw) if kind == opamp.OPAMP else _converter(kind, raw)


def noise_gain(bench: Bench) -> float:
    return bench.values["gain"] + (1 if bench.inverting else 0)


def output_levels(bench: Bench) -> tuple[float, float]:
    """The op-amp's ideal output before and after the input step."""
    v = bench.values
    gain = -v["gain"] if bench.inverting else v["gain"]
    return tuple(v["vref_v"] + gain * (v[k] - v["vref_v"])
                 for k in ("input_low_v", "input_high_v"))


def _switcher_times(p: Values, b: dict) -> tuple[list[float], float, float]:
    period = 1 / p["switching_frequency_hz"]
    slow = 1 / (2 * math.pi * p["loop_zero_hz"])
    low = b["load_low_a"]
    pulses = switchers.pulse_period(p, b, low) if low > 0 else math.inf
    rise = b["load_high_a"] / (2 * math.pi * p["crossover_hz"])     # A·s left in the inductor
    steady_low = max(40 * period, 16 * min(pulses, 1e3 * period))
    settle_low = 8 * slow + (rise / low if low > 0 else math.inf)
    cap = MOST_PERIODS * period
    on = switchers.duty(b["kind"], b["vin_v"], b["vout_v"]) * period
    return ([min(max(16 * slow, steady_low), cap),
             min(max(16 * slow, 40 * period), cap),
             min(max(2 * settle_low, steady_low), cap)],
            min(period / 120, on / 25, (period - on) / 15), cap)


def _own_times(bench: Bench, p: Values) -> tuple[list[float], float]:
    """``([low, high, low], longest time step)`` this model needs."""
    b = bench.numbers()
    if bench.kind == opamp.OPAMP:
        slow = noise_gain(bench) / (2 * math.pi * p["gbw_hz"])
        lo, hi = output_levels(bench)
        ramp = abs(hi - lo) / p["slew_v_per_s"] if p["slew_v_per_s"] else 0.0
        load = (p["output_resistance_ohm"]) * b["load_f"]
        phase = 40 * slow + 3 * ramp + 20 * load
        return [phase / 4, phase, phase], min(slow / 15, phase / 1000)
    if bench.kind == linear.LDO:
        slow = 1 / (2 * math.pi * p["loop_zero_hz"])
        rise = b["load_high_a"] / (2 * math.pi * p["crossover_hz"])
        back = min(rise / b["load_low_a"] if b["load_low_a"] > 0 else math.inf, 50 * slow)
        return [16 * slow, 24 * slow, 24 * slow + 2 * back], 1 / (
            2 * math.pi * p["crossover_hz"]) / 20
    phases, step, _cap = _switcher_times(p, b)
    return phases, step


def _vendor_times(bench: Bench) -> tuple[list[float], float]:
    if bench.kind == opamp.OPAMP:
        return [2e-6, 20e-6, 20e-6], 5e-9
    return [VENDOR_SETTLE_S, 0.5e-3, 0.5e-3], 10e-9


def plan(bench: Bench, parts: list[Values | None]) -> list[Times]:
    """The times of every part (``None``: a vendor model). The load steps last as long for all
    of them, as long as the slowest needs, so that a settling time means the same in each row."""
    own = [_vendor_times(bench) if p is None else _own_times(bench, p) for p in parts]
    v = bench.values
    high = v["high_s"] or max(o[0][1] for o in own)
    back = v["recover_s"] or max(o[0][2] for o in own)
    edge = 5 * (v["input_edge_s"] or 1e-9 if bench.kind == opamp.OPAMP else v["load_edge_s"])
    if min(high, back) < edge:
        refuse(f"bench: high_s and recover_s must be at least five times the edge of the step "
               f"({edge:.3g} s)")
    out = []
    for p, (phases, step) in zip(parts, own, strict=True):
        lead = v["settle_s"] or phases[0]
        ready = 0.0
        if p is None and bench.kind in CONVERTERS:
            ready = lead / 2
        elif bench.startup:
            model = linear if bench.kind == linear.LDO else switchers
            ready = 1.2 * max(p["soft_start_s"], model.charging_s(p, bench.numbers()))
            lead += ready
        if bench.kind in (switchers.BUCK, switchers.BOOST) and p is not None:
            # the step falls just after a clock edge for every part
            period = 1 / p["switching_frequency_hz"]
            lead = math.ceil(lead / period) * period
        short = frozenset(k for k, need in zip(("settle_s", "high_s"), phases, strict=False)
                          if v[k] and v[k] < need)
        out.append(Times(lead, lead + high, lead + high + back, step, ready, short))
    return out


def edge_s(bench: Bench) -> float:
    """The rise time of the op-amp's input step."""
    v = bench.values
    return v["input_edge_s"] or 1e-9


__all__ = ["CONVERTERS", "KINDS", "MOST_POINTS", "Bench", "Times", "edge_s",
           "mode_of", "noise_gain", "output_levels", "plan", "read_bench"]
