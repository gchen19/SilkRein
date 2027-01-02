"""#1367 — a UART net that ends on a bus transceiver is not crossed: the transceiver's ``RXD``
is its output to the MCU. The right circuit passes ``check_pinmux`` and is exported, the
exchanged one is not; a UART device, a bridge, a modem, an MCU and a connector stay as they were.

Hand-built netlists, then a few boards through KiCad.
"""
from __future__ import annotations

from pathlib import Path

import pytest
from silkrein.core.authoring.sch.transceiver_pins import Transceiver, read_transceiver
from silkrein.firmware.firmware import esp32_matrix, rp2040_functions
from silkrein.firmware.firmware import pinmux as MUX
from silkrein.firmware.firmware.pin_groups import group_pins
from silkrein.parts.firmware import pin_functions as PF

from kicad_mcp.firmware import pin_map as PM
from kicad_mcp.firmware import zephyr as Z

from ._flat_boards_465 import io, netlist, part
from .test_wiring_checks_868 import STOCK, _graph, _review, check_bus_lines, needs_kicad

#: far part -> (library, its RXD type, its TXD type, its other pins)
FAR = {
    "lin": ("Interface_CAN_LIN", "open_collector", "input", ["LIN bidirectional"]),
    "lbus": ("Interface_CAN_LIN", "output", "input", ["LBUS bidirectional"]),
    "can": ("Interface_CAN_LIN", "tri_state", "input", ["CANH passive", "CANL passive"]),
    # the stock MCP251863T draws its TXD as an output
    "can_txd_drawn_out": ("Interface_CAN_LIN", "output", "output", ["CANH passive"]),
    "rs485": ("Interface_UART", "output", "input",
              ["A bidirectional", "B bidirectional", "DE input", "~{RE} input"]),
    "rs485_auto_direction": ("mine", "output", "input", ["A bidirectional", "B bidirectional"]),
    "infrared": ("mine", "output", "input", ["IRED_CATHODE passive"]),
    "typed_at_txd_only": ("mine", "passive", "input", ["LIN passive"]),
    "rs485_typed_at_rxd_only": ("mine", "output", "passive", ["A passive", "B passive"]),
    # a pin beside the data pins says nothing of them
    "rs485_rx_en": ("mine", "output", "input",
                    ["A bidirectional", "B bidirectional", "RX_EN input", "LED_TX output"]),
    "can_dash": ("mine", "output", "input", ["CAN-H bidirectional", "CAN-L bidirectional"]),
    "lin_bus": ("mine", "output", "input", ["LIN_BUS bidirectional"]),
    # --- not transceivers, or not settled
    "bridge": ("Interface_USB", "input", "output", ["D+ bidirectional", "D- bidirectional"]),
    "module": ("RF_Module", "bidirectional", "bidirectional", ["ANT passive"]),
    "modem_host_side": ("RF_GSM", "output", "input", ["RTS input", "CTS output"]),
    "device_with_can": ("mine", "input", "output", ["CANH bidirectional", "CANL bidirectional"]),
    "device_can_tx_en": ("mine", "input", "output", ["CANH passive", "TX_EN input"]),
    "device_ab_tx_en": ("mine", "input", "output", ["A input", "B input", "TX_EN input"]),
    "device_ab_rx_led": ("mine", "input", "output", ["A input", "B input", "RX_LED output"]),
    "device_ab_txd_out": ("mine", "bidirectional", "output", ["A input", "B input"]),
    "device_ab_txd_out_en": ("mine", "passive", "output", ["A input", "B input", "EN_TX input"]),
    "audio_module": ("mine", "bidirectional", "bidirectional", ["LIN input", "RIN input"]),
    "mcu_with_can": ("MCU_NXP_LPC", "bidirectional", "bidirectional", ["CANH passive"]),
    "untyped_lin": ("mine", "passive", "passive", ["LIN passive"]),
    # as a symbol adopted from a parts shop: no type on any signal pin
    "untyped_rs485": ("mine", "unspecified", "unspecified", ["A unspecified", "B unspecified"]),
    "untyped_ab_tx_en": ("mine", "bidirectional", "bidirectional",
                         ["A input", "B input", "TX_EN input"]),
    "untyped_ab_leds": ("mine", "unspecified", "unspecified",
                        ["A input", "B input", "RX_LED output", "LED_RX output", "EN_TX input"]),
    "untyped_can_tx_en": ("mine", "passive", "passive", ["CANH passive", "TX_EN input"]),
    "can_two_inputs": ("mine", "input", "input", ["CANH bidirectional", "CANL bidirectional"]),
    "rs485_two_inputs": ("mine", "input", "input", ["A passive", "B passive", "DE input"]),
    "lin_txd_sends": ("mine", "passive", "output", ["LIN passive"]),
}
TRANSCEIVERS = [*FAR][:[*FAR].index("bridge")]
CROSSED_PARTS = [*FAR][len(TRANSCEIVERS):[*FAR].index("untyped_lin")]
UNSETTLED = [*FAR][len(TRANSCEIVERS) + len(CROSSED_PARTS):]
MCUS = {
    "stm32": ("STM32F103C8T6", "MCU_ST_STM32F1", ("31", "PA10"), ("30", "PA9")),
    "rp2040": ("RP2040", "MCU_RaspberryPi", ("3", "GPIO1"), ("2", "GPIO0")),
    "esp32": ("ESP32-WROOM-32E-N8", "RF_Module", ("26", "IO4"), ("29", "IO5")),
    "nrf": ("nRF52832-QFAA", "MCU_Nordic", ("8", "P0.06"), ("9", "P0.07")),
}
FIXED = ("stm32", "rp2040")


