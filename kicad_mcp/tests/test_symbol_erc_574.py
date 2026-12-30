"""Generated symbols under KiCad's own ERC (#574).

Correct circuits must be clean, and a fault must be reported: with every signal
pin passive or bidirectional ERC passed a board whose op-amp outputs were tied
together. The netlists are drawn as symbols with a label on each pin; one full
circuit goes through build_project.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from silkrein.core import sexpr
from silkrein.parts.extraction.symbol_build import build_symbol_from_extraction
from silkrein.parts.symbols.library_text import extract_symbol_blocks

from kicad_mcp.authoring import build_project
from kicad_mcp.cli import KiCadCli
from tests._stock_extraction import STOCK_SYMBOLS
from tests.test_adopted_symbol_types_574 import adopted
from tests.test_symbol_pads_574 import BUCK, part

pytestmark = pytest.mark.skipif(
    shutil.which("kicad-cli") is None or not STOCK_SYMBOLS.is_dir(),
    reason="needs kicad-cli and KiCad's symbol libraries",
)

# Findings about this test's bare drawing, not about the circuit.
_DRAWING = {
    "lib_symbol_issues",
    "lib_symbol_mismatch",
    "footprint_link_issues",
    "isolated_pin_label",
    "missing_unit",
}


def generated(extraction, tmp_path: Path) -> tuple[str, str]:
    """``(lib id, symbol block)`` as a schematic's lib_symbols holds it."""
    res = build_symbol_from_extraction(extraction, tmp_path / f"{extraction.part_number}.kicad_sym")
    assert res.ok, res.error
    ((name, block),) = extract_symbol_blocks(res.path.read_text(encoding="utf-8")).items()
    return f"gen:{name}", block.replace(f'(symbol "{name}"', f'(symbol "gen:{name}"', 1)


def stock(library: str, name: str) -> tuple[str, str]:
    text = (STOCK_SYMBOLS / f"{library}.kicad_sym").read_text(encoding="utf-8")
    block = extract_symbol_blocks(text)[name]
    return f"{library}:{name}", block.replace(f'(symbol "{name}"', f'(symbol "{library}:{name}"', 1)


def _unit_pins(block: str) -> dict[int, list[tuple[str, float, float]]]:
    """Unit -> (number, x, y); unit 0's pins belong to every unit, so to the first."""
    units: dict[int, list] = {}
    for body in (n for n in sexpr.loads(block) if sexpr.tag_of(n) == "symbol"):
        unit = int(str(body[1]).rsplit("_", 2)[1])
        for pin in sexpr.find_all(body, "pin"):
            at, number = sexpr.first(pin, "at"), sexpr.first(pin, "number")
            units.setdefault(unit or 1, []).append((str(number[1]), float(at[1]), float(at[2])))
    return units


