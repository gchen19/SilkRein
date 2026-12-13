"""SR-1892 item 3 — the channel report, against the facts SR-1883's agents derived by hand.

* oracle_1 counted eight tracks through the gap between C5 and C6 below U1;
* the two report-arm agents that turned the flash did so after re-deriving the
  QSPI pin order against U1 pins 51–56 — and two of the three blind agents
  never did;
* nothing here may suggest exchanging parts (the prototype's top suggestion
  swapped capacitors across rails on nearly every run).
"""
from __future__ import annotations

import asyncio
import json

import pytest

from kicad_mcp.authoring.pcb.placement_board import read_placed_board
from kicad_mcp.authoring.pcb.placement_channels import (
    _facing,
    _sides,
    _tracks_fit,
    report_placement_channels,
)

from . import placement_1892_boards as boards
from .placement_1892_boards import chip, toy_board


@pytest.fixture(scope="module")
def oracle_1() -> dict:
    return report_placement_channels(boards.arm_board("oracle_1"))


def _side(res, part, side):
    """A side by its FOOTPRINT-local name (the frame these facts were derived
    in); ``side`` itself is board-frame since SR-2042."""
    return next(s for s in res["sides"] if s["part"] == part and s["footprint_side"] == side)


def _order(res, ic, other):
    return next(r for r in res["pin_order"] if r["ic"] == ic and r["with"] == other)


def test_result_shape(oracle_1):
    assert list(oracle_1) == ["ok", "pcb", "depth_mm", "rules", "poured_nets", "sides",
                              "via_room", "power_pins", "pin_order"]
    assert oracle_1["ok"] is True and oracle_1["poured_nets"] == ["GND"]
    assert oracle_1["rules"] == {"track": 0.2, "clearance": 0.15, "source": "project"}
    assert {s["part"] for s in oracle_1["sides"]} == {"U1", "U2", "U4", "J1"}


def test_tracks_fit_arithmetic():
    # n tracks need n*w + (n+1)*clearance
    assert _tracks_fit(0.5, 0.2, 0.15) == 1 and _tracks_fit(0.49, 0.2, 0.15) == 0
    assert _tracks_fit(3.85, 0.2, 0.15) == 10 and _tracks_fit(0.1, 0.2, 0.15) == 0


def test_qfn_sides_follow_the_pad_rows_and_the_rotation():
    board = read_placed_board(boards.arm_board("oracle_1"))
    u1 = board.parts["U1"]                         # QFN-56, placed at 90 deg
    sides = _sides(u1)
    assert {s: sorted(int(p.num) for p in pads)[::13] for s, pads in sides.items()} == {
        "left": [1, 14], "bottom": [15, 28], "right": [29, 42], "top": [43, 56]}
    assert "57" not in {p.num for pads in sides.values() for p in pads}    # exposed pad
    # +90 is counter-clockwise on screen: the footprint's left side faces down (+y)
    assert {s: _facing(u1, s) for s in sides} == {
        "left": "+y", "bottom": "+x", "right": "-y", "top": "-x"}
    u2 = board.parts["U2"]                         # SOIC-8: two sides only
    assert sorted(_sides(u2)) == ["left", "right"]


def test_the_c5_c6_gap_needs_eight_tracks(oracle_1):
    """oracle_1's hand count: eight of U1's lower-side signals pass between
    the +3V3 capacitors C5 and C6."""
    side = _side(oracle_1, "U1", "left")
    assert side["faces"] == "+y" and side["pins"] == ["1", "14"]
    assert (side["signals"], side["local"], side["poured"]) == (12, 2, 0)
    gap = side["gaps"][0]
    assert gap["between"] == ["C5", "C6"] and gap["need"] == 8
    assert gap["pins"] == ["2", "3", "4", "5", "6", "7", "8", "9"]
    # C5 at x = 29.2, C6 at 34.0, both vertical 0603s (pads 0.95 wide)
    assert gap["width_mm"] == pytest.approx(34.0 - 29.2 - 0.95, abs=1e-3)
    assert gap["fit"] == 10 and gap["fits"] is True
    assert gap["need_mm"] == pytest.approx(8 * 0.2 + 9 * 0.15, abs=1e-3)
    assert 29.2 < gap["at"][0] < 34.0 and gap["at"][1] > 20.8      # below U1's pad row


