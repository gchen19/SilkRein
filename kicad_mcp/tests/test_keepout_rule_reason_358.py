"""#358: a failed antenna keepout rule gives THIS board's measurement as its reason.

Both callers that refuse a board on these rules (the chip check and the antenna
gate) quoted the rule's citation, so a chip board with a trimmed keepout was
told "the antenna 14 % high (2.787 GHz vs 2.45)": another board's history.
"""
from __future__ import annotations

from kicad_mcp.analysis.antenna_rules import antenna_keepout_report
from kicad_mcp.openems.antenna_gate import antenna_gate
from kicad_mcp.openems.server import openems_chip_antenna_check, openems_emit_chip_antenna_board
from tests.test_antenna_rules import _HINT, _board

AT18A = "2450AT18A0100001E"
C1, C2, C3 = ("antenna_keepout_declared", "antenna_keepout_matches_footprint",
              "antenna_keepout_clear")


def test_the_chip_check_states_the_measured_coverage(tmp_path):
    board = openems_emit_chip_antenna_board(
        AT18A, str(tmp_path / "small.kicad_pcb"), board_mm=[46, 20],
        clearance_mm=[3.5, 2.0], fab_profile="jlcpcb_2layer")
    r = openems_chip_antenna_check(board["path"], AT18A, "AE1")
    rule = r["rules"][C1]
    (reason,) = [x for x in r["reasons"] if C1 in x]
    assert f"only {rule['coverage']:.1%}" in reason and "AE1" in reason
    assert "2.787" not in reason
    assert "2.787" in rule["cite"], "the history stays on the rule, as its citation"


def test_the_antenna_gate_states_it_too(tmp_path):
    r = antenna_gate(_board(tmp_path, keepout=None), antenna_ref="AE1", f0_hz=2.45e9,
                     rules_only=True, write_verdict=False)
    (reason,) = [x for x in r["reasons"] if C1 in x]
    assert "only 0.0%" in reason and "2.787" not in reason
    (c2,) = [x for x in r["reasons"] if C2 in x]
    assert "none is drawn" in c2


def test_a_shortfall_names_the_edge_and_a_pass_gets_no_note(tmp_path):
    short = (_HINT[0], _HINT[1], _HINT[2] - 1.5, _HINT[3])
    rules = antenna_keepout_report(_board(tmp_path, keepout=short), antenna_ref="AE1")["rules"]
    assert "+x short by 1.5 mm" in rules[C2]["note"]
    good = antenna_keepout_report(_board(tmp_path, keepout=_HINT), antenna_ref="AE1")["rules"]
    assert good[C1]["status"] == good[C2]["status"] == "pass"
    assert "note" not in good[C1] and "note" not in good[C2]


def test_many_intruders_are_counted_not_all_listed(tmp_path):
    """25 ground tracks in the keepout: three named, the rest counted. The
    findings list stops at 20, so the count comes from the intruders."""
    tracks = "".join(
        f'\n\t(segment (start 4.5 {6 + i * 0.1:.1f}) (end 15.5 {6 + i * 0.1:.1f}) (width 0.1)'
        f' (layer "F.Cu") (net 2) (uuid "s{i}"))' for i in range(25))
    rule = antenna_keepout_report(_board(tmp_path, keepout=_HINT, extra_items=tracks),
                                  antenna_ref="AE1")["rules"][C3]
    n = len(rule["intruders"])
    assert n > 20
    assert rule["note"].count("track on F.Cu (net GND)") == 3
    assert rule["note"].endswith(f"and {n - 3} more")
