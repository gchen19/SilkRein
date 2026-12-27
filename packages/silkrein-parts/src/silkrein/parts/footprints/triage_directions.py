"""Which way is better for each part field, and which fields are spans or hard limits.

One table for every reader (#577): ``triage_parts`` ranks an unconstrained
field by it, and ``find_alternates`` derives its requirement from it. Every class
field and every datasheet quantity is in exactly one set (#591): more is better, less
is better, an operating span, or :data:`NEEDS_CONSTRAINT`, where neither is better and
only a constraint that names a target ranks it.
"""
from __future__ import annotations

#: More is better (ratings, capability).
AT_LEAST = frozenset({
    "output_current", "input_voltage_max", "voltage_rating", "power_rating",
    "output_voltage_max", "gain_bandwidth_hz", "slew_rate_v_per_us",
    "number_of_channels", "bits", "sample_rate_hz", "speed_hz", "flash_kb",
    "ram_kb", "gpio", "tx_power_dbm", "data_rate_bps", "cmrr_db", "psrr_db",
    "efficiency_pct", "switch_current_limit", "isolation_voltage",
    "saturation_current", "rms_current", "self_resonant_frequency",
    "drain_source_voltage", "gate_source_voltage_max", "drain_current",
    "drain_current_case", "open_loop_gain_db", "phase_margin",
    "junction_margin",
})
#: Less is better (losses, error terms).
AT_MOST = frozenset({
    "dropout_voltage", "quiescent_current", "quiescent_current_per_channel", "tolerance",
    "input_voltage_min", "input_noise_density_nv_sqrthz", "input_offset_voltage",
    "input_bias_current", "input_offset_current", "output_voltage_accuracy",
    "rx_sensitivity_dbm",
    "input_headroom_low", "input_headroom_high", "output_swing_headroom",
    "high_side_rds_on", "low_side_rds_on", "on_resistance", "rds_on", "gate_charge",
    "dc_resistance", "height", "theta_ja", "propagation_delay", "temperature_drift",
    "low_frequency_noise",
    "min_stable_gain", "input_offset_drift", "input_current_noise_density",
    "power_loss", "junction_temperature",
    "height_mm", "area_mm2",
})
#: A part's size, which every class has (#595), with the unit that each name says.
#: ``triage_size`` says where they come from.
SIZE_FIELDS = {"height_mm": "mm", "area_mm2": "mm2"}
#: What no source gives: computed at the spec's operating point and board (#594), with the
#: unit of each. ``triage_thermal`` says what they are.
COMPUTED_FIELDS = {"power_loss": "W", "junction_temperature": "degC", "junction_margin": "degC"}
#: Of those, the ones the board model's band applies to.
JUNCTION_FIELDS = frozenset({"junction_temperature", "junction_margin"})
#: Fields whose value is an operating span ``(lo, hi)``, not one number.
SPAN_FIELDS = frozenset({"supply_voltage_v", "operating_temperature"})
#: Neither more nor less is better: a nominal value, a protection threshold (a load
#: switch's current limit), a kind, or a yes/no that only the design can want.
NEEDS_CONSTRAINT = frozenset({
    "output_voltage", "feedback_voltage", "switching_frequency", "inductance", "current_limit",
    "gate_threshold_voltage", "hysteresis", "capacitance", "resistance", "frequency_hz",
    "output_type", "rail_to_rail_input", "rail_to_rail_output", "light_load_mode",
    "fet_integrated", "synchronous", "shielding", "channel_type", "reference_type",
    "dielectric", "temp_coefficient", "amplifier_type", "interface", "architecture",
    "input_type", "core", "core_size", "connectivity", "protocol", "wifi_standard",
    "host_interface", "antenna", "gnss",
    "package",                      # ranked by its area, as a special priority
})
#: Fields that say what a part can be SET to: one number for a fixed part, a
#: ``(lo, hi)`` span for an adjustable one. A constraint asks whether the part can
#: produce such a value (#582, #591).
SETTABLE_FIELDS = frozenset({"output_voltage", "switching_frequency"})
#: Operating limits: a part outside one does not work or is damaged, so a
#: near miss is a failure. Every other field keeps the 10 % marginal band.
HARD_LIMIT_FIELDS = SPAN_FIELDS | {
    "input_voltage_min", "input_voltage_max", "voltage_rating", "min_stable_gain",
    "drain_source_voltage", "gate_source_voltage_max", "isolation_voltage"}
#: Compared by size, without the sign (#591): a P-channel datasheet prints -20 V where
#: a distributor prints 20 V, and a bias current of -45 nA is 45 nA of error.
#: An accuracy of -3 to +1.5 % is 3 % off at worst.
MAGNITUDE_FIELDS = frozenset({
    "output_voltage_accuracy", "tolerance", "temperature_drift",
    "drain_source_voltage", "gate_source_voltage_max", "gate_threshold_voltage",
    "drain_current", "drain_current_case", "gate_charge", "rds_on", "output_current",
    "input_offset_voltage", "input_bias_current", "input_offset_current", "input_offset_drift"})
#: Of those, what a part is off by: a limit on either side of zero is a limit on the size.
_ERROR_FIELDS = frozenset({
    "output_voltage_accuracy", "tolerance", "temperature_drift",
    "input_offset_voltage", "input_bias_current", "input_offset_current", "input_offset_drift"})
#: And what a part gives or takes on both sides of zero, of which the smaller counts.
_TWO_SIDED = frozenset({"gate_source_voltage_max", "output_current"})
#: Rail limits keep their sign: -40 V is the input limit of a negative regulator, and
#: reaches further than -20 V.
RAIL_FIELDS = frozenset({"input_voltage_min", "input_voltage_max", "output_voltage_max"})


def better_direction(field: str) -> str | None:
    """``"higher"``, ``"lower"``, or ``None`` when neither is better."""
    if field in AT_LEAST:
        return "higher"
    return "lower" if field in AT_MOST else None


def badness(field: str, value: float) -> float:
    """``value`` as a number that is lower for a better one, for a field with a better
    direction and no constraint. A rail limit counts by its distance from zero."""
    size = abs(value) if field in RAIL_FIELDS else value
    return -size if better_direction(field) == "higher" else size


def magnitude(field: str, low: float | None, typ: float | None,
              high: float | None) -> tuple[float | None, ...]:
    """A row's bounds, without the sign where ``field`` is compared by size. A P-channel
    table prints a gate threshold as MIN -0.4, MAX -1 V, so a column keeps its meaning;
    -1 to -0.4 V is 0.4 to 1 V too. Bounds on both sides of zero limit the size from
    above: at the larger of the two, but a gate rated -8 to +12 V takes only 8 V, and an
    output rated -10 to +15 mA gives 10 mA. An error with no more than a MIN of -5 mV is
    5 mV at worst. A typical error of 0 % says nothing of its size."""
    if field in MAGNITUDE_FIELDS and typ == 0 and not low is high is None:
        typ = None
    given = [v for v in (low, typ, high) if v is not None]
    if field not in MAGNITUDE_FIELDS or not any(v < 0 for v in given):
        return low, typ, high
    size = None if typ is None else abs(typ)
    if high is None and low is not None and low < 0 and field in _ERROR_FIELDS:
        return None, size, abs(low)
    if low is None or high is None:
        return low and abs(low), size, high and abs(high)
    if low * high < 0:
        ends = abs(low), abs(high)
        return None, size, min(ends) if field in _TWO_SIDED else max(ends)
    return min(abs(low), abs(high)), size, max(abs(low), abs(high))
