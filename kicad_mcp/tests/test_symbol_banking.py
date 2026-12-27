"""Role-based pin banking (SR-87 session 1) — classification + banked layout.

Covers the data-driven rule table (``BANK_RULES``), the KLC-style banked
layout (power top / ground bottom / control+analog left / ports contiguous
with visible gaps / NC last), the ERC-load-bearing electrical types
(``power_in`` on supplies, ``no_connect`` on NC), the visible "other" bank
for rule misses, and determinism (input-order invariance).

The ERC round-trip gate (session 3) lives in test_symbol_erc_roundtrip.py.
"""
from __future__ import annotations

import json
import random
import shutil
import subprocess
from pathlib import Path

import pytest

from kicad_mcp.extraction import FootprintExtraction, Pad, Pin
from kicad_mcp.extraction.symbol_build import build_symbol_from_extraction
from kicad_mcp.symbols import (
    BANKED_LAYOUT_MIN_PINS, PinSpec, Symbol, classify_bank, classify_banks, default_properties,
    lay_out_banked, write_symbol_library,
)
from kicad_mcp.symbols.banking import _pin_pairs
from kicad_mcp.symbols.layout import PIN_SPACING

# NB: gate on shutil.which (cross-platform) not a spawned `which` — the latter
# is Unix-only and raises FileNotFoundError at collection time on Windows. This
# test invokes the bare `kicad-cli` name, so it needs the binary on PATH
# specifically (the product's find_kicad_cli fallback isn't consulted here).
need_kicad_cli = pytest.mark.skipif(
    shutil.which("kicad-cli") is None,
    reason="kicad-cli not on PATH",
)

_FIXTURES = Path(__file__).parent / "datasets" / "symbol_banking"


# --- fixture loading ---------------------------------------------------------


def load_fixture(name: str) -> tuple[FootprintExtraction, dict]:
    """Load a golden pinout fixture. Pads are synthesized 1:1 from pin
    numbers (the fixture's golden content is the pinout; pad geometry for
    the round-trip comes from the emitter's footprint catalog)."""
    data = json.loads((_FIXTURES / name).read_text())
    pins = [Pin(**p) for p in data["pins"]]
    ext = FootprintExtraction(
        part_number=data["part_number"],
        package_family=data["package_family"],
        pin_count=data["pin_count"],
        pads=[
            Pad(number=p.number, position_mm=[0.0, 0.0],
                size_mm=[0.5, 0.5], shape="rect")
            for p in pins
        ],
        pins=pins,
    )
    return ext, data


# --- classification rule table ------------------------------------------------


@pytest.mark.parametrize("name,function,bank,group", [
    ("VDD_2", "unclassified", "power", None),
    ("VCC", "unclassified", "power", None),
    ("VBAT", "power_in", "power", None),
    ("VIN", "unclassified", "power", None),
    ("AVDD", "unclassified", "power", None),
    ("VSS_1", "unclassified", "ground", None),
    ("GND", "unclassified", "ground", None),
    ("AGND", "unclassified", "ground", None),
    ("EP", "unclassified", "ground", None),
    ("EPAD", "unclassified", "ground", None),
    ("VEE", "unclassified", "ground", None),
    ("PA0", "digital_io", "port", "PA"),
    ("PB15", "unclassified", "port", "PB"),
    ("P1.3", "unclassified", "port", "P1"),
    ("PIO0_5", "unclassified", "port", "PIO0"),
    ("GPIO12", "unclassified", "port", "GPIO"),
    ("IO7", "unclassified", "port", "IO"),
    ("NRST", "unclassified", "control", None),
    ("RESET_N", "unclassified", "control", None),
    ("BOOT0", "unclassified", "control", None),
    ("SWDIO", "unclassified", "control", None),
    ("SWCLK", "unclassified", "control", None),
    ("TDI", "unclassified", "control", None),
    ("XTAL1", "unclassified", "control", None),
    ("OSC_IN", "clock", "control", None),
    ("EN", "unclassified", "control", None),
    ("VREF+", "unclassified", "analog", None),
    ("ADC_IN3", "unclassified", "analog", None),
    ("DAC1_OUT", "unclassified", "analog", None),
    ("AIN0", "analog_in", "analog", None),
    ("A3", "unclassified", "analog", None),
    ("NC", "unclassified", "nc", None),
    ("DNC", "unclassified", "nc", None),
    ("RESERVED", "unclassified", "nc", None),
    # No name rule -> extractor-function fallback.
    ("SCLK", "digital_in", "signal_in", None),
    ("DOUT", "digital_out", "signal_out", None),
    ("SDA", "digital_io", "signal_out", None),
    # No rule at all -> visible "other" bank.
    ("FROB", "unclassified", "other", None),
])
def test_bank_rule_table(name, function, bank, group):
    bp = classify_bank(PinSpec(number="1", name=name, function=function))
    assert bp.bank == bank, f"{name}: {bp.bank} != {bank}"
    assert bp.group == group


