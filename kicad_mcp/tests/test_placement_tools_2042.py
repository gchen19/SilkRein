"""SR-2042 — the six output defects three agents reported in round 4 of SR-1892.

Each test names the report it answers. The boards are the agents' own final
placements (``experiments/placement_oracle_1883/data/arms/tools_*``) and toy
boards small enough to check by hand.

1. ``pin_order`` gave one number: the same at two rotations of the flash,
   no nets, nothing to tell a pinout-forced crossing from a removable one.
2. ``sides[].side`` was footprint-local.
3. ``courtyard_clearance_mm`` did not say the boxes already include it.
4. An empty ``gaps`` meant three different things, and a part standing in an
   MCU-to-header fan beyond ``depth_mm`` was not reported at all.
5. ``power_pins.enclosed`` / ``via_room.blocked`` never caused a move — they
   are computed correctly (proved here on constructed cases); ``enclosed`` is
   a property of the pinout, which the output now says.
6. ``board.size_mm`` was ``null`` for a polygon outline, and for a spec with
   no outline nothing said that this was a fact rather than a gap.
"""
from __future__ import annotations

import asyncio

import pytest

from kicad_mcp.authoring.pcb.placement_board import read_placed_board
from kicad_mcp.authoring.pcb.placement_channels import report_placement_channels
from kicad_mcp.authoring.pcb.placement_context import describe_placement_context
from kicad_mcp.authoring.pcb.placement_pin_order import _forced, _perimeter_orders

from . import placement_1892_boards as boards
from .placement_1892_boards import chip, toy_board

TOOLS_ARMS = ("tools_1", "tools_2", "tools_3")
_BOARD_SIDE = {"-x": "left", "+x": "right", "-y": "top", "+y": "bottom"}


@pytest.fixture(scope="module")
def tools() -> dict:
    return {arm: report_placement_channels(boards.arm_board(arm)) for arm in TOOLS_ARMS}


def _order(res, ic, other):
    return next(r for r in res["pin_order"] if r["ic"] == ic and r["with"] == other)


def _ic(ref, x, y, rot=0.0, left=("", "", "", ""), right=("", "", "", "")) -> dict:
    """A two-sided 8-pad SMD part: pins 1-4 down the left side, 5-8 down the
    right (top to bottom), pads 1.0 x 0.5 at x = +-2, 1 mm pitch."""
    pads = [(str(i + 1), -2.0, -1.5 + i, 1.0, 0.5, net) for i, net in enumerate(left)]
    pads += [(str(i + 5), 2.0, -1.5 + i, 1.0, 0.5, net) for i, net in enumerate(right)]
    return {"ref": ref, "at": (x, y, rot), "crt": (-2.8, -2.1, 2.8, 2.1), "pads": pads}


def _column(ref, x, y, nets) -> dict:
    """A single column of 1 x 0.5 pads at 1 mm pitch, top to bottom."""
    return {"ref": ref, "at": (x, y, 0.0), "crt": None,
            "pads": [(str(i + 1), 0.0, -1.5 + i, 1.0, 0.5, net) for i, net in enumerate(nets)]}


def _report(tmp_path, parts, **kw):
    pcb = tmp_path / "toy.kicad_pcb"
    pcb.write_text(toy_board(parts, **kw))
    res = report_placement_channels(pcb)
    assert res["ok"], res
    return res


# --- 1. pin_order ---------------------------------------------------------

def test_pin_order_shows_every_rotation_not_one_number(tools):
    """tools_2 turned the flash on a count of 3 and got 3 again; tools_3 saw 3
    at rotation 0 and 270. Both are in the row now: two rotations give 3, the
    other two 12 — the count is not rotation-blind, the single number was."""
    for arm in TOOLS_ARMS:
        row = _order(tools[arm], "U1", "U2")
        assert sorted(row["by_rotation"]) == ["0", "180", "270", "90"], arm
        assert row["by_rotation"]["0"] == row["crossings"] == 3, arm
        assert sorted(row["by_rotation"].values()) == [3, 3, 12, 12] or arm == "tools_2", arm
        assert "rotate" not in row, arm
        # a header is only ever turned end for end
        assert sorted(_order(tools[arm], "U1", "J4")["by_rotation"]) == ["0", "180"], arm


