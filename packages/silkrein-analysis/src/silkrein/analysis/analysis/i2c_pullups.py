"""I2C pull-up sizing: is each line's pull-up inside the window its bus allows?

Two limits bound the pull-up of an open-drain line.

**Too large: the line rises too slowly.** The pull-up charges the bus capacitance
``Cb`` as an RC, so the time from 0.3 VDD to 0.7 VDD is ``ln(0.7/0.3) Rp Cb``::

    tr = 0.8473 Rp Cb          Rp(max) = tr(max) / (0.8473 Cb)

**Too small: a device cannot pull the line low.** At ``VOL(max)`` it must sink what
the pull-up supplies::

    I = (VDD - VOL(max)) / Rp  Rp(min) = (VDD - VOL(max)) / IOL

Source: TI application note SLVA689A, "I2C Bus Pullup Resistor Calculation",
equations 1, 5 and 6 and Table 2-1, which quotes the I2C-bus specification (NXP
UM10204):

=============== ======== ======== ========= ==============================
mode            tr max   Cb max   IOL       VOL(max)
=============== ======== ======== ========= ==============================
Standard 100k   1000 ns  400 pF   3 mA      0.4 V
Fast 400k       300 ns   400 pF   3 mA      0.4 V; 0.2 VDD at 2 mA when
                                            VDD <= 2 V
Fast Plus 1M    120 ns   550 pF   20 mA     as Fast
=============== ======== ======== ========= ==============================

The 20 mA is NOT in that note, whose table tests all modes at 3 mA. It is the
Fast-mode Plus drive the specification asks for, taken here from device datasheets
that state "20 mA at VOL = 0.4 V, Fast-mode Plus". A bus with a part that sinks
less needs ``Rp`` larger than this check asks for. Standard mode has no low-voltage
VOL in the table; the 0.4 V at 3 mA is kept for it.

What is never assumed
    The bus speed and the bus capacitance are not on a schematic. Without a speed
    a limit is judged in all three modes, and only an answer that is the same in
    each one counts. Without a capacitance the rise time is ``not_assessed`` and
    the row gives the largest ``Cb`` the fitted resistor allows. A capacitor drawn
    on the line is a lower bound of ``Cb``: it can prove a line too slow, never fast
    enough. A pull-up whose value or rail voltage cannot be read is
    ``not_assessed``, not absent.

What it does not see
    Pull-ups inside an MCU or on a board behind a connector, the resistor's
    tolerance, and a series resistor's effect on the low level. Lines joined by a
    series resistor of at most 1 kohm are one line, and all their pull-ups count in
    parallel.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from silkrein.analysis.analysis.annotate import classify_signal_subtype
from silkrein.analysis.analysis.connector_protection import (
    SERIES_RESISTOR_MAX_OHM,
    _is_connector,
    _is_dnp,
    _is_test_point,
    _ohms,
    _passive_kind,
)
from silkrein.analysis.analysis.graph import NetGraph
from silkrein.analysis.analysis.rail_voltages import match_rail_voltages

#: ln(0.7 / 0.3), as SLVA689A equation 5 rounds it
RISE_CONSTANT = 0.8473


@dataclass(frozen=True)
class Mode:
    """One bus speed class and its limits (see the module's table)."""

    name: str
    max_hz: float
    rise_max_s: float
    cb_max_f: float
    iol_a: float
    low_vdd_vol: bool       # 0.2 VDD at 2 mA applies when VDD <= 2 V

    def sink(self, vdd: float) -> tuple[float, float]:
        """``(VOL(max), IOL)`` at this supply."""
        if self.low_vdd_vol and vdd <= 2.0:
            return 0.2 * vdd, 2e-3
        return 0.4, self.iol_a


MODES = (
    Mode("standard", 100e3, 1000e-9, 400e-12, 3e-3, low_vdd_vol=False),
    Mode("fast", 400e3, 300e-9, 400e-12, 3e-3, low_vdd_vol=True),
    Mode("fast_plus", 1e6, 120e-9, 550e-12, 20e-3, low_vdd_vol=True),
)

_NAME_LINE_RE = re.compile(r"^(?:I2C\d*)?(SDA|SCL)\d*$", re.IGNORECASE)
_PAD_SUFFIX_RE = re.compile(r"_[A-Z]*\d+$", re.IGNORECASE)
_CAP_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([pnuµμ])(\d*)\s*F?\b", re.IGNORECASE)
_CAP_SCALE = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "μ": 1e-6}


