"""Regulators and passives for the whole-solution tests (#595). Every part and figure here is
made up; the parameter names are DigiKey's."""
from __future__ import annotations

from silkroute.authoring.authoring.solution_area import courtyard_of
from silkroute.parts.footprints.solution.surface import compare_solutions

DAY = "2026-12-20T09:00:00+00:00"


def q(value, unit, **more):
    return {"value": value, "unit": unit, **more}


def part(mpn, price=None, *, stock=100_000, moq=1, breaks=(), source="digikey", currency="USD",
         **parameters):
    """A listing. ``price`` is that of one piece, ``breaks`` ``(qty, price)`` rows."""
    return {"mpn": mpn, "manufacturer": "Acme", "source": source, "unit_price": price,
            "currency": currency, "quantity_available": stock, "minimum_order_quantity": moq,
            "price_breaks": [{"qty": n, "unit_price": p} for n, p in breaks],
            "product_status": "Active", "retrieved_at": DAY, "parameters": parameters}


def inductor(mpn, value, isat, irms, height, price, **more):
    p = {"Inductance": value, "Tolerance": "±20%", "Current - Saturation (Isat)": isat,
         "Current Rating (Amps)": irms, "Height - Seated (Max)": height,
         "Package / Case": "Nonstandard", "Size / Dimension": "4.00mm L x 4.00mm W"}
    return part(mpn, price, **{**p, **more})


def mlcc(mpn, value, volts, price, *, package="0805 (2012 Metric)", code="X5R",
         height='0.057" (1.45mm)', **more):
    return part(mpn, price, **{
        "Capacitance": value, "Voltage - Rated": volts, "Tolerance": "±10%",
        "Temperature Coefficient": code, "Package / Case": package,
        "Thickness (Max)": height, **more})


def resistor(mpn, value, price=0.002):
    return part(mpn, price, **{
        "Resistance": value, "Tolerance": "±1%", "Supplier Device Package": "0402",
        "Height - Seated (Max)": '0.016" (0.40mm)'})


def buck(mpn="BUCK", price=0.55, **more):
    return part(mpn, price, **{
        "Voltage - Input (Min)": "4.5V", "Voltage - Input (Max)": "17V",
        "Voltage - Output (Min/Fixed)": "0.8V", "Voltage - Output (Max)": "15V",
        "Output Type": "Adjustable", "Current - Output": "3A", "Frequency - Switching": "500kHz",
        "Synchronous Rectifier": "Yes", "Supplier Device Package": "SOT-23-6",
        "Height - Seated (Max)": '0.043" (1.10mm)', **more})


def module(mpn="MODULE", price=3.2, **more):
    return part(mpn, price, **{
        "Voltage - Input (Min)": "4.5V", "Voltage - Input (Max)": "17V",
        "Voltage - Output 1": "3.3V", "Voltage - Output (Min/Fixed)": "3.3V",
        "Output Type": "Fixed", "Current - Output (Max)": "3A", "Frequency - Switching": "1MHz",
        "Supplier Device Package": "Module",
        "Size / Dimension": "3.00mm x 2.80mm x 1.30mm", **more})


COILS = [inductor("COIL-LOW", "10µH", "4.6 A", "2.6 A", '0.071" (1.80mm)', 0.30),
         inductor("COIL-TALL", "10µH", "6.2 A", "5.1 A", '0.157" (4.00mm)', 0.12)]
CAPS = [mlcc("CAP-22U", "22µF", "25V", 0.09, package="1210 (3225 Metric)",
             height='0.106" (2.70mm)'),
        mlcc("CAP-10U", "10µF", "25V", 0.03),
        mlcc("CAP-100N", "0.1µF", "50V", 0.002, package="0402 (1005 Metric)", code="X7R",
             height='0.022" (0.55mm)')]
RESISTORS = [resistor("R-10K", "10 kOhms"), resistor("R-31K6", "31.6 kOhms")]
PASSIVES = {"inductor": COILS, "mlcc": CAPS, "resistor": RESISTORS}

#: What the buck's datasheet says: nothing about it stays open.
KNOWN = {"kind": "buck", "switching_frequency": {"min": 430, "max": 570, "unit": "kHz"},
         "current_limit": {"min": 3.8, "max": 4.5, "unit": "A"},
         "feedback_voltage": q(0.8, "V"), "bootstrap_capacitance": q(100, "nF"),
         "not_needed": ["compensation", "bypass"]}
MODULE = {"kind": "module", "switching_frequency": {"min": 0.9, "max": 1.1, "unit": "MHz"},
          "min_output_capacitance": q(10, "uF"), "min_input_capacitance": q(4, "uF"),
          "height_mm": 1.4, "courtyard_mm2": 12.0,
          "internal": ["inductor", "feedback_top", "feedback_bottom"]}


def spec(**more):
    out = {"operating_point": {
        "input_voltage": {"min": 10.8, "max": 13.2, "unit": "V"},
        "output_voltage": q(3.3, "V"),
        "load_current": {"min": 0, "max": 2, "unit": "A"}},
        "build": {"boards": 500}}
    return {**out, **more}


def compare(candidates, asked=None, passives=PASSIVES, **more):
    return compare_solutions(asked or spec(), candidates, passives=passives,
                             courtyard=courtyard_of, **more)


def solution(result, name):
    assert result["ok"], result
    return next(s for s in result["solutions"] if s["name"] == name)


def line(sol, role):
    return next(x for x in sol["parts"] if x["role"] == role)
