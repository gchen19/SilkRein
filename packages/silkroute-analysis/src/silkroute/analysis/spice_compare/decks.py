"""#596 — the bench as SPICE lines, from checked numbers only."""
from __future__ import annotations

from . import linear, opamp, switchers
from .benches import Bench, Times, edge_s
from .request import Values

#: The nets a vendor's pins can go to.
CONVERTER_NETS = ("VIN", "SW", "OUT", "EN", "GND")
OPAMP_NETS = ("INP", "INN", "VCC", "VEE", "OUT")
CONVERTER_PROBES = ("out", "sw", "iin", "il", "iload", "vcap")
OPAMP_PROBES = ("out", "in", "inp", "iload", "icc")


def nets_of(bench: Bench) -> tuple[str, ...]:
    return OPAMP_NETS if bench.kind == opamp.OPAMP else CONVERTER_NETS


def probes_of(bench: Bench) -> list[str]:
    return list(OPAMP_PROBES if bench.kind == opamp.OPAMP else CONVERTER_PROBES)


def _n(x: float) -> str:
    return f"{x:.9g}"


def _pulse(low: float, high: float, times: Times, edge: float) -> str:
    width = times.back - times.step - edge
    return (f"PULSE({_n(low)} {_n(high)} {_n(times.step)} {_n(edge)} {_n(edge)} {_n(width)} "
            f"{_n(2 * times.end)})")


def _converter(bench: Bench, times: Times, *, vendor: bool) -> list[str]:
    v = bench.values
    cold = bench.startup or vendor
    supply = f"PWL(0 0 10u {_n(v['vin_v'])})" if vendor else f"DC {_n(v['vin_v'])}"
    first = 0.0 if cold else v["vout_v"]
    if cold and bench.kind == switchers.BOOST and not vendor:
        first = v["vin_v"]                      # the rectifier has charged it already
    half = 0.5 * v["vout_v"]
    lines = [
        f"Vsupply vsrc 0 {supply}",
        "Vmin vsrc vin 0",
        "Biinm iin 0 V=I(Vmin)",
        f"Cout vcap 0 {_n(v['cout_f'])}",
        f".ic v(vcap)={_n(first)}",
        f"Vload want 0 {_pulse(v['load_low_a'], v['load_high_a'], times, v['load_edge_s'])}",
        # a load takes no current from an output that is not there yet
        f"Bload out 0 I=V(want)*min(max(V(out)/{_n(half)},0),1)",
        f"Bloadm iload 0 V=V(want)*min(max(V(out)/{_n(half)},0),1)",
    ]
    esr = v["cout_esr_ohm"]
    lines.append(f"Resr out vcap {_n(esr)}" if esr > 0 else "Vesr out vcap 0")
    if bench.kind == linear.LDO:
        lines += ["Rild il 0 1", *(["Rswd sw 0 1e9"] if vendor else [])]
    else:
        a, b = ("sw", "out") if bench.kind == switchers.BUCK else ("vin", "sw")
        dcr = v["l_dcr_ohm"]
        lines += [f"Vmil {a} l1 0", f"L1 l1 {'l2' if dcr > 0 else b} {_n(v['l_h'])}",
                  *([f"Rdcr l2 {b} {_n(dcr)}"] if dcr > 0 else []), "Bilm il 0 V=I(Vmil)"]
    if vendor:
        lines.append("Ren vin en 1k")
    return lines


def _opamp(bench: Bench, times: Times) -> list[str]:
    v = bench.values
    lines = [
        f"Vvcc vccs 0 DC {_n(v['vcc_v'])}",
        "Vmcc vccs vcc 0",
        "Biccm icc 0 V=I(Vmcc)",
        f"Vvee vee 0 DC {_n(v['vee_v'])}",
        f"Vvref vref 0 DC {_n(v['vref_v'])}",
        f"Vin in 0 {_pulse(v['input_low_v'], v['input_high_v'], times, edge_s(bench))}",
        "Vmout out vl 0",
        "Bioutm iload 0 V=I(Vmout)",
        f"Rload vl vref {_n(v['load_ohm'])}",
    ]
    if v["load_f"] > 0:
        lines.append(f"Cload vl 0 {_n(v['load_f'])}")
    rf = v["feedback_ohm"]
    if bench.inverting:
        return [*lines, "Vinp inp vref 0", f"Rg in inn {_n(rf / v['gain'])}",
                f"Rf vl inn {_n(rf)}"]
    lines.append("Vinp inp in 0")
    if v["gain"] == 1:
        return [*lines, "Vinn inn vl 0"]
    return [*lines, f"Rg vref inn {_n(rf / (v['gain'] - 1))}", f"Rf vl inn {_n(rf)}"]


def _model(bench: Bench, p: Values, mode: str | None) -> list[str]:
    b = bench.numbers()
    if bench.kind == opamp.OPAMP:
        return [*opamp.subckt("silkroute_opamp", p, b),
                "XU1 inp inn vcc vee out silkroute_opamp"]
    if bench.kind == linear.LDO:
        return [*linear.subckt("silkroute_ldo", p, b), "XU1 vin sw out silkroute_ldo"]
    name = f"silkroute_{bench.kind}"
    return [*switchers.subckt(bench.kind, name, p, b, mode=mode), f"XU1 vin sw out {name}"]


def deck(bench: Bench, times: Times, p: Values | None, mode: str | None,
         vendor: dict | None) -> str:
    """One part's bench. ``vendor``: the checked model of :func:`vendor.read_model`, whose
    instance the simulator adds."""
    head = ["* SilkRoute candidate comparison bench"]
    body = (_opamp(bench, times) if bench.kind == opamp.OPAMP
            else _converter(bench, times, vendor=vendor is not None))
    if vendor is None:
        body += _model(bench, p, mode)
    else:
        body += [f"{ref} {a} {b} {_n(value)}" for ref, a, b, value in vendor["parts"]]
        body += [f"Rfloat{i} {net} 0 1e9" for i, net in enumerate(vendor["floating"])]
    return "\n".join([*head, *body, ".end"]) + "\n"


__all__ = ["deck", "nets_of", "probes_of"]