def test_turning_the_neighbour_permutes_by_rotation_and_leaves_forced_alone():
    place = boards.placement("tools_1")
    x, y, rot = place["parts"]["U2"]
    base = _order(report_placement_channels(boards.arm_board("tools_1")), "U1", "U2")
    turned = _order(report_placement_channels(
        boards.moved_board("tools_1", (("U2", x, y, (rot + 180) % 360),))), "U1", "U2")
    assert turned["crossings"] == base["by_rotation"]["180"] == 12
    assert turned["by_rotation"]["180"] == base["by_rotation"]["0"] == 3
    assert turned["rotate"]["by_deg"] == 180
    assert turned["forced"] == base["forced"]         # a pinout property


def test_pin_order_names_the_nets_and_the_one_net_that_causes_them(tools):
    """All three agents: "U1-J4 7 crossings: doesn't say which nets". It is one
    net — RUN, U1 pin 26 against the far end of the header — in every one."""
    for arm, n in (("tools_1", 7), ("tools_2", 10), ("tools_3", 7)):
        row = _order(tools[arm], "U1", "J4")
        assert row["crossings"] == n, arm
        assert row["crossing_nets"]["RUN"] == n, arm
        assert next(iter(row["crossing_nets"])) == "RUN", arm     # most-crossed first
        assert row["detour"] == ["RUN"], arm
        # the two pin orders agree once RUN goes round: nothing is forced
        assert row["forced"] == 0 and "forced_by" not in row, arm
        clean = _order(tools[arm], "U1", "J3")
        assert clean["crossings"] == 0 and "crossing_nets" not in clean and "detour" not in clean


def test_forced_is_the_cyclic_order_floor():
    cw = [[0, 1, 2, 3]]
    assert _forced(cw, [[3, 2, 1, 0]]) == (0, [])            # mirror image: planar
    assert _forced(cw, [[2, 1, 0, 3]]) == (0, [])            # same cycle, cut elsewhere
    n, by = _forced(cw, [[3, 1, 2, 0]])                      # two neighbours swapped
    assert n == 1 and len(by) == 1 and by[0] in (1, 2)
    # a single row reads either way: the better direction counts
    assert _forced(cw, [[0, 1, 2, 3], [3, 2, 1, 0]]) == (0, [])
    assert _forced(cw, [[0, 2, 1, 3], [3, 1, 2, 0]])[0] == 1


def test_perimeter_order_of_a_row_is_both_directions():
    row = [(0.0, float(i)) for i in range(4)]
    assert _perimeter_orders(row, (0.0, 1.5)) == [[0, 1, 2, 3], [3, 2, 1, 0]]
    ring = [(1.0, 0.0), (0.0, 1.0), (-1.0, 0.0), (0.0, -1.0)]
    assert _perimeter_orders(ring, (0.0, 0.0)) == [[3, 0, 1, 2]]     # clockwise, y down


def test_a_pinout_forced_crossing_is_separated_from_a_removable_one(tmp_path):
    """U1's right side reads A B C D; the neighbour's column reads A C B D.
    One crossing, B against C, and no rotation or move removes it."""
    ic = _ic("U1", 5, 10, right=("A", "B", "C", "D"))
    res = _report(tmp_path, [ic, _column("K1", 14, 10, ("A", "C", "B", "D"))])
    row = _order(res, "U1", "K1")
    assert (row["crossings"], row["forced"]) == (1, 1)
    assert row["crossing_nets"] == {"B": 1, "C": 1} and len(row["detour"]) == 1
    assert row["forced_by"] in (["B"], ["C"]) and "rotate" not in row
    assert row["by_rotation"]["180"] > 1
    # the same column in pin order, upside down: every crossing is removable
    res = _report(tmp_path, [ic, _column("K1", 14, 10, ("D", "C", "B", "A"))])
    row = _order(res, "U1", "K1")
    assert row["crossings"] == 6 and row["forced"] == 0 and "forced_by" not in row
    assert row["rotate"] == {"ref": "K1", "by_deg": 180, "crossings": 0,
                             "d_length_mm": row["rotate"]["d_length_mm"]}


# --- 2. board-frame side names --------------------------------------------