def erc(
    tmp_path: Path,
    chips: dict[str, tuple[str, str]],
    nets: dict[str, str],
    flags: tuple[str, ...] = ("VCC", "GND"),
) -> list[tuple[str, str, str]]:
    """``(severity, type, pins)`` for ``chips`` (ref -> lib id, block) wired as
    ``nets`` says (name -> ``"U1.3 R1.1"``); ``flags`` are the driven rails."""
    chips = chips | {f"#FLG{i}": stock("power", "PWR_FLAG") for i in range(len(flags))}
    net_of = {node: net for net, nodes in nets.items() for node in nodes.split()}
    net_of |= {f"#FLG{i}.1": net for i, net in enumerate(flags)}
    root, items, x = "11111111-1111-4111-8111-111111111111", [], 50.8
    for ref, (lib_id, block) in chips.items():
        for unit, pins in sorted(_unit_pins(block).items()):
            items.append(
                f'(symbol (lib_id "{lib_id}") (at {x} 101.6 0) (unit {unit}) (in_bom yes)'
                f' (on_board yes) (property "Reference" "{ref}" (at {x} 101.6 0))'
                f' (property "Value" "v" (at {x} 101.6 0))'
                f' (instances (project "t" (path "/{root}" (reference "{ref}") (unit {unit})))))'
            )
            for number, px, py in pins:
                at = f"(at {round(x + px, 4)} {round(101.6 - py, 4)}"
                net = net_of.get(f"{ref}.{number}")
                items.append(
                    f'(label "{net}" {at} 0) (effects (font (size 1.27 1.27))))'
                    if net
                    else f"(no_connect {at}))"
                )
            x += 101.6
    libs = " ".join(dict(chips.values()).values())
    sch = tmp_path / "t.kicad_sch"
    sch.write_text(
        f'(kicad_sch (version 20250114) (generator "t") (uuid "{root}") (paper "A0")\n'
        f"(lib_symbols {libs})\n" + "\n".join(items) + '\n(sheet_instances (path "/" (page "1"))))',
        encoding="utf-8",
    )
    (tmp_path / "t.kicad_pro").write_text('{"meta": {"filename": "t.kicad_pro", "version": 3}}')
    out = tmp_path / "erc.json"
    subprocess.run(
        ["kicad-cli", "sch", "erc", "--format", "json", "--severity-all", "-o", str(out), str(sch)],
        check=True,
        capture_output=True,
    )
    return [
        (v["severity"], v["type"], " | ".join(i["description"] for i in v["items"]))
        for sheet in json.loads(out.read_text())["sheets"]
        for v in sheet["violations"]
        if v["type"] not in _DRAWING
    ]


def passives(*refs: str) -> dict[str, tuple[str, str]]:
    return {ref: stock("Device", ref[0]) for ref in refs}


def pins_in(found: list[tuple[str, str, str]], kind: str) -> list[list[str]]:
    return [re.findall(r"Pin (\w+)", text) for _, k, text in found if k == kind]


OPAMP = [
    ("OUTA", "analog_io"),
    ("INA-", "analog_io"),
    ("INA+", "analog_io"),
    ("GND", "ground"),
    ("INB+", "analog_io"),
    ("INB-", "analog_io"),
    ("OUTB", "analog_io"),
    ("VCC", "power_in"),
]
SUPPLY = {"VCC": "U1.8 C1.1 R3.1", "GND": "U1.4 C1.2"}


def test_two_opamp_stages(tmp_path: Path):
    chips = {
        "U1": generated(part(OPAMP, name="LM358"), tmp_path),
        **passives("C1", "R1", "R2", "R3"),
    }
    good = {
        **SUPPLY,
        "SIG": "R3.2 U1.3 U1.5",
        "BUF": "U1.1 U1.2 R1.1",
        "MID": "R1.2 U1.6 R2.1",
        "OUT": "U1.7 R2.2",
    }
    assert erc(tmp_path, chips, good) == []
    tied = {**good, "BUF": "U1.1 U1.2 R1.1 U1.7 R2.2", "OUT": ""}
    assert pins_in(erc(tmp_path, chips, tied), "pin_to_pin") == [["1", "7"]]


def test_a_missing_supply_and_a_floating_input_are_reported(tmp_path: Path):
    chips = {"U1": generated(part(OPAMP, name="LM358"), tmp_path), **passives("C1", "R3")}
    found = erc(
        tmp_path,
        chips,
        {**SUPPLY, "FLOAT": "U1.3 U1.5", "A": "U1.1 U1.2", "B": "U1.6 U1.7"},
        flags=("GND",),
    )
    assert pins_in(found, "power_pin_not_driven") == [["8"]]
    assert len(pins_in(found, "pin_not_driven")) == 1


@pytest.mark.parametrize("name, clean", [("LM393", True), ("TLV3502", False)])
def test_wired_or_is_right_only_for_outputs_that_pull_down(name: str, clean: bool, tmp_path: Path):
    chips = {"U1": generated(part(OPAMP, name=name), tmp_path), **passives("C1", "R1", "R2", "R3")}
    found = erc(
        tmp_path,
        chips,
        {
            "VCC": "U1.8 C1.1 R1.1 R2.1 R3.1",
            "GND": "U1.4 C1.2",
            "SIG": "R3.2 U1.3 U1.6",
            "REF": "R2.2 U1.2 U1.5",
            "OUT": "U1.1 U1.7 R1.2",
        },
    )
    assert (found == []) is clean