@dataclass
class _Line:
    """One electrical line: the nets a small series resistor joins."""

    nets: list[str]
    kind: str               # SDA | SCL
    basis: str              # net_name | pin_name
    pullups: list[dict] = field(default_factory=list)
    unread: list[str] = field(default_factory=list)
    cap_f: float = 0.0
    parts: set[str] = field(default_factory=set)
    connectors: set[str] = field(default_factory=set)


def _farads(value) -> float | None:
    m = _CAP_RE.match(str(value or ""))
    if not m:
        return None
    whole, unit, frac = m.groups()
    return float(f"{whole}.{frac}" if frac else whole) * _CAP_SCALE[unit.lower()]


def _line_kind(graph: NetGraph, net: str) -> tuple[str, str] | None:
    """``("SDA" | "SCL", basis)`` for an I2C net, else ``None``. A net named as another
    bus is not one, whatever its pins are called: an SPI display calls its data pin SDA."""
    if graph.net_kind(net) in ("power", "ground") or net.startswith("unconnected-"):
        return None
    if not net.startswith("Net-("):     # KiCad's own name repeats a pin's
        for token in re.split(r"[^A-Za-z0-9]+", net.rsplit("/", 1)[-1]):
            if m := _NAME_LINE_RE.match(token):
                return m.group(1).upper(), "net_name"
    if classify_signal_subtype(net) not in (None, "i2c"):
        return None
    for node in graph.nodes_on(net):
        if m := _NAME_LINE_RE.match(_PAD_SUFFIX_RE.sub("", node.get("pinfunction") or "")):
            return m.group(1).upper(), "pin_name"
    return None


def _far_net(graph: NetGraph, ref: str, net: str) -> str | None:
    """The other net of a two-pin part."""
    pins = graph.pins_of(ref)
    far = {n for _p, n in pins if n != net}
    return far.pop() if len(pins) == 2 and len(far) == 1 else None


def _series_nets(graph: NetGraph, start: str) -> list[str]:
    """``start`` and every signal net a series resistor of at most 1 kohm joins to it."""
    seen, todo = {start}, [start]
    while todo:
        net = todo.pop()
        for node in graph.nodes_on(net):
            comp = graph.components.get(node["ref"], {})
            if _passive_kind(comp) != "R" or _is_dnp(comp):
                continue
            ohm, far = _ohms(comp.get("value")), _far_net(graph, node["ref"], net)
            if (far and far not in seen and ohm is not None
                    and ohm <= SERIES_RESISTOR_MAX_OHM
                    and graph.net_kind(far) not in ("power", "ground")):
                seen.add(far)
                todo.append(far)
    return sorted(seen)


def _rail_voltage(graph: NetGraph, rail: str, stated: dict) -> float | None:
    if rail in stated:
        return stated[rail]
    tags = graph.net_tags.get(rail)
    return tags.voltage_nominal_v if tags else None


def _read_node(graph: NetGraph, line: _Line, net: str, ref: str, rails_v: dict) -> None:
    """File one part of ``net`` under what it is to the line."""
    comp = graph.components.get(ref, {})
    if _is_dnp(comp) or _is_test_point(comp):
        return
    kind = _passive_kind(comp)
    if kind is None:
        (line.connectors if _is_connector(comp) else line.parts).add(ref)
        return
    far = _far_net(graph, ref, net)
    far_kind = graph.net_kind(far) if far else None
    if kind == "C" and far_kind == "ground":
        line.cap_f += _farads(comp.get("value")) or 0.0
    if kind != "R" or far_kind != "power":
        return
    ohm, volts = _ohms(comp.get("value")), _rail_voltage(graph, far, rails_v)
    if not ohm:
        line.unread.append(f"the value of pull-up {ref} ({comp.get('value')!r})")
    elif volts is None:
        line.unread.append(f"the voltage of {far}, the rail of pull-up {ref}")
    else:
        line.pullups.append({"ref": ref, "ohms": ohm, "rail": far, "rail_v": volts})


