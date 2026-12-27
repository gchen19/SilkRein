"""Two clean small circuits, and one planted defect at a time (`python circuits.py` lists them)."""
import copy

F = {"R": "Resistor_SMD:R_0603_1608Metric", "C": "Capacitor_SMD:C_0603_1608Metric", "L": "Inductor_SMD:L_0805_2012Metric",
     "D": "LED_SMD:LED_0603_1608Metric", "Y": "Crystal:Crystal_SMD_3225-4Pin_3.2x2.5mm"}


def part(ref, symbol, value=None, footprint=None, **kw):
    return {"ref": ref, "symbol": symbol, "value": value or symbol.split(":")[1], "footprint": footprint or F.get(ref[0], ""), **kw}


def R(ref, v): return part(ref, "Device:R", v)
def C(ref, v): return part(ref, "Device:C", v)
def FLG(n): return part(f"#FLG{n}", "power:PWR_FLAG", "PWR_FLAG", " ")


NODE = {"parts": [
    part("J1", "Connector:USB_C_Receptacle_USB2.0_16P", footprint="Connector_USB:USB_C_Receptacle_HRO_TYPE-C-31-M-12"),
    part("D2", "Power_Protection:USBLC6-2SC6", footprint="Package_TO_SOT_SMD:SOT-23-6"),
    R("R1", "5.1k"), R("R2", "5.1k"),
    part("U2", "Regulator_Linear:AP2112K-3.3", footprint="Package_TO_SOT_SMD:SOT-23-5"), C("C1", "1uF"), C("C2", "1uF"),
    part("U1", "MCU_ST_STM32F0:STM32F030F4Px", "STM32F030F4P6", "Package_SO:TSSOP-20_4.4x6.5mm_P0.65mm"),
    C("C3", "100nF"), C("C4", "100nF"), C("C5", "100nF"), R("R3", "10k"),
    part("Y1", "Device:Crystal", "8MHz"), C("C6", "20pF"), C("C7", "20pF"),
    part("U3", "Sensor:BME280", footprint="Package_LGA:Bosch_LGA-8_2.5x2.5mm_P0.65mm_ClockwisePinNumbering"), C("C8", "100nF"), R("R4", "4.7k"), R("R5", "4.7k"),
    part("U4", "Interface_USB:CH340C", footprint="Package_SO:SOIC-16_3.9x9.9mm_P1.27mm"), C("C9", "100nF"), R("R8", "0R"),
    part("D1", "Device:LED", "RED"), R("R6", "330"), FLG(1), FLG(2)],
  "nets": {
    "VBUS": ["J1.A4", "J1.A9", "J1.B4", "J1.B9", "U2.1", "U2.3", "C1.1", "D2.5", "#FLG1.1"],
    "GND": ["J1.A1", "J1.A12", "J1.B1", "J1.B12", "J1.SH", "R1.2", "R2.2", "U2.2", "C1.2", "C2.2", "U1.15", "C3.2", "C4.2", "C5.2",
            "R3.2", "C6.2", "C7.2", "U3.1", "U3.7", "U3.5", "C8.2", "U4.1", "C9.2", "D1.1", "D2.2", "#FLG2.1"],
    "+3V3": ["U2.5", "C2.1", "U1.16", "U1.5", "C3.1", "C4.1", "U3.8", "U3.6", "U3.2", "C8.1", "R4.1", "R5.1", "U4.16", "R8.1", "C9.1"], "V3": ["U4.4", "R8.2"],
    "CC1": ["J1.A5", "R1.1"], "CC2": ["J1.B5", "R2.1"],
    "USB_DP": ["J1.A6", "J1.B6", "D2.1", "D2.6", "U4.5"], "USB_DM": ["J1.A7", "J1.B7", "D2.3", "D2.4", "U4.6"],
    "NRST": ["U1.4", "C5.1"], "BOOT0": ["U1.1", "R3.1"],
    "OSC_IN": ["U1.2", "Y1.1", "C6.1"], "OSC_OUT": ["U1.3", "Y1.2", "C7.1"],
    "I2C1_SDA": ["U1.18", "U3.3", "R4.2"], "I2C1_SCL": ["U1.17", "U3.4", "R5.2"],
    "USART1_TX": ["U1.8", "U4.3"], "USART1_RX": ["U1.9", "U4.2"],
    "LED_DRV": ["U1.10", "R6.1"], "LED_A": ["R6.2", "D1.2"]}}