def _table(name: str, mcu: dict) -> PF.PinFunctionTable:
    if name == "stm32":
        return PF.PinFunctionTable("symbol_alternates", "test", "test", [
            {"number": "31", "name": "PA10", "functions": ["USART1_RX", "TIM1_CH3"]},
            {"number": "30", "name": "PA9", "functions": ["USART1_TX", "TIM1_CH2"]}])
    return {"rp2040": rp2040_functions.builtin_table, "esp32": esp32_matrix.builtin_table,
            "nrf": PF.nordic_table}[name](mcu)


def _board(mcu: str, far: str, *, wired: str, nets: tuple[str, str] = ("UART0_RX", "UART0_TX"),
           series: bool = False, ref: str = "U2") -> tuple[dict, dict, PF.PinFunctionTable]:
    """The MCU's RX pin on ``nets[0]``, its TX pin on ``nets[1]``. ``wired="same"`` joins the far
    ``RXD`` to the MCU's RX, as a transceiver wants it, ``"crossed"`` to its TX, as a device."""
    value, lib, rx, tx = MCUS[mcu]
    far_lib, rxd, txd, others = FAR[far]
    nets = tuple(n.replace("UART0", "USART1") for n in nets) if mcu == "stm32" else nets
    ends = ["far_rx", "far_tx"] if series else [*nets]
    at_rxd, at_txd = ends if wired == "same" else ends[::-1]
    parts = [part("U1", value, lib, {rx[0]: io(rx[1], nets[0]), tx[0]: io(tx[1], nets[1])}),
             part(ref, "FAR", far_lib, {
                 "1": ("RXD", rxd, at_rxd), "4": ("TXD", txd, at_txd),
                 **{str(k): (*row.split(), None) for k, row in enumerate(others, 5)}})]
    if series:
        parts += [part(f"R{k}", "22", "Device", {"1": ("", "passive", net),
                                                 "2": ("", "passive", end)})
                  for k, (net, end) in enumerate(zip(nets, ends, strict=True), 1)]
    pm = PM.build_pin_map(netlist(parts), ref="U1")
    (entry,) = pm["mcus"]
    return entry, pm, _table(mcu, entry)


def _rows(board: tuple) -> dict[str, dict]:
    """``{"rx": row, "tx": row}`` of ``check_mcu``, by the MCU pin."""
    rx, tx = MUX.check_mcu(*board)["pins"]
    return {"rx": rx, "tx": tx} if rx["net"].endswith("RX") else {"rx": tx, "tx": rx}


def _code(board: tuple) -> dict[str, str]:
    entry, pm, table = board
    return {d["net"][-2:].lower(): d["signal"]
            for d in Z.zephyr_skeleton(entry, pm, "brd", table=table)["derived"]}


