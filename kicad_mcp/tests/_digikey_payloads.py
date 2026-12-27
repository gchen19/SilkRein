"""SYNTHETIC DigiKey Product Search v4 responses, one per ``triage_parts`` class.

Nothing here is a DigiKey response or was copied from one. The part numbers, makers,
prices and values are made up. The field names and the nesting are those that
``digikey._parse_part_listings`` and ``digikey_parametric.parse_filter_options`` read and
that DigiKey's published v4 schema gives (compared with the client that the PyPI package
``digikey-api`` 2.1.0 has generated from it). The real captures are not redistributed
(``THIRD_PARTY_NOTICES.md``), and the tests that need them are skipped without them.

The ``ParameterText`` names are written out here by hand, NOT taken from
``CLASS_ATTRIBUTE_MAPS``: a name changed there no longer finds its value here. That holds
the code to these names. It does not show that DigiKey uses them today.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ClassPayload:
    """``params`` and the ``fields`` that ``extract_fields`` must read from them; ``others``
    has more ``(params, fields)``, sparse parts for the other names the class reads. A
    quantity is ``(value, unit)`` and a span ``(low, high, unit)``."""

    params: dict[str, str]
    fields: dict
    others: tuple[tuple[dict[str, str], dict], ...] = ()

    @property
    def parts(self) -> tuple[tuple[dict[str, str], dict], ...]:
        return (self.params, self.fields), *self.others


def category_path(*nodes: tuple[int, str]) -> dict:
    """A product's ``Category``: the top one, each holding the one below it."""
    path: dict = {}
    for i, (cid, name) in reversed(list(enumerate(nodes))):
        path = {"CategoryId": cid, "ParentId": nodes[i - 1][0] if i else 0, "Name": name,
                "ChildCategories": [path] if path else []}
    return path


def product(mpn: str, params: dict[str, str], *, stock: int = 1200, moq: int = 1,
            status: str = "Active", price: float = 1.0) -> dict:
    """One entry of ``Products``."""
    return {
        "Description": {"ProductDescription": f"SYNTHETIC {mpn}",
                        "DetailedDescription": f"Synthetic test part {mpn}, not for sale"},
        "Manufacturer": {"Id": 1, "Name": "Example Semiconductor"},
        "ManufacturerProductNumber": mpn,
        "UnitPrice": price,
        "ProductUrl": f"https://example.invalid/{mpn}",
        "DatasheetUrl": f"https://example.invalid/{mpn}.pdf",
        "PhotoUrl": "",
        "ProductVariations": [{
            "DigiKeyProductNumber": f"SYN-{mpn}-ND",
            "PackageType": {"Id": 2, "Name": "Cut Tape (CT)"},
            "StandardPricing": [
                {"BreakQuantity": moq, "UnitPrice": price, "TotalPrice": price * moq}],
            "MinimumOrderQuantity": moq,
            "QuantityAvailableforPackageType": stock,
        }],
        "QuantityAvailable": stock,
        "ProductStatus": {"Id": 0, "Status": status},
        "Parameters": [
            {"ParameterId": 9000 + i, "ParameterText": name, "ParameterType": "String",
             "ValueId": f"syn{i}", "ValueText": value}
            for i, (name, value) in enumerate(params.items())],
        "Category": category_path((900, "Synthetic category")),
        "ManufacturerLeadWeeks": "13",
        "Series": {"Id": 0, "Name": "SYN"},
        "Classifications": {"RohsStatus": "ROHS3 Compliant", "ReachStatus": "REACH Unaffected"},
    }


def filter_options(category: int, parameters: dict[str, tuple[int, list[str]]]) -> dict:
    """``FilterOptions``: ``{name: (parameter id, [value, ...])}`` of one category. A
    value's id is ``<parameter id>-<its place>``."""
    return {"ParametricFilters": [
        {"Category": {"Id": category, "Value": "Synthetic category"},
         "ParameterType": "String", "ParameterId": pid, "ParameterName": name,
         "FilterValues": [{"ProductCount": 1, "ValueId": f"{pid}-{i}", "ValueName": value,
                           "RangeFilterType": "Range"} for i, value in enumerate(values)]}
        for name, (pid, values) in parameters.items()]}