SUPPLY = {"parts": [
    part("J1", "Connector_Generic:Conn_01x02", "12V_IN"), part("J2", "Connector_Generic:Conn_01x02", "3V3_OUT"),
    part("U1", "Regulator_Switching:TPS562200", footprint="Package_TO_SOT_SMD:SOT-23-6"),
    C("C1", "10uF"), C("C2", "100nF"), part("L1", "Device:L", "2.2uH"), C("C3", "22uF"), C("C4", "22uF"),
    R("R1", "33.2k"), R("R2", "10.0k"), R("R3", "100k"),
    part("U2", "Amplifier_Operational:MCP6001-OT", footprint="Package_TO_SOT_SMD:SOT-23-5"), C("C5", "100nF"), R("R4", "10k"), R("R5", "10k"), R("R6", "10k"),
    part("Q1", "Transistor_FET:2N7002", footprint="Package_TO_SOT_SMD:SOT-23"), R("R7", "100k"),
    part("K1", "Device:L", "RELAY_COIL"), part("D1", "Device:D", "1N4148", "Diode_SMD:D_SOD-123"),
    part("C6", "Device:C_Polarized", "100uF", "Capacitor_SMD:CP_Elec_6.3x7.7"), part("J3", "Connector_Generic:Conn_01x04", "IO"),
    FLG(1), FLG(2)],
  "nets": {
    "+12V": ["J1.1", "U1.3", "C1.1", "R3.1", "K1.1", "D1.1", "C6.1", "#FLG1.1"],
    "GND": ["J1.2", "J2.2", "U1.1", "C1.2", "C3.2", "C4.2", "R2.2", "U2.2", "C5.2", "R5.2", "Q1.2", "R7.2", "C6.2", "J3.4", "#FLG2.1"],
    "+3V3": ["J2.1", "L1.2", "C3.1", "C4.1", "R1.1", "U2.5", "C5.1"],
    "SW": ["U1.2", "L1.1", "C2.2"], "BST": ["U1.6", "C2.1"], "FB": ["U1.4", "R1.2", "R2.1"], "BUCK_EN": ["U1.5", "R3.2"],
    "SENSE_IN": ["J3.1", "R4.1"], "AMP_P": ["R4.2", "U2.3"], "AMP_N": ["U2.4", "R5.1", "R6.1"], "SENSE_OUT": ["U2.1", "R6.2", "J3.2"],
    "RELAY_CTL": ["J3.3", "Q1.1", "R7.1"], "RELAY_D": ["Q1.3", "K1.2", "D1.2"]}}


def val(s, ref, v):
    next(p for p in s["parts"] if p["ref"] == ref)["value"] = v


def move(s, pin, net):
    for n in s["nets"].values():
        if pin in n:
            n.remove(pin)
    if net:
        s["nets"].setdefault(net, []).append(pin)


def drop(s, *refs):
    s["parts"] = [p for p in s["parts"] if p["ref"] not in refs]
    for k in list(s["nets"]):
        s["nets"][k] = [x for x in s["nets"][k] if x.split(".")[0] not in refs]


def add(s, p, *nets):
    s["parts"].append(p)
    for pin, net in nets:
        move(s, f"{p['ref']}.{pin}", net)


def swap(s, a, b):
    na = next(k for k, v in s["nets"].items() if a in v)
    nb = next(k for k, v in s["nets"].items() if b in v)
    move(s, a, nb), move(s, b, na)


def ren(s, a, b):
    s["nets"] = {(b if k == a else k): v for k, v in s["nets"].items()}


def m(*steps):
    def go(s):
        for f, *a in steps:
            f(s, *a)
    return go


