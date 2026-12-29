"""#1067 — the clean verdict of a routed board, on hand-made results.

One net left open makes a board that cannot work. Every other test of the verdict needs
a router or KiCad, or uses a board with several open nets, so a verdict that let exactly
one through would have passed the pull request checks.
"""
from __future__ import annotations

import pytest
from silkrein.route.autorouter.route_verdict import not_clean_reasons, stamp_clean_verdict


@pytest.mark.parametrize("unconnected,errors,reasons", [
    (0, {}, []),
    (0, {"clearance": 0}, []),
    (1, {}, ["1 unconnected item(s)"]),
    (2, {}, ["2 unconnected item(s)"]),
    (0, {"clearance": 1}, ["1 DRC error(s): clearance x1"]),
    (1, {"shorting_items": 1, "clearance": 2},
     ["1 unconnected item(s)", "3 DRC error(s): clearance x2, shorting_items x1"]),
])
def test_a_board_is_clean_only_with_nothing_open_and_no_error(unconnected, errors, reasons):
    assert not_clean_reasons(errors, unconnected) == reasons
    # a stale verdict on the result is not believed
    got = stamp_clean_verdict({"ok": True, "unconnected_after": unconnected,
                               "drc_errors_by_type": errors, "drc_clean": bool(reasons)})
    assert got["drc_clean"] is (not reasons)
    assert got["not_clean_reasons"] == reasons


def test_a_board_nobody_graded_is_neither_clean_nor_dirty():
    got = stamp_clean_verdict({"ok": True})
    assert got["drc_clean"] is None
    assert got["not_clean_reasons"]


def test_a_route_without_a_board_is_not_clean():
    got = stamp_clean_verdict({"ok": False, "stage": "route", "reason": "router crashed"})
    assert got["drc_clean"] is False
    assert "router crashed" in got["not_clean_reasons"][0]
