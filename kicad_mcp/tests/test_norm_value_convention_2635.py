"""SR-2635 — the sch_gd pull-up pairing reads values the way the rest of the
repo does (``kicad_mcp.component_values``, SR-2615: ``M`` = mega, ``m`` =
milli). The private regex it replaced upper-cased the multiplier, so ``1m``
paired with ``1M`` as one megohm.
"""
from __future__ import annotations

import copy

import pytest

from kicad_mcp.authoring.sch_gd.layer2_templates.i2c_pullup_pair import _norm_value
from kicad_mcp.authoring.sch_gd.verification import golden
from kicad_mcp.component_values import parse_value

FX = "i2c_pullup_pair"


def test_milli_and_mega_are_not_equal():
    assert _norm_value("1m") == ("ohm", 0.001)
    assert _norm_value("1M") == ("ohm", 1e6)
    assert _norm_value("1m") != _norm_value("1M")


@pytest.mark.parametrize("a,b", [
    ("4k7", "4.7k"), ("4k7", "4700"), ("4K7", "4.7k"), ("2M2", "2.2M"),
    ("2M2", "2200k"), ("1Meg", "1M"), ("5k1", "5100"), ("100R", "100"),
    ("10kOhm", "10k"), ("10k", "10K"), ("0R1", "0.1"),
])
def test_spellings_of_one_value_pair(a, b):
    assert _norm_value(a) == _norm_value(b)
    assert _norm_value(a)[0] == "ohm"


@pytest.mark.parametrize("text", ["1m", "1M", "4k7", "2M2", "1Meg", "100R", "10kOhm"])
def test_agrees_with_the_one_reader(text):
    """One reader: the template's ohms are component_values' ohms."""
    assert _norm_value(text)[1] == pytest.approx(parse_value(text), rel=1e-12)


def test_unreadable_falls_back_to_the_upper_cased_string():
    assert _norm_value("DNP") == _norm_value("dnp") == ("s", "DNP")
    assert _norm_value("4.7k7") == ("s", "4.7K7")
    assert _norm_value(None) == ("s", "")
    # a non-ohm unit is not an ohm reading
    assert _norm_value("10uF")[0] == "s"


def _detect(spec):
    from tests.test_sch_gd_i2c_pullup_pair import _detect as detect
    return detect(spec)


def _with_values(r1: str, r2: str) -> dict:
    spec = copy.deepcopy(golden.load_spec(FX))
    for p in spec["parts"]:
        if p["ref"] == "R1":
            p["value"] = r1
        elif p["ref"] == "R2":
            p["value"] = r2
    return spec


def test_detector_does_not_pair_1m_with_1M():
    assert _detect(_with_values("1m", "1M")) == []


def test_detector_pairs_4k7_with_4_7k():
    (m,) = _detect(_with_values("4k7", "4.7k"))
    assert set(m.member_refs) == {"R1", "R2"}