@pytest.mark.parametrize("series", [False, True], ids=["direct", "past_22R"])
@pytest.mark.parametrize("far", TRANSCEIVERS)
@pytest.mark.parametrize("mcu", MCUS)
def test_a_transceiver_wired_well_is_ok_and_exported(mcu, far, series):
    board = _board(mcu, far, wired="same", series=series)
    rows = _rows(board)
    assert {r["status"] for r in rows.values()} == {"ok"}, rows
    assert "its RXD is an output to the MCU" in rows["rx"]["basis"]
    assert "its TXD is an input from the MCU" in rows["tx"]["basis"]
    assert _code(board) == {"rx": "rx", "tx": "tx"}


@pytest.mark.parametrize("series", [False, True], ids=["direct", "past_22R"])
@pytest.mark.parametrize("far", TRANSCEIVERS)
@pytest.mark.parametrize("mcu", MCUS)
def test_an_exchanged_transceiver_is_refused_and_says_why(mcu, far, series):
    board = _board(mcu, far, wired="crossed", series=series)
    rows = _rows(board)
    status, where = ("violation", "detail") if mcu in FIXED else ("undetermined", "reason")
    for end, says in (("rx", "TXD is an input from the MCU"),
                      ("tx", "RXD is an output to the MCU")):
        assert rows[end]["status"] == status
        assert "U2 is a transceiver (" in rows[end][where] and says in rows[end][where]
        named = rows[end]["basis" if mcu in FIXED else "reason"]
        assert ("U2.4 is named TXD" if end == "rx" else "U2.1 is named RXD") in named
    assert _code(board) == {}
    grouped = [r for of in group_pins(*board, None)["groups"].values() for r in of]
    assert len(grouped) == 2 and all("is a transceiver" in str(r) for r in grouped)


@pytest.mark.parametrize("far", CROSSED_PARTS)
@pytest.mark.parametrize("mcu", MCUS)
def test_every_other_part_is_crossed_as_before(mcu, far):
    good, bad = (_board(mcu, far, wired=way) for way in ("crossed", "same"))
    assert {r["status"] for r in _rows(good).values()} == {"ok"}
    assert _code(good) == {"rx": "rx", "tx": "tx"} and _code(bad) == {}
    rows = _rows(bad).values()
    assert {r["status"] for r in rows} == {"violation" if mcu in FIXED else "undetermined"}
    assert not any("transceiver" in str(r) for r in (*rows, *_rows(good).values()))
    assert "transceiver" not in good[1]["parts"]["U2"]


def test_the_wording_for_a_device_did_not_move():
    rows = _rows(_board("rp2040", "bridge", wired="same"))
    assert rows["rx"]["detail"] == (
        "pin cannot carry UART0_TX; serial functions it has: I2C0_SCL, SPI0_CSn, UART0_RX")
    assert rows["rx"]["basis"] == (
        "net name 'UART0_RX'; direction from the far end (U2.1 is named RXD); the net name "
        "reads the other way from this side, and this pin cannot be both")


@pytest.mark.parametrize("wired", ["same", "crossed"])
@pytest.mark.parametrize("series", [False, True], ids=["direct", "past_22R"])
@pytest.mark.parametrize("far", UNSETTLED)
@pytest.mark.parametrize("mcu", MCUS)
def test_bus_pins_without_types_that_settle_it_leave_the_direction_open(mcu, far, series, wired):
    """Nothing says whether it is a transceiver or a UART device with a bus: neither way round
    is a violation, and neither is ok."""
    board = _board(mcu, far, wired=wired, series=series)
    rows = _rows(board).values()
    assert {r["status"] for r in rows} == {"undetermined"}
    # of the part, not of the pin: lin_txd_sends does say what its TXD is
    assert all("U2 has the bus pins of a transceiver (" in r["reason"] and "its symbol's pin "
               "types do not settle which way its RXD and TXD run" in r["reason"] for r in rows)
    assert _code(board) == {}
    assert MUX.check_mcu(*board)["warnings"] == []


@pytest.mark.parametrize("mcu", FIXED)
def test_a_net_named_from_the_bus_side_is_settled_by_the_pin(mcu):
    """``UART0_TX`` is what the transceiver sends: on its RXD and the MCU's RX that is right."""
    nets = ("UART0_TX", "UART0_RX")
    rows = MUX.check_mcu(*_board(mcu, "lin", wired="same", nets=nets))["pins"]
    assert {r["status"] for r in rows} == {"ok"}
    rows = MUX.check_mcu(*_board(mcu, "lin", wired="crossed", nets=nets))["pins"]
    assert {r["status"] for r in rows} == {"violation"}


