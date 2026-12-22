"""Reading a symbol file's pins, and typing a downloaded one's (#574)."""

from __future__ import annotations

from pathlib import Path

import pytest
from silkroute.parts.symbols import read_symbol_pins, settle_adopted_symbol_types
from silkroute.parts.symbols.symbol_pins import expand_pin_number


def _pin(number: str, name: str, etype: str = "unspecified") -> str:
    return (
        f"(pin {etype} line (at 0 0 0) (length 2.54)\n"
        f'  (name "{name}" (effects (font (size 1.27 1.27))))\n'
        f'  (number "{number}" (effects (font (size 1.27 1.27)))))'
    )


def _library(tmp_path: Path, *symbols: str) -> Path:
    path = tmp_path / "lib.kicad_sym"
    path.write_text(
        "(kicad_symbol_lib (version 20241209) (generator t)\n" + "\n".join(symbols) + "\n)\n",
        encoding="utf-8",
    )
    return path


def _symbol(name: str, *units: str) -> str:
    bodies = "\n".join(f'(symbol "{name}_{i}_1"\n{body})' for i, body in enumerate(units, 1))
    return f'(symbol "{name}"\n(property "Value" "a (pin input line fake" (at 0 0 0))\n{bodies})'


def test_pins_of_all_units_with_stacks_expanded(tmp_path: Path):
    path = _library(
        tmp_path,
        _symbol(
            "X",
            _pin("1", "A", "input"),
            _pin("[2,4-6]", "GND", "power_in") + _pin("EP", "~{RST}", "output"),
        ),
    )
    assert read_symbol_pins(path) == [
        ("1", "A", "input"),
        ("2", "GND", "power_in"),
        ("4", "GND", "power_in"),
        ("5", "GND", "power_in"),
        ("6", "GND", "power_in"),
        ("EP", "~{RST}", "output"),
    ]


@pytest.mark.parametrize(
    "number, expected",
    [
        ("7", ["7"]),
        ("[1,6,10]", ["1", "6", "10"]),
        ("[A1-A3, B2]", ["A1", "A2", "A3", "B2"]),
        ("[]", ["[]"]),
        ("[5-2]", ["5-2"]),
    ],
)
def test_stacked_numbers(number: str, expected: list[str]):
    assert expand_pin_number(number) == expected


def test_a_derived_symbol_has_its_parents_pins(tmp_path: Path):
    child = '(symbol "Y" (extends "X") (property "Value" "Y" (at 0 0 0)))'
    path = _library(tmp_path, _symbol("X", _pin("1", "A", "input")), child)
    assert read_symbol_pins(path) == [("1", "A", "input")]


def test_which_symbol_must_be_plain(tmp_path: Path):
    path = _library(tmp_path, _symbol("X", _pin("1", "A")), _symbol("Z", _pin("2", "B")))
    with pytest.raises(ValueError, match="name one"):
        read_symbol_pins(path)
    assert [p.number for p in read_symbol_pins(path, "Z")] == ["2"]
    with pytest.raises(ValueError, match="no symbol 'Q'"):
        read_symbol_pins(path, "Q")
    broken = tmp_path / "broken.kicad_sym"
    broken.write_text("(kicad_symbol_lib (symbol", encoding="utf-8")
    with pytest.raises(ValueError):
        read_symbol_pins(broken)


def test_only_settled_unspecified_pins_are_typed(tmp_path: Path):
    path = _library(
        tmp_path,
        _symbol(
            "X",
            "\n".join(
                [
                    _pin("1", "VCC"),
                    _pin("2", "GND"),
                    _pin("3", "OUT1"),
                    _pin("4", "NC"),
                    _pin("5", "GND", "input"),
                    _pin("6", "+VOUT"),
                    _pin("7", "+VOUT"),
                    _pin("8", "FAULT"),
                ]
            ),
        ),
    )
    before = path.read_text(encoding="utf-8")
    report = settle_adopted_symbol_types(path)
    assert {k: report[k] for k in ("typed", "inferred", "unspecified")} == {
        "typed": 1,
        "inferred": 5,
        "unspecified": 2,
    }
    assert report["changes"][0] == {
        "number": "1",
        "name": "VCC",
        "from": "unspecified",
        "to": "power_in",
    }
    assert [t for _, _, t in read_symbol_pins(path)] == [
        "power_in",
        "power_in",
        "unspecified",
        "no_connect",
        "input",
        "power_out",
        "passive",
        "unspecified",
    ]
    # nothing but the type words moved, and a second run has nothing to do
    after = path.read_text(encoding="utf-8")
    for word in ("power_in", "no_connect", "power_out", "passive"):
        after = after.replace(f"(pin {word} ", "(pin unspecified ")
    assert after == before
    again = settle_adopted_symbol_types(path)
    assert again["inferred"] == 0 and again["changes"] == []


def test_a_file_that_is_no_library_is_refused_unchanged(tmp_path: Path):
    path = tmp_path / "x.kicad_sym"
    path.write_text('(kicad_symbol_lib (symbol "X" ', encoding="utf-8")
    before = path.read_bytes()
    with pytest.raises(ValueError):
        settle_adopted_symbol_types(path)
    assert path.read_bytes() == before