def test_two_gates_tied_together(tmp_path: Path):
    pins = [
        *((f"{i}{x}", "digital_io") for i in range(1, 3) for x in "ABY"),
        ("GND", "ground"),
        ("VCC", "power_in"),
    ]
    chips = {"U1": generated(part(pins, name="GATES"), tmp_path), **passives("C1", "R3")}
    nets = {**SUPPLY, "GND": "U1.7 C1.2", "IN": "R3.2 U1.1 U1.2 U1.4"}
    found = erc(tmp_path, chips, {**nets, "Y": "U1.3 U1.6", "OPEN": "U1.5"})
    assert pins_in(found, "pin_to_pin") == [["3", "6"]]
    assert pins_in(found, "pin_not_driven") == [["5"]]


LDO = [
    ("OUT", "power_out"),
    ("OUT", "power_out"),
    ("FB", "analog_io"),
    ("GND", "ground"),
    ("PG", "digital_io"),
    ("SS", "analog_io"),
    ("EN", "enable"),
    ("IN", "power_in"),
]


def test_a_regulator_a_reset_chip_and_a_clock(tmp_path: Path):
    """Paralleled OUT pins are one driver, a supervisor's RESET drives, and the
    regulator's output is what supplies the rest: no flag on that rail."""
    chips = {
        "U1": generated(part(LDO, ep={"net_hint": "GND"}, name="LDO1"), tmp_path),
        "U2": generated(
            part([("RESET", "reset"), ("GND", "ground"), ("VDD", "power_in")], name="SUP1"),
            tmp_path,
        ),
        "U3": generated(
            part(
                [
                    ("VDD", "power_in"),
                    ("VSS", "ground"),
                    ("NRST", "reset"),
                    ("CLKIN", "clock"),
                    *((f"PA{i}", "digital_io") for i in range(4)),
                    ("RSVD", "digital_io"),
                ],
                name="MCU1",
            ),
            tmp_path,
        ),
        "U4": generated(
            part([("OUT", "clock"), ("GND", "ground"), ("VDD", "power_in")], name="OSC1"), tmp_path
        ),
        **passives("C1", "C2", "C3", "R1", "R2", "R3"),
    }
    nets = {
        "VCC": "U1.8 U1.7 C1.1",
        "GND": "U1.4 U1.9 U2.2 U3.2 U3.9 U4.2 C1.2 C2.2 C3.2 R2.2",
        "V3V3": "U1.1 U1.2 C2.1 R1.1 R3.1 U2.3 U3.1 U4.3",
        "FB": "U1.3 R1.2 R2.1",
        "SS": "U1.6 C3.1",
        "PG": "U1.5 R3.2 U3.5",
        "NRST": "U2.1 U3.3",
        "CK": "U4.1 U3.4",
    }
    assert erc(tmp_path, chips, nets) == []


def test_two_rails_tied_together(tmp_path: Path):
    pins = [("VIN", "power_in"), ("GND", "ground"), ("VOUT1", "power_out"), ("VOUT2", "power_out")]
    chips = {"U1": generated(part(pins, name="DUAL"), tmp_path), **passives("C1")}
    found = erc(tmp_path, chips, {"VCC": "U1.1", "GND": "U1.2 C1.2", "V": "U1.3 U1.4 C1.1"})
    assert pins_in(found, "pin_to_pin") == [["3", "4"]]


