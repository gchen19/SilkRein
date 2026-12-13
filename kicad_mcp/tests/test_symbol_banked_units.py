"""Banked MULTI-UNIT symbol generation (SR-87 session 2).

Large parts (100-pin MCUs, BGAs) split their role banks across
separately-placeable KiCad units instead of one giant banked body:
misc (control/analog/signal/other) first, IO port units (whole groups
packed to the UNIT_MAX_PINS ceiling; oversized flat groups paginate),
and a dedicated power unit LAST carrying every supply / ground / NC pin
with its ERC-load-bearing electrical type intact.

Pure-python coverage of the planner + layout + emission; the kicad-cli
ERC round-trip for the same fixtures lives in
tests/test_symbol_erc_roundtrip_multiunit.py.
"""
from __future__ import annotations

import json
import random
from pathlib import Path

import pytest

from kicad_mcp.extraction import FootprintExtraction, Pad, Pin
from kicad_mcp.extraction.symbol_build import build_symbol_from_extraction
from kicad_mcp.symbols import (
    BANKED_MULTI_UNIT_MIN_PINS, PinSpec, UNIT_MAX_PINS,
    lay_out_banked_units, plan_banked_units,
)
from kicad_mcp.symbols.generators import _extract_symbol_blocks

_FIXTURES = Path(__file__).parent / "datasets" / "symbol_banking"


# --- synthetic pinout helpers -------------------------------------------------


def _mcu_pins(
    n_ports: int = 5, port_len: int = 16, n_vdd: int = 5, n_vss: int = 5,
    control: tuple = ("NRST", "BOOT0", "SWDIO", "SWCLK"),
    analog: tuple = ("VREF+", "ADC_IN0"),
) -> list[PinSpec]:
    pins: list[PinSpec] = []
    n = 0
    for p in range(n_ports):
        port = chr(ord("A") + p)
        for i in range(port_len):
            n += 1
            pins.append(PinSpec(str(n), f"P{port}{i}", "digital_io"))
    for _ in range(n_vdd):
        n += 1
        pins.append(PinSpec(str(n), "VDD", "power_in"))
    for _ in range(n_vss):
        n += 1
        pins.append(PinSpec(str(n), "VSS", "ground"))
    for nm in control:
        n += 1
        pins.append(PinSpec(str(n), nm, "unclassified"))
    for nm in analog:
        n += 1
        pins.append(PinSpec(str(n), nm, "unclassified"))
    return pins


def _flat_gpio_pins(n_io: int) -> list[PinSpec]:
    pins = [PinSpec(str(i + 1), f"GPIO{i}", "digital_io") for i in range(n_io)]
    pins.append(PinSpec(str(n_io + 1), "VDD", "power_in"))
    pins.append(PinSpec(str(n_io + 2), "GND", "ground"))
    return pins


def _extraction(pins: list[PinSpec], part: str = "MUDEMO") -> FootprintExtraction:
    return FootprintExtraction(
        part_number=part, package_family="LQFP-100",
        pin_count=len(pins),
        pads=[Pad(number=p.number, position_mm=[0.0, 0.0],
                  size_mm=[0.5, 0.5], shape="rect") for p in pins],
        pins=[Pin(number=p.number, name=p.name, function=p.function)
              for p in pins],
    )


# --- planning -------------------------------------------------------------


def test_plan_roles_and_order():
    """misc first, IO units in port order, power unit last."""
    plan = plan_banked_units(_mcu_pins())
    assert plan is not None
    roles = [u.role for u in plan]
    assert roles[0] == "misc"
    assert roles[-1] == "power"
    assert all(r == "io" for r in roles[1:-1]) and roles.count("io") >= 1


def test_plan_partition_covers_every_pin_exactly_once():
    pins = _mcu_pins()
    plan = plan_banked_units(pins)
    seen: list[str] = []
    for u in plan:
        seen.extend(u.pin_numbers())
    assert sorted(seen, key=int) == [p.number for p in pins]
    assert len(seen) == len(set(seen))


def test_plan_packs_whole_port_groups_to_ceiling():
    """5 x 16-pin ports at a 48-pin ceiling -> PA+PB+PC and PD+PE units."""
    plan = plan_banked_units(_mcu_pins())
    io = [u for u in plan if u.role == "io"]
    assert [u.pin_count for u in io] == [48, 32]
    first_names = {bp.spec.name for bank in io[0].banks for bp in bank}
    assert all(nm[1] in "ABC" for nm in first_names)