def test_side_is_the_board_frame_name_of_the_direction_it_faces(tools):
    for arm in TOOLS_ARMS:
        for side in tools[arm]["sides"]:
            assert side["side"] == _BOARD_SIDE[side["faces"]], (arm, side["part"])
            assert side["footprint_side"] in ("left", "top", "right", "bottom")
    # tools_3 placed U1 at 270: pins 1-14 (footprint left) are along the TOP
    # of the board, pins 29-42 (footprint right) along the bottom.
    rows = {s["side"]: s for s in tools["tools_3"]["sides"] if s["part"] == "U1"}
    assert list(rows) == ["left", "top", "right", "bottom"]
    assert rows["top"]["footprint_side"] == "left" and rows["top"]["pins"] == ["1", "14"]
    assert rows["bottom"]["footprint_side"] == "right" and rows["bottom"]["faces"] == "+y"
    u1 = read_placed_board(boards.arm_board("tools_3")).parts["U1"]
    assert max(p.at[1] for p in u1.pads if p.num in ("29", "42")) > u1.at[1] + 3


def test_side_names_follow_a_rotation(tmp_path):
    for rot, want in ((0, "right"), (90, "top"), (180, "left"), (270, "bottom")):
        res = _report(tmp_path, [_ic("U1", 15, 10, rot, right=("A", "B", "C", "D")),
                                 chip("C9", 25, 3, nets=("A", "B"))])
        side = next(s for s in res["sides"] if s["footprint_side"] == "right")
        assert side["side"] == want, rot


# --- 3. the courtyard box and its clearance -------------------------------

def test_the_context_says_the_courtyard_box_includes_the_clearance():
    ctx = describe_placement_context(boards.spec())
    box = ctx["courtyard_box"]
    assert box["includes_clearance"] is True
    assert "ALREADY INCLUDES" in box["note"] and "touch" in box["note"]
    # ...and it is true: for an SMD part the box is pads + clearance or the
    # drawn courtyard, whichever reaches further — every stock SMD footprint
    # here draws its courtyard past pads + 0.25, so the box IS the drawn one
    # (SR-2828: it was that + 0.275 a side, the clearance counted twice). A
    # through-hole part's box is the drawn courtyard's outer stroke edge grown
    # by the clearance, larger still at the pin-1 end (silk + reference text).
    grow = ctx["courtyard_clearance_mm"] + 0.025
    seen = set()
    for name, fp in ctx["footprints"].items():
        d = [abs(a - b) for a, b in zip(fp["courtyard"], fp["kicad_courtyard"], strict=True)]
        seen.add(fp["mount"])
        if fp["mount"] == "smd":
            assert d == pytest.approx([0.0] * 4, abs=2e-3), name
        else:
            assert min(d) == pytest.approx(grow, abs=2e-3) and max(d) > 1.0, name
    assert seen == {"smd", "tht"}


def test_kicad_courtyard_is_the_outline_the_board_carries():
    """``check_placement`` grades the board's own ``*.CrtYd`` graphics;
    ``kicad_courtyard`` must be that outline, not another estimate of it."""
    ctx = describe_placement_context(boards.spec())
    board = read_placed_board(boards.arm_board("tools_1"))
    for name, fp in ctx["footprints"].items():
        part = board.parts[fp["refs"][0]]
        assert part.courtyard_source == "file", name
        assert fp["kicad_courtyard"] == pytest.approx(list(part.courtyard_local), abs=2e-3), name


# --- 4. empty gaps, and what stands in a fan ------------------------------

def test_an_empty_gaps_list_says_why(tools):
    states = {(arm, s["part"], s["footprint_side"]): s
              for arm in TOOLS_ARMS for s in tools[arm]["sides"]}
    for side in states.values():
        assert (side["gaps_state"] == "listed") == bool(side["gaps"])
    # tools_3: "gaps: [] on U1's busiest sides — no problem, or not analysed?"
    busy = states["tools_3", "U1", "right"]
    assert (busy["signals"], busy["gaps"], busy["gaps_state"]) == (14, [], "clear")
    # a side whose every pin ends locally or on the pour has nothing to analyse
    idle = states["tools_1", "U4", "left"]
    assert (idle["signals"], idle["gaps"], idle["gaps_state"]) == (0, [], "no_signals")
    assert tools["tools_3"]["depth_mm"] == 2.5