def response(products: list[dict], options: dict | None = None) -> dict:
    """A whole keyword-search response."""
    return {"Products": products, "ProductsCount": len(products), "ExactMatches": [],
            **({"FilterOptions": options} if options else {})}


_TEMP = {"operating_temperature": (-40, 125, "degC")}
_CASE = ({"Package / Case": "SOT-23-6"}, {"package": "SOT-23-6"})
_SUPPLIER = ({"Supplier Device Package": "0805"}, {"package": "0805"})
_SOT = {"package": "SOT-23-5"}

_SWITCHER = ClassPayload(
    {"Voltage - Input (Min)": "4.1V", "Voltage - Input (Max)": "31V",
     "Voltage - Output (Min/Fixed)": "0.7V", "Voltage - Output (Max)": "27V",
     "Output Type": "Adjustable", "Current - Output": "2.3A",
     "Frequency - Switching": "300kHz ~ 1.7MHz", "FET - Integrated": "Yes",
     "Synchronous Rectifier": "No", "Current - Quiescent (Iq)": "37µA",
     "Operating Temperature": "-40°C ~ 125°C (TJ)", "Supplier Device Package": "SOT-23-5"},
    {"input_voltage_min": (4.1, "V"), "input_voltage_max": (31, "V"),
     "output_voltage": (0.7, 27, "V"), "output_kind": "adjustable",
     "output_voltage_max": (27, "V"), "output_current": (2.3, "A"),
     "switching_frequency": (300e3, 1.7e6, "Hz"), "fet_integrated": True,
     "synchronous": False, "quiescent_current": (37e-6, "A"), **_TEMP, **_SOT},
    (_CASE, ({"Current - Quiescent": "41µA"}, {"quiescent_current": (41e-6, "A")}),
     ({"Voltage - Output (Min/Fixed)": "2.7V", "Output Type": "Fixed"},
      {"output_voltage": (2.7, "V"), "output_kind": "fixed", "output_voltage_max": (2.7, "V")}),
     # the same name again: a switch's current is a limit, not an output current
     ({"Current - Output": "3.1A (Switch)"}, {"switch_current_limit": (3.1, "A")})))

