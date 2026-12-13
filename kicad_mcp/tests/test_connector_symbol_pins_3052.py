"""SR-3052 — a generated connector's symbol has exactly its footprint's pads.

``generate_connector`` counted the numbered ``(pad `` lines and drew pins
``1..N``. The two USB-C receptacles' pads are ``A1..B12`` and ``SH``, so no pin
matched a pad (and each of the 4 or 6 ``SH`` legs was counted as a pin).
"""
from __future__ import annotations

import shutil
import warnings
from pathlib import Path

import pytest

from kicad_mcp import sexpr
from kicad_mcp.authoring import build_project, symbol_lib
from kicad_mcp.connectors import (
    generate_connector,
    supported_families,
    usb_c_16p_pin_signals,
    usb_c_24p_pin_signals,
)
from kicad_mcp.footprints.parse import parse_kicad_mod

needs_cli = pytest.mark.skipif(
    shutil.which("kicad-cli") is None, reason="kicad-cli not installed")

# Every supported family; the 2-row and tab-less variants change the pad set.
CASES: list[tuple[str, int, dict]] = [
    ("PIN_HEADER", 5, {}),
    ("PIN_HEADER", 5, {"rows": 2}),
    ("PIN_HEADER_SMT", 5, {}),
    ("PIN_HEADER_SMT", 5, {"rows": 2}),
    *[(f"JST_{s}", 4, {"include_mount_tabs": tabs})
      for s in ("PH", "SH", "GH", "ZH", "XH") for tabs in (True, False)],
    ("SCREW_TERMINAL", 3, {}),
    ("FFC", 10, {"pitch_mm": 0.5}),
    ("FPC", 12, {"pitch_mm": 1.0}),
    ("USB_C_16P", 16, {}),
    ("USB_C_24P", 24, {}),
]
USB_C = {"USB_C_16P": (16, usb_c_16p_pin_signals, "USB_C_Receptacle_USB2.0_16P"),
         "USB_C_24P": (24, usb_c_24p_pin_signals, "USB_C_Receptacle")}


def _generate(family: str, pincount: int, out: Path, **kw):
    res = generate_connector(family, pincount, out_dir=out, run_kicad_drc=False, **kw)
    assert res.ok, res.error
    return res


def _pins(block: list) -> list[tuple[str, str]]:
    """``[(number, name)]`` of a symbol, in file order."""
    return [(str(sexpr.first(pin, "number")[1]), str(sexpr.first(pin, "name")[1]))
            for pin in sexpr.find_all(block, "pin")]


def test_every_family_has_a_case():
    assert {family for family, _n, _kw in CASES} == set(supported_families())


@pytest.mark.parametrize(("family", "pincount", "kw"), CASES, ids=str)
def test_symbol_pins_are_the_numbered_pads(family, pincount, kw, tmp_path):
    res = _generate(family, pincount, tmp_path, **kw)
    pads = {p.number for p in parse_kicad_mod(res.kicad_mod_path).pads if p.number}
    numbers = [n for n, _name in _pins(sexpr.load(res.kicad_sym_path))]
    assert len(numbers) >= pincount
    assert set(numbers) == pads
    assert len(numbers) == len(set(numbers)), "one pin per pad number"


@pytest.mark.parametrize("family", sorted(USB_C))
def test_usb_c_pins_are_named_by_the_generators_table(family, tmp_path):
    pincount, signals, _stock = USB_C[family]
    assert len(signals()) == pincount
    pins = _pins(sexpr.load(_generate(family, pincount, tmp_path).kicad_sym_path))
    # The table has no signal for the shell; that pin keeps its pad's number.
    assert dict(pins) == {**signals(), "SH": "SH"}


def _stock_spelling(name: str) -> str:
    """``Dp1`` -> ``D+``; ``SSTXn2`` -> ``TX2-``; the shell -> ``SHIELD``."""
    if name == "SH":
        return "SHIELD"
    if name.startswith("SS"):
        return f"{name[2:4]}{name[5]}{'+' if name[4] == 'p' else '-'}"
    return {"Dp": "D+", "Dn": "D-"}.get(name[:2], name)


@pytest.mark.parametrize("family", sorted(USB_C))
def test_usb_c_pins_agree_with_the_stock_symbol(family, tmp_path):
    """Same numbers, and the same signal on each under stock's spelling."""
    pincount, _signals, stock = USB_C[family]
    try:
        block = symbol_lib.extract_symbol_block(f"Connector:{stock}")
    except symbol_lib.SymbolNotFound:
        pytest.skip("KiCad Connector symbols not installed")
    pins = _pins(sexpr.load(_generate(family, pincount, tmp_path).kicad_sym_path))
    assert ({n: _stock_spelling(name) for n, name in pins}
            == dict(_pins(sexpr.loads(block))))


@needs_cli
@pytest.mark.parametrize("family", sorted(USB_C))
def test_usb_c_pair_builds_with_every_pad_on_its_net(family, tmp_path, monkeypatch):
    """Symbol and footprint loaded from the generated library, as a user does."""
    pincount, signals, _stock = USB_C[family]
    res = _generate(family, pincount, tmp_path / "lib")
    monkeypatch.setenv("KICAD_SYMBOL_DIR", str(tmp_path / "lib"))
    monkeypatch.setenv("KICAD_FOOTPRINT_DIR", str(tmp_path / "lib"))
    lib_id = f"{res.symbol_name}:{res.symbol_name}"
    want = {**signals(), "SH": "SHIELD"}
    by_net: dict[str, list[list[str]]] = {}
    for pad, net in want.items():
        by_net.setdefault(net, []).append(["J1", pad])
    by_net["CC1"].append(["R1", "1"])
    by_net["CC2"].append(["R2", "1"])
    by_net["GND"] += [["R1", "2"], ["R2", "2"]]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        built = build_project(
            {"parts": [{"ref": "J1", "value": "USB-C", "symbol": lib_id,
                        "footprint": lib_id},
                       {"ref": "R1", "value": "5.1k", "footprint": "0603"},
                       {"ref": "R2", "value": "5.1k", "footprint": "0603"}],
             "nets": [{"name": n, "nodes": nodes} for n, nodes in by_net.items()]},
            tmp_path / "p", project_name="usbc", lever_budget_seconds=0)
    part = built["netlist_partition"]
    assert part["checked"] and part["ok"] and part["names_checked"]
    assert (part["pins_without_pad"], part["pads_without_pin"]) == (0, 0)

    board = sexpr.load(next((tmp_path / "p").rglob("usbc.kicad_pcb")))
    j1 = next(f for f in sexpr.find_all(board, "footprint")
              if any([str(x) for x in prop[1:3]] == ["Reference", "J1"]
                     for prop in sexpr.find_all(f, "property")))
    on_board = {(str(p[1]), str(sexpr.first(p, "net")[-1]))
                for p in sexpr.find_all(j1, "pad") if str(p[1])}
    assert on_board == set(want.items())