def test_multiplexed_name_first_segment_wins():
    """"PB3/JTDO" belongs with its port run, not the JTAG control bank."""
    bp = classify_bank(PinSpec(number="1", name="PB3/JTDO", function="digital_io"))
    assert bp.bank == "port" and bp.group == "PB" and bp.group_index == 3


def test_negation_decorations_normalized():
    for name in ("~{RST}", "/RESET", "nRST"):
        assert classify_bank(PinSpec("1", name, "unclassified")).bank == "control", name


@pytest.mark.parametrize("name,function,etype", [
    ("VDD", "unclassified", "power_in"),      # the repo-known ERC gotcha
    ("VSS", "unclassified", "power_in"),
    ("EP", "ground", "power_in"),
    ("VOUT", "power_out", "power_out"),       # extractor-declared out preserved
    ("NC", "unclassified", "no_connect"),
    ("PA0", "digital_io", "bidirectional"),
    ("PA1", "unclassified", "bidirectional"), # port default
    ("NRST", "unclassified", "input"),        # control default
    ("AIN0", "unclassified", "input"),        # named an input: a floating one is a fault (#574)
    ("FROB", "unclassified", "passive"),      # other default
])
def test_banked_electrical_types(name, function, etype):
    assert classify_bank(PinSpec("1", name, function)).electrical_type == etype


# --- banked layout -------------------------------------------------------------


def _mcu_pins() -> list[PinSpec]:
    ext, _ = load_fixture("mcu48_qfn.json")
    return [PinSpec(p.number, p.name, p.function) for p in ext.pins]


def test_power_top_ground_bottom():
    layout, _ = lay_out_banked(_mcu_pins())
    by_name = {p.name: p for p in layout.pins}
    for name in ("VDD_1", "VDD_2", "VDD_3", "VDDA", "VBAT"):
        assert by_name[name].side == "T", name
        assert by_name[name].electrical_type == "power_in"
    for name in ("VSS_1", "VSS_2", "VSS_3", "VSSA", "EP"):
        assert by_name[name].side == "B", name
        assert by_name[name].electrical_type == "power_in"


def test_control_bank_on_left():
    layout, _ = lay_out_banked(_mcu_pins())
    by_name = {p.name: p for p in layout.pins}
    for name in ("NRST", "BOOT0", "OSC_IN", "OSC_OUT"):
        assert by_name[name].side == "L", name


def test_port_groups_contiguous_and_ordered():
    """Each port bank occupies one contiguous run on a single side, in
    numeric order top-to-bottom, never interleaved with another bank."""
    layout, report = lay_out_banked(_mcu_pins())
    by_name = {p.name: p for p in layout.pins}
    for port, indices in (("PA", range(16)), ("PB", range(16)),
                          ("PC", (13, 14, 15))):
        pins = [by_name[f"{port}{i}"] for i in indices]
        sides = {p.side for p in pins}
        assert len(sides) == 1, f"{port} split across sides {sides}"
        ys = [p.y for p in pins]
        assert ys == sorted(ys, reverse=True), f"{port} not in numeric order"
        # Contiguous: consecutive pins exactly one grid step apart.
        for a, b in zip(ys, ys[1:]):
            assert abs((a - b) - PIN_SPACING) < 1e-6, f"{port} run has a hole"
    assert set(report.port_groups) == {"PA", "PB", "PC"}


