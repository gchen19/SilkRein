"""#366: the texts of a rule-drawn sheet: none lies on anything, and the author's names are there.

Every circuit is written here for one fault. A part that a caption collides at is put down by
hand where the collision needs it; the drawn sheets go through :func:`draw`.
"""
from __future__ import annotations

import re
import subprocess

import pytest
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.part_identity.rails import is_negative_supply
from silkrein.schematic.authoring.rule_layout import (
    draw,
    entry,
    hold,
    layout,
    net_names,
    sheet_text,
)
from silkrein.schematic.authoring.rule_layout.board_names import longest_run
from silkrein.schematic.authoring.rule_layout.captions import FAULTS, captions, crowded
from silkrein.schematic.authoring.rule_layout.clock import OutOfTimeError
from silkrein.schematic.authoring.rule_layout.connectivity import netcheck, pieces
from silkrein.schematic.authoring.rule_layout.counts import metrics
from silkrein.schematic.authoring.rule_layout.emission import with_flag_wires
from silkrein.schematic.authoring.rule_layout.grid import CHAR_W, drawn_width
from silkrein.schematic.authoring.rule_layout.net_names import name_wire, unnamed
from silkrein.schematic.authoring.rule_layout.paint import tidy
from silkrein.schematic.authoring.rule_layout.scene import Scene
from silkrein.schematic.authoring.rule_layout.search import DEADLINE, REQUESTED
from silkrein.schematic.authoring.rule_layout.sheet import Drawing
from silkrein.schematic.authoring.rule_layout.symbol_texts import symbol_texts
from silkrein.schematic.authoring.sch_gd.verification.netlist import KICAD_CLI

from tests._circuits_366 import written
from tests.test_rule_layout_symbols_366 import _own, _part, _spec

pytestmark = pytest.mark.skipif("Device:R" not in stock_index(),
                                reason="KiCad's symbol libraries are not installed")
STEP = 1.27


class _NoBoxes:
    """The one thing the caption pass asks of the model: which chips are drawn as boxes."""

    strip = ()


def _placed(parts, nets, **at) -> Drawing:
    d = Drawing(written(parts, nets))
    for ref, (x, y, rot) in at.items():
        d.place(ref, (x * STEP, y * STEP), rot)
    return d


def _collisions(d) -> dict:
    found = metrics(d)
    return {k: found[k] for k in FAULTS if found.get(k)}


def _names(d) -> set[str]:
    return {n for n, *_ in d.labels}


# --- the caption pass -----------------------------------------------------------


def test_the_value_of_a_two_pin_part_moves_off_a_wire():
    d = _placed("R1 | 10k\nR2 | 10k", "A: R1.1 R2.1\nB: R1.2 R2.2", R1=(20, 20, 0), R2=(60, 20, 0))
    x0, _y0, x1, _y1 = d.body("R1")
    d.wire("A", (x1 + 3 * STEP, 10 * STEP), (x1 + 3 * STEP, 30 * STEP))  # through "10k"
    assert _collisions(d)
    other = d.captions("R2")
    captions(d, _NoBoxes)
    assert _collisions(d) == {}
    ref, value = d.captions("R1")
    assert ref[2] == value[2] == "right"  # both on the other side, still one block
    assert ref[0] < x0
    assert d.captions("R2") == other  # a text that lies on nothing stays


def test_the_value_leaves_its_reference_when_no_place_holds_both():
    """A long value has no room beside its part, the reference has."""
    d = _placed("D1 | A_VERY_LONG_VALUE_OF_A_DIODE | Device:D | Diode_SMD:D_SMA",
                "A: D1.1\nB: D1.2", D1=(40, 40, 0))
    x0, y0, x1, y1 = d.body("D1")
    d.wire("X", (x0 - 9, y0 - 3), (x1 + 9, y0 - 3))  # one free row over the part, two under it
    d.wire("X", (x0 - 9, y1 + 2.6), (x1 + 9, y1 + 2.6))
    d.text["D1"] = ((x0, y0 - 1.4, "left"), (x0, y0 - 3.0, "left"))
    captions(d, _NoBoxes)
    assert _collisions(d) == {}
    ref, value = d.captions("D1")
    assert ref[1] < y0 < y1 < value[1]


def test_a_colliding_name_reserves_its_room_and_the_sheet_is_drawn_again(monkeypatch):
    """The value of a header is wider than the header and the capacitor beside it stands under
    it. Were that a collision, the next try would keep the whole width free."""
    tries = []

    def one(*args):
        tries.append((args[5], args[8]))  # the room for wires, and the chips with their own
        return real(*args)

    real = layout._draw
    monkeypatch.setattr(layout, "_draw", one)
    # a text collides in the first drawing and none in the next, however often it is asked
    monkeypatch.setattr(layout, "text_faults", lambda _f: int(len(tries) < 2))
    monkeypatch.setattr(layout, "crowded", lambda _d: {"J1"})
    d = draw(written("""
J1 | LONG_CONNECTOR_NAME | Connector_Generic:Conn_02x05_Odd_Even | Connector_IDC:IDC-Header_2x05
C1 | 100nF
""", "VCC: J1.2 J1.4 J1.6 J1.8 J1.10 C1.1\nGND: J1.1 J1.3 J1.5 J1.7 J1.9 C1.2")).drawing
    assert tries == [(0, set()), (2, {"J1"})]
    assert d.body("C1")[0] > d.body("J1")[0] + len("LONG_CONNECTOR_NAME") * CHAR_W


