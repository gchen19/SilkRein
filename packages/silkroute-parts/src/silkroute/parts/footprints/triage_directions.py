"""Which way is better for each part field, and which fields are spans or hard limits.

One table for every reader (#577): ``triage_parts`` ranks an unconstrained
field by it, and ``find_alternates`` derives its requirement from it. A field
in neither set (``output_voltage``, ``switching_frequency``, a text field) has
no better direction: it can be ranked only against a constraint that names a
target.
"""
from __future__ import annotations

#: More is better (ratings, capability).
AT_LEAST = frozenset({
    "output_current", "input_voltage_max", "voltage_rating", "power_rating",
    "output_voltage_max", "gain_bandwidth_hz", "slew_rate_v_per_us",
    "number_of_channels", "bits", "sample_rate_hz", "speed_hz", "flash_kb",
    "ram_kb", "gpio", "tx_power_dbm", "data_rate_bps", "cmrr_db", "psrr_db",
})
#: Less is better (losses, error terms).
AT_MOST = frozenset({
    "dropout_voltage", "quiescent_current", "tolerance", "input_voltage_min",
    "input_noise_density_nv_sqrthz", "input_offset_voltage",
    "input_bias_current", "input_offset_current", "output_voltage_accuracy",
    "rx_sensitivity_dbm",
})
#: Fields whose value is an operating span ``(lo, hi)``, not one number.
SPAN_FIELDS = frozenset({"supply_voltage_v"})
#: Fields that say what a part can be SET to: one number for a fixed part, a
#: ``(lo, hi)`` span for an adjustable one. A constraint asks whether the part can
#: produce such a value (#582).
SETTABLE_FIELDS = frozenset({"output_voltage"})
#: Operating limits: a part outside one does not work or is damaged, so a
#: near miss is a failure. Every other field keeps the 10 % marginal band.
HARD_LIMIT_FIELDS = SPAN_FIELDS | {
    "input_voltage_min", "input_voltage_max", "voltage_rating"}


def better_direction(field: str) -> str | None:
    """``"higher"``, ``"lower"``, or ``None`` when neither is better."""
    if field in AT_LEAST:
        return "higher"
    return "lower" if field in AT_MOST else None