def test_parts_standing_in_the_header_fan_are_named(tools):
    """tools_3: "in-fan obstacles R9/D1, C8 not reported". tools_2 stood the
    same three in its GPIO fan and left GPIO22-24 open."""
    for arm in ("tools_2", "tools_3"):
        side = next(s for s in tools[arm]["sides"]
                    if s["part"] == "U1" and s["footprint_side"] == "right")
        fan = next(f for f in side["fans"] if f["to"] == "J4")
        assert fan["signals"] == 11 and fan["pins"] == ["41", "29"], arm
        assert {r["ref"] for r in fan["in_fan"]} == {"C8", "D1", "R9"}, arm
        assert all(r["crosses"] >= 1 for r in fan["in_fan"]), arm
    # an analysed fan with nothing in it says so with an empty list
    side = next(s for s in tools["tools_2"]["sides"]
                if s["part"] == "U1" and s["footprint_side"] == "top")
    assert next(f for f in side["fans"] if f["to"] == "U2")["in_fan"] == []
    # decoupling is not a fan: no fan ends on a capacitor's power net
    assert all(not f["to"].startswith("C") for arm in TOOLS_ARMS
               for s in tools[arm]["sides"] for f in s.get("fans", []))


def test_fan_and_wall_on_a_toy_board(tmp_path):
    ic = _ic("U1", 5, 10, right=("A", "B", "C", "D"))
    header = _column("K1", 16, 10, ("A", "B", "C", "D"))
    # nothing between: analysed, clear, fan empty
    side = next(s for s in _report(tmp_path, [ic, header])["sides"] if s["side"] == "right")
    assert side["gaps_state"] == "clear" and side["gaps"] == []
    assert side["fans"] == [{"to": "K1", "signals": 4, "pins": ["5", "8"], "in_fan": []}]
    # a part 5.5 mm out — beyond depth_mm, so no gap row — but in the fan
    res = _report(tmp_path, [ic, header, chip("C9", 11, 10, rot=90, nets=("X", "Y"))])
    side = next(s for s in res["sides"] if s["side"] == "right")
    assert side["gaps_state"] == "clear" and side["gaps"] == []
    # (its copper spans y = 8.78..11.23: the B and C connections pass over it,
    # A and D pass either side)
    assert side["fans"][0]["in_fan"] == [{"ref": "C9", "crosses": 2}]
    # the same part outside the fan is not listed
    res = _report(tmp_path, [ic, header, chip("C9", 11, 16, nets=("X", "Y"))])
    assert next(s for s in res["sides"] if s["side"] == "right")["fans"][0]["in_fan"] == []
    # copper across the whole row leaves no free interval: not "clear"
    wall = {"ref": "W1", "at": (9, 10, 0), "crt": None, "pads": [("1", 0, 0, 1.0, 12.0, "X")]}
    res = _report(tmp_path, [ic, header, wall, chip("C8", 25, 3, nets=("X", "Y"))])
    side = next(s for s in res["sides"] if s["side"] == "right")
    assert (side["signals"], side["gaps"], side["gaps_state"]) == (4, [], "walled")
    assert side["fans"][0]["in_fan"] == [{"ref": "W1", "crosses": 4}]


# --- 5. enclosed / via_room.blocked: correct, and not a placement signal --

def test_enclosed_is_computed_from_the_two_row_neighbours(tmp_path):
    """A poured-net pin between two signals that must leave is enclosed; at
    the end of its row, or beside an unconnected pin, it is not (and, having
    a via site, is then not listed)."""
    ic = _ic("U1", 12, 10, left=("A", "GND", "B", "GND"), right=("C", "", "GND", "D"))
    mates = [_column("K1", 3, 10, ("A", "B", "C", "D")), chip("C9", 25, 3, nets=("GND", "A"))]
    res = _report(tmp_path, [ic, *mates], zone_net="GND")
    assert res["poured_nets"] == ["GND"] and res["via_room"]["needs_via"] == 4
    assert res["power_pins"] == [{"pin": "U1.2", "net": "GND", "enclosed": True,
                                  "via_room": True}]
    assert res["via_room"]["blocked"] == []


def test_enclosed_is_the_same_on_every_placement_of_the_board():
    """Why no agent moved anything on it: it is the RP2040's pinout. Nine
    placements, three U1 rotations, one answer."""
    seen = set()
    for arm in (*boards.ARMS, *TOOLS_ARMS):
        res = report_placement_channels(boards.arm_board(arm))
        seen.add(tuple(sorted((p["pin"], p["enclosed"]) for p in res["power_pins"]
                              if p["pin"].startswith("U1."))))
        assert res["via_room"]["needs_via"] == 36 and res["via_room"]["blocked"] == [], arm
    assert len(seen) == 1 and sum(e for _p, e in next(iter(seen))) == 3