def test_a_buck_through_build_project(tmp_path: Path):
    """ERC-clean, and the feedback pin is on the right edge, where the schematic
    writer's divider motif can use it."""
    lib_id, block = generated(part(BUCK, ep={"net_hint": "GND"}, name="BUCK1"), tmp_path)
    values = {
        "R1": "10k",
        "R2": "3.3k",
        "R4": "332k",
        "R5": "68k",
        "R3": "50k",
        "C1": "10uF",
        "C2": "100nF",
        "C3": "15nF",
        "C4": "1nF",
        "C6": "47uF",
        "L1": "6.8uH",
    }
    nets = {
        "VIN": "J1.1 U1.2 C1.1 R4.1",
        "GND": "J1.2 U1.7 U1.9 C1.2 C3.2 C4.2 C6.2 R2.2 R5.2",
        "SW": "U1.8 C2.2 L1.1",
        "BOOT": "U1.1 C2.1",
        "VOUT": "L1.2 C6.1 R1.1 J1.3",
        "FB": "U1.5 R1.2 R2.1",
        "COMP": "U1.6 R3.1",
        "COMP_RC": "R3.2 C4.1",
        "SS": "U1.4 C3.1",
        "EN": "U1.3 R4.2 R5.1",
    }
    spec = {
        "parts": [
            {
                "ref": "U1",
                "value": "BUCK1",
                "footprint": "Package_SO:TI_SO-PowerPAD-8",
                "symbol": lib_id,
            },
            {
                "ref": "J1",
                "value": "IO",
                "footprint": "PinHeader_1x4",
                "symbol": "Connector_Generic:Conn_01x04",
            },
            *({"ref": r, "value": v, "footprint": "0603"} for r, v in values.items()),
        ],
        "nets": [
            {"name": n, "nodes": [x.split(".") for x in nodes.split()]} for n, nodes in nets.items()
        ],
    }
    out = build_project(
        spec,
        tmp_path / "p",
        project_name="p",
        extra_lib_symbols={lib_id: block},
        place_board=False,
        generate_pours=False,
        sch_gd_levers={"fb_divider": True},
    )
    assert "fb_divider" in [m["template"] for m in out["layer2"]["engaged"]]
    assert out["netlist_partition"]["ok"]
    report = KiCadCli().erc(Path(out["files"]["sch"]), tmp_path / "erc.json").report
    assert report is not None
    assert [
        v for s in report["sheets"] for v in s["violations"] if v["type"] != "isolated_pin_label"
    ] == []


def _adopted(library: str, name: str, tmp_path: Path) -> tuple[str, str]:
    """KiCad's symbol, its types lost and settled again by name."""
    text = adopted(library, name, tmp_path).read_text(encoding="utf-8")
    ((_, block),) = extract_symbol_blocks(text).items()
    return f"ad:{name}", block.replace(f'(symbol "{name}"', f'(symbol "ad:{name}"', 1)


BUFFER = [
    ("A1", "digital_in"),
    ("Y1", "digital_out"),
    ("A2", "digital_in"),
    ("Y2", "digital_out"),
    ("GND", "ground"),
    ("VCC", "power_in"),
]
REGULATOR = [("VOUT", "power_out"), ("GND", "ground"), ("VIN", "power_in")]
CP2102N = {
    "VCC": "U1.7 U1.8 C1.1",
    "GND": "U1.2 U1.25 C1.2 C2.2",
    "V33": "U1.6 U1.5 C2.1 R1.1",
    "RST": "U1.9 R1.2",
}


@pytest.mark.parametrize(
    "library, name, neighbour, nets",
    [
        ("Interface_USB", "CP2102N-Axx-xQFN24", None, CP2102N),
        (
            "Driver_Motor",
            "DRV8871DDA",
            BUFFER,
            {
                "VCC": "U1.5 U2.6 R1.1",
                "GND": "U1.1 U1.7 U1.9 U2.5 R2.2",
                "I": "U2.1 U2.3 R1.2",
                "IN1": "U2.2 U1.3",
                "IN2": "U2.4 U1.2",
                "LIM": "U1.4 R2.1",
                "M1": "U1.6 C1.1",
                "M2": "U1.8 C1.2",
            },
        ),
        (
            "Battery_Management",
            "MCP73831-2-OT",
            REGULATOR,
            {
                "VCC": "U1.4 C1.1 R1.1",
                "GND": "U1.2 C1.2 R2.2 C2.2 U2.2",
                "BAT": "U1.3 C2.1 U2.3",
                "PROG": "U1.5 R2.1",
                "STAT": "U1.1 R1.2",
            },
        ),
    ],
)
def test_a_correct_circuit_of_an_adopted_part_has_no_new_error(
    library, name, neighbour, nets, tmp_path: Path
):
    """VREGIN and OUT1 were made regulator outputs, IN1 and a charger's VBAT supply
    inputs: each an ERC error on a circuit that is clean with KiCad's own symbol."""
    v33 = "V33" in nets         # VDD is a supply input in KiCad's symbol
    chips = passives("C1", "C2", "R1", "R2")
    if neighbour:
        chips["U2"] = generated(part(neighbour, name="N1"), tmp_path)
    for symbol in (stock(library, name), _adopted(library, name, tmp_path)):
        found = erc(tmp_path, {"U1": symbol, **chips}, nets, ("VCC", "GND", *("V33",) * v33))
        # What VBAT feeds has no known driver: that pin stays "unspecified".
        errors = [f for f in found if f[0] == "error"]
        assert [f for f in errors if f[1] != "power_pin_not_driven" or "U1" in f[2]] == []