def test_a_worse_second_try_is_not_taken(monkeypatch):
    """The first drawing stands when more room brings no better one."""
    monkeypatch.setattr(layout, "text_faults", lambda _f: 1)
    d = draw(_divider()).drawing
    monkeypatch.undo()
    assert sheet_text(d) == sheet_text(draw(_divider()).drawing)


def _recorded(monkeypatch, second=None) -> list:
    """The arrangements every try of a sheet starts from whose texts never come right; ``second``
    is raised in the second try."""
    tries, real = [], layout._draw

    def one(*args):
        tries.append(list(args[9].found.starts))
        if len(tries) == 2 and second:
            raise second
        return real(*args)

    monkeypatch.setattr(layout, "_draw", one)
    monkeypatch.setattr(layout, "text_faults", lambda _f: 1)
    return tries


def test_after_the_deadline_the_texts_get_more_room_without_a_search(monkeypatch):
    """The next try takes the arrangement there is. The report says that the clock came first."""
    tries = _recorded(monkeypatch)
    late = draw(_divider(), max_seconds=0)
    assert late.drawing is not None
    assert late.report.cut_short == DEADLINE
    assert tries[0] == []
    assert len(tries[1]) == 1
    tries.clear()
    assert draw(_divider(), max_seconds=600).report.cut_short == ""
    assert tries == [[], []]


def test_a_request_to_stop_gets_no_second_try_for_the_texts(monkeypatch):
    tries = _recorded(monkeypatch)
    assert draw(_divider(), asked=lambda: True).report.cut_short == REQUESTED
    assert len(tries) == 1


def test_a_late_try_for_the_texts_never_costs_the_sheet(monkeypatch):
    """The first drawing is right; the time to finish runs out in the try after it."""
    tries = _recorded(monkeypatch, second=OutOfTimeError())
    result = draw(_divider(), max_seconds=0)
    assert result.drawing is not None
    assert result.report.cut_short == DEADLINE
    assert len(tries) == 2


def test_more_room_that_changes_no_text_fault_is_given_once(monkeypatch):
    tries = _recorded(monkeypatch)
    assert draw(_divider()).drawing is not None
    assert len(tries) == 2


def test_an_error_in_a_later_try_keeps_the_right_drawing(monkeypatch):
    tries = _recorded(monkeypatch, second=ValueError("no room"))
    result = draw(_divider())
    assert result.drawing is not None
    assert result.report.retries == ("ValueError: no room",)
    assert len(tries) == 2  # the third would be the second once more


def test_a_text_keeps_off_the_cross_of_an_open_pin():
    d = _placed("""
R1 | 10k
U1 | 74LVC1G04 | 74xGxx:74LVC1G04 | Package_TO_SOT_SMD:SOT-23-5
""", "A: R1.1\nB: R1.2\nGND: U1.3\nVCC: U1.5\nOUT: U1.4", U1=(60, 40, 0), R1=(20, 20, 0))
    x, y = next(q.at for q in d.pins("U1") if q.num == "2")  # open: it gets a cross
    d.place("R1", (x - 4 * STEP, y), 0)
    assert "text_on_cross" in _collisions(d)
    captions(d, _NoBoxes)
    assert _collisions(d) == {}
    d.wire("A", (x - STEP, y + STEP), (x + STEP, y + STEP))
    assert not name_wire(d, "A")  # the only place is right under the cross


def test_a_text_may_stand_between_two_units_of_one_part():
    """The gates of a package stand side by side, with room for the names on their pins."""
    d = _placed("U1 | LM358 | Amplifier_Operational:LM358 | Package_SO:SOIC-8_3.9x4.9mm_P1.27mm",
                "A: U1.1\nB: U1.2\nC: U1.3\nD: U1.5\nE: U1.6\nF: U1.7\nGND: U1.4\nVCC: U1.8",
                U1=(40, 40, 0))
    first, second = sorted(b[::2] for b in d.bodies("U1").values())[:2]
    assert first[1] < second[0]
    out = next(q for q in d.pins("U1") if q.num == "1")
    d.wire("A", out.at, (out.at[0] + 2 * STEP, out.at[1]))
    d.label("A", out.at, "right")
    assert _collisions(d) == {}
    d.label("X", (first[0] + 3 * STEP, 40 * STEP), "right")  # on the first gate
    assert set(_collisions(d)) >= {"text_on_body"}


