"""The part classes ``triage_parts`` knows, as data: each field and the distributor
parameter names it is read from.

Split out of :mod:`triage_attributes` (#591), which reads the values. **Which names are
checked.** The ``opamp`` and ``adc`` names were captured from live DigiKey payloads on the
date in :data:`KEYS_CAPTURED`. Those payloads are a distributor's data and are not in this
repository: its tests run on synthetic ones, which hold the code to these names and do not
show that DigiKey still uses them. For the ``ldo``, ``buck``, ``mlcc`` and ``resistor``
names no dated capture is recorded. The names of
every class made by :func:`_unchecked_class`, and of every field made with
:func:`_unchecked`, are DigiKey's as they are understood to be, NOT compared with a live
payload: ``class_vocabulary`` lists those fields as ``unverified_fields``. A name that is
wrong leaves its field missing, which is *marginal*, never a pass.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from functools import partial
from typing import Any

# =============================================================================
# 3. Per-class attribute maps — data, not code per class
# =============================================================================

@dataclass(frozen=True)
class AttributeSpec:
    """canonical field ← DigiKey ``ParameterText`` names (checked in order).

    ``parser``: ``quantity`` (single value; an ``@`` qualifier is
    :attr:`Reading.qualifier`) |
    ``quantity_max`` (single value, or the max of an ``a ~ b`` range) |
    ``quantity_paren`` (strips a parenthetical and a ``Max`` / ``Typ`` first:
    ``"36mOhm Max"``) |
    ``supply_total`` / ``supply_per_channel`` (``"17µA (x2 Channels)"`` → 34 µA for the
    package, 17 µA for a channel, #591) |
    ``range_low`` (the lower end of an ``a ~ b`` range, nothing of a single value) |
    ``temperature_range`` (``"-40°C ~ 125°C (TJ)"`` → an interval, only of a range) |
    ``switch_current`` (``"3.7A (Switch)"``, which is no output current) |
    ``ambient_current`` / ``case_current`` (of ``"11A (Ta), 52A (Tc)"``, one each) |
    ``smallest_size`` (``"+20V, -16V"`` → the -16 V, and the note names both) |
    ``quantity_first`` (one value written in several ways: ``"0.1W, 1/10W"`` → 0.1 W) |
    ``quantity_or_range`` (``"500kHz"`` or, for what the board sets, ``"0.1MHz ~ 2MHz"``) |
    ``height`` (mm: ``0.083" (2.10mm)``, or the third size of ``4 x 4 x 2.1mm``) |
    ``quantity_range`` (an ``a ~ b`` range → ``(lo, hi)`` Quantity interval;
    a single value degrades to a zero-width interval) |
    ``output_setting`` (what a regulator can produce, from its Min/Fixed and Max
    voltages and its Output Type: one value when fixed, a ``(lo, hi)`` interval
    when adjustable, #582) |
    ``span_pair`` (exactly two attribute names = the Min/Max halves of an
    interval published as separate parameters) |
    ``sample_rate`` (bare SI count-per-second — ``"200k"``/``"1M"`` → Hz) |
    ``count_max`` (max of a comma list — ``"4, 8"`` inputs → 8) |
    ``rail_to_rail`` (Output Type text → does it say rail-to-rail?) |
    ``interface`` (text with ``²`` normalized so ``I²C`` == ``I2C``) |
    ``memory_kb`` (flash/RAM size → dimensionless Quantity in KB; handles both
    ``"256KB"`` / ``"1MB"`` and DigiKey's organization form ``"256K x 8"``) |
    ``package`` | ``text`` | ``flag`` (Yes/No → bool).
    """

    field: str
    attributes: tuple[str, ...]
    parser: str
    unverified: bool = False    # the parameter names were not seen in a live payload


_unchecked = partial(AttributeSpec, unverified=True)


def _unchecked_class(**cmap: Any) -> dict:
    """A class none of whose parameter names were compared with a live payload."""
    return {**cmap, "fields": tuple(replace(s, unverified=True) for s in cmap["fields"])}


# A regulator's Min/Fixed voltage is the output of a fixed part and the reference
# of an adjustable one; these two parameters tell which.
_OUTPUT_MAX = "Voltage - Output (Max)"
_OUTPUT_TYPE = "Output Type"

_PACKAGE = AttributeSpec("package", ("Supplier Device Package", "Package / Case"), "package")
_TEMPERATURE = _unchecked("operating_temperature", ("Operating Temperature",),
                          "temperature_range")
_IQ = _unchecked("quiescent_current", ("Current - Quiescent (Iq)", "Current - Quiescent"),
                 "quantity_paren")

# What a switching regulator is chosen on. A boost's "Current - Output" is often its
# switch's, "3.7A (Switch)", which is the current limit and no output current.
_SWITCHER_FIELDS = (
    AttributeSpec("input_voltage_min", ("Voltage - Input (Min)",), "quantity"),
    AttributeSpec("input_voltage_max", ("Voltage - Input (Max)",), "quantity"),
    AttributeSpec("output_voltage",
                  ("Voltage - Output (Min/Fixed)", _OUTPUT_MAX, _OUTPUT_TYPE),
                  "output_setting"),
    AttributeSpec("output_voltage_max", (_OUTPUT_MAX,), "quantity"),
    AttributeSpec("output_current", ("Current - Output",), "quantity"),
    _unchecked("switch_current_limit", ("Current - Output",), "switch_current"),
    AttributeSpec("switching_frequency", ("Frequency - Switching",), "quantity_or_range"),
    AttributeSpec("fet_integrated", ("FET - Integrated",), "flag"),
    AttributeSpec("synchronous", ("Synchronous Rectifier",), "flag"),
    _IQ,
    _TEMPERATURE,
    _PACKAGE,
)
_SWITCHER_DATASHEET = ("efficiency_pct", "light_load_mode", "high_side_rds_on",
                       "low_side_rds_on", "output_voltage_accuracy", "theta_ja")
_INPUT_RANGE = ("input_headroom_low", "input_headroom_high")

#: When a class's parameter names were compared with a live DigiKey payload. The payloads
#: are not in this repository; a fresh live check changes the date.
KEYS_CAPTURED = {"opamp": "2026-07-11", "adc": "2026-07-11"}

#: ``fields`` come from a distributor's parameters or a datasheet table; ``datasheet``
#: names the quantities no distributor lists, which only a table gives.
CLASS_ATTRIBUTE_MAPS: dict[str, dict] = {
    "ldo": {
        "display": "LDO linear regulator",
        "search_keywords": "LDO linear voltage regulator",
        "fields": (
            AttributeSpec("output_voltage",
                          ("Voltage - Output (Min/Fixed)", "Voltage - Output",
                           _OUTPUT_MAX, _OUTPUT_TYPE),
                          "output_setting"),
            AttributeSpec("dropout_voltage", ("Voltage Dropout (Max)",),
                          "quantity"),
            AttributeSpec("output_current", ("Current - Output",), "quantity"),
            AttributeSpec("input_voltage_max", ("Voltage - Input (Max)",),
                          "quantity"),
            AttributeSpec("quiescent_current", ("Current - Quiescent (Iq)",),
                          "quantity"),
            AttributeSpec("output_type", ("Output Type",), "text"),
            AttributeSpec("package",
                          ("Supplier Device Package", "Package / Case"),
                          "package"),
        ),
        "datasheet": ("input_voltage_min", "output_voltage_accuracy", "psrr_db",
                      "operating_temperature", "theta_ja"),
    },
    "buck": {
        "display": "buck (step-down) switching regulator",
        "search_keywords": "buck switching regulator step-down",
        "fields": _SWITCHER_FIELDS,
        "datasheet": _SWITCHER_DATASHEET,
    },
    "mlcc": {
        "display": "multilayer ceramic capacitor",
        "search_keywords": "ceramic capacitor",
        "fields": (
            AttributeSpec("capacitance", ("Capacitance",), "quantity"),
            AttributeSpec("voltage_rating", ("Voltage - Rated",), "quantity"),
            AttributeSpec("tolerance", ("Tolerance",), "quantity"),
            AttributeSpec("dielectric", ("Temperature Coefficient",), "text"),
            AttributeSpec("package",
                          ("Package / Case", "Supplier Device Package"),
                          "package"),
        ),
    },
    "resistor": {
        "display": "fixed resistor",
        "search_keywords": "chip resistor",
        "fields": (
            AttributeSpec("resistance", ("Resistance",), "quantity"),
            AttributeSpec("tolerance", ("Tolerance",), "quantity"),
            AttributeSpec("power_rating", ("Power (Watts)",), "quantity_first"),
            AttributeSpec("temp_coefficient", ("Temperature Coefficient",),
                          "text"),
            AttributeSpec("package",
                          ("Package / Case", "Supplier Device Package"),
                          "package"),
        ),
    },
    # Attribute names below were captured from live DigiKey Product Search V4
    # keyword payloads on 2026-07-11 — they were the real ``ParameterText``
    # strings then, not guesses, except where marked UNVERIFIED. The captures
    # (opamp_ and adc_digikey_search.json) are not in this repository.
    # Canonical field names match what authoring.design_architect emits in
    # its SR-89 requirement handoff (gain_bandwidth_hz / slew_rate_v_per_us /
    # input_noise_density_nv_sqrthz / supply_voltage_v / rail_to_rail_output)
    # so the architect→triage path connects without translation.
    "opamp": {
        "display": "operational amplifier",
        "search_keywords": "op amp operational amplifier",
        # words for a yes/no field, when the spec asks for a yes
        "flag_keywords": {"rail_to_rail_output": "rail-to-rail",
                          "rail_to_rail_input": "rail-to-rail"},
        "fields": (
            AttributeSpec("gain_bandwidth_hz", ("Gain Bandwidth Product",),
                          "quantity"),
            AttributeSpec("slew_rate_v_per_us", ("Slew Rate",), "quantity"),
            # UNVERIFIED attribute name: DigiKey's op-amp keyword payloads
            # carried no noise-density parameter at capture time (checked on
            # general-purpose AND zero-drift precision parts). Kept so the
            # architect's noise constraint lands *marginal* ("missing this
            # field") — loud, never a silent pass — and starts extracting the
            # moment DigiKey ships the parameter under this name.
            _unchecked("input_noise_density_nv_sqrthz", ("Noise Density",), "quantity"),
            AttributeSpec("supply_voltage_v",
                          ("Voltage - Supply Span (Min)",
                           "Voltage - Supply Span (Max)"),
                          "span_pair"),
            AttributeSpec("rail_to_rail_output", ("Output Type",),
                          "rail_to_rail"),
            # No parameter of this kind in the captured payloads either.
            _unchecked("rail_to_rail_input", ("Rail-to-Rail Input", "Rail to Rail"),
                       "rail_to_rail_input"),
            AttributeSpec("output_type", ("Output Type",), "text"),
            # The whole package's: a quad at 60 µA a channel draws 240 µA.
            AttributeSpec("quiescent_current", ("Current - Supply",), "supply_total"),
            AttributeSpec("quiescent_current_per_channel", ("Current - Supply",),
                          "supply_per_channel"),
            AttributeSpec("number_of_channels", ("Number of Circuits",),
                          "count_max"),
            AttributeSpec("input_offset_voltage", ("Voltage - Input Offset",),
                          "quantity"),
            AttributeSpec("input_bias_current", ("Current - Input Bias",),
                          "quantity"),
            AttributeSpec("output_current", ("Current - Output / Channel",),
                          "quantity"),
            AttributeSpec("amplifier_type", ("Amplifier Type",), "text"),
            _TEMPERATURE,
            _PACKAGE,
        ),
        "datasheet": (*_INPUT_RANGE, "output_swing_headroom", "cmrr_db", "psrr_db",
                      "input_offset_current", "input_offset_drift",
                      "input_current_noise_density", "open_loop_gain_db", "phase_margin",
                      "min_stable_gain", "theta_ja"),
    },
    "adc": {
        "display": "analog-to-digital converter",
        "search_keywords": "analog to digital converter ADC",
        "fields": (
            AttributeSpec("bits", ("Number of Bits",), "quantity"),
            AttributeSpec("sample_rate_hz", ("Sampling Rate (Per Second)",),
                          "sample_rate"),
            # "Number of Inputs" is a comma list when differential and
            # single-ended counts differ ("4, 8") — count_max reports the
            # single-ended (larger) count.
            AttributeSpec("number_of_channels", ("Number of Inputs",),
                          "count_max"),
            AttributeSpec("interface", ("Data Interface", "Interface"),
                          "interface"),
            AttributeSpec("architecture", ("Architecture",), "text"),
            AttributeSpec("input_type", ("Input Type",), "text"),
            AttributeSpec("supply_voltage_v",
                          ("Voltage - Supply, Analog", "Voltage - Supply"),
                          "quantity_range"),
            AttributeSpec("package",
                          ("Supplier Device Package", "Package / Case"),
                          "package"),
        ),
    },
    # ---- digital / wireless silicon (SR-331) -------------------------------
    # DigiKey ``ParameterText`` names for the "Embedded - Microcontrollers",
    # "RF" (transceiver/SoC), and RF/Cellular "Module" categories. These are
    # the well-known, long-stable names (Core Processor / Speed / Program
    # Memory Size / RAM Size / Connectivity / Frequency / Data Rate / Power -
    # Output / Sensitivity …) but were NOT re-captured from a live payload for
    # this slice — treat as UNVERIFIED like the op-amp noise-density field: a
    # name that doesn't match lands the constraint *marginal* ("candidate is
    # missing this field"), loud and never a silent pass, and starts extracting
    # the moment the real name is confirmed. Memory sizes use the ``memory_kb``
    # parser (dimensionless KB); RF power/sensitivity are dBm and data rate is
    # bps (units added to _UNIT_ALIASES).
    "mcu": _unchecked_class(
        display="microcontroller",
        search_keywords="microcontroller MCU",
        fields=(
            AttributeSpec("core", ("Core Processor",), "text"),
            AttributeSpec("core_size", ("Core Size",), "text"),
            AttributeSpec("speed_hz", ("Speed",), "quantity"),
            AttributeSpec("flash_kb", ("Program Memory Size",), "memory_kb"),
            AttributeSpec("ram_kb", ("RAM Size",), "memory_kb"),
            AttributeSpec("gpio", ("Number of I/O",), "quantity"),
            AttributeSpec("supply_voltage_v",
                          ("Voltage - Supply (Vcc/Vdd)", "Voltage - Supply"),
                          "quantity_range"),
            AttributeSpec("connectivity", ("Connectivity",), "interface"),
            AttributeSpec("package",
                          ("Supplier Device Package", "Package / Case"),
                          "package"),
        ),
    ),
    "wireless_soc": _unchecked_class(
        display="wireless SoC (BLE / Thread / Zigbee / 802.15.4)",
        search_keywords="wireless SoC Bluetooth BLE 802.15.4 Thread Zigbee",
        fields=(
            AttributeSpec("core", ("Core Processor",), "text"),
            AttributeSpec("speed_hz", ("Speed",), "quantity"),
            AttributeSpec("flash_kb", ("Program Memory Size",), "memory_kb"),
            AttributeSpec("ram_kb", ("RAM Size",), "memory_kb"),
            AttributeSpec("protocol",
                          ("Protocol", "Modulation or Protocol",
                           "RF Family/Standard"),
                          "interface"),
            AttributeSpec("frequency_hz", ("Frequency",), "quantity_max"),
            AttributeSpec("tx_power_dbm", ("Power - Output",), "quantity"),
            AttributeSpec("rx_sensitivity_dbm", ("Sensitivity",), "quantity"),
            AttributeSpec("data_rate_bps", ("Data Rate",), "quantity_max"),
            AttributeSpec("connectivity", ("Connectivity",), "interface"),
            AttributeSpec("supply_voltage_v",
                          ("Voltage - Supply (Vcc/Vdd)", "Voltage - Supply"),
                          "quantity_range"),
            AttributeSpec("package",
                          ("Supplier Device Package", "Package / Case"),
                          "package"),
        ),
    ),
    "wifi_module": _unchecked_class(
        display="Wi-Fi module",
        search_keywords="WiFi module 802.11 transceiver",
        fields=(
            AttributeSpec("wifi_standard", ("Protocol", "Standard"),
                          "interface"),
            AttributeSpec("frequency_hz", ("Frequency",), "quantity_max"),
            AttributeSpec("data_rate_bps", ("Data Rate",), "quantity_max"),
            AttributeSpec("host_interface", ("Interface", "Serial Interfaces"),
                          "interface"),
            AttributeSpec("antenna", ("Antenna Connector", "Antenna Type"),
                          "text"),
            AttributeSpec("supply_voltage_v",
                          ("Voltage - Supply", "Voltage - Supply (Vcc/Vdd)"),
                          "quantity_range"),
            AttributeSpec("package",
                          ("Package", "Package / Case",
                           "Supplier Device Package"),
                          "package"),
        ),
    ),
    "cellular_module": _unchecked_class(
        display="cellular module (LTE-M / NB-IoT / Cat-1)",
        search_keywords="cellular module LTE NB-IoT Cat-M1 modem",
        fields=(
            AttributeSpec("protocol", ("Protocol", "Cellular Standard"),
                          "interface"),
            AttributeSpec("data_rate_bps", ("Data Rate (Max)", "Data Rate"),
                          "quantity_max"),
            AttributeSpec("host_interface", ("Interface", "Serial Interfaces"),
                          "interface"),
            AttributeSpec("gnss", ("Feature", "GNSS"), "text"),
            AttributeSpec("antenna", ("Antenna Connector",), "text"),
            AttributeSpec("supply_voltage_v",
                          ("Voltage - Supply", "Voltage - Supply (Vcc/Vdd)"),
                          "quantity_range"),
            AttributeSpec("package",
                          ("Package", "Package / Case"), "package"),
        ),
    ),
    # ---- #591 ---------------------------------------------------------------
    "inductor": _unchecked_class(
        display="fixed power inductor",
        search_keywords="fixed inductor power shielded",
        fields=(
            AttributeSpec("inductance", ("Inductance",), "quantity"),
            AttributeSpec("tolerance", ("Tolerance",), "quantity"),
            # Two limits: the core's, past which the inductance falls, and the
            # winding's, at which the part gets hot. One never stands in for the other.
            AttributeSpec("saturation_current", ("Current - Saturation (Isat)",
                                                 "Current - Saturation"), "quantity_paren"),
            AttributeSpec("rms_current", ("Current Rating (Amps)", "Current Rating"),
                          "quantity_paren"),
            AttributeSpec("dc_resistance", ("DC Resistance (DCR)", "DC Resistance (DCR) (Max)"),
                          "quantity_paren"),
            AttributeSpec("self_resonant_frequency", ("Frequency - Self Resonant",),
                          "quantity"),
            AttributeSpec("shielding", ("Shielding",), "text"),
            AttributeSpec("height", ("Height - Seated (Max)", "Height (Max)",
                                     "Size / Dimension", "Supplier Device Package"),
                          "height"),
            _TEMPERATURE,
            # "Nonstandard" is a usual Package / Case here; the size is beside it.
            AttributeSpec("package", ("Package / Case", "Supplier Device Package",
                                      "Size / Dimension"), "package"),
        ),
    ),
    "boost": _unchecked_class(
        display="boost (step-up) switching regulator",
        search_keywords="boost switching regulator step-up",
        fields=_SWITCHER_FIELDS, datasheet=_SWITCHER_DATASHEET),
    "buck_boost": _unchecked_class(
        display="buck-boost switching regulator",
        search_keywords="buck-boost switching regulator",
        fields=_SWITCHER_FIELDS, datasheet=_SWITCHER_DATASHEET),
    "power_module": _unchecked_class(
        display="DC-DC converter module, inductor included",
        search_keywords="DC DC converter module",
        fields=(
            AttributeSpec("input_voltage_min", ("Voltage - Input (Min)",), "quantity"),
            AttributeSpec("input_voltage_max", ("Voltage - Input (Max)",), "quantity"),
            AttributeSpec("output_voltage",
                          ("Voltage - Output 1", "Voltage - Output (Min/Fixed)",
                           _OUTPUT_MAX, _OUTPUT_TYPE), "output_setting"),
            AttributeSpec("output_current", ("Current - Output (Max)", "Current - Output"),
                          "quantity"),
            AttributeSpec("efficiency_pct", ("Efficiency",), "quantity"),
            AttributeSpec("switching_frequency", ("Frequency - Switching",),
                          "quantity_or_range"),
            AttributeSpec("isolation_voltage", ("Voltage - Isolation",), "quantity"),
            _IQ,
            AttributeSpec("height", ("Height - Seated (Max)", "Size / Dimension",
                                     "Supplier Device Package"), "height"),
            _TEMPERATURE,
            AttributeSpec("package", ("Supplier Device Package", "Package / Case",
                                      "Size / Dimension"), "package"),
        ),
        datasheet=("light_load_mode", "output_voltage_accuracy", "theta_ja")),
    "comparator": _unchecked_class(
        display="comparator",
        search_keywords="comparator",
        fields=(
            AttributeSpec("propagation_delay", ("Propagation Delay (Max)",), "quantity"),
            AttributeSpec("supply_voltage_v", ("Voltage - Supply, Single/Dual (±)",
                                               "Voltage - Supply"), "quantity_range"),
            AttributeSpec("quiescent_current", ("Current - Quiescent (Max)",),
                          "supply_total"),
            AttributeSpec("quiescent_current_per_channel", ("Current - Quiescent (Max)",),
                          "supply_per_channel"),
            AttributeSpec("number_of_channels", ("Number of Elements",), "count_max"),
            AttributeSpec("input_offset_voltage", ("Voltage - Input Offset (Max)",),
                          "quantity"),
            AttributeSpec("input_bias_current", ("Current - Input Bias (Max)",),
                          "quantity"),
            AttributeSpec("hysteresis", ("Hysteresis",), "quantity"),
            AttributeSpec("output_type", ("Output Type",), "text"),
            AttributeSpec("rail_to_rail_input", ("Rail-to-Rail Input", "Rail to Rail"),
                          "rail_to_rail_input"),
            _TEMPERATURE, _PACKAGE,
        ),
        datasheet=(*_INPUT_RANGE, "output_current", "cmrr_db", "psrr_db", "theta_ja")),
    "voltage_reference": _unchecked_class(
        display="voltage reference",
        search_keywords="voltage reference",
        fields=(
            AttributeSpec("output_voltage", ("Voltage - Output (Min/Fixed)", _OUTPUT_MAX,
                                             _OUTPUT_TYPE), "output_setting"),
            AttributeSpec("output_voltage_accuracy", ("Tolerance",), "quantity"),
            AttributeSpec("temperature_drift", ("Temperature Coefficient",), "quantity"),
            AttributeSpec("low_frequency_noise", ("Noise - 0.1Hz to 10Hz",), "quantity"),
            AttributeSpec("reference_type", ("Reference Type",), "text"),
            AttributeSpec("input_voltage_min", ("Voltage - Input",), "range_low"),
            AttributeSpec("input_voltage_max", ("Voltage - Input",), "quantity_max"),
            AttributeSpec("output_current", ("Current - Output",), "quantity"),
            AttributeSpec("quiescent_current", ("Current - Supply",), "quantity_paren"),
            _TEMPERATURE, _PACKAGE,
        ),
        datasheet=("dropout_voltage", "psrr_db", "theta_ja")),
    "load_switch": _unchecked_class(
        display="load switch / power distribution switch",
        search_keywords="load switch power distribution switch",
        fields=(
            AttributeSpec("input_voltage_min", ("Voltage - Load",), "range_low"),
            AttributeSpec("input_voltage_max", ("Voltage - Load",), "quantity_max"),
            AttributeSpec("output_current", ("Current - Output (Max)",), "quantity"),
            AttributeSpec("on_resistance", ("Rds On (Typ)",), "quantity"),
            AttributeSpec("number_of_channels", ("Number of Outputs",), "count_max"),
            _IQ, _TEMPERATURE, _PACKAGE,
        ),
        datasheet=("current_limit", "theta_ja")),
    # Voltages, currents and charge are sizes, for a P-channel part too.
    "mosfet": _unchecked_class(
        display="MOSFET (single)",
        search_keywords="MOSFET single",
        fields=(
            AttributeSpec("channel_type", ("FET Type",), "text"),
            AttributeSpec("drain_source_voltage", ("Drain to Source Voltage (Vdss)",),
                          "quantity"),
            AttributeSpec("gate_source_voltage_max", ("Vgs (Max)",), "smallest_size"),
            AttributeSpec("drain_current", ("Current - Continuous Drain (Id) @ 25°C",),
                          "ambient_current"),
            AttributeSpec("drain_current_case",
                          ("Current - Continuous Drain (Id) @ 25°C",), "case_current"),
            AttributeSpec("rds_on", ("Rds On (Max) @ Id, Vgs",), "quantity"),
            AttributeSpec("gate_threshold_voltage", ("Vgs(th) (Max) @ Id",), "quantity"),
            AttributeSpec("gate_charge", ("Gate Charge (Qg) (Max) @ Vgs",), "quantity"),
            _TEMPERATURE, _PACKAGE,
        ),
        datasheet=("theta_ja",)),
}