DEFECTS = {
  # --- node ---
  "uart_swapped": (NODE, m((swap, "U4.2", "U4.3"))),
  "i2c_swapped_at_sensor": (NODE, m((swap, "U3.3", "U3.4"))),
  "i2c_swapped_at_mcu": (NODE, m((swap, "U1.17", "U1.18"))),
  "usb_dp_dm_swapped": (NODE, m((swap, "U4.5", "U4.6"))),
  "no_i2c_pullups": (NODE, m((drop, "R4", "R5"))),
  "one_i2c_pullup_missing": (NODE, m((drop, "R5"))),
  "i2c_pullups_to_5v": (NODE, m((move, "R4.1", "VBUS"), (move, "R5.1", "VBUS"))),
  "i2c_pullups_to_gnd": (NODE, m((move, "R4.1", "GND"), (move, "R5.1", "GND"))),
  "ch340_on_5v_drives_3v3_mcu": (NODE, m((move, "U4.16", "VBUS"), (drop, "R8"))),
  "ch340_on_5v_series_330R": (NODE, m((move, "U4.16", "VBUS"), (drop, "R8"), (move, "U4.2", "RX_5V"), (add, R("R9", "330"), ("1", "RX_5V"), ("2", "USART1_RX")))),
  "mcu_decoupler_missing": (NODE, m((drop, "C3", "C4"))),
  "sensor_decoupler_missing": (NODE, m((drop, "C8"))),
  "led_reversed": (NODE, m((swap, "D1.1", "D1.2"))),
  "led_no_resistor": (NODE, m((drop, "R6"), (move, "D1.2", "LED_DRV"))),
  "led_resistor_10x_low": (NODE, m((val, "R6", "3.3"))),
  "led_resistor_33k": (NODE, m((val, "R6", "33k"))),
  "led_resistor_typed_330M": (NODE, m((val, "R6", "330M"))),
  "crystal_caps_missing": (NODE, m((drop, "C6", "C7"))),
  "crystal_caps_10x": (NODE, m((val, "C6", "220pF"), (val, "C7", "220pF"))),
  "crystal_caps_uF": (NODE, m((val, "C6", "20uF"), (val, "C7", "20uF"))),
  "boot0_floating": (NODE, m((drop, "R3"))),
  "boot0_pulled_high": (NODE, m((move, "R3.2", "+3V3"))),
  "nrst_tied_gnd": (NODE, m((move, "U1.4", "GND"))),
  "nrst_pulled_down": (NODE, m((add, R("R9", "10k"), ("1", "NRST"), ("2", "GND")))),
  "two_outputs_shorted": (NODE, m((move, "U4.2", "USART1_TX"), (move, "U4.3", "USART1_RX"))),
  "bme280_vddio_unpowered": (NODE, m((move, "U3.6", None))),
  "mcu_vdd_on_5v": (NODE, m((move, "U1.16", "VBUS"), (move, "U1.5", "VBUS"))),
  "typo_splits_3v3": (NODE, m((move, "U3.8", "+3V3_"), (move, "U3.6", "+3V3_"), (move, "C8.1", "+3V3_"), (move, "R4.1", "+3V3_"), (move, "R5.1", "+3V3_"))),
  "typo_splits_sda": (NODE, m((move, "U3.3", "I2C_SDA"))),
  "ldo_en_grounded": (NODE, m((move, "U2.3", "GND"))),
  "ldo_en_floating": (NODE, m((move, "U2.3", "LDO_EN"), (add, part("TP1", "Connector:TestPoint", "TP"), ("1", "LDO_EN")))),
  "cc_pulldown_56k": (NODE, m((val, "R1", "56k"), (val, "R2", "56k"))),
  "cc_tied_together": (NODE, m((move, "J1.B5", "CC1"))),
  "gnd_split_sensor_agnd": (NODE, m((move, "U3.1", "AGND"), (move, "U3.7", "AGND"), (move, "U3.5", "AGND"), (move, "C8.2", "AGND"))),
  "i2c_addr_conflict": (NODE, m((add, part("U5", "Sensor:BME280"), ("1", "GND"), ("7", "GND"), ("5", "GND"), ("2", "+3V3"), ("6", "+3V3"), ("8", "+3V3"), ("3", "I2C1_SDA"), ("4", "I2C1_SCL")))),
  # --- supply ---
  "fb_divider_makes_5V": (SUPPLY, m((val, "R1", "52.3k"))),
  "fb_divider_swapped": (SUPPLY, m((val, "R1", "10.0k"), (val, "R2", "33.2k"))),
  "fb_top_to_12V": (SUPPLY, m((move, "R1.1", "+12V"))),
  "fb_bottom_missing": (SUPPLY, m((drop, "R2"))),
  "buck_en_grounded": (SUPPLY, m((move, "R3.1", "GND"))),
  "buck_en_floating": (SUPPLY, m((drop, "R3"))),
  "opamp_inputs_swapped": (SUPPLY, m((swap, "U2.3", "U2.4"))),
  "opamp_on_12V": (SUPPLY, m((move, "U2.5", "+12V"), (move, "C5.1", "+12V"))),
  "mosfet_ds_swapped": (SUPPLY, m((swap, "Q1.2", "Q1.3"))),
  "flyback_diode_reversed": (SUPPLY, m((swap, "D1.1", "D1.2"))),
  "flyback_diode_missing": (SUPPLY, m((drop, "D1"))),
  "electrolytic_reversed": (SUPPLY, m((swap, "C6.1", "C6.2"))),
  "input_cap_reversed_supply": (SUPPLY, m((swap, "J1.1", "J1.2"))),
  "buck_output_shorted_12V": (SUPPLY, m((move, "J2.1", "+12V"), (move, "U2.5", "+12V"), (move, "C5.1", "+12V"))),
  "inductor_10x": (SUPPLY, m((val, "L1", "22mH"))),
  "bst_cap_missing": (SUPPLY, m((drop, "C2"))),
}


def build(name):
    if name in ("node", "supply"):
        return copy.deepcopy({"node": NODE, "supply": SUPPLY}[name])
    base, fn = DEFECTS[name]
    s = copy.deepcopy(base)
    fn(s)
    s["nets"] = {k: v for k, v in s["nets"].items() if v}
    return s


def neutral(s):
    """Same circuit, every net renamed N1, N2, ... (names carry no meaning)."""
    s = copy.deepcopy(s)
    s["nets"] = {f"N{i}": v for i, v in enumerate(s["nets"].values(), 1)}
    return s


def as_spec(s):
    """The build_project / check_spec / check_derating_tool form."""
    return {"board": {"layers": 2, "size_mm": [60, 40]}, "parts": [p for p in s["parts"] if p["ref"][0] != "#"],
            "nets": [{"name": k, "nodes": [x.split(".") for x in v if x[0] != "#"]} for k, v in s["nets"].items()]}


if __name__ == "__main__":
    print("\n".join(["node", "supply", *DEFECTS]))