def test_crowded_names_the_parts_whose_texts_collide():
    d = _placed("R1 | 10k\nR2 | 10k", "A: R1.1 R2.1\nB: R1.2 R2.2", R1=(20, 20, 0), R2=(22, 20, 0))
    assert crowded(d) == {"R1", "R2"}


# --- the names of the author ----------------------------------------------------

DIVIDER = ("""
J1 | IN | x2
R1 | 100k
R2 | 10k
C1 | 100nF
R3 | 1k
J2 | OUT | x2
""", """
IN: J1.1 R1.1
GND: J1.2 R2.2 C1.2 J2.2
{mid}: R1.2 R2.1 C1.1 R3.1
{last}: R3.2 J2.1
""")


def _divider(mid="MID", last="FILTERED"):
    return written(DIVIDER[0], DIVIDER[1].format(mid=mid, last=last))


def test_a_name_the_author_gave_stands_on_the_wire_and_joins_nothing():
    spec = _divider()
    result = draw(spec)
    d = result.drawing
    assert "MID" in _names(d)  # it ends on resistors and a capacitor only
    assert set(result.report.unnamed) <= {"IN", "FILTERED"}  # short wires at the headers
    assert _collisions(d) == {}
    piece = pieces(d)[0]
    for net in spec["nets"]:  # as before, wire alone joins every net
        if net["name"] != "GND":
            assert len({piece[r, str(p)] for r, p in net["nodes"]}) == 1
    assert "O12" not in {r.id for r in result.report.missed}  # a name on a wire is no tag


def test_a_name_kicad_made_is_not_written():
    """The same wire has room for a name of that length when somebody gave it."""
    made = "Net-(C1-Pad1)"
    given = made.replace("Net-", "Net_")
    assert given in _names(draw(_divider(mid=given)).drawing)
    d = draw(_divider(mid=made)).drawing
    assert made not in _names(d)
    assert unnamed(d, [made, given]) == [given]


def test_a_name_in_another_script_is_written():
    """Not one letter of it is Latin, and the pins of a resistor are called ``~``."""
    assert "СИГНАЛ" in _names(draw(_divider(mid="СИГНАЛ")).drawing)


@pytest.mark.parametrize(("pin", "net", "said"), [
    ("GPIO4/SDA", "SDA", True), ("СИГНАЛ/TX", "Сигнал", True), ("1", "Ж1", False),
    ("~", "СИГНАЛ", False), ("~", "%", False)])
def test_a_pin_says_a_name_only_by_a_whole_word(pin, net, said):
    assert net_names._says(pin, net) is said


def test_a_chinese_name_takes_its_drawn_width():
    """Its characters are wider: eight of them do not fit where eight letters do."""
    for name, fits in (("ABCDEFGH", True), ("滤波信号线路电压", False)):
        d = _placed("R1 | 1k", f"{name}: R1.1\nB: R1.2", R1=(60, 60, 0))
        d.wire(name, (10 * STEP, 20 * STEP), (17 * STEP, 20 * STEP))
        assert name_wire(d, name) is fits


def test_a_word_that_a_pin_shows_is_not_written_again():
    nets = "SDA: U1.5 R1.1 J1.1\nBUS_SCL: U1.6 R2.1 J1.2\nGND: U1.4 J1.3\n+3V3: U1.8 R1.2 R2.2"
    d = Drawing(written("""
U1 | 24LC02 | Memory_EEPROM:24LC02 | Package_SO:SOIC-8_3.9x4.9mm_P1.27mm
R1 | 4k7
R2 | 4k7
J1 | I2C | Connector_Generic:Conn_01x03 | Connector_PinHeader_2.54mm:PinHeader_1x03_P2.54mm_Vertical
""", nets))
    assert unnamed(d, ["SDA", "BUS_SCL"]) == ["BUS_SCL"]


def test_a_name_without_room_is_left_out():
    d = _placed("R1 | 10k\nR2 | 10k", "A_LONG_NET_NAME: R1.1 R2.1\nB: R1.2 R2.2",
                R1=(20, 20, 0), R2=(30, 20, 0))
    d.wire("A_LONG_NET_NAME", (20 * STEP, 17 * STEP), (30 * STEP, 17 * STEP))
    assert not name_wire(d, "A_LONG_NET_NAME")
    d.wire("B", (20 * STEP, 23 * STEP), (30 * STEP, 23 * STEP))
    assert name_wire(d, "B")
    assert _names(d) == {"B"}