def test_plan_paginates_oversized_flat_group():
    """A single flat GPIO0..99 group chunks into ceiling-sized IO units."""
    plan = plan_banked_units(_flat_gpio_pins(100))
    io = [u for u in plan if u.role == "io"]
    assert [u.pin_count for u in io] == [UNIT_MAX_PINS, UNIT_MAX_PINS, 4]
    # Chunks stay numerically contiguous (GPIO0..47 | GPIO48..95 | ...).
    first = [bp.spec.name for bank in io[0].banks for bp in bank]
    assert first == [f"GPIO{i}" for i in range(UNIT_MAX_PINS)]


def test_plan_is_input_order_invariant():
    pins = _mcu_pins()
    shuffled = list(pins)
    random.Random(87).shuffle(shuffled)
    p1, p2 = plan_banked_units(pins), plan_banked_units(shuffled)
    as_tuples = lambda plan: [
        (u.role, [[bp.spec.number for bp in b] for b in u.banks])
        for u in plan
    ]
    assert as_tuples(p1) == as_tuples(p2)


def test_plan_degenerate_returns_none():
    # Power-only part: nothing to split.
    only_power = [PinSpec("1", "VDD", "power_in"), PinSpec("2", "GND", "ground")]
    assert plan_banked_units(only_power) is None
    # One small IO group and no power: single unit is the right answer.
    only_io = [PinSpec(str(i + 1), f"GPIO{i}", "digital_io") for i in range(8)]
    assert plan_banked_units(only_io) is None


def test_plan_rejects_duplicate_numbers():
    with pytest.raises(ValueError, match="duplicate"):
        plan_banked_units([PinSpec("1", "PA0", "digital_io"),
                           PinSpec("1", "PA1", "digital_io")])


# --- layout ----------------------------------------------------------------


def test_layout_power_unit_types_and_sides():
    """Supply pins stay power_in on top, grounds power_in on bottom, NC
    no_connect on the right — the power_pin_not_driven ERC contract."""
    pins = _mcu_pins()
    pins.append(PinSpec("99", "NC", "nc"))
    layouts, report = lay_out_banked_units(pins)
    power_unit = report.units[-1]
    assert power_unit["role"] == "power"
    pl = layouts[power_unit["unit"] - 1]
    by_name: dict[str, list] = {}
    for lp in pl.pins:
        by_name.setdefault(lp.name, []).append(lp)
    assert all(lp.electrical_type == "power_in" and lp.side == "T"
               for lp in by_name["VDD"])
    assert all(lp.electrical_type == "power_in" and lp.side == "B"
               for lp in by_name["VSS"])
    assert all(lp.electrical_type == "no_connect" and lp.side == "R"
               for lp in by_name["NC"])


def test_layout_reports_unit_of_every_bank():
    pins = _mcu_pins()
    layouts, report = lay_out_banked_units(pins)
    assert len(layouts) == len(report.units)
    assert all("unit" in b for b in report.banks)
    total = sum(b["count"] for b in report.banks)
    assert total == sum(u["count"] for u in report.units) == len(pins)


def test_layout_diff_pair_adjacent_within_unit():
    """USB_P/USB_N in the misc unit's 'other' bank sit on adjacent slots,
    positive above negative."""
    pins = _mcu_pins()
    pins.append(PinSpec("101", "USB_P", "unclassified"))
    pins.append(PinSpec("102", "USB_N", "unclassified"))
    layouts, report = lay_out_banked_units(pins)
    misc = layouts[0]
    pos = {lp.name: (lp.x, lp.y) for lp in misc.pins}
    assert "USB_P" in pos and "USB_N" in pos
    assert pos["USB_P"][0] == pos["USB_N"][0]
    assert pos["USB_P"][1] - pos["USB_N"][1] == pytest.approx(2.54)


# --- build_symbol_from_extraction wiring ------------------------------------


def test_auto_threshold():
    below = _mcu_pins(n_ports=3, port_len=15, n_vdd=3, n_vss=3,
                      control=("NRST",), analog=())
    assert len(below) == 52 < BANKED_MULTI_UNIT_MIN_PINS
    at = _mcu_pins(n_ports=3, port_len=18, n_vdd=4, n_vss=4,
                   control=("NRST", "BOOT0"), analog=())
    assert len(at) == 64 == BANKED_MULTI_UNIT_MIN_PINS
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        r_below = build_symbol_from_extraction(
            _extraction(below), Path(td) / "b.kicad_sym")
        r_at = build_symbol_from_extraction(
            _extraction(at), Path(td) / "a.kicad_sym")
    assert r_below.ok and r_below.unit_count == 1
    assert r_below.banks is not None and r_below.banks["units"] == []
    assert r_at.ok and r_at.unit_count > 1
    assert [u["role"] for u in r_at.banks["units"]][-1] == "power"