def test_a_gap_too_narrow_for_its_tracks_is_flagged(oracle_1):
    gap = next(g for g in _side(oracle_1, "U1", "right")["gaps"]
               if g["between"] == ["R9", "C8"])
    assert (gap["need"], gap["fit"], gap["fits"]) == (6, 5, False)
    assert gap["need_mm"] > gap["width_mm"]


def test_a_side_with_nothing_in_front_lists_no_gap(oracle_1):
    side = _side(oracle_1, "U1", "bottom")
    assert side["gaps"] == [] and side["signals"] == 13 and side["poured"] == 1


def test_pin_order_agrees_with_what_the_agents_did():
    """The flash's QSPI order against U1 pins 51–56. Turned: 3 crossings and no
    better rotation. Not turned: 12, and "rotate U2 by 180" removes 9."""
    turned = {"oracle_1", "oracle_2", "oracle_3", "blind_1"}
    for arm in boards.ARMS:
        row = _order(report_placement_channels(boards.arm_board(arm)), "U1", "U2")
        assert row["shared_nets"] == 6 and row["ic_pins"] == ["51", "56"]
        if arm in turned:
            assert row["crossings"] == 3 and "rotate" not in row, arm
        else:
            assert row["crossings"] == 12, arm
            assert (row["rotate"]["ref"], row["rotate"]["by_deg"],
                    row["rotate"]["crossings"]) == ("U2", 180, 3), arm


def test_turning_the_flash_the_wrong_way_is_caught_and_listed_first():
    x, y, rot = boards.placement("oracle_1")["parts"]["U2"]
    pcb = boards.moved_board("oracle_1", (("U2", x, y, (rot + 180) % 360),))
    res = report_placement_channels(pcb)
    first = res["pin_order"][0]
    assert (first["ic"], first["with"], first["crossings"]) == ("U1", "U2", 12)
    assert first["rotate"] == {"ref": "U2", "by_deg": 180, "crossings": 3,
                               "d_length_mm": first["rotate"]["d_length_mm"]}
    assert first["rotate"]["d_length_mm"] < 0


def test_it_never_suggests_swapping_parts(oracle_1):
    text = json.dumps(oracle_1).lower()
    assert "swap" not in text and "exchange" not in text
    # the only move is a rotation of a part about its own centre
    for row in oracle_1["pin_order"]:
        assert set(row) <= {"ic", "with", "shared_nets", "ic_pins", "crossings", "by_rotation",
                            "forced", "forced_by", "crossing_nets", "detour", "rotate"}


def test_a_header_is_only_ever_offered_180(oracle_1):
    assert _order(oracle_1, "U1", "J3")["crossings"] == 0
    tool = report_placement_channels(boards.tool_board())
    row = _order(tool, "U1", "J3")
    assert row["crossings"] > 40 and row["rotate"]["by_deg"] == 180
    assert row["rotate"]["crossings"] < row["crossings"]


def test_power_pins_name_their_capacitor(oracle_1):
    pins = {p["pin"]: p for p in oracle_1["power_pins"]}
    assert pins["U1.10"] == {"pin": "U1.10", "net": "+3V3", "enclosed": True,
                             "via_room": True, "nearest": "C6.1", "dist_mm": 2.388}
    assert pins["U1.1"]["nearest"] == "C5.1" and pins["U1.1"]["enclosed"] is False
    # a pour pin is listed only when it is enclosed or has no via site
    assert pins["U1.19"] == {"pin": "U1.19", "net": "GND", "enclosed": True, "via_room": True}
    assert "U2.4" not in pins and "J1.A1" not in pins


def test_capacitor_distance_separates_the_agent_board_from_the_tool_board(oracle_1):
    tool = report_placement_channels(boards.tool_board())
    mine = [p["dist_mm"] for p in oracle_1["power_pins"]
            if p["pin"].startswith("U1.") and "dist_mm" in p]
    theirs = [p["dist_mm"] for p in tool["power_pins"]
              if p["pin"].startswith("U1.") and "dist_mm" in p]
    # SR-2828: the shelf pack's nearest cap came in from 4.17 to 2.26 mm once the
    # stock QFN-56 / 0603 envelopes stopped carrying 0.275 mm a side too much;
    # half its U1 power pins are still farther from a cap than ANY on the agent
    # board, and its worst is still past 9 mm.
    assert max(mine) < 6.0 and max(theirs) > 9.0
    assert sum(d > max(mine) for d in theirs) >= len(theirs) // 2