@pytest.mark.parametrize(("net", "arrow"), [("5V", True), ("RDY", False)])
def test_a_supply_drawn_as_a_wire_gets_its_arrow(net, arrow):
    """A fuse and resistors say nothing of a supply; the name does."""
    spec = written("""
J1 | IN | x2
F1 | 1A | Device:Fuse | Fuse:Fuse_1206_3216Metric
R1 | 1k
R2 | 1k
R3 | 1k
""", f"RAW_IN: J1.1 F1.1\n{net}: F1.2 R1.1 R2.1 R3.1\nGND: J1.2 R1.2 R2.2 R3.2")
    d = draw(spec).drawing
    assert (net in {n for n, *_ in d.powers}) is arrow
    assert (net in _names(d)) is not arrow


def test_a_part_moved_by_hand_stays_wired_where_its_net_has_a_name_on_the_wire():
    """The name joined nothing before the move, and it joins nothing after it."""
    d = draw(_divider()).drawing
    assert "MID" in d.named
    part = d.parts["R3"]
    x, y = part.at_mm
    moved = hold(d, {"R3": ((x + 12 * STEP, y - 6 * STEP), part.rotation_deg, part.mirror)})
    assert netcheck(moved) == set()
    piece = pieces(moved)[0]
    assert len({piece[r, p] for r, p in (("R1", "2"), ("R2", "1"), ("C1", "1"), ("R3", "1"))}) == 1
    assert sheet_text(moved).count('(label "MID"') == 1


def test_a_supply_known_by_what_is_on_it_gets_its_arrow():
    """The name says no supply, the chip's supply pin and the capacitor do."""
    d = draw(written("""
U1 | AP2112K-3.3 | Regulator_Linear:AP2112K-3.3 | Package_TO_SOT_SMD:SOT-23-5
C1 | 1uF
C2 | 1uF
""", "AFTER_SWITCH: U1.1 U1.3 C1.1\nGND: U1.2 C1.2 C2.2\nVCC: U1.5 C2.1")).drawing
    assert "AFTER_SWITCH" in {n for n, *_ in d.powers}


def test_a_name_starts_beside_a_ground_symbol_that_lies_on_the_pin_above():
    d = draw(written("""
J1 | IO | Connector_Generic:Conn_01x04 | Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical
R1 | 1k
C1 | 1uF
""", "SIG: J1.1 R1.1\nGND: J1.2 C1.2\nENABLE: J1.3\nOUT: R1.2 C1.1 J1.4")).drawing
    assert "ENABLE" in _names(d)
    assert not metrics(d).get("glyph_on_text")


def test_an_upright_name_starts_past_the_symbols_of_the_pin_beside_it():
    d = draw(written("""
U1 | LM386 | Amplifier_Audio:LM386 | Package_DIP:DIP-8_W7.62mm
R1 | 10k
J1 | IO | Connector_Generic:Conn_01x04 | Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical
""", "IN: J1.1 R1.1\nINA: R1.2 U1.3\nGND: J1.2 U1.2 U1.4\nVCC: J1.3 U1.6\nOUT: U1.5 J1.4\n"
         "MUTE: U1.7")).drawing
    assert "MUTE" in _names(d)
    assert not metrics(d).get("glyph_on_text")


def test_wires_that_cross_stay_one_net_when_they_are_put_in_order_twice():
    d = _placed("R1 | 1k", "A: R1.1\nB: R1.2", R1=(40, 40, 0))
    d.wire("A", (0, 10 * STEP), (20 * STEP, 10 * STEP))
    d.wire("A", (10 * STEP, 0), (10 * STEP, 20 * STEP))
    tidy(d)
    once = list(d.wires)
    assert len(once) == 4  # four wires end where the two runs meet
    tidy(d)
    assert d.wires == once


def test_a_name_keeps_off_the_source_symbol_that_the_emitter_hangs():
    d = _placed("""
J1 | IO | Connector_Generic:Conn_01x02 | Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical
U1 | 74LVC1G04 | 74xGxx:74LVC1G04 | Package_TO_SOT_SMD:SOT-23-5
""", "A: J1.1\nB: J1.2\nIN: U1.2\nGND: U1.3\nVCC: U1.5\nOUT: U1.4", J1=(40, 40, 0), U1=(80, 60, 0))
    d.text["J1"] = ((40 * STEP, 44 * STEP, "left"), (40 * STEP, 46 * STEP, "left"))
    assert _collisions(d) == {}
    x, y = 42 * STEP, 44 * STEP
    d.wire("IN", (x + STEP, y), (x + 6 * STEP, y))  # its open end is where the source goes
    assert _collisions(d) == {"glyph_on_text": [("source IN", "J1:J1")]}
    captions(d, _NoBoxes)
    assert _collisions(d) == {}


def test_a_name_keeps_off_a_dashed_outline():
    d = _placed("R1 | 1k", "SIG: R1.1\nB: R1.2", R1=(60, 60, 0))
    d.wire("SIG", (10 * STEP, 20 * STEP), (30 * STEP, 20 * STEP))
    d.regions.append(("", (20 * STEP, 10 * STEP, 50 * STEP, 40 * STEP)))  # its side cuts the wire
    assert name_wire(d, "SIG")
    x0, _y0, x1, _y1 = d.label_box(*d.labels[-1])
    assert x1 < 20 * STEP or x0 > 20 * STEP