@pytest.mark.parametrize("mcu", MCUS)
def test_a_net_named_after_the_bus_still_asks_for_nothing(mcu):
    for wired in ("same", "crossed"):
        rows = MUX.check_mcu(*_board(mcu, "lin", wired=wired, nets=("LIN_RX", "LIN_TX")))["pins"]
        assert {r["status"] for r in rows} == {"not_named"}


def test_a_connector_with_a_transceivers_pins_is_still_a_label():
    board = _board("rp2040", "lin", wired="same", ref="J2")
    assert "transceiver" not in board[1]["parts"]["J2"]
    assert all(r["status"] == "undetermined" and "connector label" in r["warning"]
               for r in _rows(board).values())
    past = _board("rp2040", "lin", wired="same", ref="J2", series=True)
    assert "transceivers" not in past[1]["series"]["R1"]


def test_a_transceiver_and_a_bridge_on_one_net():
    """Both drive the MCU's RX (a jumper picks one): they agree. RXD beside RXD does not."""
    def row(bridge_pin: tuple) -> dict:
        pm = PM.build_pin_map(netlist([
            part("U1", "RP2040", "MCU_RaspberryPi", {"3": io("GPIO1", "UART0_RX")}),
            part("U2", "TJA1021", "Interface_CAN_LIN", {
                "1": ("RXD", "output", "UART0_RX"), "6": ("LIN", "bidirectional", "LIN")}),
            part("U3", "CP2102N", "Interface_USB", {"9": (*bridge_pin, "UART0_RX")})]), ref="U1")
        (entry,) = pm["mcus"]
        return MUX.check_mcu(entry, pm, _table("rp2040", entry))["pins"][0]
    assert row(("TXD", "output"))["status"] == "ok"
    assert "peers disagree" in row(("RXD", "input"))["reason"]


def test_rts_and_cts_are_crossed_at_a_transceiver_too():
    from silkrein.firmware.firmware.uart_direction import read_direction
    parts = {"U2": {"lib_id": "x:y", "pins": {"1": "CTS"},
                    "transceiver": {"bus": "RS-485", "settled": True}}}
    assert read_direction("rts", ["U2.1"], parts)["signal"] == "rts"


