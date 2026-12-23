"""#366: the texts of a rule-drawn sheet: none lies on anything, and the author's names are there.

Every circuit is written here for one fault. A part that a caption collides at is put down by
hand where the collision needs it; the drawn sheets go through :func:`draw`.
"""
from __future__ import annotations

import pytest
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.part_identity.rails import is_negative_supply
from silkrein.schematic.authoring.rule_layout import draw, hold, layout, net_names, sheet_text
from silkrein.schematic.authoring.rule_layout.captions import FAULTS, captions, crowded
from silkrein.schematic.authoring.rule_layout.connectivity import netcheck, pieces
from silkrein.schematic.authoring.rule_layout.counts import metrics
from silkrein.schematic.authoring.rule_layout.grid import CHAR_W
from silkrein.schematic.authoring.rule_layout.net_names import name_wire, unnamed
from silkrein.schematic.authoring.rule_layout.paint import tidy
from silkrein.schematic.authoring.rule_layout.reading import Reading
from silkrein.schematic.authoring.rule_layout.search import OutOfTime
from silkrein.schematic.authoring.rule_layout.sheet import Drawing

from tests._circuits_366 import written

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
    tries, faults = [], iter((1, 1))  # asked twice for each drawing

    def one(*args):
        tries.append((args[5], args[-1]))  # the room for wires, and the chips with their own
        return real(*args)

    real = layout._draw
    monkeypatch.setattr(layout, "_draw", one)
    monkeypatch.setattr(layout, "text_faults", lambda _f: next(faults, 0))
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
    """The deadline of every try of a sheet whose texts never come right; ``second`` is raised
    in the second try."""
    tries, real = [], layout._draw

    def one(*args):
        tries.append(args[3])
        if len(tries) == 2 and second:
            raise second
        return real(*args)

    monkeypatch.setattr(layout, "_draw", one)
    monkeypatch.setattr(layout, "text_faults", lambda _f: 1)
    return tries


def test_the_clock_does_not_stop_the_tries_after_a_right_drawing(monkeypatch):
    """The sheet is not lost, and a slow machine draws the same one as a fast machine."""
    tries = _recorded(monkeypatch)
    assert draw(_divider(), max_seconds=600).drawing is not None
    assert tries[0] is not None
    assert tries[1:] == [None]
    monkeypatch.undo()
    real = layout._draw

    def late(*args):
        monkeypatch.setattr("silkrein.schematic.authoring.rule_layout.search.time.monotonic",
                            lambda: float("inf"))
        return real(*args)

    monkeypatch.setattr(layout, "_draw", late)  # nothing right yet: the clock counts
    with pytest.raises(OutOfTime):
        layout.lay_out(Reading(_divider()), _divider(), deadline=1.0)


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