def test_an_arrow_keeps_off_the_number_of_a_pin():
    """The other end of the short wire is taken, and at the pin the arrow would lie on its
    number."""
    d = _placed("U1 | AP2112K-3.3 | Regulator_Linear:AP2112K-3.3 | Package_TO_SOT_SMD:SOT-23-5",
                "5V: U1.1\nGND: U1.2\nEN: U1.3\nVCC: U1.5", U1=(40, 40, 0))
    x, y = next(q.at for q in d.pins("U1") if q.num == "1")
    d.wire("5V", (x - STEP, y), (x, y))
    d.wire("X", (x - 3.0, y - 9), (x - 3.0, y + 9))
    assert not net_names._arrow(d, "5V", below=False)
    assert d.powers == []


def test_a_name_on_the_wire_between_two_chips_is_no_tag():
    result = draw(written("""
U1 | 74LVC1G04 | 74xGxx:74LVC1G04 | Package_TO_SOT_SMD:SOT-23-5
U2 | 74LVC1G04 | 74xGxx:74LVC1G04 | Package_TO_SOT_SMD:SOT-23-5
R1 | 10k
J1 | IO | x4
""", "VCC: J1.1 U1.5 U2.5 R1.1\nGND: J1.4 U1.3 U2.3\nIN: J1.2 U1.2\nOUT: U2.4 J1.3\n"
         "A_B: U1.4 U2.2 R1.2"))
    assert "A_B" in result.drawing.named
    assert "O12" not in {r.id for r in result.report.missed}


@pytest.mark.parametrize("net", [
    "-5V", "-12VA", "-3V3", "5V_NEG", "NEG5V", "N12V", "12VN", "MINUS_5V", "VEE", "AVEE", "VEE_5V",
    "VNEG", "V_NEG", "VGL", "VCC-", "V-", "-VDD", "VDD_NEG"])
def test_the_whole_name_is_a_rail_under_ground(net):
    assert is_negative_supply(net)


@pytest.mark.parametrize("net", [
    "NEG5V_DET", "VNEG_FB", "VEE_SENSE", "VNEG_EN", "5V_NEG_PG", "VEE_MON", "NEG", "IN-", "VIN-",
    "VOUT-", "SPK-", "D-", "VCC", "GND", "+5V"])
def test_a_signal_about_a_rail_under_ground_is_no_rail(net):
    assert not is_negative_supply(net)


@pytest.mark.parametrize(("net", "arrow"), [("NEG5V_DET", False), ("NEG5V", True)])
def test_the_sense_node_of_a_negative_rail_gets_its_name_and_no_arrow(net, arrow):
    d = draw(written("""
R1 | 100k
R2 | 10k
J1 | IO | x4
R3 | 1k
Q1 | AO3400A | Transistor_FET:AO3400A | Package_TO_SOT_SMD:SOT-23
C1 | 100nF
""", f"-5V: J1.1 R1.1\nGND: J1.2 R2.2 Q1.2\n{net}: R1.2 R2.1 R3.1 Q1.3\nMON: R3.2 J1.3 C1.1\n"
         "DRV: Q1.1 J1.4 C1.2")).drawing
    assert (net in {n for n, *_ in d.powers}) is arrow
    assert (net in _names(d)) is not arrow


# --- the names at supply and ground symbols -------------------------------------


def _as_shown(d) -> dict:
    """The text faults of the sheet with the wires on which its flags hang."""
    return _collisions(with_flag_wires(d))


SPEAKER = ("""
J1 | SPEAKER | x5
J2 | SPK | x2
C1 | 10uF
R1 | 10k
R2 | 10k
""", """
{0}: J1.2
GND: J1.1 J1.4 J2.2 R1.2
AUD: J1.5 C1.1
AIN: C1.2 R1.1 R2.1
AUDIO: R2.2 J2.1
""")
TWO_HEADERS = ("""
J1 | OLED | x4
J2 | SENSOR | x4
R1 | 4.7k
R2 | 4.7k
""", """
{0}: J1.2 J2.2
GND: J1.1 J2.1
SDA: J1.3 J2.3 R1.1
SCL: J1.4 J2.4 R2.1
3V3: R1.2 R2.2
""")


@pytest.mark.parametrize("circuit", [SPEAKER, TWO_HEADERS], ids=["speaker", "i2c"])
@pytest.mark.parametrize("net", ["5V", "VCC", "+5V"])
def test_no_flag_hangs_on_a_wire_through_the_name_of_a_supply(circuit, net):
    """The symbol lies at the pin of a header with its name behind it, and the wire to the flag
    once ran out through both."""
    parts, nets = circuit
    d = draw(written(parts, nets.format(net))).drawing
    assert _as_shown(d) == {}