def test_multi_unit_off_forces_single_body(tmp_path: Path):
    r = build_symbol_from_extraction(
        _extraction(_mcu_pins()), tmp_path / "s.kicad_sym", multi_unit="off")
    assert r.ok and r.unit_count == 1 and r.banks["units"] == []


def test_multi_unit_on_below_threshold(tmp_path: Path):
    pins = _mcu_pins(n_ports=2, port_len=8, n_vdd=1, n_vss=1,
                     control=("NRST",), analog=())
    assert len(pins) < BANKED_MULTI_UNIT_MIN_PINS
    r = build_symbol_from_extraction(
        _extraction(pins), tmp_path / "f.kicad_sym", multi_unit="on")
    assert r.ok and r.unit_count > 1


def test_multi_unit_on_degenerate_falls_back(tmp_path: Path):
    pins = [PinSpec(str(i + 1), f"GPIO{i}", "digital_io") for i in range(16)]
    r = build_symbol_from_extraction(
        _extraction(pins), tmp_path / "d.kicad_sym", multi_unit="on")
    assert r.ok and r.unit_count == 1
    assert any("does not split" in w for w in r.warnings)


def test_multi_unit_rejects_bad_value(tmp_path: Path):
    r = build_symbol_from_extraction(
        _extraction(_mcu_pins()), tmp_path / "x.kicad_sym",
        multi_unit="banana")
    assert not r.ok and "multi_unit" in (r.error or "")


def test_explicit_units_still_win(tmp_path: Path):
    """An explicit partition bypasses the banked plan entirely."""
    pins = _mcu_pins()
    explicit = [[p.number for p in pins[:50]], [p.number for p in pins[50:]]]
    r = build_symbol_from_extraction(
        _extraction(pins), tmp_path / "e.kicad_sym", units=explicit)
    assert r.ok and r.unit_count == 2 and r.banks is None


def test_emitted_library_has_per_unit_blocks(tmp_path: Path):
    r = build_symbol_from_extraction(
        _extraction(_mcu_pins()), tmp_path / "m.kicad_sym")
    assert r.ok and r.unit_count == 4
    (name, block), = _extract_symbol_blocks(
        (tmp_path / "m.kicad_sym").read_text()).items()
    for u in range(1, 5):
        assert f'(symbol "{name}_{u}_1"' in block
    assert f'(symbol "{name}_5_1"' not in block

    # Cross-check with the CONSUMPTION side's parser: the authoring layer
    # must see the same pad->unit map the planner intended.
    from kicad_mcp.authoring.symbol_lib import parse_pin_units
    pad_units = parse_pin_units(block)
    for u in r.banks["units"]:
        for b in r.banks["banks"]:
            if b["unit"] != u["unit"]:
                continue
            for entry in b["pins"]:
                num = entry.split(":", 1)[0]
                assert pad_units[num] == u["unit"]


def test_multi_unit_build_deterministic(tmp_path: Path):
    data = json.loads((_FIXTURES / "mcu100_lqfp.json").read_text())
    pins = [Pin(**p) for p in data["pins"]]
    ext = FootprintExtraction(
        part_number=data["part_number"],
        package_family=data["package_family"],
        pin_count=data["pin_count"],
        pads=[Pad(number=p.number, position_mm=[0.0, 0.0],
                  size_mm=[0.5, 0.5], shape="rect") for p in pins],
        pins=pins,
    )
    r1 = build_symbol_from_extraction(ext, tmp_path / "1.kicad_sym")
    r2 = build_symbol_from_extraction(ext, tmp_path / "2.kicad_sym")
    assert r1.ok and r2.ok and r1.unit_count == 4
    assert r1.kicad_sym_bytes == r2.kicad_sym_bytes
    assert r1.banks == r2.banks
    shuffled = ext.model_copy(deep=True)
    random.Random(87).shuffle(shuffled.pins)
    r3 = build_symbol_from_extraction(shuffled, tmp_path / "3.kicad_sym")
    assert r3.ok and r3.kicad_sym_bytes == r1.kicad_sym_bytes