def test_visible_gap_between_banks():
    """Adjacent banks on the same side are separated by exactly one empty
    grid slot (2 x PIN_SPACING between the flanking pins)."""
    layout, report = lay_out_banked(_mcu_pins())
    for side in ("L", "R"):
        banks = [b for b in report.banks if b["side"] == side]
        if len(banks) < 2:
            continue
        by_num = {p.number: p for p in layout.pins}
        for upper, lower in zip(banks, banks[1:]):
            last_upper = by_num[upper["pins"][-1].split(":")[0]]
            first_lower = by_num[lower["pins"][0].split(":")[0]]
            gap = last_upper.y - first_lower.y
            assert abs(gap - 2 * PIN_SPACING) < 1e-6, (
                f"{side}: {upper['bank']} -> {lower['bank']} gap {gap}"
            )


def test_all_pins_on_grid_and_unique_positions():
    layout, _ = lay_out_banked(_mcu_pins())
    seen = set()
    for p in layout.pins:
        for coord in (p.x, p.y):
            steps = coord / PIN_SPACING
            assert abs(steps - round(steps)) < 1e-6, (p.number, p.x, p.y)
        key = (round(p.x, 3), round(p.y, 3))
        assert key not in seen, f"pin collision at {key}"
        seen.add(key)


def test_nc_bank_last_on_right_typed_no_connect():
    ext, _ = load_fixture("pmic20_nc_ep.json")
    pins = [PinSpec(p.number, p.name, p.function) for p in ext.pins]
    layout, report = lay_out_banked(pins)
    nc = [p for p in layout.pins if p.name == "NC"]
    assert len(nc) == 4
    assert all(p.side == "R" and p.electrical_type == "no_connect" for p in nc)
    right_banks = [b for b in report.banks if b["side"] == "R"]
    assert right_banks[-1]["bank"] == "nc"
    # NC pins sit below every other right-side pin.
    other_right = [p for p in layout.pins if p.side == "R" and p.name != "NC"]
    assert max(p.y for p in nc) < min(p.y for p in other_right)


def test_other_bank_visible_and_counted():
    ext, _ = load_fixture("pmic20_nc_ep.json")
    pins = [PinSpec(p.number, p.name, p.function) for p in ext.pins]
    layout, report = lay_out_banked(pins)
    other_names = {e.split(":", 1)[1] for e in report.other_pins}
    assert other_names == {"SYNC", "SS", "FB", "BST", "SW", "MODE"}
    assert report.counts["other"] == 6
    # They form their own visible bank (present in the ordered bank list).
    assert any(b["bank"] == "other" for b in report.banks)


def test_duplicate_power_out_rail_demoted_to_passive():
    """KLC-style: a multi-pin output rail keeps one power_out pin; the
    duplicates go passive so wiring the rail doesn't trip KiCad's
    power_out x power_out pin_to_pin ERC error. Distinct rails each keep
    their own power_out."""
    ext, _ = load_fixture("pmic20_nc_ep.json")
    pins = [PinSpec(p.number, p.name, p.function) for p in ext.pins]
    layout, _ = lay_out_banked(pins)
    by_num = {p.number: p for p in layout.pins}
    vout_types = sorted(by_num[n].electrical_type for n in ("13", "14"))
    assert vout_types == ["passive", "power_out"]
    assert by_num["17"].electrical_type == "power_out"   # VCC LDO rail
    # power_in duplicates are untouched (power_in x power_in is ERC-legal).
    assert by_num["1"].electrical_type == "power_in"
    assert by_num["2"].electrical_type == "power_in"