@pytest.mark.parametrize(("pins", "found"), [
    ("RXD output, TXD input, CANH bidirectional", ("CAN", True)),
    ("TXD input, LIN bidirectional", ("LIN", True)),
    ("RXD1 output, TXD1 input, LIN1 passive, RXD2 output, TXD2 input, LIN2 passive",
     ("LIN", True)),
    ("RXD passive, TXD output, LIN passive", ("LIN", False)),
    ("RXD output, RXD2 input, TXD input, LIN passive", ("LIN", False)),
    ("RXD passive, TXD passive, A passive, B passive, DE passive", ("RS-485", False)),
    ("RXD passive, TXD passive, A passive, B passive", ("RS-485", False)),
    ("RXD unspecified, TXD input, A input, B input", ("RS-485", True)),
    ("RXD input, TXD input, LIN passive", ("LIN", False)),
    ("RXD input, TXD output, A input, B input", None),
    ("RXD input, TXD passive, CANH passive", None),
    ("RXD input, RX/CX input, A input, B input", None),     # a 4538's timing pin
    ("RXD output, TXD input, A passive, Y passive", None),
    ("RXD input, TXD output, CANH passive, CANL passive", None),
    ("RXD output, TXD input, CAN-L passive", ("CAN", True)),
    # TXD drawn as an output: a device beside A and B alone, no more than a doubt beside DE
    ("RXD passive, TXD output, A passive, B passive", None),
    ("RXD passive, TXD output, A passive, B passive, DE input", ("RS-485", False)),
    ("RXD output, TXD output, A passive, B passive", ("RS-485", True)),
    # a longer name counts where no pin is called RXD or TXD
    ("MCU_RXD output, MCU_TXD input, CANH passive", ("CAN", True)),
    ("PA10_RXD output, RXD_EN input, TX_LED output, LIN passive", ("LIN", True)),
    ("RXD_A output, TXD_A input, A passive, B passive, DE input", ("RS-485", True)),
    ("CAN_RXD output, CAN_TXD input, CANH passive", ("CAN", True)),
    ("HOST_RXD input, HOST_TXD output, CANH passive", None),
    ("MCU_RXD passive, MCU_TXD passive, TX_EN input, CANH passive", ("CAN", False)),
    # two ports, or a pin beside the data that the list does not know: no pin settles it alone
    ("HOST_RXD input, HOST_TXD output, RXD output, TXD input, CANH passive", ("CAN", False)),
    ("RXD1 bidirectional, TXD1 bidirectional, RXD2 output, TXD2 input, LIN passive",
     ("LIN", False)),
    ("HOST_RXD bidirectional, HOST_TXD bidirectional, TX_ENA input, A input, B input",
     ("RS-485", False)),
    ("HOST_RXD passive, HOST_TXD passive, RX_RDY output, CANH passive", ("CAN", False)),
    ("RXD passive, TXD output, TXD2 input, A passive, B passive", ("RS-485", False)),
    ("RXD bidirectional, MCU_TXD input, CANH passive", ("CAN", False)),
    ("MCU_RXD input, TXD input, CANH passive", ("CAN", False)),
    # a device with its types keeps them beside such a pin
    ("RXD input, TXD output, TX_ENA input, A input, B input", None),
    ("RXD input, TXD output, CAN_TXD input, CANH passive", None),
    # words that are no such pin
    ("INT_RXD output, INT_TXD input, LIN passive", ("LIN", True)),
    ("RXD output, TXD input, TX_DIS input, RX_ENABLE input, LIN passive", ("LIN", True)),
    # a module's own CAN port says nothing of its UART
    ("U_RXD passive, U_TXD passive, CAN_RXD output, CAN_TXD input, CANH passive", ("CAN", False)),
    ("UART_RXD passive, UART_TXD passive, CAN_TXD input, CANH passive", ("CAN", False)),
    ("RXD input, TXD output, CAN_RXD output, CAN_TXD input, CANH passive", None),
    ("RXD output, TXD input, LINBUS passive", ("LIN", True)),
    ("RXD output, TXD input, LIN_BUS passive, RIN passive", None),
    ("HIN input, LIN input, TX passive", None),
    ("R output, D input, CANH passive", None),          # no pin named RXD or TXD to read
    ("RXD output, TXD input, RTS input, CTS output", None),
    ("", None),
])
def test_read_transceiver(pins, found):
    rows = [tuple(p.split()) for p in pins.split(", ") if p]
    assert read_transceiver(rows) == (found and Transceiver(*found))


@pytest.mark.parametrize(("side", "rxd_sends"), [
    (["LIN bidirectional"], True), (["LIN input", "RIN input"], False), (["CANH passive"], True)])
def test_the_check_of_the_lines_uses_the_same_rule(side, rxd_sends):
    """``bus_lines`` against an ESP32's RXD0, pins drawn bidirectional."""
    far = [f"U7.{k} {row}" for k, row in enumerate(side, 10)]
    same = check_bus_lines(_graph({
        "A": ["U7.4 RXD bidirectional", "U6.24 RXD0 bidirectional"],
        "B": ["U7.1 TXD bidirectional", "U6.25 TXD0 bidirectional"],
        **{f"S{k}": [row] for k, row in enumerate(far)}}))
    assert (same["violations"] == []) is rxd_sends


@pytest.mark.parametrize("crossed", [False, True])
@pytest.mark.parametrize("control", [False, True])
def test_the_check_of_the_lines_does_not_guess_from_a_and_b_alone(control, crossed):
    """``A`` and ``B`` may be an encoder's inputs on a UART device. With ``DE`` they are not."""
    rxd, txd = ("B", "A") if crossed else ("A", "B")
    nets = {"A": ["U6.24 RXD0 bidirectional"], "B": ["U6.25 TXD0 bidirectional"],
            "SA": ["U7.10 A bidirectional"], "SB": ["U7.11 B bidirectional"],
            **({"DE": ["U7.12 DE input"]} if control else {})}
    nets[rxd].append("U7.4 RXD bidirectional")
    nets[txd].append("U7.1 TXD bidirectional")
    assert bool(check_bus_lines(_graph(nets))["violations"]) is (control and crossed)