def test_a_wire_to_a_flag_counts_like_any_other(monkeypatch):
    parts, nets = SPEAKER
    spec = written(parts, nets.format("5V"))
    assert not {k for k, n in draw(spec).report.faults.items() if k in FAULTS and n}
    monkeypatch.setattr(entry, "with_flag_wires", _through_the_name)
    assert draw(spec).report.faults["wire_on_name"] > 0


def _through_the_name(d):
    n, name = next((g[0], bs[1]) for g in d.powers if len(bs := d.glyph_boxes(*g)) > 1)
    y = (name[1] + name[3]) / 2
    d.wire(n, (name[0] - 1, y), (name[2] + 1, y))
    return d


def _chip(nets, **pins):
    """``U1`` with these pins, ``name=(number, type, x, y, angle)``, between a header and three
    capacitors."""
    spec = written("""
U1 | CHIP | Test:CHIP
C1 | 1uF
C2 | 1uF
C3 | 1uF
J1 | POWER | x5
R1 | 10k
""", nets)
    drawn = "".join(f'(pin {t} line (at {x} {y} {a}) (length 2.54) (name "{n}") (number "{k}"))'
                    for n, (k, t, x, y, a) in pins.items())
    spec["_lib_symbols"] = {"Test:CHIP": (
        '(symbol "Test:CHIP" (symbol "CHIP_1_1" (rectangle (start -7.62 5.08) (end 7.62 -10.16) '
        f"(stroke (width 0)) (fill (type none))) {drawn}))")}
    return spec


ROW = {"VIN": (1, "power_in", -10.16, 2.54, 0), "A": (2, "input", -10.16, 0, 0),
       "G1": (3, "power_in", -5.08, -12.7, 90), "G2": (4, "power_in", -2.54, -12.7, 90),
       "G3": (5, "power_in", 0, -12.7, 90), "B": (6, "input", 2.54, -12.7, 90),
       "O": (7, "output", 10.16, 0, 180)}


#: The same chip with its bottom row the other way round.
MIRRORED = ROW | {k: (v[0], v[1], -v[2] - 2.54, *v[3:]) for k, v in ROW.items() if v[3] < -10}


@pytest.mark.parametrize("row", [ROW, MIRRORED], ids=["left", "right"])
@pytest.mark.parametrize("nets", ["""
VIN: J1.1 U1.1 C1.1 C2.1 C3.1
AGND: J1.2 U1.3 C1.2
DGND: J1.3 U1.4 C2.2
PGND: J1.4 U1.5 C3.2 R1.2
A: J1.5 U1.2
B: U1.6 R1.1
""", """
VIN: J1.1 U1.1 C1.1 C2.1 C3.1
GND_ANALOG: J1.2 U1.3 C1.2
GND_MOTOR: J1.3 U1.4 U1.5 C2.2 C3.2 R1.2
A: J1.5 U1.2
B: U1.6 R1.1
"""], ids=["three", "two_long_ones"])
def test_named_grounds_on_neighbour_pins_stand_apart(nets, row):
    d = draw(_chip(nets.strip(), **row)).drawing
    grounds = {n for n, *_ in d.powers if d.is_ground(n)}
    assert len(grounds) == nets.count("GND")
    assert _as_shown(d) == {}
    assert set(metrics(d)["counts"]) <= {"crossing"}  # the long name lay on R1, then on its wire
    assert netcheck(d) == set()


def test_the_two_grounds_of_a_converter_stand_apart():
    if "Regulator_Switching:TPS62160DGK" not in stock_index():
        pytest.skip("this library has no such symbol")
    d = draw(written("""
U1 | TPS62160 | Regulator_Switching:TPS62160DGK | Package_SO:VSSOP-8_3x3mm_P0.65mm
L1 | 2.2uH | Device:L | Inductor_SMD:L_1210_3225Metric
C1 | 10uF
C2 | 22uF
R1 | 422k
R2 | 80.6k
R3 | 100k
R4 | 0
J1 | IN | x2
J2 | OUT | x3
""", """
12V: J1.1 U1.2 U1.3 C1.1
PGND: J1.2 J2.2 U1.1 C1.2 C2.2 R4.1
AGND: U1.4 R2.2 R4.2
SW: U1.7 L1.1
5V: L1.2 C2.1 R1.1 U1.6 J2.1 R3.1
FB: R1.2 R2.1 U1.5
PG: U1.8 R3.2 J2.3
""")).drawing
    assert _as_shown(d) == {}


@pytest.mark.parametrize(("dx", "kinds"), [
    (2, {"name_on_glyph"}), (5, set())])
def test_two_ground_names_in_one_another_are_counted(dx, kinds):
    d = _placed("R1 | 10k\nR2 | 10k", "AGND: R1.1\nPGND: R2.1\nB: R1.2 R2.2",
                R1=(60, 60, 0), R2=(80, 60, 0))
    for net, x in (("AGND", 20), ("PGND", 20 + dx)):
        d.powers.append((net, (x * STEP, 20 * STEP), 0))
    assert {k for k in _collisions(d) if k != "glyph_on_glyph"} == kinds