def test_an_adopted_part_nobody_powers_is_reported(tmp_path: Path):
    chips = {
        "U1": _adopted("Interface_USB", "CP2102N-Axx-xQFN24", tmp_path),
        **passives("C1", "C2", "R1", "R2"),
    }
    found = erc(tmp_path, chips, CP2102N, flags=("GND",))
    assert ["7"] in pins_in(found, "power_pin_not_driven")


MUXES = {
    # 74HC4051 with NXP's names: Y0 to Y7 were outputs, so the signal that Y2 passes on
    # to Z was a conflict of two drivers.
    "HC4051": ([*(f"Y{i}" for i in range(8)), "Z"], ["S0", "S1", "S2", "E"]),
    # CD4051 / MC14051: X2 was a crystal's driven end.
    "CD4051": ([*(f"X{i}" for i in range(8)), "X"], ["A", "B", "C", "INH"]),
    "TI4051": ([*(f"CH {i} IN/OUT" for i in range(8)), "COM OUT/IN"], ["A", "B", "C", "INH"]),
}


@pytest.mark.parametrize("chip", MUXES)
def test_a_multiplexers_channels_are_no_drivers(chip: str, tmp_path: Path):
    contacts, selects = MUXES[chip]
    mux = [
        *((name, "analog_io") for name in contacts),
        *((name, "digital_in") for name in selects),
        ("VEE", "power_in"),
        ("GND", "ground"),
        ("VCC", "power_in"),
    ]
    chips = {
        "U1": generated(part(mux, name=chip), tmp_path),
        "U2": generated(part(BUFFER, name="BUF"), tmp_path),
        **passives("R1"),
    }
    nets = {
        "VCC": "U1.16 U2.6 R1.1",
        "GND": "U1.14 U1.15 U1.10 U1.11 U1.12 U1.13 U2.5",
        "SIG": "U2.1 R1.2",
        "CH2": "U2.2 U1.3",
        "COMMON": "U1.9 U2.3",
    }
    assert erc(tmp_path, chips, nets) == []


def test_a_bilateral_switch_drives_neither_side(tmp_path: Path):
    """CD4066 with a pin called IN1 and one called OUT1: OUT1 may be the driven side."""
    switch = [
        *((f"{end}{i}", "analog_io") for i in range(1, 5) for end in ("IN", "OUT")),
        *((f"CONTROL{i}", "digital_in") for i in range(1, 5)),
        ("VSS", "ground"),
        ("VDD", "power_in"),
    ]
    chips = {
        "U1": generated(part(switch, name="CD4066"), tmp_path),
        "U2": generated(part(BUFFER, name="BUF"), tmp_path),
        **passives("R1"),
    }
    nets = {
        "VCC": "U1.14 U2.6 R1.1 U1.9 U1.10 U1.11 U1.12",
        "GND": "U1.13 U2.5",
        "SIG": "U2.1 R1.2",
        "FROM": "U2.2 U1.2",
        "TO": "U1.1 U2.3",
    }
    assert erc(tmp_path, chips, nets) == []
