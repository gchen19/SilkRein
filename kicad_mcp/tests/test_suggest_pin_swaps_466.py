"""#466 — ``suggest_pin_swaps``: MCU pin swaps scored on the placed board.

Most tests hand the tool a hand-written netlist, a pin-function JSON and a
board whose pads stand where the test puts them, so each geometry is readable
from the test. The last ones go through kicad-cli on a committed sheet.

The base circuit: U1's pins on the line y = 0, J1's on y = 10.
``SPI1_SCK`` runs from pin 1 (x = 0) to x = 4 and ``SPI1_MOSI`` from pin 2
(x = 2) to x = 1, so the two cross; pin 3 (x = 4) is free.
"""
from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path

import pytest
from silkroute.authoring.authoring import pin_swaps as PS
from silkroute.firmware.firmware import pin_map as PM
from silkroute.layout.authoring.pcb.net_swap_score import NetSwapScore
from silkroute.layout.authoring.pcb.placement_board import read_placed_board
from silkroute.layout.authoring.pcb.placement_check import _ratsnest

STM = Path(__file__).parent / "datasets" / "pin_map_2585" / "stm32f103_usart_i2c.kicad_sch"
needs_cli = pytest.mark.skipif(
    shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")

SCK_MOSI = {"SPI1_SCK": ["U1.1", "J1.2"], "SPI1_MOSI": ["U1.2", "J1.1"]}
PADS = {"U1.1": (0, 0), "U1.2": (2, 0), "U1.3": (4, 0), "J1.1": (1, 10), "J1.2": (4, 10)}
PINS = {"1": ("PA5", ["SPI1_SCK"]), "2": ("PA7", ["SPI1_MOSI"]), "3": ("PB3", ["SPI1_SCK"])}


def _write_board(path: Path, pads: dict, nets: dict) -> None:
    """A minimal placed board: one footprint per ref, pads at world ``(x, y)``."""
    number = {net: i for i, net in enumerate(nets, start=1)}
    net_of = {node: net for net, nodes in nets.items() for node in nodes}
    out = ['(kicad_pcb (version 20241229) (generator "test")',
           '(layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user))',
           '(net 0 "")', *(f'(net {i} "{n}")' for n, i in number.items())]
    for ref in sorted({n.split(".")[0] for n in pads}):
        mine = {n.split(".")[1]: at for n, at in pads.items() if n.split(".")[0] == ref}
        x0, y0 = next(iter(mine.values()))
        out.append(f'(footprint "t:{ref}" (layer "F.Cu") (at {x0} {y0}) '
                   f'(property "Reference" "{ref}" (at 0 0) (layer "F.SilkS"))')
        for num, (x, y) in mine.items():
            net = net_of.get(f"{ref}.{num}")
            tail = f' (net {number[net]} "{net}")' if net else ""
            out.append(f'(pad "{num}" smd rect (at {x - x0} {y - y0}) (size 0.3 0.3) '
                       f'(layers "F.Cu"){tail})')
        out.append(")")
    path.write_text("\n".join([*out, ")"]) + "\n", encoding="utf-8")


def _netlist(pins: dict, nets: dict, part: str) -> dict:
    refs = sorted({n.split(".")[0] for nodes in nets.values() for n in nodes} | {"U1"})
    comps, libparts = {}, {}
    for ref in refs:
        lib, name = ("MCU_Test", part) if ref == "U1" else ("Connector_Generic", f"Conn_{ref}")
        comps[ref] = {"value": name, "lib": lib, "part": name, "description": "", "keywords": ""}
        libparts[(lib, name)] = (
            [{"num": n, "name": p[0], "type": "bidirectional"} for n, p in pins.items()]
            if ref == "U1" else
            [{"num": str(i), "name": f"Pin_{i}", "type": "passive"} for i in range(1, 9)])
    return {"components": comps, "libparts": libparts, "nets": {
        net: [{"ref": n.split(".")[0], "pin": n.split(".")[1], "pinfunction": "",
               "pintype": "bidirectional"} for n in nodes] for net, nodes in nets.items()}}


@pytest.fixture
def suggest(tmp_path, monkeypatch):
    """Run the tool on ``pins`` / ``nets`` / ``pads``; ``board_nets`` when the
    board is to disagree with the schematic."""
    def run(pins=PINS, nets=SCK_MOSI, pads=PADS, part="STM32G030F6Px", *,
            board_nets=None, table=None, **kw):
        sch = tmp_path / "brd.kicad_sch"
        sch.write_text("(kicad_sch (version 20250114) (lib_symbols))\n", encoding="utf-8")
        _write_board(tmp_path / "brd.kicad_pcb", pads, board_nets or nets)
        monkeypatch.setattr(PS, "load_netlist", lambda _s, cli=None: _netlist(pins, nets, part))
        if "nRF" not in part:
            data = tmp_path / "pins.json"
            data.write_text(json.dumps({
                "format": "kicad_mcp.pin_functions/1", "part": part, **(table or {}),
                "pins": [{"number": n, "name": name, "functions": fns}
                         for n, (name, fns) in pins.items()]}), encoding="utf-8")
            kw["pin_data"] = {"U1": str(data)}
        return PS.suggest_pin_swaps(sch, **kw)
    return run


def _kinds(row: dict) -> set[str]:
    return {c["kind"] for c in row["conflicts"]}


# --------------------------------------------------------------------------
# the issue's fixtures: one gain, only-conflicting, nothing
# --------------------------------------------------------------------------

def test_one_swap_removes_the_crossing_and_names_the_spec_edit(suggest):
    res = suggest()
    assert res["verdict"] == "suggestions" and res["objective"]["crossings"] == 1
    (s,) = res["suggestions"]
    assert s["kind"] == "move" and s["conflicts"] == []
    assert s["spec_edit"] == [{"net": "SPI1_SCK", "remove_node": ["U1", "1"],
                               "add_node": ["U1", "3"]}]
    assert s["gain"] == {"crossings_removed": 1, "hpwl_saved_mm": 4.0,
                         "crossings": [1, 0], "hpwl_mm": [25.0, 21.0]}
    assert s["nets"][0]["function"] == {"before": "SPI1_SCK", "after": "SPI1_SCK"}
    assert res["conflicted"] == []


def test_the_gain_is_what_the_edited_board_measures(suggest, tmp_path):
    """Apply the edit to the netlist and score again: the promised numbers,
    and nothing left to suggest."""
    (s,) = suggest()["suggestions"]
    (edit,) = s["spec_edit"]
    nets = {n: [".".join(edit["add_node"]) if x == ".".join(edit["remove_node"]) else x
                for x in nodes] if n == edit["net"] else nodes
            for n, nodes in SCK_MOSI.items()}
    res = suggest(nets=nets)
    assert res["objective"]["crossings"] == s["gain"]["crossings"][1]
    assert res["objective"]["hpwl_mm"] == s["gain"]["hpwl_mm"][1]
    assert res["verdict"] == "none"
    # one crossing count in the repo: check_placement's
    board = read_placed_board(tmp_path / "brd.kicad_pcb")
    assert _ratsnest(board)["crossings"] == NetSwapScore(board).crossings == 0


def test_a_used_target_is_a_conflict_with_both_reasons(suggest):
    """Pin 3 carries an LED whose name says no function: nothing verifies it
    on pin 1, so the only alternative is reported, not suggested."""
    res = suggest(nets={**SCK_MOSI, "LED1": ["U1.3", "J1.3"]},
                  pads={**PADS, "J1.3": (-1, 10)})
    assert res["verdict"] == "none" and res["suggestions"] == []
    (c,) = res["conflicted"]
    assert c["kind"] == "exchange" and c["gain"]["crossings"] == [3, 0]
    assert _kinds(c) == {"pin_in_use", "function_unavailable"}
    assert "already carries LED1" in c["conflicts"][0]["detail"]
    assert [n["net"] for n in res["not_considered"]] == ["LED1"]


@pytest.mark.parametrize(("pin", "kind", "says"), [
    (("PB3/PB4", ["SPI1_SCK (PB3)", "SPI1_MISO (PB4)"]), "shared_pad", "not PB4"),
    (("PA14", ["SYS_SWCLK", "SPI1_SCK"]), "special_pin", "SWCLK"),
    (("PC14", ["RCC_OSC32_IN", "SPI1_SCK"]), "special_pin", "OSC32_IN"),
])
def test_a_shared_or_special_target_is_a_conflict(suggest, pin, kind, says):
    res = suggest(pins={**PINS, "3": pin})
    assert res["suggestions"] == []
    (c,) = res["conflicted"]
    assert _kinds(c) == {kind} and says in c["conflicts"][0]["detail"]


def test_one_die_pad_on_two_package_pins_is_a_shared_pad(suggest):
    """STM32G031K8Tx bonds PA9 to pin 19 and pin 22; pin 2 here shares PB3."""
    res = suggest(pins={**PINS, "2": ("PA7/PB3", ["SPI1_MOSI (PA7)", "SPI1_SCK (PB3)"])})
    moved = [c for c in res["conflicted"] if c["spec_edit"][0]["add_node"] == ["U1", "3"]]
    assert _kinds(moved[0]) == {"shared_pad"} and "pin 2" in moved[0]["conflicts"][0]["detail"]


def test_nothing_is_suggested_when_the_free_pin_lacks_the_function(suggest):
    """The move would remove the crossing; pin 3 has SPI2's clock, not SPI1's."""
    res = suggest(pins={**PINS, "3": ("PB3", ["SPI2_SCK", "TIM1_CH2"])})
    assert res["verdict"] == "none"
    assert res["suggestions"] == res["conflicted"] == []
    assert res["counts"]["compared"] == 0


def test_nothing_is_suggested_when_no_swap_gains(suggest):
    """Pin 3 carries the function, but stands farther away."""
    res = suggest(pads={**PADS, "U1.1": (4, 0), "U1.3": (4.5, 0)})
    assert res["verdict"] == "none"
    assert res["counts"]["compared"] == 1 and res["counts"]["with_gain"] == 0


# --------------------------------------------------------------------------
# what counts as verified
# --------------------------------------------------------------------------

def test_an_exchange_needs_both_nets_verified(suggest):
    """nRF routes serial signals to any GPIO, so the two nets trade pins."""
    pins = {"1": ("P0.06", []), "2": ("P0.07", [])}
    nets = {"SPI0_SCK": ["U1.1", "J1.2"], "SPI0_MOSI": ["U1.2", "J1.1"]}
    pads = {k: v for k, v in PADS.items() if k != "U1.3"}
    (s,) = suggest(pins, nets, pads, "nRF52832-QFxx")["suggestions"]
    assert s["kind"] == "exchange" and s["gain"]["crossings"] == [1, 0]
    assert s["spec_edit"] == [
        {"net": "SPI0_SCK", "remove_node": ["U1", "1"], "add_node": ["U1", "2"]},
        {"net": "SPI0_MOSI", "remove_node": ["U1", "2"], "add_node": ["U1", "1"]}]


def test_an_nrf_advisory_on_the_target_is_a_conflict(suggest):
    pins = {"1": ("P0.06", []), "2": ("P0.07", ["AIN1"]), "3": ("NFC1/P0.09", [])}
    nets = {"SPI0_SCK": ["U1.1", "J1.2"], "ADC_AIN1": ["U1.2", "J1.1"]}
    res = suggest(pins, nets, PADS, "nRF52832-QFxx")
    assert not any(e["add_node"] == ["U1", "3"] for s in res["suggestions"]
                   for e in s["spec_edit"])
    nfc = [c for c in res["conflicted"] if c["spec_edit"][0]["add_node"] == ["U1", "3"]]
    assert _kinds(nfc[0]) == {"nfc_pin_as_gpio"}


@pytest.mark.parametrize(("third", "suggested"), [
    (["USART1_TX", "I2C1_SCL"], 1),       # everything pin 1 could be using
    (["USART1_RX"], 0),                   # the other direction only
    (["USART2_TX"], 0),                   # another instance
])
def test_a_uart_to_a_plain_header_keeps_its_function(suggest, third, suggested):
    """Whose TX a net on a header is, check_pinmux cannot say. A pin with the
    same function is right whichever it is."""
    pins = {"1": ("PA9", ["USART1_TX"]), "2": ("PA10", ["USART1_RX"]), "3": ("PB6", third)}
    nets = {"USART1_TX": ["U1.1", "J1.2"], "USART1_RX": ["U1.2", "J1.1"]}
    res = suggest(pins, nets)
    assert len(res["suggestions"]) == suggested


def test_two_pwm_outputs_do_not_land_on_one_timer_channel(suggest):
    """TIM1_CH1N is the complement of TIM1_CH1, not another output."""
    pins = {"1": ("PA0", ["TIM2_CH1"]), "2": ("PA8", ["TIM1_CH1"]), "3": ("PA7", ["TIM1_CH1N"])}
    nets = {"FAN_PWM": ["U1.1", "J1.2"], "LED_PWM": ["U1.2", "J1.1"]}
    res = suggest(pins, nets)
    to_3 = [c for c in res["conflicted"] if c["spec_edit"][0]["add_node"] == ["U1", "3"]]
    assert "signal_conflict" in _kinds(to_3[0])
    pins["3"] = ("PA6", ["TIM3_CH1"])
    (s,) = [s for s in suggest(pins, nets)["suggestions"] if s["kind"] == "move"
            and s["nets"][0]["net"] == "FAN_PWM"]
    assert s["nets"][0]["function"] == {"before": "TIM2_CH1", "after": "TIM3_CH1"}


def test_an_unreviewed_extraction_is_unchecked_never_a_source(suggest):
    res = suggest(table={"kind": "datasheet_extraction"})
    assert res["verdict"] == "unchecked" and res["suggestions"] == []
    assert "not trusted" in res["unchecked"][0]["reason"]


# --------------------------------------------------------------------------
# the board has to be the placed board of this schematic
# --------------------------------------------------------------------------

def test_a_board_that_disagrees_with_the_schematic_is_not_scored(suggest):
    res = suggest(board_nets={"SPI1_SCK": ["U1.1", "J1.1"], "SPI1_MOSI": ["U1.2", "J1.2"]})
    assert res["suggestions"] == [] and res["counts"]["compared"] == 0
    assert all("disagree" in n["reason"] for n in res["not_considered"])


def test_an_unplaced_board_is_refused(suggest):
    with pytest.raises(PM.PinMapError, match="J1, U1 sit on one point"):
        suggest(pads={**PADS, "J1.1": (0, 0)})


def test_a_missing_board_is_named(tmp_path):
    sch = tmp_path / "x.kicad_sch"
    sch.write_text("(kicad_sch)", encoding="utf-8")
    with pytest.raises(FileNotFoundError, match=r"x\.kicad_pcb"):
        PS.suggest_pin_swaps(sch)


# --------------------------------------------------------------------------
# through kicad-cli and the registered tool
# --------------------------------------------------------------------------

@needs_cli
def test_the_tool_on_a_real_sheet_is_read_only_and_holds_an_f1_remap(tmp_path):
    """STM32F103: SPI1_SCK is alone on its peripheral and may move to PB3;
    USART1_TX may not leave USART1_RX behind on the unremapped pins."""
    from silkroute.server.server import mcp
    sch = tmp_path / STM.name
    shutil.copy(STM, sch)
    netlist = PM.load_netlist(sch)
    nets = {name: [f"{n['ref']}.{n['pin']}" for n in nodes]
            for name, nodes in netlist["nets"].items()}
    where, at = {}, {"15": (40, 0), "39": (0, 0), "30": (60, 0), "42": (20, 0)}
    for i, node in enumerate(sorted(n for nodes in nets.values() for n in nodes)):
        ref, num = node.split(".")
        where[node] = at.get(num, (100 + i, 0)) if ref == "U1" else (100 + i, 50 + len(ref))
    where.update({"J1.1": (0, 10), "U2.20": (20.5, 10)})
    pcb = sch.with_suffix(".kicad_pcb")
    _write_board(pcb, where, nets)
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    out = asyncio.run(mcp.call_tool("suggest_pin_swaps", {"project_path": str(sch)}))
    res = json.loads(out[0][0].text if isinstance(out, tuple) else out[0].text)
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == before
    assert res["data_source"]["U1"]["kind"] == "kicad_symbol_alternates"
    moves = {(s["nets"][0]["net"], s["nets"][0]["to"]): s
             for s in res["suggestions"] + res["conflicted"]}
    sck = moves["SPI1_SCK", "39 PB3"]
    assert sck["conflicts"] == [] and "JTAG" in sck["notes"][0]
    assert not any("USART1" in n["net"] for s in res["suggestions"] for n in s["nets"])
    assert any("f1_remap" in _kinds(s) for s in res["conflicted"])