@pytest.mark.parametrize("names,pairs", [
    (["RXD_N", "D-", "RXD_P", "D+"], [("RXD_P", "RXD_N"), ("D+", "D-")]),
    (["USB_DM", "PA0", "USB_DP"], [("USB_DP", "USB_DM")]),
    (["CANL", "CANH"], [("CANH", "CANL")]),
    (["SCK^{-}", "SCK^{+}"], [("SCK^{+}", "SCK^{-}")]),
    # Two balls of a grid, rows N and P.
    (["IO1_N2", "IO1_P2"], []),
    # No signal, and side by side all the same.
    (["VREF-", "VREF+"], [("VREF+", "VREF-")]),
    # Bare P/N without underscore must NOT read as a polarity marker.
    (["VIN", "VIP", "EN", "PA0"], []),
    # A name on two pins is no half.
    (["D+", "D+", "D-"], []),
])
def test_the_pins_of_a_pair(names, pairs):
    bank = classify_banks([PinSpec(str(i), n, "") for i, n in enumerate(names)])
    got = [(p.spec.name, n.spec.name) for p, n in _pin_pairs(bank)]
    assert sorted(got) == sorted(pairs)


def test_diff_pair_pins_adjacent_in_pair_order():
    """RXD_P/RXD_N and TXD_P/TXD_N land on consecutive slots within their
    side, positive above negative — even though a plain name sort would put
    RXD_N above RXD_P (and interleave the two pairs)."""
    ext, _ = load_fixture("diffpair16.json")
    pins = [PinSpec(p.number, p.name, p.function) for p in ext.pins]
    layout, report = lay_out_banked(pins)
    by_name = {p.name: p for p in layout.pins}

    order = ("RXD_P", "RXD_N", "TXD_P", "TXD_N")
    # All four share one side.
    assert len({by_name[n].side for n in order}) == 1

    # Consecutive slots (one grid step apart), in P-then-N pair order,
    # descending down the side.
    ys = [by_name[n].y for n in order]
    assert ys == sorted(ys, reverse=True), ys
    for a, b in zip(ys, ys[1:]):
        assert abs((a - b) - PIN_SPACING) < 1e-6, (a, b)

    # The report's bank pin order reflects the paired arrangement.
    sig = [b for b in report.banks if b["pins"][0].endswith("RXD_P")]
    assert sig and [e.split(":", 1)[1] for e in sig[0]["pins"]][:4] == list(order)


def test_diff_pair_adjacency_input_order_invariant():
    """Pairing is a function of the pin set, not input order."""
    ext, _ = load_fixture("diffpair16.json")
    pins = [PinSpec(p.number, p.name, p.function) for p in ext.pins]
    base, _ = lay_out_banked(pins)
    shuffled = list(pins)
    random.Random(87).shuffle(shuffled)
    other, _ = lay_out_banked(shuffled)
    key = lambda p: p.number
    assert sorted(base.pins, key=key) == sorted(other.pins, key=key)


def test_lay_out_banked_rejects_duplicates_and_empty():
    with pytest.raises(ValueError):
        lay_out_banked([])
    with pytest.raises(ValueError):
        lay_out_banked([PinSpec("1", "A", "unclassified"),
                        PinSpec("1", "B", "unclassified")])


def test_input_order_invariance():
    """Bank assignment + layout are a function of the pin SET — shuffling
    the input order changes nothing."""
    pins = _mcu_pins()
    base, base_report = lay_out_banked(pins)
    shuffled = list(pins)
    random.Random(87).shuffle(shuffled)
    other, other_report = lay_out_banked(shuffled)
    key = lambda p: p.number
    assert sorted(base.pins, key=key) == sorted(other.pins, key=key)
    assert base_report.to_dict() == other_report.to_dict()


# --- build_symbol_from_extraction wiring ---------------------------------------