def test_via_room_counts_every_smd_pad_on_the_pour(oracle_1):
    assert oracle_1["via_room"] == {"needs_via": 36, "blocked": [], "reach_mm": 1.0,
                                    "via": [0.6, 0.3]}


def _boxed(with_floor: bool) -> list[dict]:
    """A 1 mm GND pad 1 mm from the left edge, walled in above and to the
    right — and, with ``with_floor``, below — by another net's copper."""
    walls = [("1", 2.85, 0, 4.3, 10, "X"), ("2", 1.5, -2.85, 9, 4.3, "X")]
    if with_floor:
        walls.append(("3", 1.5, 2.85, 9, 4.3, "X"))
    return [{"ref": "C1", "at": (1.0, 10, 0), "crt": None,
             "pads": [("1", 0, 0, 1.0, 1.0, "GND")]},
            {"ref": "W1", "at": (1.0, 10, 0), "crt": None, "pads": walls},
            chip("C9", 20, 5, nets=("GND", "X"))]


@pytest.mark.parametrize("dialect", ["table", "kicad10"])
def test_a_boxed_in_ground_pad_has_no_via_site(tmp_path, dialect):
    pcb = tmp_path / "boxed.kicad_pcb"
    pcb.write_text(toy_board(_boxed(True), dialect=dialect, zone_net="GND"))
    res = report_placement_channels(pcb)
    assert res["ok"] and res["poured_nets"] == ["GND"]
    assert res["via_room"]["needs_via"] == 2
    assert res["via_room"]["blocked"] == [{"pad": "C1.1", "net": "GND", "at": [1.0, 10.0]}]
    pcb.write_text(toy_board(_boxed(False), dialect=dialect, zone_net="GND"))
    assert report_placement_channels(pcb)["via_room"]["blocked"] == []


def test_a_kicad10_saved_board_reports_identically(tmp_path):
    parts = [*_boxed(True), chip("C2", 12, 12), chip("C3", 14.5, 12)]
    out = []
    for dialect in ("table", "kicad10"):
        pcb = tmp_path / f"{dialect}.kicad_pcb"
        pcb.write_text(toy_board(parts, dialect=dialect, zone_net="GND"))
        res = report_placement_channels(pcb)
        res.pop("pcb")
        out.append(res)
    assert out[0] == out[1] and out[0]["note"].startswith("no SMD part with >= 6 pads")


def test_unreadable_board_is_not_ok(tmp_path):
    res = report_placement_channels(tmp_path / "nope.kicad_pcb")
    assert res["ok"] is False and "no such board file" in res["reason"]
    assert "sides" not in res
    pcb = tmp_path / "x.kicad_pcb"
    pcb.write_text(toy_board([chip("C1", 10, 10, nets=("", ""))]))
    res = report_placement_channels(pcb)
    assert res["ok"] is False and "named net" in res["reason"]


def test_output_stays_compact(oracle_1):
    # SR-2042 added the board-frame side, gaps_state, fans and the per-rotation /
    # per-net pin-order fields: ~1.5 kB on this board, all asked for by name.
    assert len(json.dumps(oracle_1, separators=(",", ":"))) < 8_000


def test_mcp_seam(oracle_1):
    import kicad_mcp.server as server
    res = asyncio.run(server.mcp._tool_manager.call_tool(
        "report_placement_channels", {"pcb_path": str(boards.arm_board("oracle_1"))}))
    assert res["ok"] is True
    assert {k: res[k] for k in ("sides", "via_room", "power_pins", "pin_order")} == {
        k: oracle_1[k] for k in ("sides", "via_room", "power_pins", "pin_order")}
    bad = asyncio.run(server.mcp._tool_manager.call_tool(
        "report_placement_channels", {"pcb_path": "/nonexistent/board.kicad_pcb"}))
    assert bad["ok"] is False and bad["reason"]