def _find_lines(graph: NetGraph, rails_v: dict) -> list[_Line]:
    lines: list[_Line] = []
    taken: set[str] = set()
    named = [(net, k) for net in sorted(graph.nets) if (k := _line_kind(graph, net))]
    for net, (kind, basis) in sorted(named, key=lambda x: x[1][1] != "net_name"):
        if net in taken:
            continue
        line = _Line(_series_nets(graph, net), kind, basis)
        taken.update(line.nets)
        for member in line.nets:
            for ref in sorted({n["ref"] for n in graph.nodes_on(member)}):
                _read_node(graph, line, member, ref, rails_v)
        lines.append(line)
    return lines


def _over_modes(modes: tuple[Mode, ...], fails) -> bool | None:
    """``fails(mode)`` where every mode gives the same answer, else ``None``."""
    said = {fails(m) for m in modes}
    return said.pop() if len(said) == 1 else None


def _sink_check(line: _Line, modes: tuple[Mode, ...]) -> dict:
    """The low level: what a device must sink at VOL(max), against IOL."""
    vdd = max(p["rail_v"] for p in line.pullups)

    def current(mode: Mode) -> float:
        vol = mode.sink(vdd)[0]
        return sum((p["rail_v"] - vol) / p["ohms"] for p in line.pullups)

    limits = [{"mode": m.name, "sink_ma": round(current(m) * 1e3, 3),
               "limit_ma": m.sink(vdd)[1] * 1e3, "vol_max_v": round(m.sink(vdd)[0], 3),
               "r_min_ohm": round((vdd - m.sink(vdd)[0]) / m.sink(vdd)[1], 1)}
              for m in modes]
    verdict = _over_modes(modes, lambda m: current(m) > m.sink(vdd)[1] * (1 + 1e-9))
    out = {"status": _word(verdict), "by_mode": limits}
    if verdict is None:
        out["reason"] = "the answer depends on the bus speed, which is not stated"
        out["needs"] = ["i2c_bus_speed_hz"]
    return out


def _rise_check(line: _Line, modes: tuple[Mode, ...], cb_f: float | None) -> dict:
    """The rise time of the parallel pull-ups into ``cb_f``, against tr(max)."""
    r = 1 / sum(1 / p["ohms"] for p in line.pullups)
    k = RISE_CONSTANT * r
    out: dict = {"status": "not_assessed", "by_mode": [
        {"mode": m.name, "rise_max_ns": round(m.rise_max_s * 1e9),
         "cb_supported_pf": round(min(m.rise_max_s / k, m.cb_max_f) * 1e12, 1)}
        for m in modes]}
    known = cb_f if cb_f is not None else line.cap_f
    if known:
        out["rise_ns"] = round(k * known * 1e9, 1)
        out["cb_pf"] = round(known * 1e12, 1)
        out["cb_basis"] = "stated" if cb_f is not None else "capacitors on the line only"
        for row, m in zip(out["by_mode"], modes, strict=True):
            row["r_max_ohm"] = round(m.rise_max_s / (RISE_CONSTANT * known), 1)
    verdict = _over_modes(modes, lambda m: k * known > m.rise_max_s * (1 + 1e-9)
                          or known > m.cb_max_f * (1 + 1e-9))
    if verdict or (verdict is False and cb_f is not None):
        out["status"] = _word(verdict)
        return out
    out["needs"] = (["i2c_bus_capacitance_pf"] if cb_f is None else []) + (
        ["i2c_bus_speed_hz"] if len(modes) > 1 else [])
    out["reason"] = " and ".join(
        {"i2c_bus_capacitance_pf": "the bus capacitance is not stated",
         "i2c_bus_speed_hz": "the bus speed is not stated"}[n] for n in out["needs"])
    return out