@pytest.mark.parametrize("crossed", [False, True])
def test_the_check_of_the_lines_does_not_judge_one_port_by_another(crossed):
    """The module's second port listens at its TXD2. That says nothing of RXD and TXD."""
    rxd, txd = ("B", "A") if crossed else ("A", "B")
    nets = {"A": ["U6.24 RXD0 bidirectional"], "B": ["U6.25 TXD0 bidirectional"],
            "SA": ["U7.10 A input"], "SB": ["U7.11 B input"], "T2": ["U7.12 TXD2 input"]}
    nets[rxd].append("U7.4 RXD bidirectional")
    nets[txd].append("U7.1 TXD bidirectional")
    assert check_bus_lines(_graph(nets))["violations"] == []


# --- through KiCad ------------------------------------------------------------------

SYMBOLS = {
    "stm32": ("MCU_ST_STM32F1:STM32F103C8Tx", "STM32F103C8T6", "U1.31", "U1.30"),
    "esp32": ("RF_Module:ESP32-WROOM-32", "ESP32-WROOM-32", "U1.26", "U1.29"),
    "TJA1021": ("Interface_CAN_LIN:TJA1021xT", "U2.1", "U2.4", {"LINB": ["U2.6"]}),
    "ADM2483": ("Interface_UART:ADM2483xRW", "U2.3", "U2.6", {}),
}


def _sheet(tmp_path, mcu: str, far: str, *, crossed: bool, series: bool) -> str:
    symbol, value, rx, tx = SYMBOLS[mcu]
    far_symbol, rxd, txd, nets = SYMBOLS[far]
    at_rx, at_tx = (txd, rxd) if crossed else (rxd, txd)
    parts = [{"ref": "U1", "symbol": symbol, "value": value},
             {"ref": "U2", "symbol": far_symbol, "value": far}]
    if series:
        parts += [{"ref": r, "symbol": "Device:R", "value": "22"} for r in ("R1", "R2")]
        nets = {**nets, "UART_RX": [rx, "R1.1"], "UART_TX": [tx, "R2.1"],
                "N1": ["R1.2", at_rx], "N2": ["R2.2", at_tx]}
    else:
        nets = {**nets, "UART_RX": [rx, at_rx], "UART_TX": [tx, at_tx]}
    return str(_review("mk_sch").make({"parts": parts, "nets": nets}, tmp_path, "p",
                                      symdir=str(STOCK)))


@needs_kicad
@pytest.mark.parametrize(("mcu", "far", "series"), [
    ("stm32", "TJA1021", False), ("stm32", "ADM2483", True), ("esp32", "ADM2483", False),
    ("esp32", "TJA1021", True)])
def test_both_ways_round_through_the_tools(tmp_path, mcu, far, series):
    from silkrein.server import design_review as dr
    from silkrein.server.review_entry import _pinmux
    from silkrein.server.tools.firmware import check_pinmux, export_pin_map
    good, bad = (_sheet(tmp_path / str(x), mcu, far, crossed=x, series=series)
                 for x in (False, True))
    found = check_pinmux(good, allow_datasheet_extraction=False)
    assert (found["verdict"], found["bus_lines"]["not_assessed"]) == ("clean", [])
    found = check_pinmux(bad, allow_datasheet_extraction=False)
    assert found["verdict"] == ("violations" if mcu == "stm32" else "incomplete")
    written = {x: "".join(m["files"][f] for m in export_pin_map(x, format="zephyr")["mcus"]
                          for f in m["files"]) for x in (good, bad)}
    line = {"stm32": "pinctrl-0 = <&usart1_tx_pa9 &usart1_rx_pa10>;"}.get(mcu)
    if line:
        assert line in written[good] and line not in written[bad]
    assert "is a transceiver" in written[bad]
    assert "is a transceiver" in str(export_pin_map(bad, format="c_header")["header"])
    rows = {x: _pinmux(dr.Review(sch=Path(x), pcb=None)) for x in (good, bad)}
    assert rows[good]["findings"] == 0
    assert rows[bad]["findings"] == (2 if mcu == "stm32" else 0)
