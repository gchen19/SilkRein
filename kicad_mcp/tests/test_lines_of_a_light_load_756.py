"""#756 — the curves that do not apply take two lines and not one each, and a frequency is
printed as people write it."""
from __future__ import annotations

import pytest
from silkrein.parts.footprints.triage_conditions import span_text
from silkrein.parts.footprints.triage_units import Quantity, parse_quantity

from tests.test_unused_curves_and_fraction_728 import figures
from tests.test_curves_to_loss_594 import POINT
from tests.test_junction_temperature_594 import entry, pad, part, run, spec


@pytest.mark.parametrize(("hertz", "text"), [
    (2.1e6, "2.1 MHz"), (4e5, "400 kHz"), (1000, "1 kHz"), (999, "999 Hz"), (50, "50 Hz"),
    (2.4e9, "2.4 GHz"), (0, "0 Hz")])
def test_a_frequency_is_printed_with_its_prefix(hertz, text):
    assert Quantity(hertz, "Hz").display() == span_text((hertz, hertz), "Hz") == text
    assert parse_quantity(text) == Quantity(hertz, "Hz")        # and is read back as it was


def volts(v: float) -> dict:
    return {"min": v, "max": v, "unit": "V"}


def lacks(*vouts: float) -> list[str]:
    """What the loss at no load lacks, with a figure of four curves for each output."""
    file = figures("A", *({"at": {"vin": volts(5), "vout": volts(v)}} for v in vouts))
    res = run(spec("buck", point=POINT), [part("A")], {"A": pad()}, curves=[file])
    return [x for x in entry(res, "A")["thermal"]["light_load_loss"]["lacks"] if "apply" in x]


def test_many_curves_that_do_not_apply_take_two_lines():
    own = POINT["output_voltage"]["value"]
    near, rest = lacks(own + 1, own, own + 2)
    assert near.startswith("Figure 9-8 ") and "load: given at" in near
    assert "output voltage" not in near                 # the one that comes nearest
    assert rest == "11 more efficiency curves do not apply: 11 for the load, " \
                   "8 for the output voltage"