def _word(fails: bool | None) -> str:
    return {True: "findings", False: "no_findings", None: "not_assessed"}[fails]


def _no_pullup(line: _Line) -> dict:
    """The verdict for a line on which no pull-up was found."""
    out = {"status": "not_assessed", "needs": ["a pull-up on this board"]}
    if line.connectors:
        out["reason"] = ("no pull-up on this board, and the line leaves it through "
                         f"{', '.join(sorted(line.connectors))}: it may be on the other side")
    elif line.basis == "pin_name":
        out["reason"] = ("no pull-up, and only a pin name says this is I2C: a 3-wire SPI "
                         "part names its pins SDA and SCL too")
    elif len(line.parts) < 2:
        out["reason"] = "no pull-up, and fewer than two parts on the line"
    else:
        return {"status": "findings"}
    return out


def _low_message(name: str, line: _Line, row: dict) -> str:
    worst = row["by_mode"][-1]
    return (f"{name}: the pull-up is too strong. A device must sink {worst['sink_ma']:g} mA "
            f"at {worst['vol_max_v']:g} V and {worst['mode']} mode guarantees "
            f"{worst['limit_ma']:g} mA; use at least {worst['r_min_ohm']:g} ohm in total")


def _rise_message(name: str, line: _Line, row: dict) -> str:
    # by_mode is slowest first, and a finding holds in every mode listed
    m = row["by_mode"][0]
    cb_max = next(x for x in MODES if x.name == m["mode"]).cb_max_f * 1e12
    if row["cb_pf"] > cb_max:
        return (f"{name}: {row['cb_pf']:g} pF on the line is over the {cb_max:g} pF "
                f"{m['mode']} mode allows; split the bus or buffer it")
    return (f"{name}: rises in {row['rise_ns']:g} ns with {row['cb_pf']:g} pF, over the "
            f"{m['rise_max_ns']} ns of {m['mode']} mode; use at most "
            f"{m['r_max_ohm']:g} ohm in total")


def _judge(line: _Line, modes: tuple[Mode, ...], cb_f: float | None) -> dict:
    """One line's row, its two checks included."""
    row: dict = {"net": line.nets[0], "nets": line.nets, "line": line.kind,
                 "basis": line.basis, "parts": sorted(line.parts),
                 "connectors": sorted(line.connectors), "pullups": line.pullups}
    if line.unread:
        lost = {"status": "not_assessed", "needs": line.unread,
                "reason": "could not read " + "; ".join(line.unread)}
        return {**row, "low_level": lost, "rise_time": dict(lost)}
    if not line.pullups:
        return {**row, "pull_up": _no_pullup(line)}
    row["r_parallel_ohm"] = round(1 / sum(1 / p["ohms"] for p in line.pullups), 1)
    row["low_level"] = _sink_check(line, modes)
    if len({p["rail_v"] for p in line.pullups}) > 1:
        row["rise_time"] = {"status": "not_assessed", "needs": ["one pull-up rail"],
                            "reason": "its pull-ups go to rails of different voltage"}
    else:
        row["rise_time"] = _rise_check(line, modes, cb_f)
    return row


_CHECKS = {"low_level": _low_message, "rise_time": _rise_message}


def _collect(rows: list[dict]) -> tuple[list[dict], list[dict]]:
    findings, unknown = [], []
    for row in rows:
        name = row["net"]
        for check in ("pull_up", *_CHECKS):
            got = row.get(check)
            if got is None:
                continue
            if got["status"] == "findings":
                text = (_CHECKS[check](name, row, got) if check in _CHECKS else
                        f"{name}: no pull-up. An open-drain line with none never goes high")
                findings.append({"severity": "error", "check": check, "net": name,
                                 "message": text})
            elif got["status"] == "not_assessed":
                unknown.append({"check": check, "net": name, "reason": got["reason"],
                                "needs": got["needs"]})
    return findings, unknown


