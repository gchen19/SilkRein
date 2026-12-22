"""The part requirement of a regulator stage, in ``triage_parts``' own words (#594).

The dict of :func:`stage_requirement` goes into ``triage_parts`` unchanged. It asks only for
what a distributor's listing or the triage's own calculation can answer. What only a
datasheet table answers is beside it (``datasheet_constraints``): add those to the
requirement's ``constraints`` when ``electrical_characteristics`` tables are passed too.
What no field of triage answers is listed with its reason (``not_in_requirement``).

**Heat.** The stage's package pick and its loss used to go into the requirement as a
``package_ceiling`` and a ``pd_max``. A ceiling refuses the parts that are larger, so it let
a small hot package through and refused the ones that would have run cooler. The
requirement asks for the junction temperature itself instead: at most the policy's limit
and within the part's own, on the ``board`` the caller states. Without a board both are
unknown, so no part *meets* the requirement. A ceiling the caller sets is a size limit of
their own, and stays.

**Negative rails.** A negative LDO is of the class ``ldo``, whose input limits are negative
too: ``input_voltage_max <= -5.5``. An inverting converter is asked for as ``buck_boost``
with a negative output, since triage has no class of its own for it.
"""
from __future__ import annotations

from silkroute.authoring.authoring.power_synth_policy import (
    _DEFAULT_AVAILABILITY,
    ANALOG_NOISE_UVRMS_MAX,
    ANALOG_PSRR_1KHZ_DB_MIN,
    SWITCHER_EFFICIENCY,
    T_JUNCTION_MAX_C,
)

_PART_CLASS = {
    "ldo": "ldo", "negative_ldo": "ldo", "reference": "voltage_reference",
    "buck": "buck", "boost": "boost", "buck_boost": "buck_boost",
    "inverting": "buck_boost"}
_LINEAR = frozenset({"ldo", "negative_ldo", "reference"})
_ACCURACY_PCT = 0.5


def _con(field: str, op: str, value: float | list[float], unit: str) -> dict:
    return {"field": field, "op": op, "value": value, "unit": unit}


def _input_limits(window: list[float]) -> tuple[dict, dict]:
    """``(input_voltage_min, input_voltage_max)``: a part of a negative rail has negative
    limits, and reaches further with a lower one."""
    near, far = sorted((round(v, 4) for v in window), key=abs)
    below = far < 0
    return (_con("input_voltage_min", ">=" if below else "<=", near, "V"),
            _con("input_voltage_max", "<=" if below else ">=", far, "V"))


def _output(stage: dict, is_final: bool) -> dict:
    if is_final:
        return _con("output_voltage", "range",
                    [round(v, 4) for v in stage["output_window"]], "V")
    return _con("output_voltage", "==", round(stage["output_v"], 4), "V")


def _priorities(kind: str, quiet: bool) -> list[str]:
    if kind == "reference":
        return ["output_voltage_accuracy", "temperature_drift", "low_frequency_noise"]
    if quiet:
        return ["junction_margin", "price"]
    if kind in _LINEAR:
        return ["price", "dropout_voltage", "junction_margin"]
    return ["power_loss", "price"]


def stage_requirement(stage: dict, *, is_final: bool, fam: str, efficiency_floor: float,
                      ambient_c: float, package_ceiling: str | None = None,
                      board: dict | None = None) -> dict:
    """``{"requirement", "datasheet_constraints", "not_in_requirement"}`` for one regulator
    stage; see the module."""
    kind = stage["kind"]
    quiet = fam in ("analog", "reference") and is_final
    window = stage["input_window"]
    low, high = _input_limits(window)
    table: list[dict] = []
    left_out: list[dict] = []
    # no distributor lists an LDO's minimum input: its dropout says what it needs
    constraints = [*([low] if kind not in ("ldo", "negative_ldo") else []), high,
                   _output(stage, is_final),
                   _con("output_current", ">=", round(stage["i_out_a"], 4), "A")]
    if kind in ("ldo", "negative_ldo"):
        table.append(low)
    if kind in _LINEAR:
        room = min(abs(v) for v in window) - abs(stage["output_v"])
        (table if kind == "reference" else constraints).append(
            _con("dropout_voltage", "<=", round(room, 4), "V"))
    else:
        floor = min(SWITCHER_EFFICIENCY.get(kind, efficiency_floor), efficiency_floor)
        table.append(_con("efficiency_pct", ">=", round(floor * 100, 2), "%"))
    if kind == "reference":
        constraints.append(_con("output_voltage_accuracy", "<=", _ACCURACY_PCT, "%"))
    if quiet:
        table.append(_con("psrr_db", ">=", ANALOG_PSRR_1KHZ_DB_MIN, "dB"))
        left_out.append({
            "want": f"output noise at most {ANALOG_NOISE_UVRMS_MAX:g} µVrms",
            "reason": "triage has no field for a regulator's integrated output noise: "
                      "read it in the datasheet"})
    constraints += [_con("junction_temperature", "<=", T_JUNCTION_MAX_C, "C"),
                    _con("junction_margin", ">=", 0, "K")]
    requirement = {
        "part_class": _PART_CLASS[kind],
        "constraints": constraints,
        "package_ceiling": package_ceiling,
        "availability": dict(_DEFAULT_AVAILABILITY),
        "priorities": _priorities(kind, quiet),
        # where the regulator runs, in triage's own names (#590)
        "operating_point": {
            "input_voltage": {"min": round(min(window), 4), "max": round(max(window), 4),
                              "unit": "V"},
            "output_voltage": {"value": round(stage["output_v"], 4), "unit": "V"},
            "load_current": {"value": round(stage["i_out_a"], 4), "unit": "A"},
            "ambient": {"value": ambient_c, "unit": "C"}},
        **({"board": board} if board else {})}
    return {"requirement": requirement, "datasheet_constraints": table,
            "not_in_requirement": left_out}