def test_auto_banking_threshold():
    """Small parts keep the legacy layout (banks=None, byte-identical to
    banking='off'); mid-size parts bank automatically."""
    small = FootprintExtraction(
        part_number="TINY8", package_family="SOIC-8", pin_count=8,
        pads=[Pad(number=str(i), position_mm=[0, 0], size_mm=[1, 1],
                  shape="rect") for i in range(1, 9)],
        pins=[Pin(number=str(i), name=f"D{i}", function="digital_io")
              for i in range(1, 9)],
    )
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        auto = build_symbol_from_extraction(
            small, Path(td) / "a.kicad_sym", auto_units=False)
        off = build_symbol_from_extraction(
            small, Path(td) / "b.kicad_sym", auto_units=False, banking="off")
        forced = build_symbol_from_extraction(
            small, Path(td) / "c.kicad_sym", auto_units=False, banking="on")
    assert auto.ok and off.ok and forced.ok
    assert auto.banks is None
    assert auto.kicad_sym_bytes == off.kicad_sym_bytes
    assert forced.banks is not None

    ext, _ = load_fixture("mcu48_qfn.json")
    assert len(ext.pins) >= BANKED_LAYOUT_MIN_PINS
    with tempfile.TemporaryDirectory() as td:
        big = build_symbol_from_extraction(ext, Path(td) / "m.kicad_sym")
    assert big.ok and big.banks is not None
    assert big.banks["other_pins"] == []
    assert big.banks["counts"]["power"] == 5
    assert big.banks["counts"]["ground"] == 5


def test_build_symbol_rejects_bad_banking_value(tmp_path: Path):
    ext, _ = load_fixture("mcu48_qfn.json")
    res = build_symbol_from_extraction(ext, tmp_path / "x.kicad_sym",
                                       banking="banana")
    assert not res.ok and "banking" in (res.error or "")


def test_other_bank_warned_in_build_result(tmp_path: Path):
    ext, _ = load_fixture("pmic20_nc_ep.json")
    # A PMIC is drawn by role unless asked for banks (#574).
    res = build_symbol_from_extraction(ext, tmp_path / "p.kicad_sym", banking="on")
    assert res.ok and res.banks is not None
    assert len(res.banks["other_pins"]) == 6
    assert any("'other' bank" in w for w in res.warnings)
    assert res.to_dict()["banks"]["other_pins"] == res.banks["other_pins"]


def test_banked_build_deterministic(tmp_path: Path):
    ext, _ = load_fixture("adc28_mixed.json")
    r1 = build_symbol_from_extraction(ext, tmp_path / "1.kicad_sym")
    r2 = build_symbol_from_extraction(ext, tmp_path / "2.kicad_sym")
    assert r1.ok and r2.ok
    assert r1.kicad_sym_bytes == r2.kicad_sym_bytes
    assert r1.banks == r2.banks
    # Input-order invariance through the full build path too.
    shuffled = ext.model_copy(deep=True)
    random.Random(87).shuffle(shuffled.pins)
    r3 = build_symbol_from_extraction(shuffled, tmp_path / "3.kicad_sym")
    assert r3.ok and r3.kicad_sym_bytes == r1.kicad_sym_bytes


@need_kicad_cli
def test_banked_symbol_parses_via_kicad_cli(tmp_path: Path):
    """kicad-cli sym upgrade rejects malformed libraries loudly — parse
    gate on the banked emission (mirrors the legacy-layout test)."""
    layout, _ = lay_out_banked(_mcu_pins())
    props = default_properties(
        name="MCU48DEMO", ref_prefix="U",
        body_half_height=layout.body_half_height,
    )
    out = tmp_path / "banked.kicad_sym"
    write_symbol_library(
        [Symbol(name="MCU48DEMO", layout=layout, properties=props)], out)
    res = subprocess.run(
        ["kicad-cli", "sym", "upgrade", str(out)],
        stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30,
    )
    assert res.returncode == 0, f"kicad-cli rejected library:\n{res.stderr}\n{res.stdout}"
