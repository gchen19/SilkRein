"""What the current and voltage-drop tools take from a caller, checked before the solve (#845).

A sink of -20 A drops -302 mV and a rail of unknown voltage was graded at 3.3 V: both read as
within budget. :class:`~.pdn_types.PDNLoad` refuses a load no pad draws; here are the per-net
arguments, the ``discover`` spec, and where a rail's voltage comes from.
"""
from __future__ import annotations

from collections.abc import Collection
from pathlib import Path

from silkrein.core.analysis.net_lookup import net_not_found, resolve_net
from silkrein.core.inputs import a_dict, number, plating_um, refuse_unknown

from .pdn_types import PDNLoad, drop_pct, rail_volts

#: Where ``rail_voltage_v`` of a result came from: the caller or the spec, the net's
#: name, or nowhere, and then there is no budget and no verdict.
STATED, FROM_NAME, UNKNOWN = "stated", "name", "unknown"

#: Every key a ``discover`` spec may have: ``discover_rail_sinks``'s arguments.
DISCOVER_KEYS = (
    "net_pattern", "total_current_a", "per_load_current_a", "current_hints", "strategy",
    "distribution", "load_pin_functions", "load_ref_prefixes", "include_refs",
    "exclude_refs", "source", "rail_voltage_v", "rail_voltages", "max_drop_pct",
    "pattern_mode")

_AMPS = "a load current, in amps"


def check_net_currents(net_currents: dict | None) -> dict[str, float]:
    """``net_currents`` without signs: a conductor heats the same either way, and a
    negative current would read as no heating at all (#636). 0 A and NaN heat nothing, so
    they are refused (#845)."""
    given = a_dict(net_currents or {}, "net_currents", "{'VOUT': 2.0}")
    return {net: number(abs(number(amps, f"net_currents[{net!r}]", unit="A")),
                        f"net_currents[{net!r}]", above=0, unit="A", why=_AMPS)
            for net, amps in given.items()}


def check_loads(loads: dict | None) -> dict[str, dict]:
    """``loads`` (``{net: {source, sinks}}``) as given, once every entry is a load."""
    given = a_dict(loads or {}, "loads", "{'VOUT': {'source': {…}, 'sinks': [{…}]}}")
    for net, spec in given.items():
        what = f"loads[{net!r}]"
        PDNLoad.from_dict({"net": net, **a_dict(spec, what, "{'source': {…}, 'sinks': […]}")},
                          what)
    return given


def check_heating(via_plating_um, allowed_temp_rise_c, conductivity_w_mk) -> None:
    """The ampacity checks' own figures: plating, budget and board conductivity."""
    plating_um(via_plating_um)
    number(allowed_temp_rise_c, "allowed_temp_rise_c", hi=500, above=0, unit="C")
    if conductivity_w_mk is not None:
        number(conductivity_w_mk, "board_thermal_conductivity_w_mk", above=0, unit="W/mK")


def check_solver(via_resistance_ohm, zone_resolution_mm) -> None:
    """The solve's own figures. A negative via resistance would lift the voltage back up."""
    number(via_resistance_ohm, "via_resistance_ohm", 0, 1, "0.5 mOhm is 0.0005", unit="ohm")
    number(zone_resolution_mm, "zone_resolution_mm", hi=20, above=0, unit="mm")


def check_sample_step(sample_step_mm) -> None:
    """The step a track's samples are counted at. The cuts are exact since #861, so any
    length above 0 will do."""
    number(sample_step_mm, "sample_step_mm", above=0, unit="mm", why="the default is 0.5")


def check_perimeter_step(perimeter_step_mm) -> None:
    """The step a via fence is walked at: 0 never ends, a long one steps over an opening."""
    number(perimeter_step_mm, "perimeter_step_mm", 0.001, 10, "the default is 0.5", unit="mm")


def check_discover(spec: dict, what: str = "discover", extra: tuple = ()) -> None:
    """A ``discover`` spec before the board is read. A hint of 0 A takes a part out of the
    split; the rail's own current must be above 0. ``extra`` keys are the caller's own
    (``return_net``, which one rail's analysis solves and a batch does not)."""
    refuse_unknown(a_dict(spec, what, "{'net_pattern': 'VOUT', 'total_current_a': 2.0}"),
                   (*DISCOVER_KEYS, *extra), what)
    for key in ("total_current_a", "per_load_current_a"):
        if spec.get(key) is not None:
            number(spec[key], f"{what}.{key}", above=0, unit="A", why=_AMPS)
    for pattern, amps in (spec.get("current_hints") or {}).items():
        number(amps, f"{what}.current_hints[{pattern!r}]", 0, unit="A", why=_AMPS)
    if spec.get("rail_voltage_v") is not None:
        rail_volts(spec["rail_voltage_v"], f"{what}.rail_voltage_v")
    check_rail_voltages(spec.get("rail_voltages"), f"{what}.rail_voltages")
    if "max_drop_pct" in spec:
        drop_pct(spec["max_drop_pct"], f"{what}.max_drop_pct")


def check_rail_voltages(given: dict | None, what: str = "rail_voltages") -> dict[str, float]:
    """``{name: volts}`` as magnitudes. A ``[min, max]`` pair counts as its smaller one: at
    its lowest a rail allows the least drop."""
    a_dict(given or {}, what, "{'VIN': 12.0}")
    return {net: rail_volts(min(v, key=abs) if isinstance(v, (list, tuple)) and v else v,
                            f"{what}[{net!r}]")
            for net, v in (given or {}).items()}


def voltages_by_net(given: dict[str, float], board_nets: Collection[str],
                    ) -> tuple[dict[str, float], list[dict]]:
    """``(rail_voltages by the board's net names, not_checked rows of the unmatched)``."""
    from .rail_voltages import match_rail_voltages
    applied, unmatched = match_rail_voltages(board_nets, given)
    return applied, [{"net": n, "why": f"rail_voltages: {net_not_found(n, board_nets)}"}
                     for n in unmatched]


def rail_voltage(pcb_path: Path | str, net: str, given: dict[str, float] | None = None,
                 board_nets: Collection[str] = ()) -> tuple[float | None, str]:
    """``(volts, source)`` of a rail: ``given`` (:func:`voltages_by_net`), the ``voltage_v``
    the project recorded (#702), then the net's name. ``(None, UNKNOWN)`` where nothing says
    it: 3.3 V was a guess that passed a 1.0 V rail (#845). A project that is there and cannot
    be read raises ``KiCadFileError`` unless ``given`` has the rail (#1046)."""
    from .annotate import infer_rail_voltage
    from .declared_nets import board_rail_voltages
    names = [net, resolve_net(net, board_nets) or net]
    if volts := next((abs(given[n]) for n in names if (given or {}).get(n)), None):
        return volts, STATED
    stated = board_rail_voltages(pcb_path, names, given)
    volts = next((stated[n] for n in names if stated.get(n)), None)
    if volts is not None:
        return volts, STATED
    volts = infer_rail_voltage(net)
    return (abs(volts), FROM_NAME) if volts else (None, UNKNOWN)


def unknown_voltage(net: str) -> str:
    """Why a rail has a drop and no verdict."""
    return (f"rail {net!r}: its voltage is not in its name, so there is no budget to judge "
            f"the drop by; pass rail_voltages={{{net!r}: <V>}} or the load's rail_voltage_v")


def no_sink(net: str) -> str:
    return f"net {net!r}: no sink declared, so no current and nothing to judge"