PAYLOADS: dict[str, ClassPayload] = {
    "ldo": ClassPayload(
        {"Voltage - Output (Min/Fixed)": "3.3V", "Voltage - Output (Max)": "-",
         "Output Type": "Fixed", "Voltage Dropout (Max)": "0.21V @ 600mA",
         "Current - Output": "600mA", "Voltage - Input (Max)": "6.1V",
         "Current - Quiescent (Iq)": "33µA", "Supplier Device Package": "SOT-23-5"},
        {"output_voltage": (3.3, "V"), "output_kind": "fixed", "output_type": "Fixed",
         "dropout_voltage": (0.21, "V"), "output_current": (0.6, "A"),
         "input_voltage_max": (6.1, "V"), "quiescent_current": (33e-6, "A"), **_SOT},
        (_CASE,
         ({"Voltage - Output": "0.9V ~ 4.7V"},
          {"output_voltage": (0.9, 4.7, "V"), "output_kind": "adjustable"}),
         ({"Voltage - Output (Min/Fixed)": "0.9V", "Voltage - Output (Max)": "4.7V"},
          {"output_voltage": (0.9, 4.7, "V"), "output_kind": "adjustable"}))),
    "buck": _SWITCHER,
    "boost": _SWITCHER,
    "buck_boost": _SWITCHER,
    "mlcc": ClassPayload(
        {"Capacitance": "4.7 µF", "Voltage - Rated": "16V", "Tolerance": "±10%",
         "Temperature Coefficient": "X7R", "Package / Case": "0603 (1608 Metric)"},
        {"capacitance": (4.7e-6, "F"), "voltage_rating": (16, "V"), "tolerance": (10, "%"),
         "dielectric": "X7R", "package": "0603"}, (_SUPPLIER,)),
    "resistor": ClassPayload(
        {"Resistance": "7.7 kOhms", "Tolerance": "±1%", "Power (Watts)": "0.1W, 1/10W",
         "Temperature Coefficient": "±100ppm/°C", "Package / Case": "0603 (1608 Metric)"},
        {"resistance": (7.7e3, "ohm"), "tolerance": (1, "%"), "power_rating": (0.1, "W"),
         "temp_coefficient": "±100ppm/°C", "package": "0603"}, (_SUPPLIER,)),
    "opamp": ClassPayload(
        {"Amplifier Type": "General Purpose", "Number of Circuits": "2",
         "Output Type": "Rail-to-Rail", "Slew Rate": "2.7V/µs",
         "Gain Bandwidth Product": "3.4 MHz", "Current - Input Bias": "3 pA",
         "Voltage - Input Offset": "1.3 mV", "Current - Supply": "70µA (x2 Channels)",
         "Current - Output / Channel": "23 mA", "Voltage - Supply Span (Min)": "1.9 V",
         "Voltage - Supply Span (Max)": "5.6 V", "Noise Density": "19nV/√Hz",
         "Rail-to-Rail Input": "Yes", "Operating Temperature": "-40°C ~ 125°C (TA)",
         "Supplier Device Package": "SOT-23-5"},
        {"amplifier_type": "General Purpose", "number_of_channels": (2, ""),
         "output_type": "Rail-to-Rail", "rail_to_rail_output": True,
         "rail_to_rail_input": True, "slew_rate_v_per_us": (2.7, "V/us"),
         "gain_bandwidth_hz": (3.4e6, "Hz"), "input_bias_current": (3e-12, "A"),
         "input_offset_voltage": (1.3e-3, "V"), "quiescent_current": (140e-6, "A"),
         "quiescent_current_per_channel": (70e-6, "A"), "output_current": (0.023, "A"),
         "supply_voltage_v": (1.9, 5.6, "V"),
         "input_noise_density_nv_sqrthz": (19e-9, "V/sqrtHz"), **_TEMP, **_SOT},
        (_CASE, ({"Rail to Rail": "Input and Output"}, {"rail_to_rail_input": True}))),
    "adc": ClassPayload(
        {"Number of Bits": "14", "Sampling Rate (Per Second)": "310k",
         "Number of Inputs": "3, 6", "Input Type": "Differential, Single Ended",
         "Data Interface": "I²C, SPI", "Architecture": "SAR",
         "Voltage - Supply, Analog": "2.6V ~ 5.4V", "Supplier Device Package": "SOT-23-5"},
        {"bits": (14, ""), "sample_rate_hz": (310e3, "Hz"), "number_of_channels": (6, ""),
         "input_type": "Differential, Single Ended", "interface": "I2C, SPI",
         "architecture": "SAR", "supply_voltage_v": (2.6, 5.4, "V"), **_SOT},
        (_CASE, ({"Interface": "SPI"}, {"interface": "SPI"}),
         ({"Voltage - Supply": "3.1V"}, {"supply_voltage_v": (3.1, 3.1, "V")}))),
    "mcu": ClassPayload(
        {"Core Processor": "Example Core M", "Core Size": "32-Bit", "Speed": "72MHz",
         "Connectivity": "I²C, SPI, UART/USART", "Number of I/O": "27",
         "Program Memory Size": "192KB (192K x 8)", "RAM Size": "24K x 8",
         "Voltage - Supply (Vcc/Vdd)": "1.8V ~ 3.5V", "Supplier Device Package": "32-LQFP (7x7)"},
        {"core": "Example Core M", "core_size": "32-Bit", "speed_hz": (72e6, "Hz"),
         "connectivity": "I2C, SPI, UART/USART", "gpio": (27, ""), "flash_kb": (192, ""),
         "ram_kb": (24, ""), "supply_voltage_v": (1.8, 3.5, "V"), "package": "LQFP-32"},
        (_CASE, ({"Voltage - Supply": "2V ~ 3.4V"}, {"supply_voltage_v": (2, 3.4, "V")}))),
    "wireless_soc": ClassPayload(
        {"Core Processor": "Example Core M", "Speed": "48MHz", "Program Memory Size": "384KB",
         "RAM Size": "48KB", "Protocol": "Bluetooth v5.2, Thread",
         "Frequency": "2.402GHz ~ 2.481GHz", "Power - Output": "7dBm", "Sensitivity": "-93dBm",
         "Data Rate": "250kbps ~ 2Mbps", "Connectivity": "I²C, SPI",
         "Voltage - Supply (Vcc/Vdd)": "1.8V ~ 3.5V", "Supplier Device Package": "32-LQFP (7x7)"},
        {"core": "Example Core M", "speed_hz": (48e6, "Hz"), "flash_kb": (384, ""),
         "ram_kb": (48, ""), "protocol": "Bluetooth v5.2, Thread",
         "frequency_hz": (2.481e9, "Hz"), "tx_power_dbm": (7, "dBm"),
         "rx_sensitivity_dbm": (-93, "dBm"), "data_rate_bps": (2e6, "bps"),
         "connectivity": "I2C, SPI", "supply_voltage_v": (1.8, 3.5, "V"),
         "package": "LQFP-32"},
        (_CASE, ({"Modulation or Protocol": "Zigbee"}, {"protocol": "Zigbee"}),
         ({"RF Family/Standard": "802.15.4"}, {"protocol": "802.15.4"}),
         ({"Voltage - Supply": "2V ~ 3.4V"}, {"supply_voltage_v": (2, 3.4, "V")}))),
    "wifi_module": ClassPayload(
        {"Protocol": "802.11b/g/n", "Frequency": "2.4GHz", "Data Rate": "65Mbps",
         "Interface": "SPI, UART", "Antenna Connector": "PCB Trace",
         "Voltage - Supply": "3V ~ 3.7V", "Package": "SOT-23-5"},
        {"wifi_standard": "802.11b/g/n", "frequency_hz": (2.4e9, "Hz"),
         "data_rate_bps": (65e6, "bps"), "host_interface": "SPI, UART",
         "antenna": "PCB Trace", "supply_voltage_v": (3, 3.7, "V"), **_SOT},
        (_CASE, _SUPPLIER, ({"Standard": "802.11ax"}, {"wifi_standard": "802.11ax"}),
         ({"Serial Interfaces": "I²C"}, {"host_interface": "I2C"}),
         ({"Antenna Type": "Chip"}, {"antenna": "Chip"}),
         ({"Voltage - Supply (Vcc/Vdd)": "3.1V ~ 3.5V"}, {"supply_voltage_v": (3.1, 3.5, "V")}))),
    "cellular_module": ClassPayload(
        {"Protocol": "LTE-M, NB-IoT", "Data Rate (Max)": "1.1Mbps", "Interface": "UART, USB",
         "Feature": "GNSS", "Antenna Connector": "None", "Voltage - Supply": "3.2V ~ 4.4V",
         "Package": "SOT-23-5"},
        {"protocol": "LTE-M, NB-IoT", "data_rate_bps": (1.1e6, "bps"),
         "host_interface": "UART, USB", "gnss": "GNSS", "antenna": "None",
         "supply_voltage_v": (3.2, 4.4, "V"), **_SOT},
        (_CASE, ({"Cellular Standard": "Cat-1"}, {"protocol": "Cat-1"}),
         ({"Data Rate": "300kbps"}, {"data_rate_bps": (300e3, "bps")}),
         ({"Serial Interfaces": "I²C"}, {"host_interface": "I2C"}),
         ({"GNSS": "Yes"}, {"gnss": "Yes"}),
         ({"Voltage - Supply (Vcc/Vdd)": "3.3V ~ 4.1V"}, {"supply_voltage_v": (3.3, 4.1, "V")}))),
    "inductor": ClassPayload(
        {"Inductance": "3.9 µH", "Tolerance": "±20%", "Current - Saturation (Isat)": "5.3A",
         "Current Rating (Amps)": "4.4 A", "DC Resistance (DCR)": "29mOhm Max",
         "Frequency - Self Resonant": "31MHz", "Shielding": "Shielded",
         "Height - Seated (Max)": '0.083" (2.10mm)',
         "Operating Temperature": "-40°C ~ 125°C", "Package / Case": "1210 (3225 Metric)"},
        {"inductance": (3.9e-6, "H"), "tolerance": (20, "%"),
         "saturation_current": (5.3, "A"), "rms_current": (4.4, "A"),
         "dc_resistance": (0.029, "ohm"), "self_resonant_frequency": (31e6, "Hz"),
         "shielding": "Shielded", "height": (2.1, "mm"), "package": "1210", **_TEMP},
        (({"Supplier Device Package": "4mm x 4mm x 1.6mm"},
          {"height": (1.6, "mm"), "package": "4MM X 4MM X 1.6MM"}),
         ({"Current - Saturation": "6.1A"}, {"saturation_current": (6.1, "A")}),
         ({"Current Rating": "3.7A"}, {"rms_current": (3.7, "A")}),
         ({"DC Resistance (DCR) (Max)": "31mOhm"}, {"dc_resistance": (0.031, "ohm")}),
         ({"Height (Max)": "1.9mm"}, {"height": (1.9, "mm")}),
         ({"Size / Dimension": "4mm x 4mm x 1.7mm"},
          {"height": (1.7, "mm"), "package": "4MM X 4MM X 1.7MM"}))),
    "power_module": ClassPayload(
        {"Voltage - Input (Min)": "4.6V", "Voltage - Input (Max)": "35V",
         "Voltage - Output 1": "5.1V", "Current - Output (Max)": "2.9A", "Efficiency": "91%",
         "Frequency - Switching": "570kHz", "Voltage - Isolation": "1.6 kV",
         "Current - Quiescent (Iq)": "43µA", "Height - Seated (Max)": '0.083" (2.10mm)',
         "Operating Temperature": "-40°C ~ 125°C (TA)", "Supplier Device Package": "SOT-23-5"},
        {"input_voltage_min": (4.6, "V"), "input_voltage_max": (35, "V"),
         "output_voltage": (5.1, "V"), "output_kind": "assumed fixed",
         "output_current": (2.9, "A"), "efficiency_pct": (91, "%"),
         "switching_frequency": (570e3, "Hz"), "isolation_voltage": (1600, "V"),
         "quiescent_current": (43e-6, "A"), "height": (2.1, "mm"), **_TEMP, **_SOT},
        (_CASE,
         ({"Voltage - Output (Min/Fixed)": "0.7V", "Voltage - Output (Max)": "5.9V",
           "Output Type": "Adjustable"},
          {"output_voltage": (0.7, 5.9, "V"), "output_kind": "adjustable"}),
         ({"Voltage - Output (Min/Fixed)": "2.7V", "Output Type": "Fixed"},
          {"output_voltage": (2.7, "V"), "output_kind": "fixed"}),
         ({"Current - Output": "1.9A"}, {"output_current": (1.9, "A")}),
         ({"Current - Quiescent": "47µA"}, {"quiescent_current": (47e-6, "A")}),
         ({"Size / Dimension": "9mm x 9mm x 3.3mm"},
          {"height": (3.3, "mm"), "package": "9MM X 9MM X 3.3MM"}),
         ({"Supplier Device Package": "9mm x 9mm x 3.1mm"},
          {"height": (3.1, "mm"), "package": "9MM X 9MM X 3.1MM"}))),
    "comparator": ClassPayload(
        {"Number of Elements": "2", "Output Type": "Open Drain",
         "Voltage - Supply, Single/Dual (±)": "2.1V ~ 34V, ±1.05V ~ 17V",
         "Voltage - Input Offset (Max)": "3.7mV @ 5V", "Current - Input Bias (Max)": "27nA @ 5V",
         "Current - Quiescent (Max)": "90µA (x2 Channels)", "Propagation Delay (Max)": "430ns",
         "Hysteresis": "6mV", "Rail-to-Rail Input": "No",
         "Operating Temperature": "-40°C ~ 125°C", "Supplier Device Package": "SOT-23-5"},
        {"number_of_channels": (2, ""), "output_type": "Open Drain",
         "supply_voltage_v": (2.1, 34, "V"), "input_offset_voltage": (3.7e-3, "V"),
         "input_bias_current": (27e-9, "A"), "quiescent_current": (180e-6, "A"),
         "quiescent_current_per_channel": (90e-6, "A"), "propagation_delay": (430e-9, "s"),
         "hysteresis": (6e-3, "V"), "rail_to_rail_input": False, **_TEMP, **_SOT},
        (_CASE, ({"Rail to Rail": "Input and Output"}, {"rail_to_rail_input": True}),
         ({"Voltage - Supply": "2V ~ 3.4V"}, {"supply_voltage_v": (2, 3.4, "V")}))),
    "voltage_reference": ClassPayload(
        {"Reference Type": "Series", "Output Type": "Fixed",
         "Voltage - Output (Min/Fixed)": "2.6V", "Current - Output": "9 mA",
         "Tolerance": "±0.07%", "Temperature Coefficient": "9ppm/°C",
         "Noise - 0.1Hz to 10Hz": "11µVp-p", "Voltage - Input": "2.8V ~ 13V",
         "Current - Supply": "130µA", "Operating Temperature": "-40°C ~ 125°C (TA)",
         "Supplier Device Package": "SOT-23-5"},
        {"reference_type": "Series", "output_voltage": (2.6, "V"), "output_kind": "fixed",
         "output_current": (9e-3, "A"), "output_voltage_accuracy": (0.07, "%"),
         "temperature_drift": (9, "ppm/degC"), "low_frequency_noise": (11e-6, "Vpp"),
         "input_voltage_min": (2.8, "V"), "input_voltage_max": (13, "V"),
         "quiescent_current": (130e-6, "A"), **_TEMP, **_SOT},
        (_CASE, ({"Voltage - Output (Min/Fixed)": "1.3V", "Voltage - Output (Max)": "17V"},
                 {"output_voltage": (1.3, 17, "V"), "output_kind": "adjustable"}))),
    "load_switch": ClassPayload(
        {"Number of Outputs": "2", "Voltage - Load": "1.1V ~ 5.7V",
         "Current - Output (Max)": "1.7A", "Rds On (Typ)": "47mOhm",
         "Current - Quiescent (Iq)": "19µA", "Operating Temperature": "-40°C ~ 125°C (TA)",
         "Supplier Device Package": "SOT-23-5"},
        {"number_of_channels": (2, ""), "input_voltage_min": (1.1, "V"),
         "input_voltage_max": (5.7, "V"), "output_current": (1.7, "A"),
         "on_resistance": (0.047, "ohm"), "quiescent_current": (19e-6, "A"), **_TEMP, **_SOT},
        (_CASE, ({"Current - Quiescent": "21µA"}, {"quiescent_current": (21e-6, "A")}))),
    "mosfet": ClassPayload(
        {"FET Type": "N-Channel", "Drain to Source Voltage (Vdss)": "43 V",
         "Vgs (Max)": "+21V, -17V",
         "Current - Continuous Drain (Id) @ 25°C": "7.3A (Ta), 31A (Tc)",
         "Rds On (Max) @ Id, Vgs": "13mOhm @ 7A, 10V", "Vgs(th) (Max) @ Id": "2.3V @ 250µA",
         "Gate Charge (Qg) (Max) @ Vgs": "17 nC @ 10 V",
         "Operating Temperature": "-40°C ~ 125°C (TJ)", "Supplier Device Package": "SOT-23-5"},
        {"channel_type": "N-Channel", "drain_source_voltage": (43, "V"),
         "gate_source_voltage_max": (17, "V"), "drain_current": (7.3, "A"),
         "drain_current_case": (31, "A"), "rds_on": (0.013, "ohm"),
         "gate_threshold_voltage": (2.3, "V"), "gate_charge": (17e-9, "C"), **_TEMP, **_SOT},
        (_CASE,)),
}
