"""Readers of one argument agree, and a review row takes its coverage from the check.

Found by the automated review of the bundle: the design review's pin-voltage row
recomputed which pins were judged and could pass pins the check lists as not judged;
its thermal row named an unassessed part twice; and ``rail_voltages`` was read three
ways by the three functions the same tool passes it to.
"""
from __future__ import annotations

import pytest

import kicad_mcp  # noqa: F401  (puts packages/*/src on sys.path)


def test_the_pin_voltage_row_lists_what_the_check_did_not_judge():
    from silkrein.server.design_review_rows import _coverage_gaps
    got = {"compared": 3,
           "not_assessed": [{"ref": "U1", "pin": "5", "reason": "limit_from_own_rail"},
                            {"ref": "U2", "pin": "1", "reason": "no_known_voltage"}],
           "undecided_outputs": [{"ref": "U1", "pin": "3"}]}
    gaps = dict(_coverage_gaps(got))
    assert set(gaps) == {"U1.5", "U2.1", "U1.3"}
    assert "pin_limits_dir" in gaps["U1.5"]          # says what would unlock it
    assert "output by name only" in gaps["U1.3"]
    assert "not known" in gaps["U2.1"]
    assert _coverage_gaps({"compared": 4}) == []


def test_an_i2c_pull_up_rail_is_read_as_annotate_reads_it():
    from silkrein.analysis.analysis.rail_voltages import match_rail_voltages
    nets = ["/power/VIO", "SDA", "-12V"]
    applied, unmatched = match_rail_voltages(nets, {"VIO": [1.7, 1.9], "-12V": -12})
    assert applied == {"/power/VIO": 1.9, "-12V": -12.0} and unmatched == []
    # the I2C check keeps the rails that can pull a line up
    assert {r: v for r, v in applied.items() if v > 0} == {"/power/VIO": 1.9}


def test_the_rail_budget_takes_a_last_part_name_and_skips_a_negative_rail():
    from silkrein.authoring.authoring.rail_budget import _read_voltages
    nets = {"/power/VBAT": [], "+3V3": [], "-12V": []}
    got = _read_voltages({"VBAT": [3.0, 4.2], "+3V3": 3.3, "-12V": -12}, nets)
    assert got.window == {"/power/VBAT": [3.0, 4.2]}
    assert got.nominal == {"/power/VBAT": pytest.approx(3.6), "+3V3": 3.3}
    assert got.unmatched == []
    assert _read_voltages({"NOPE": 5}, nets).unmatched == ["NOPE"]