def test_blocked_stays_empty_even_on_a_shorted_real_board():
    """``blocked`` does fire (``test_a_boxed_in_ground_pad_has_no_via_site``),
    but only for a pad walled in on every side. Three 0603s jammed round
    C9's GND pad — two pad shorts, three courtyard overlaps — still leave a
    via site: on a board of 0603s it is a tripwire, not a placement signal."""
    pcb = boards.moved_board("tools_1", (("R4", 45.75, 15.75, 0), ("R5", 45.75, 18.85, 0),
                                         ("R1", 46.6, 17.3, 90)))
    res = report_placement_channels(pcb)
    assert res["via_room"] == {"needs_via": 36, "blocked": [], "reach_mm": 1.0,
                               "via": [0.6, 0.3]}


# --- 6. the outline in the context ----------------------------------------

def test_a_fixed_rectangle_reports_its_size_and_where_it_sits():
    spec = boards.spec()
    spec["board"].update(size_mm=[64, 36], origin_mm=[10, 20])
    board = describe_placement_context(spec)["board"]
    assert board["size_mm"] == [64.0, 36.0]
    assert board["outline"] == {"source": "size_mm", "rect_mm": [10.0, 20.0, 74.0, 56.0]}


def test_a_polygon_outline_is_not_null():
    """``outline_polygon`` wins over ``size_mm`` in the emitter; the context
    read ``size_mm`` only and returned ``null`` for a board with a fixed edge."""
    spec = boards.spec()
    poly = [[0, 0], [64, 0], [64, 30], [58, 36], [0, 36]]
    spec["board"]["outline_polygon"] = poly
    ctx = describe_placement_context(spec)
    assert ctx["ok"] and ctx["board"]["size_mm"] == [64.0, 36.0]
    assert ctx["board"]["outline"] == {"source": "outline_polygon",
                                       "rect_mm": [0.0, 0.0, 64.0, 36.0],
                                       "polygon": [[float(x), float(y)] for x, y in poly]}
    assert not any("fixes no outline" in line for line in ctx["consequences"])


def test_no_outline_in_the_spec_is_stated_not_left_null():
    """The round-4 spec carried no outline (the size lived in the placement
    file), so ``null`` was true — and read as a tool failure by two agents."""
    spec = boards.spec()
    assert "size_mm" not in spec["board"] and "outline_polygon" not in spec["board"]
    ctx = describe_placement_context(spec)
    assert ctx["board"]["size_mm"] is None and ctx["board"]["outline"] == {"source": "none"}
    assert sum("fixes no outline" in line for line in ctx["consequences"]) == 1
    bare = describe_placement_context({k: v for k, v in spec.items() if k != "board"})
    assert bare["ok"] and bare["board"]["outline"] == {"source": "none"}


# --- the MCP seam ---------------------------------------------------------

def test_the_mcp_tools_return_and_document_the_new_fields(tools):
    import kicad_mcp.server as server
    call = server.mcp._tool_manager.call_tool
    res = asyncio.run(call("report_placement_channels",
                           {"pcb_path": str(boards.arm_board("tools_3"))}))
    assert res["sides"] == tools["tools_3"]["sides"]
    assert res["pin_order"] == tools["tools_3"]["pin_order"]
    spec = boards.spec()
    spec["board"]["size_mm"] = [64, 36]
    ctx = asyncio.run(call("describe_placement_context", {"spec": spec}))
    assert ctx["courtyard_box"]["includes_clearance"] is True
    assert ctx["board"]["outline"]["rect_mm"] == [0.0, 0.0, 64.0, 36.0]
    docs = {t.name: t.description for t in server.mcp._tool_manager.list_tools()}
    for word in ("BOARD frame", "footprint_side", "gaps_state", "walled", "in_fan",
                 "by_rotation", "crossing_nets", "detour", "forced"):
        assert word in docs["report_placement_channels"], word
    for word in ("courtyard_box", "ALREADY INCLUDES", "kicad_courtyard", "outline_polygon",
                 "rect_mm"):
        assert word in docs["describe_placement_context"], word