def test_names_that_read_as_one_word_are_counted():
    d = _placed("R1 | 10k\nR2 | 10k", "AGND: R1.1\nPGND: R2.1\nB: R1.2 R2.2",
                R1=(60, 60, 0), R2=(80, 60, 0))
    room = drawn_width("AGND") / 2 + drawn_width("PGND") / 2
    for net, x in (("AGND", 0), ("PGND", room + 0.2)):
        d.powers.append((net, (20 + x, 20), 0))
    assert "name_on_glyph" in _collisions(d)


def test_a_name_or_a_value_on_the_number_of_a_pin_is_counted_and_moved():
    d = _placed("R1 | 10k\nJ1 | A | x3", "AGND: R1.1 J1.1\nB: R1.2 J1.2", R1=(60, 60, 0),
                J1=(20, 20, 0))
    number = d.number_boxes("J1")[1]
    at = ((number[0] + number[2]) / 2, (number[1] + number[3]) / 2 - 3.6)
    d.powers.append(("AGND", at, 0))
    assert ("name AGND", "number at J1") in metrics(d)["text_on_number"]
    d.powers.clear()
    d.text["J1"] = ((at[0], number[1] + 0.8, "center"), (at[0], number[1] - 30, "center"))
    assert _collisions(d)
    captions(d, _NoBoxes)
    assert _collisions(d) == {}


def test_a_ground_at_the_side_of_a_chip_keeps_off_the_next_row():
    """Four rows are enough for the symbol, but the name under it reaches the next pin."""
    d = draw(_chip("""
VIN: J1.1 U1.1 C1.1 C2.1 C3.1
GND_MOTOR: J1.2 U1.7 C1.2
GND: J1.3 U1.3 C2.2 C3.2 R1.2
A: J1.5 U1.2
5V: J1.4 U1.8 R1.1
""".strip(), **{**ROW, "O": (7, "power_in", 10.16, 2.54, 180),
                "P": (8, "power_in", 10.16, -2.54, 180)})).drawing
    assert d.is_ground("GND_MOTOR")
    assert _as_shown(d) == {}


def test_a_name_starts_past_a_long_pin_number():
    """``DSW2`` is wider than its pin, and the name on the wire once began in it."""
    d = draw(_chip("""
VIN: J1.1 U1.1 C1.1 C2.1 C3.1
GND: J1.2 U1.3 C1.2 C2.2 C3.2 R1.2
A: J1.5 U1.2 R1.1
CARD_DETECT: U1.DSW2
""".strip(), **{**ROW, "O": ("DSW2", "passive", 10.16, 0, 180)})).drawing
    assert _as_shown(d) == {}


@pytest.mark.parametrize(("text", "width"), [
    # what KiCad's own plot of the text measures at 1.27 mm, less the space round it
    ("WWWW", 5.8), ("MMMM", 5.8), ("V+", 2.66), ("GND_HOST", 9.9), ("10k", 3.4)])
def test_the_drawn_width_of_a_text(text, width):
    assert drawn_width(text) == pytest.approx(width, abs=0.45)
    assert drawn_width(text) >= len(text) * CHAR_W


def test_a_caption_keeps_off_the_name_of_a_bus():
    d = _placed("R1 | 10k", "A: R1.1\nB: R1.2", R1=(40, 40, 0))
    d.bus(["D0", "D1", "D2"], (20.32, 20.32), (20.32, 40.64))
    (_name, box), = d.bus_labels()
    d.text["R1"] = ((box[0] + 1, (box[1] + box[3]) / 2, "left"), (90, 90, "left"))
    assert "text_on_text" in _collisions(d)
    captions(d, _NoBoxes)
    assert _collisions(d) == {}


def test_a_name_never_starts_where_another_wire_crosses():
    """KiCad joins a label to every wire under its point, so ``D+`` once joined two nets."""
    d = _placed("R1 | 10k\nR2 | 10k", "D+: R1.1\nB: R1.2 R2.1\nC: R2.2", R1=(90, 60, 0),
                R2=(100, 60, 0))
    y = 20 * STEP
    d.wire("D+", (30 * STEP, y), (50 * STEP, y))
    for k in range(21):
        if k not in (3, 4):
            d.wire("B", ((30 + k) * STEP, 15 * STEP), ((30 + k) * STEP, 25 * STEP))
    at, _side = longest_run(d, Scene(d), "D+", "D+")
    assert at[0] in {33 * STEP, 34 * STEP}
    d.wire("B", (33 * STEP, 15 * STEP), (33 * STEP, 25 * STEP))
    d.wire("C", (34 * STEP, 15 * STEP), (34 * STEP, 25 * STEP))
    assert longest_run(d, Scene(d), "D+", "D+") is None


