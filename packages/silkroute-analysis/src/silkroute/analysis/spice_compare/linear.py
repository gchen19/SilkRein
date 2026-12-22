"""#596 — a low-dropout regulator: a pass element, a voltage loop, a current limit.

A behavioural model, not a part. The pass current follows a proportional-integral loop, at
most ``output_current_limit_a``, and at most what the dropout resistance lets through. Supply
rejection and noise are not modelled.
"""
from __future__ import annotations

import math

from .request import Param, Values, refuse

LDO = "ldo"
_DYNAMIC = ("droop_v", "overshoot_v", "settling_s")

PARAMS: tuple[Param, ...] = (
    Param("dropout_v", lambda _b: 0.2, "a common value, not this part's", or_equal=False),
    Param("dropout_current_a", lambda b: max(b["load_high_a"], 1e-6),
          "the high load of the bench"),
    Param("output_current_limit_a", lambda b: 1.5 * max(b["load_high_a"], 1e-6),
          "1.5 times the high load: whether the part can carry it is not checked"),
    Param("quiescent_current_a", lambda _b: 20e-6, "a common value, not this part's",
          ("efficiency_low_load",), or_equal=True),
    Param("crossover_hz", lambda _b: 100e3, "a common value, not this part's", _DYNAMIC),
    Param("loop_zero_hz", lambda b: b["crossover_hz"] / 10, "a tenth of crossover_hz",
          ("settling_s",)),
    Param("soft_start_s", lambda _b: 0.5e-3, "a common value, not this part's",
          ("startup_time_s", "startup_overshoot_v")),
)

#: What an assumed value of these leaves unchecked.
UNCHECKED = ("output_current_limit_a", "dropout_v")


def check(p: Values, bench: dict) -> None:
    if p["loop_zero_hz"] > p["crossover_hz"]:
        refuse(f"{p.where}: loop_zero_hz must not be above crossover_hz")
    if ("dropout_v" in p.given) != ("dropout_current_a" in p.given):
        refuse(f"{p.where}: a dropout is a voltage at a current; give dropout_v and "
               "dropout_current_a together")
    room = bench["vin_v"] - bench["vout_v"]
    drop = p["dropout_v"] / p["dropout_current_a"] * bench["load_high_a"]
    if "dropout_v" in p.assumed and room < 2 * drop:
        p.assumed["dropout_v"]["decides"] = list(_DYNAMIC)


def loop_gains(p: Values, bench: dict) -> tuple[float, float]:
    kp = 2 * math.pi * p["crossover_hz"] * bench["cout_f"]
    return kp, kp * 2 * math.pi * p["loop_zero_hz"]


def subckt(name: str, p: Values, bench: dict) -> list[str]:
    """``.subckt <name> vin sw out``; ``sw`` is not used."""
    kp, ki = loop_gains(p, bench)
    lim = p["output_current_limit_a"]
    ref = (f"PWL(0 0 {p['soft_start_s']:.9g} {bench['vout_v']:.9g})" if bench["startup"]
           else f"DC {bench['vout_v']:.9g}")
    first = 0.0 if bench["startup"] else bench["load_low_a"]
    r = p["dropout_v"] / p["dropout_current_a"]
    return [
        f".subckt {name} vin sw out",
        "Rsw sw 0 1e9",
        f"Vref ref 0 {ref}",
        "Berr err 0 V=V(ref)-V(out)",
        f"Braw raw 0 V={kp:.9g}*V(err)+V(x)",
        f"Bcmd cmd 0 V=min(max(V(raw),0),{lim:.9g})",
        f"Bint 0 x I=1n*({ki:.9g}*V(err)+(V(cmd)-V(raw))*{4 * math.pi * p['crossover_hz']:.9g})",
        "Cx x 0 1n",
        f".ic v(x)={first:.9g}",
        f"Bpass vin out I=min(V(cmd),max(V(vin)-V(out),0)/{r:.9g})",
        f"Biq vin 0 I={p['quiescent_current_a']:.9g}",
        f".ends {name}",
    ]


__all__ = ["LDO", "PARAMS", "UNCHECKED", "check", "loop_gains", "subckt"]