def _positive(name: str, value) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) \
            or not math.isfinite(value) or value <= 0:
        msg = f"{name} must be a number above 0, not {value!r}"
        raise ValueError(msg)
    return float(value)


def _modes_for(speed_hz: float | None) -> tuple[Mode, ...]:
    if speed_hz is None:
        return MODES
    hz = _positive("i2c_bus_speed_hz", speed_hz)
    return next(((m,) for m in MODES if hz <= m.max_hz), ())


def _per_net(name: str, value, lines: list[_Line]) -> dict[str, float | None]:
    """``value`` (one number, or ``{net: number}``) for each line, by its first net."""
    if not isinstance(value, dict):
        one = None if value is None else _positive(name, value)
        return {line.nets[0]: one for line in lines}
    known = {n: line.nets[0] for line in lines for n in line.nets}
    if missing := sorted(set(value) - set(known)):
        msg = f"{name} names no I2C line: {', '.join(missing)}; lines: {sorted(known)}"
        raise ValueError(msg)
    out: dict[str, float | None] = {line.nets[0]: None for line in lines}
    out.update({known[n]: _positive(f"{name}[{n!r}]", v) for n, v in value.items()})
    return out


def _overall(findings: list, unknown: list, rows: list[dict]) -> str:
    if findings:
        return "findings"
    if not unknown:
        return "no_findings" if rows else "not_assessed"
    passed = any(r.get(c, {}).get("status") == "no_findings" for r in rows for c in _CHECKS)
    return "partly_assessed" if passed else "not_assessed"


def check_i2c_pullups(
    graph: NetGraph,
    *,
    i2c_bus_speed_hz: float | dict | None = None,
    i2c_bus_capacitance_pf: float | dict | None = None,
    rail_voltages: dict[str, float] | None = None,
) -> dict:
    """Judge every I2C line's pull-up against the low level and the rise time.

    ``graph`` must be annotated. ``i2c_bus_speed_hz`` and ``i2c_bus_capacitance_pf`` are one
    number for every bus or ``{net: number}``; ``rail_voltages`` gives a pull-up rail
    whose name does not say its voltage. The formulas, their source and what is never
    assumed are in the module's docstring.

    ``status`` is ``findings``, ``partly_assessed``, ``not_assessed`` or
    ``no_findings`` (every line judged on both limits). ``findings`` and
    ``not_assessed`` list one entry per line and check; a ``not_assessed`` entry has
    the ``reason`` and, in ``needs``, the input that would unlock it. Raises
    ``ValueError`` on an input that is not a positive number or names no line.
    """
    # the same reading as annotate(): a bare last-part name, a [min, max] pair as its
    # maximum; a rail at or below 0 V pulls nothing up
    applied, _unmatched = match_rail_voltages(graph.nets, rail_voltages)
    rails = {r: v for r, v in applied.items() if v > 0}
    lines = _find_lines(graph, rails)
    speeds = _per_net("i2c_bus_speed_hz", i2c_bus_speed_hz, lines)
    caps = _per_net("i2c_bus_capacitance_pf", i2c_bus_capacitance_pf, lines)
    rows = []
    for line in lines:
        key = line.nets[0]
        modes = _modes_for(speeds[key])
        if modes:
            cb = caps[key]
            rows.append(_judge(line, modes, None if cb is None else cb * 1e-12))
            continue
        too_fast = {"status": "not_assessed", "needs": ["a bus speed of at most 1 MHz"],
                    "reason": f"{speeds[key]:g} Hz is above Fast-mode Plus, whose limits are "
                              "the fastest known here"}
        rows.append({"net": key, "nets": line.nets, "line": line.kind,
                     "low_level": too_fast, "rise_time": dict(too_fast)})
    findings, unknown = _collect(rows)
    out = {"status": _overall(findings, unknown, rows), "lines": rows,
           "findings": findings, "not_assessed": unknown}
    if not rows:
        out["reason"] = "no net or pin named SDA or SCL"
    return out


__all__ = ["MODES", "RISE_CONSTANT", "Mode", "check_i2c_pullups"]