def test_the_value_of_a_header_rises_clear_of_the_number_beside_it():
    d = _placed("J1 | A_LONG_HEADER_VALUE | Connector_Generic:Conn_02x05_Odd_Even",
                "A: J1.1\nB: J1.2", J1=(40, 40, 0))
    x0, y0, x1, y1 = d.body("J1")
    d.text["J1"] = ((x0, y0 - 3.05, "left"), (x0, y0 - 1.0, "left"))
    for y in (y1 + 1.9, y1 + 3.8):  # nothing fits under it
        d.wire("A", (x0 - 40, y), (x1 + 40, y))
    assert set(_collisions(d)) == {"text_on_number"}
    captions(d, _NoBoxes)
    assert _collisions(d) == {}


def test_a_long_ground_name_stands_beside_the_body_of_its_chip():
    """The body goes on below the pin, and half of the name once lay over its edge."""
    d = draw(_chip("""
VIN: J1.1 U1.1 C1.1 C2.1 C3.1
GND_ANALOG_1: J1.2 U1.7 C1.2 C2.2 C3.2 R1.2
A: J1.5 U1.2
B: U1.6 R1.1
""".strip(), **{**ROW, "O": (7, "power_in", 10.16, 2.54, 180)})).drawing
    assert d.is_ground("GND_ANALOG_1")
    assert metrics(d)["counts"].get("glyph_on_body", 0) == 0


# --- the texts a symbol draws itself --------------------------------------------


def _signed(said, x, y, turn=0, more="") -> dict:
    """R1 on A and B beside a chip whose symbol writes ``said`` at a place of its own, Y up."""
    pins = [("1", "A", "passive", -10.16, 0, 0)]
    text = f'(text "{said}" (at {x} {y} {turn}) (effects (font (size 1.27 1.27)){more}))'
    block = _own("KNOB", pins).replace("(rectangle ", f"{text} (rectangle ", 1)
    return _spec([_part("U1", "my:KNOB"), _part("R1", "Device:R")], {"my:KNOB": block},
                 A="U1.1 R1.1", B="R1.2")


def _knob(spec, rot=0, mirror=None) -> Drawing:
    d = Drawing(spec, kinds={"U1": "ic", "R1": "resistor"})
    d.place("U1", (40 * STEP, 40 * STEP), rot, mirror)
    d.place("R1", (100 * STEP, 40 * STEP), 90)
    return d


def test_a_wire_through_a_text_of_the_symbol_itself_counts():
    d = _knob(_signed("RotaryEncoder\\n", 0, -10.16))      # under the body, like its reference
    low = 48 * STEP
    assert "wire_on_text" not in metrics(d)["counts"]
    d.wire("B", (20 * STEP, low), (60 * STEP, low))
    assert metrics(d)["wire_on_text"] == [("RotaryEncoder of U1", "B")]
    d.labels = [("B", (39 * STEP, low), "right")]
    assert ("RotaryEncoder of U1", "label B") in metrics(d)["text_on_text"]
    scene = Scene(d)
    assert not scene.free("B", (20 * STEP, low), (60 * STEP, low))


def test_a_text_inside_the_body_or_a_hidden_one_is_no_obstacle():
    for spec in (_signed("KNOB", 0, 0), _signed("KNOB", 0, -10.16, 0, " (hide yes)")):
        assert symbol_texts(_knob(spec), "U1") == []


@pytest.mark.skipif(not KICAD_CLI, reason="KiCad is not installed")
@pytest.mark.parametrize("mirror", [None, "x", "y"])
@pytest.mark.parametrize("rot", [0, 90, 180, 270])
def test_the_text_of_a_symbol_is_where_kicad_draws_it(rot, mirror, tmp_path):
    for i, (turn, more) in enumerate([(0, ""), (900, ""), (0, " (justify left bottom)"),
                                      (900, " (justify right top)")]):
        d = _knob(_signed("XHEHX\\nHEH\\n", 12.7, 11.43, turn, more), rot, mirror)
        ((said, box),) = symbol_texts(d, "U1")
        assert said == "XHEHX HEH"
        sheet = tmp_path / f"s{i}.kicad_sch"
        sheet.write_text(sheet_text(d))
        subprocess.run([KICAD_CLI, "sch", "export", "svg", "-o", str(tmp_path), str(sheet)],
                       check=True, capture_output=True)
        points = [tuple(map(float, p)) for line in re.findall(
            r"<desc>X?HEHX?</desc>(.*?)</g>", sheet.with_suffix(".svg").read_text(), re.DOTALL)
            for p in re.findall(r"[ML]([\d.]+)[ ,]([\d.]+)", line)]
        drawn = [f(p[k] for p in points) for f in (min, max) for k in (0, 1)]
        assert all(abs(a - b) < 0.6 for a, b in zip(box, drawn, strict=True)), (turn, more)
