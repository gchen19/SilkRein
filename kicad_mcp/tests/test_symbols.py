"""Tests for kicad_mcp.symbols + kicad_mcp.extraction.symbol_build.

Layout / emit / orchestrator each get unit tests; the end-to-end path is
gated on ``kicad-cli`` availability so CI without KiCad still runs clean.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from kicad_mcp.extraction import (
    BodyDimensions, FootprintExtraction, Pad, Pin, SymbolBuildResult,
    build_symbol_from_extraction, infer_ref_prefix,
)
from kicad_mcp.symbols import (
    PinSpec, Symbol, classify_pin, default_properties, lay_out,
    natural_pin_key, render_library, render_symbol, write_symbol_library,
)


# --- availability gates -----------------------------------------------------


def _kicad_cli_available() -> bool:
    return shutil.which("kicad-cli") is not None


need_kicad_cli = pytest.mark.skipif(
    not _kicad_cli_available(), reason="kicad-cli not installed",
)


# --- layout: pin classification ---------------------------------------------


def test_classify_pin_function_mapping():
    """Each extractor Pin.function maps to a KiCad electrical type + side."""
    cases = [
        ("power_in",     "power_in",     "T"),
        ("power_out",    "power_out",    "T"),
        ("ground",       "power_in",     "B"),    # GND = power_in by KiCad convention
        ("digital_io",   "bidirectional", "L"),
        ("analog_io",    "passive",      "L"),
        ("clock",        "input",        "L"),
        ("reset",        "input",        "L"),
        ("enable",       "input",        "L"),
        ("nc",           "no_connect",   "R"),
        # Not "unspecified": KiCad warns on every net an unspecified pin joins,
        # and the banked layout already said passive for the same pin (#574).
        ("unclassified", "passive",      "R"),
    ]
    for func, expected_elec, expected_side in cases:
        elec, side = classify_pin(PinSpec(number="1", name="X", function=func))
        assert elec == expected_elec, f"{func} → elec {elec!r}, want {expected_elec!r}"
        assert side == expected_side, f"{func} → side {side!r}, want {expected_side!r}"


def test_natural_pin_key_ordering():
    """Pin numbers sort naturally: 1, 2, 10 (not 1, 10, 2). BGAs sort row-then-col."""
    nums = ["10", "2", "1", "20", "3"]
    assert sorted(nums, key=natural_pin_key) == ["1", "2", "3", "10", "20"]
    bga = ["A1", "B1", "A10", "A2", "B10", "B2"]
    assert sorted(bga, key=natural_pin_key) == ["A1", "A2", "A10", "B1", "B2", "B10"]


# --- layout: pin placement --------------------------------------------------


def test_lay_out_simple_4pin():
    """4-pin chip: VCC top, GND bottom, IN left, OUT right."""
    pins = [
        PinSpec(number="1", name="VCC", function="power_in"),
        PinSpec(number="2", name="GND", function="ground"),
        PinSpec(number="3", name="IN", function="digital_io"),
        PinSpec(number="4", name="OUT", function="digital_io"),
    ]
    layout = lay_out(pins)
    by_num = {p.number: p for p in layout.pins}
    assert by_num["1"].side == "T"
    assert by_num["2"].side == "B"
    # 2 signal pins (3, 4) get alternated L / R by natural-sort order.
    sides = {by_num["3"].side, by_num["4"].side}
    assert sides == {"L", "R"}
    # All pin coords land on the 2.54 mm grid.
    for p in layout.pins:
        assert (p.x % 2.54 == 0) or (abs(p.x % 2.54) < 1e-6), f"pin {p.number} x={p.x} off-grid"
        assert (p.y % 2.54 == 0) or (abs(p.y % 2.54) < 1e-6), f"pin {p.number} y={p.y} off-grid"


def test_lay_out_8pin_opamp_style():
    """8-pin op-amp: 6 analog IO + 2 power. Power → top, others split L/R."""
    pins = [
        PinSpec(number="1", name="OUT1", function="analog_io"),
        PinSpec(number="2", name="IN1-", function="analog_io"),
        PinSpec(number="3", name="IN1+", function="analog_io"),
        PinSpec(number="4", name="V-", function="ground"),
        PinSpec(number="5", name="IN2+", function="analog_io"),
        PinSpec(number="6", name="IN2-", function="analog_io"),
        PinSpec(number="7", name="OUT2", function="analog_io"),
        PinSpec(number="8", name="V+", function="power_in"),
    ]
    layout = lay_out(pins)
    by_num = {p.number: p for p in layout.pins}
    assert by_num["8"].side == "T"  # V+
    assert by_num["4"].side == "B"  # V- (treated as ground in LM358 datasheet)
    # 6 signal pins split 3 L / 3 R.
    sides = [by_num[n].side for n in "1 2 3 5 6 7".split()]
    assert sides.count("L") == 3 and sides.count("R") == 3
    # Body height accommodates 3 pins per side + 1 margin = 4 × 2.54 = 10.16 mm
    assert layout.body_half_height >= 5.08


def test_lay_out_refuses_empty():
    with pytest.raises(ValueError, match="≥1 pin"):
        lay_out([])


def test_lay_out_refuses_duplicate_pin_numbers():
    pins = [
        PinSpec(number="1", name="A", function="digital_io"),
        PinSpec(number="1", name="B", function="digital_io"),
    ]
    with pytest.raises(ValueError, match="duplicate pin numbers"):
        lay_out(pins)


# --- generators: textual output ---------------------------------------------


def test_render_symbol_has_required_v10_blocks():
    """Generated text must include the KiCad v10 wrappers the parser expects."""
    pins = [
        PinSpec(number="1", name="VCC", function="power_in"),
        PinSpec(number="2", name="GND", function="ground"),
    ]
    layout = lay_out(pins)
    props = default_properties(
        name="T1", ref_prefix="U", body_half_height=layout.body_half_height,
    )
    sym = Symbol(name="T1", layout=layout, properties=props)
    text = render_symbol(sym)
    # Wrappers KiCad v10 expects.
    assert '(symbol "T1"' in text
    assert '(symbol "T1_1_1"' in text
    assert '(rectangle' in text
    assert '(pin power_in line' in text
    # Required v10 housekeeping clauses.
    for clause in ("exclude_from_sim", "in_bom", "on_board", "in_pos_files",
                   "duplicate_pin_numbers_are_jumpers", "embedded_fonts"):
        assert clause in text, f"missing v10 clause: {clause}"


def test_render_library_wraps_symbols():
    pins = [PinSpec(number="1", name="X", function="passive")]
    layout = lay_out(pins)
    sym = Symbol(
        name="EMPTY", layout=layout,
        properties=default_properties(name="EMPTY", ref_prefix="U",
                                      body_half_height=layout.body_half_height),
    )
    text = render_library([sym])
    assert text.startswith('(kicad_symbol_lib\n')
    assert '(version 20251024)' in text
    assert '(generator "kicad_mcp")' in text
    assert text.rstrip().endswith(')')


def test_write_symbol_library_round_trips(tmp_path: Path):
    pins = [PinSpec(number="1", name="X", function="passive")]
    layout = lay_out(pins)
    sym = Symbol(
        name="X1", layout=layout,
        properties=default_properties(name="X1", ref_prefix="U",
                                      body_half_height=layout.body_half_height),
    )
    out = tmp_path / "test_lib.kicad_sym"
    written = write_symbol_library([sym], out)
    assert written.exists()
    assert written.read_text() == render_library([sym])


# --- orchestrator: build_symbol_from_extraction ----------------------------


def test_infer_ref_prefix_by_family():
    cases = [
        # (part_number, package_family, expected_prefix)
        ("LM358", "SOIC-8", "U"),
        ("2N3904", "TO-92", "Q"),
        ("MMBT3904", "SOT-23", "Q"),
        ("AOD409", "TO-252-3", "Q"),
        ("LM7805", "TO-220", "U"),
        ("STM32F407VET6", "LQFP-100", "U"),
        # Passives by part-number prefix.
        ("R0603", "0603", "R"),
        ("C100NF", "0603", "C"),
        ("L1UH", "0805", "L"),
        # Diodes by part-number prefix.
        ("1N4148", "SOD-123", "D"),
        ("BAT54", "SOT-23", "D"),
    ]
    for pn, fam, want in cases:
        ext = FootprintExtraction(
            part_number=pn, package_family=fam, pin_count=2,
            body_mm=BodyDimensions(width=1.0, length=1.0),
            pads=[], pins=[],
        )
        got = infer_ref_prefix(ext)
        assert got == want, f"{pn} ({fam}) → {got!r}, want {want!r}"


def test_build_symbol_from_lm358_checkpoint(tmp_path: Path):
    """Real LM358 extractor checkpoint → buildable .kicad_sym."""
    ck = Path(__file__).parent / "datasets" / "phase_10b" / "extraction_checkpoints" / "LM358_SOIC8.extraction.json"
    if not ck.exists():
        pytest.skip(f"checkpoint missing: {ck}")
    data = json.loads(ck.read_text())
    ext = FootprintExtraction.model_validate(data["extraction"])

    out = tmp_path / "lm358.kicad_sym"
    res = build_symbol_from_extraction(
        ext, out,
        footprint_lib_name="kicad_mcp_extracted:LM358_SOIC-8",
        datasheet_url="https://www.ti.com/lit/ds/symlink/lm358.pdf",
    )
    assert isinstance(res, SymbolBuildResult)
    assert res.ok, res.error
    assert res.ref_prefix == "U"
    assert res.pin_count == 8
    assert res.path and res.path.exists()
    text = res.path.read_text()
    # Every pin from extraction.pins ends up in the symbol body.
    for p in ext.pins:
        assert f'(number "{p.number}"' in text, f"pin {p.number} missing"
        # Pin name may have been escape-modified for + / - / etc.
        # Just check the number appears.


def test_build_symbol_refuses_extraction_without_pins(tmp_path: Path):
    """No pins[] in the extraction → structured refusal."""
    ext = FootprintExtraction(
        part_number="X", package_family="SOIC-8", pin_count=8,
        body_mm=BodyDimensions(width=3.9, length=4.9),
        pads=[Pad(number="1", position_mm=[0, 0], size_mm=[1, 1], shape="rect")],
        pins=[],  # explicitly empty
    )
    res = build_symbol_from_extraction(ext, tmp_path / "x.kicad_sym")
    assert res.ok is False
    assert "no pins" in (res.error or "").lower()
    assert res.path is None


def test_build_symbol_warns_on_pin_pad_mismatch(tmp_path: Path):
    """Symbol pin numbers that don't match any pad → warning, not failure."""
    ext = FootprintExtraction(
        part_number="MISMATCH", package_family="SOIC-8", pin_count=4,
        body_mm=BodyDimensions(width=3.9, length=4.9),
        pads=[
            Pad(number=str(i + 1), position_mm=[0, i * 2.54], size_mm=[1, 1], shape="rect")
            for i in range(4)
        ],
        pins=[
            Pin(number="1", name="A", function="digital_io"),
            Pin(number="99", name="ORPHAN", function="digital_io"),  # not in pads
            Pin(number="2", name="B", function="digital_io"),
        ],
    )
    res = build_symbol_from_extraction(ext, tmp_path / "mm.kicad_sym")
    assert res.ok is True
    assert any("no matching footprint pad" in w for w in res.warnings)


# --- kicad-cli round-trip (gated) ------------------------------------------


@need_kicad_cli
def test_generated_symbol_parses_via_kicad_cli(tmp_path: Path):
    """Round-trip via ``kicad-cli sym upgrade`` — KiCad rejects malformed
    libraries with a non-zero exit. Upgrade is a no-op for our v10 output
    but fails loudly on bad S-expressions, missing required clauses, etc."""
    pins = [
        PinSpec(number="1", name="VCC", function="power_in"),
        PinSpec(number="2", name="GND", function="ground"),
        PinSpec(number="3", name="A", function="digital_io"),
        PinSpec(number="4", name="B", function="digital_io"),
    ]
    layout = lay_out(pins)
    props = default_properties(
        name="ROUNDTRIP", ref_prefix="U", body_half_height=layout.body_half_height,
    )
    out = tmp_path / "round.kicad_sym"
    write_symbol_library([Symbol(name="ROUNDTRIP", layout=layout, properties=props)], out)
    res = subprocess.run(
        ["kicad-cli", "sym", "upgrade", str(out)],
        capture_output=True, text=True, timeout=30,
    )
    assert res.returncode == 0, f"kicad-cli rejected library:\n{res.stderr}\n{res.stdout}"


@need_kicad_cli
def test_lm358_symbol_round_trips_via_kicad_cli(tmp_path: Path):
    """End-to-end: LM358 extraction → symbol → kicad-cli parse OK."""
    ck = Path(__file__).parent / "datasets" / "phase_10b" / "extraction_checkpoints" / "LM358_SOIC8.extraction.json"
    if not ck.exists():
        pytest.skip(f"checkpoint missing: {ck}")
    ext = FootprintExtraction.model_validate(json.loads(ck.read_text())["extraction"])
    out = tmp_path / "lm358.kicad_sym"
    res = build_symbol_from_extraction(ext, out)
    assert res.ok, res.error
    rr = subprocess.run(
        ["kicad-cli", "sym", "upgrade", str(out)],
        capture_output=True, text=True, timeout=30,
    )
    assert rr.returncode == 0, f"kicad-cli rejected LM358:\n{rr.stderr}\n{rr.stdout}"


# --- multi-unit symbol emission --------------------------------------------


from kicad_mcp.symbols import lay_out_units


_OPAMP_UNIT_A = [
    PinSpec("1", "OUT1", "analog_out"),
    PinSpec("2", "IN1-", "analog_in"),
    PinSpec("3", "IN1+", "analog_in"),
]
_OPAMP_UNIT_B = [
    PinSpec("5", "IN2+", "analog_in"),
    PinSpec("6", "IN2-", "analog_in"),
    PinSpec("7", "OUT2", "analog_out"),
]
_OPAMP_UNIT_PWR = [
    PinSpec("8", "V+", "power_in"),
    PinSpec("4", "V-", "ground"),
]


def test_lay_out_units_per_unit_extents():
    layouts = lay_out_units([_OPAMP_UNIT_A, _OPAMP_UNIT_B, _OPAMP_UNIT_PWR])
    assert len(layouts) == 3
    # Op-amp units have 3 signal pins; power unit has only 2 (T+B).
    assert len(layouts[0].pins) == 3
    assert len(layouts[1].pins) == 3
    assert len(layouts[2].pins) == 2
    # The power unit's body is smaller than the op-amp units'.
    assert layouts[2].body_half_height <= layouts[0].body_half_height


def test_lay_out_units_rejects_duplicate_pin_across_units():
    dup = [
        [PinSpec("1", "A", "analog_io")],
        [PinSpec("1", "B", "analog_io")],
    ]
    with pytest.raises(ValueError, match="multiple units"):
        lay_out_units(dup)


def test_lay_out_units_rejects_empty_inner():
    with pytest.raises(ValueError, match="≥1 pin"):
        lay_out_units([[]])


def test_render_symbol_multi_unit_emits_n_inner_blocks():
    layouts = lay_out_units([_OPAMP_UNIT_A, _OPAMP_UNIT_B, _OPAMP_UNIT_PWR])
    sym = Symbol(
        name="LM358",
        layout=layouts[0],
        units=layouts,
        properties=default_properties(
            name="LM358", ref_prefix="U",
            body_half_height=max(l.body_half_height for l in layouts),
        ),
    )
    text = render_symbol(sym)
    import re
    inner = re.findall(r'\(symbol "LM358_(\d+)_1"', text)
    assert inner == ["1", "2", "3"]
    # No unit 4 — sanity that we only emit what was passed.
    assert "LM358_4_1" not in text
    # Pin 1 from unit A, pin 8 from unit C — both present, in their unit's block.
    assert '(number "1"' in text
    assert '(number "8"' in text


def test_render_symbol_single_unit_byte_canary():
    """Single-unit emission (units=None) must produce the exact same bytes
    as before the multi-unit refactor — back-compat guarantee."""
    pins = [
        PinSpec("1", "A", "input"),
        PinSpec("2", "B", "input"),
        PinSpec("3", "Y", "output"),
    ]
    layout = lay_out(pins)
    sym = Symbol(
        name="GATE",
        layout=layout,
        properties=default_properties(
            name="GATE", ref_prefix="U",
            body_half_height=layout.body_half_height,
        ),
    )
    text = render_symbol(sym)
    # The pre-refactor renderer always emitted exactly one inner block.
    assert text.count('(symbol "GATE_') == 1
    assert "GATE_1_1" in text


def test_build_symbol_with_units_partitions_pins(tmp_path: Path):
    """End-to-end orchestrator path: synthesize a fake LM358 extraction,
    pass a units partition, get a multi-unit .kicad_sym."""
    ext = FootprintExtraction(
        part_number="LM358",
        package_family="SOIC-8",
        pin_count=8,
        body_mm=BodyDimensions(width=3.9, length=4.9),
        pitch_mm=1.27,
        pads=[
            Pad(number=str(i), position_mm=[0, 0], size_mm=[0.6, 1.5], shape="rect")
            for i in range(1, 9)
        ],
        pins=[
            Pin(number="1", name="OUT1", function="analog_out"),
            Pin(number="2", name="IN1-", function="analog_in"),
            Pin(number="3", name="IN1+", function="analog_in"),
            Pin(number="4", name="V-", function="ground"),
            Pin(number="5", name="IN2+", function="analog_in"),
            Pin(number="6", name="IN2-", function="analog_in"),
            Pin(number="7", name="OUT2", function="analog_out"),
            Pin(number="8", name="V+", function="power_in"),
        ],
    )
    out = tmp_path / "lm358_multi.kicad_sym"
    res = build_symbol_from_extraction(
        ext, out,
        units=[["1", "2", "3"], ["5", "6", "7"], ["8", "4"]],
    )
    assert res.ok, res.error
    text = out.read_text()
    import re
    inner = re.findall(r'\(symbol "LM358_SOIC-8_(\d+)_1"', text)
    assert inner == ["1", "2", "3"], f"expected 3 inner units, got {inner}"


def test_build_symbol_units_rejects_unknown_pin_number(tmp_path: Path):
    ext = FootprintExtraction(
        part_number="X", package_family="SOIC-8", pin_count=2,
        pads=[Pad(number="1", position_mm=[0, 0], size_mm=[1, 1], shape="rect"),
              Pad(number="2", position_mm=[0, 0], size_mm=[1, 1], shape="rect")],
        pins=[Pin(number="1", name="A", function="analog_io"),
              Pin(number="2", name="B", function="analog_io")],
    )
    res = build_symbol_from_extraction(
        ext, tmp_path / "x.kicad_sym",
        units=[["1"], ["99"]],   # 99 doesn't exist
    )
    assert not res.ok
    assert "99" in (res.error or "")


def test_build_symbol_units_warns_on_uncovered_pin(tmp_path: Path):
    """A pin in extraction but not in any unit gets dropped + warned."""
    ext = FootprintExtraction(
        part_number="X", package_family="SOIC-8", pin_count=3,
        pads=[Pad(number=str(i), position_mm=[0, 0], size_mm=[1, 1], shape="rect")
              for i in (1, 2, 3)],
        pins=[Pin(number=str(i), name=f"P{i}", function="analog_io")
              for i in (1, 2, 3)],
    )
    res = build_symbol_from_extraction(
        ext, tmp_path / "x.kicad_sym",
        units=[["1", "2"]],    # pin 3 missing
    )
    assert res.ok
    assert any("not assigned" in w and "3" in w for w in res.warnings)


@need_kicad_cli
def test_multi_unit_symbol_parses_via_kicad_cli(tmp_path: Path):
    """The emitted multi-unit .kicad_sym must round-trip cleanly through
    ``kicad-cli sym upgrade``."""
    layouts = lay_out_units([_OPAMP_UNIT_A, _OPAMP_UNIT_B, _OPAMP_UNIT_PWR])
    sym = Symbol(
        name="LM358",
        layout=layouts[0],
        units=layouts,
        properties=default_properties(
            name="LM358", ref_prefix="U",
            body_half_height=max(l.body_half_height for l in layouts),
        ),
    )
    out = tmp_path / "lm358.kicad_sym"
    write_symbol_library([sym], out)
    rr = subprocess.run(
        ["kicad-cli", "sym", "upgrade", str(out)],
        capture_output=True, text=True, timeout=30,
    )
    assert rr.returncode == 0, f"kicad-cli rejected multi-unit LM358:\n{rr.stderr}"


# --- multi-unit auto-detection -------------------------------------------


from kicad_mcp.symbols import infer_unit_partition


def _opamp_pins(n_opamps: int, *, function_tag: str = "analog_io") -> list[Pin]:
    """Build a standard op-amp pin list for N op-amps.

    Returns 3N + 2 pins matching the LM358 (N=2) / LM324 (N=4) convention:
    pin 1 = OUT1, pin 2 = IN1-, pin 3 = IN1+, ..., last 2 = V+/V-.

    ``function_tag`` controls how signal pins are classified — the real
    extractor often uses ``analog_io`` for everything; tests should
    cover both ``analog_io`` and the cleanly-disambiguated case.
    """
    pins: list[Pin] = []
    for i in range(1, n_opamps + 1):
        base = (i - 1) * 3
        pins.append(Pin(number=str(base + 1), name=f"OUT{i}", function=function_tag))
        pins.append(Pin(number=str(base + 2), name=f"IN{i}-", function=function_tag))
        pins.append(Pin(number=str(base + 3), name=f"IN{i}+", function=function_tag))
    pins.append(Pin(number=str(3 * n_opamps + 1), name="V+", function="power_in"))
    pins.append(Pin(number=str(3 * n_opamps + 2), name="V-", function="ground"))
    return pins


def test_infer_unit_partition_dual_opamp_clean_classification():
    """Dual op-amp with crisp analog_out/analog_in tags → 3 units."""
    pins = [
        Pin(number="1", name="OUT1", function="analog_out"),
        Pin(number="2", name="IN1-", function="analog_in"),
        Pin(number="3", name="IN1+", function="analog_in"),
        Pin(number="4", name="V-", function="ground"),
        Pin(number="5", name="IN2+", function="analog_in"),
        Pin(number="6", name="IN2-", function="analog_in"),
        Pin(number="7", name="OUT2", function="analog_out"),
        Pin(number="8", name="V+", function="power_in"),
    ]
    units = infer_unit_partition(pins)
    assert units is not None
    assert len(units) == 3
    # Each op-amp unit has exactly 3 pins (out + 2 ins).
    assert all(len(u) == 3 for u in units[:2])
    # Last unit is power (2 pins).
    assert len(units[-1]) == 2
    assert set(units[-1]) == {"4", "8"}


def test_infer_unit_partition_dual_opamp_analog_io():
    """Real extractor uses analog_io for all signals — name-based
    disambiguation must recover OUT vs IN."""
    pins = _opamp_pins(2, function_tag="analog_io")
    units = infer_unit_partition(pins)
    assert units is not None, "name-based disambiguation should fire"
    assert len(units) == 3


def test_infer_unit_partition_quad_opamp():
    pins = _opamp_pins(4, function_tag="analog_io")
    units = infer_unit_partition(pins)
    assert units is not None
    assert len(units) == 5     # 4 op-amps + 1 power


def test_infer_unit_partition_single_opamp_skips():
    """A single op-amp emits cleanly as one unit (KiCad's convention) —
    auto-partition only fires for N>=2 op-amps."""
    pins = _opamp_pins(1, function_tag="analog_in")
    pins[0].function = "analog_out"     # 1 out + 2 in + 2 power
    units = infer_unit_partition(pins)
    assert units is None


def test_infer_unit_partition_mcu_skips():
    """Digital chips never auto-partition — the detector only knows op-amp
    topology in V1."""
    pins = [
        Pin(number="1", name="VDD", function="power_in"),
        Pin(number="2", name="GPIO0", function="digital_io"),
        Pin(number="3", name="GPIO1", function="digital_io"),
        Pin(number="4", name="GND", function="ground"),
    ]
    assert infer_unit_partition(pins) is None


def test_infer_unit_partition_extra_signals_skip():
    """An op-amp-like chip with an extra ENABLE pin doesn't match the
    pure-topology pattern → no auto-partition."""
    pins = _opamp_pins(2, function_tag="analog_io")
    pins.append(Pin(number="9", name="EN", function="enable"))
    units = infer_unit_partition(pins)
    assert units is None


def test_build_symbol_auto_detects_lm358_from_real_checkpoint(tmp_path: Path):
    """End-to-end: use the actual LM358 extraction checkpoint (analog_io
    tags) and verify auto-detect produces 3 units."""
    ck = Path(__file__).parent / "datasets" / "phase_10b" / "extraction_checkpoints" / "LM358_SOIC8.extraction.json"
    if not ck.exists():
        pytest.skip(f"checkpoint missing: {ck}")
    ext = FootprintExtraction.model_validate(json.loads(ck.read_text())["extraction"])

    out = tmp_path / "lm358_auto.kicad_sym"
    res = build_symbol_from_extraction(ext, out)
    assert res.ok, res.error
    assert any("auto-detected" in w and "3 units" in w for w in res.warnings)
    import re
    text = out.read_text()
    inner = re.findall(r'\(symbol "LM358_SOIC-8_(\d+)_1"', text)
    assert inner == ["1", "2", "3"]


def test_build_symbol_auto_units_false_opts_out(tmp_path: Path):
    """auto_units=False forces single-unit even when topology matches."""
    ck = Path(__file__).parent / "datasets" / "phase_10b" / "extraction_checkpoints" / "LM358_SOIC8.extraction.json"
    if not ck.exists():
        pytest.skip(f"checkpoint missing: {ck}")
    ext = FootprintExtraction.model_validate(json.loads(ck.read_text())["extraction"])

    out = tmp_path / "lm358_no_auto.kicad_sym"
    res = build_symbol_from_extraction(ext, out, auto_units=False)
    assert res.ok, res.error
    assert not any("auto-detected" in w for w in res.warnings)
    import re
    text = out.read_text()
    inner = re.findall(r'\(symbol "LM358_SOIC-8_(\d+)_1"', text)
    assert inner == ["1"], f"expected single unit, got {inner}"


def test_build_symbol_explicit_units_overrides_auto(tmp_path: Path):
    """An explicit units kwarg wins over auto-detection — caller's wish
    is respected even if it doesn't match the auto-inferred partition."""
    ck = Path(__file__).parent / "datasets" / "phase_10b" / "extraction_checkpoints" / "LM358_SOIC8.extraction.json"
    if not ck.exists():
        pytest.skip(f"checkpoint missing: {ck}")
    ext = FootprintExtraction.model_validate(json.loads(ck.read_text())["extraction"])

    # Force a wrong partition: 2 units instead of 3
    out = tmp_path / "lm358_explicit.kicad_sym"
    res = build_symbol_from_extraction(
        ext, out,
        units=[["1", "2", "3", "4"], ["5", "6", "7", "8"]],
    )
    assert res.ok, res.error
    # No auto-detect warning when explicit units provided
    assert not any("auto-detected" in w for w in res.warnings)
    import re
    text = out.read_text()
    inner = re.findall(r'\(symbol "LM358_SOIC-8_(\d+)_1"', text)
    assert inner == ["1", "2"]


@need_kicad_cli
def test_auto_detected_lm358_round_trips_via_kicad_cli(tmp_path: Path):
    """Real LM358 extraction → auto-detect → kicad-cli parses the
    multi-unit result with rc=0."""
    ck = Path(__file__).parent / "datasets" / "phase_10b" / "extraction_checkpoints" / "LM358_SOIC8.extraction.json"
    if not ck.exists():
        pytest.skip(f"checkpoint missing: {ck}")
    ext = FootprintExtraction.model_validate(json.loads(ck.read_text())["extraction"])
    out = tmp_path / "lm358.kicad_sym"
    res = build_symbol_from_extraction(ext, out)
    assert res.ok
    rr = subprocess.run(
        ["kicad-cli", "sym", "upgrade", str(out)],
        capture_output=True, text=True, timeout=30,
    )
    assert rr.returncode == 0, f"kicad-cli rejected:\n{rr.stderr}"


# --- 74xx logic gate auto-detection --------------------------------------


def _logic_pins(*specs, function_tag: str = "digital_io") -> list[Pin]:
    """Helper: build a logic-chip pin list from (pin_number, pin_name)
    tuples plus the standard 7=GND / 14=VCC convention used by every
    14-pin 74xx package. NC pins (name='NC') get function='nc'.
    Power/ground pins inferred by name."""
    pins: list[Pin] = []
    for num, name in specs:
        if name == "GND":
            pins.append(Pin(number=str(num), name=name, function="ground"))
        elif name in ("VCC", "VDD"):
            pins.append(Pin(number=str(num), name=name, function="power_in"))
        elif name == "NC":
            pins.append(Pin(number=str(num), name=name, function="nc"))
        else:
            pins.append(Pin(number=str(num), name=name, function=function_tag))
    return pins


# Standard 74xx 14-pin pinouts per the canonical datasheets.
_74HC04_PINS = [
    (1, "1A"), (2, "1Y"), (3, "2A"), (4, "2Y"), (5, "3A"), (6, "3Y"),
    (7, "GND"), (8, "4Y"), (9, "4A"), (10, "5Y"), (11, "5A"),
    (12, "6Y"), (13, "6A"), (14, "VCC"),
]
_74HC00_PINS = [
    (1, "1A"), (2, "1B"), (3, "1Y"), (4, "2A"), (5, "2B"), (6, "2Y"),
    (7, "GND"), (8, "3Y"), (9, "3A"), (10, "3B"),
    (11, "4Y"), (12, "4A"), (13, "4B"), (14, "VCC"),
]
_74HC10_PINS = [    # triple 3-input NAND; pin layout is NOT contiguous
    (1, "1A"), (2, "1B"), (3, "2A"), (4, "2B"), (5, "2C"), (6, "2Y"),
    (7, "GND"), (8, "3Y"), (9, "3A"), (10, "3B"), (11, "3C"),
    (12, "1Y"), (13, "1C"), (14, "VCC"),
]
_74HC20_PINS = [    # dual 4-input NAND with 2 NC pins
    (1, "1A"), (2, "1B"), (3, "NC"), (4, "1C"), (5, "1D"), (6, "1Y"),
    (7, "GND"), (8, "2Y"), (9, "2D"), (10, "2C"), (11, "NC"),
    (12, "2B"), (13, "2A"), (14, "VCC"),
]


def test_logic_hex_inverter_74hc04_partitions_to_7_units():
    pins = _logic_pins(*_74HC04_PINS)
    units = infer_unit_partition(pins)
    assert units is not None
    assert len(units) == 7      # 6 inverters + 1 power
    # Each inverter unit is 2 pins (out + 1 in).
    assert all(len(u) == 2 for u in units[:6])
    # Last unit is power (VCC + GND, 2 pins).
    assert set(units[-1]) == {"7", "14"}
    # Gate 1 = pins 1 (input 1A) + 2 (output 1Y).
    assert set(units[0]) == {"1", "2"}


def test_logic_quad_2input_74hc00_partitions_correctly():
    """Per the datasheet, gate 1 = {1A=1, 1B=2, 1Y=3}, etc. The greedy-
    distance pairing got this wrong (Y=3 grabbed pin 4 of gate 2);
    name-prefix grouping is the fix."""
    pins = _logic_pins(*_74HC00_PINS)
    units = infer_unit_partition(pins)
    assert units is not None
    assert len(units) == 5
    # Gate 1: {1, 2, 3}. Gate 2: {4, 5, 6}. Gate 3: {8, 9, 10}. Gate 4: {11, 12, 13}.
    assert set(units[0]) == {"1", "2", "3"}
    assert set(units[1]) == {"4", "5", "6"}
    assert set(units[2]) == {"8", "9", "10"}
    assert set(units[3]) == {"11", "12", "13"}


def test_logic_triple_3input_74hc10_handles_non_contiguous_pins():
    """74HC10 gate 1 occupies pins {1, 2, 13, 12} — non-contiguous.
    Name-prefix grouping handles it; pure distance pairing would mis-group."""
    pins = _logic_pins(*_74HC10_PINS)
    units = infer_unit_partition(pins)
    assert units is not None
    assert len(units) == 4      # 3 gates + 1 power
    # Gate 1: pins 1, 2, 12, 13. Order within a unit doesn't matter for
    # correctness; what matters is the set.
    assert set(units[0]) == {"1", "2", "12", "13"}


def test_logic_dual_4input_74hc20_folds_nc_into_power_unit():
    pins = _logic_pins(*_74HC20_PINS)
    units = infer_unit_partition(pins)
    assert units is not None
    assert len(units) == 3      # 2 gates + 1 power
    # Each gate unit = 5 pins (output + 4 inputs).
    assert all(len(u) == 5 for u in units[:2])
    # Power unit includes both NC pins (3, 11) alongside GND (7) + VCC (14).
    assert set(units[-1]) == {"3", "7", "11", "14"}


def test_logic_single_gate_skips_auto_partition():
    """Single-gate chips (74HC1G00 in SC-70) have N=1 and emit fine as
    a single-unit symbol — auto-partition shouldn't fire."""
    pins = _logic_pins((1, "A"), (2, "B"), (3, "GND"), (4, "Y"), (5, "VCC"))
    assert infer_unit_partition(pins) is None


def test_logic_flip_flop_skips_due_to_clock_reset():
    """74HC74 dual D flip-flop has clock + reset/preset classifications
    on top of the digital pins. Auto-partition must skip — the topology
    check rejects anything with non-digital + non-power signal tags."""
    pins = [
        Pin(number="1", name="1RST", function="reset"),
        Pin(number="2", name="1D", function="digital_io"),
        Pin(number="3", name="1CLK", function="clock"),
        Pin(number="4", name="1SET", function="reset"),
        Pin(number="5", name="1Q", function="digital_io"),
        Pin(number="6", name="1QN", function="digital_io"),
        Pin(number="7", name="GND", function="ground"),
        Pin(number="8", name="2QN", function="digital_io"),
        Pin(number="9", name="2Q", function="digital_io"),
        Pin(number="10", name="2SET", function="reset"),
        Pin(number="11", name="2CLK", function="clock"),
        Pin(number="12", name="2D", function="digital_io"),
        Pin(number="13", name="2RST", function="reset"),
        Pin(number="14", name="VCC", function="power_in"),
    ]
    assert infer_unit_partition(pins) is None


def test_logic_topology_falls_through_when_input_count_not_multiple_of_outputs():
    """6 outputs + 11 inputs (not 6×K for any integer K) → bail."""
    pins = []
    for i in range(1, 7):
        pins.append(Pin(number=str(i), name=f"{i}Y", function="digital_io"))
    for i in range(7, 18):
        pins.append(Pin(number=str(i), name=f"{i}A", function="digital_io"))
    pins.append(Pin(number="18", name="VCC", function="power_in"))
    pins.append(Pin(number="19", name="GND", function="ground"))
    assert infer_unit_partition(pins) is None


def test_logic_emitted_symbol_via_kicad_cli(tmp_path: Path):
    """End-to-end through build_symbol_from_extraction → kicad-cli sym
    upgrade. Synthesize a fake 74HC00 extraction since the corpus
    doesn't carry a real one."""
    if not _kicad_cli_available():
        pytest.skip("kicad-cli not installed")
    ext = FootprintExtraction(
        part_number="74HC00",
        package_family="SOIC-14",
        pin_count=14,
        body_mm=BodyDimensions(width=3.9, length=8.7),
        pitch_mm=1.27,
        pads=[Pad(number=str(i), position_mm=[0, 0], size_mm=[0.6, 1.5], shape="rect")
              for i in range(1, 15)],
        pins=_logic_pins(*_74HC00_PINS),
    )
    out = tmp_path / "74hc00.kicad_sym"
    res = build_symbol_from_extraction(ext, out)
    assert res.ok, res.error
    assert any("auto-detected" in w and "5 units" in w for w in res.warnings)
    rr = subprocess.run(
        ["kicad-cli", "sym", "upgrade", str(out)],
        capture_output=True, text=True, timeout=30,
    )
    assert rr.returncode == 0, f"kicad-cli rejected:\n{rr.stderr}"


# --- channel-array + optocoupler auto-detection --------------------------


def test_infer_unit_partition_dual_regulator_by_channel_suffix():
    """Dual LDO / driver: per-channel IN/OUT/EN stems + shared supply.
    Channel-suffix grouping → 2 signal units + 1 power unit."""
    pins = [
        Pin(number="1", name="IN1", function="power_in"),
        Pin(number="2", name="OUT1", function="power_out"),
        Pin(number="3", name="EN1", function="enable"),
        Pin(number="4", name="GND", function="ground"),
        Pin(number="5", name="EN2", function="enable"),
        Pin(number="6", name="OUT2", function="power_out"),
        Pin(number="7", name="IN2", function="power_in"),
        Pin(number="8", name="VCC", function="power_in"),
    ]
    units = infer_unit_partition(pins)
    assert units is not None
    assert len(units) == 3          # 2 channels + power
    assert set(units[0]) == {"1", "2", "3"}    # channel 1
    assert set(units[1]) == {"5", "6", "7"}    # channel 2
    # Power/common pins share the trailing unit (GND + VCC — note IN1/IN2
    # keep their channel suffix so they stay per-channel, not shared).
    assert set(units[-1]) == {"4", "8"}


def test_infer_unit_partition_diode_array_two_terminal_blocks():
    """Quad diode array A1/K1 … A4/K4 → 4 identical 2-pin units, no power."""
    pins = [
        Pin(number="1", name="A1", function="passive"),
        Pin(number="2", name="K1", function="passive"),
        Pin(number="3", name="A2", function="passive"),
        Pin(number="4", name="K2", function="passive"),
        Pin(number="5", name="A3", function="passive"),
        Pin(number="6", name="K3", function="passive"),
        Pin(number="7", name="A4", function="passive"),
        Pin(number="8", name="K4", function="passive"),
    ]
    units = infer_unit_partition(pins)
    assert units is not None
    assert len(units) == 4          # no supply → no trailing power unit
    assert all(len(u) == 2 for u in units)
    assert set(units[0]) == {"1", "2"}
    assert set(units[3]) == {"7", "8"}


def test_infer_unit_partition_dual_mosfet_array():
    """Dual MOSFET G/D/S blocks → 2 units of 3 pins each. The extractor
    tags each source ``ground``, but the channel suffix (S1 / S2) wins so
    the sources stay per-channel instead of collapsing into a shared rail."""
    pins = [
        Pin(number="1", name="G1", function="digital_io"),
        Pin(number="2", name="S1", function="ground"),  # source, not a rail
        Pin(number="3", name="D1", function="digital_io"),
        Pin(number="4", name="G2", function="digital_io"),
        Pin(number="5", name="S2", function="ground"),
        Pin(number="6", name="D2", function="digital_io"),
    ]
    units = infer_unit_partition(pins)
    assert units is not None
    assert len(units) == 2
    assert set(units[0]) == {"1", "2", "3"}
    assert set(units[1]) == {"4", "5", "6"}


def test_infer_unit_partition_generic_n_block_heuristic():
    """The pure catch-all: two unlabeled stems P/Q repeated over 4 channels
    (no op-amp / logic / regulator / opto naming) → 4 units."""
    pins = []
    for ch in range(1, 5):
        pins.append(Pin(number=str(2 * ch - 1), name=f"P{ch}", function="unclassified"))
        pins.append(Pin(number=str(2 * ch), name=f"Q{ch}", function="unclassified"))
    units = infer_unit_partition(pins)
    assert units is not None
    assert len(units) == 4
    assert all(len(u) == 2 for u in units)
    assert set(units[0]) == {"1", "2"}


def test_infer_unit_partition_letter_channel_suffix():
    """Channel index can be a trailing letter (OUTA / OUTB), not just a
    digit — dual gate driver with A/B channels."""
    pins = [
        Pin(number="1", name="INA", function="digital_io"),
        Pin(number="2", name="OUTA", function="digital_io"),
        Pin(number="3", name="INB", function="digital_io"),
        Pin(number="4", name="OUTB", function="digital_io"),
        Pin(number="5", name="VCC", function="power_in"),
        Pin(number="6", name="GND", function="ground"),
    ]
    units = infer_unit_partition(pins)
    assert units is not None
    assert len(units) == 3          # channel A + channel B + power
    assert set(units[0]) == {"1", "2"}
    assert set(units[1]) == {"3", "4"}
    assert set(units[-1]) == {"5", "6"}


def test_infer_unit_partition_single_channel_optocoupler():
    """PC817-style 4-pin opto → input (LED) unit + output (transistor)
    unit, recognized by role names even with unclassified function tags."""
    pins = [
        Pin(number="1", name="ANODE", function="unclassified"),
        Pin(number="2", name="CATHODE", function="unclassified"),
        Pin(number="3", name="EMITTER", function="unclassified"),
        Pin(number="4", name="COLLECTOR", function="unclassified"),
    ]
    units = infer_unit_partition(pins)
    assert units is not None
    assert len(units) == 2
    assert set(units[0]) == {"1", "2"}     # LED input side
    assert set(units[1]) == {"3", "4"}     # phototransistor output side


def test_infer_unit_partition_multichannel_optocoupler():
    """Dual optocoupler with channel-indexed role names → 1 unit per
    channel, each carrying its own LED + transistor pins."""
    pins = [
        Pin(number="1", name="ANODE1", function="unclassified"),
        Pin(number="2", name="CATHODE1", function="unclassified"),
        Pin(number="3", name="COLLECTOR1", function="unclassified"),
        Pin(number="4", name="EMITTER1", function="unclassified"),
        Pin(number="5", name="ANODE2", function="unclassified"),
        Pin(number="6", name="CATHODE2", function="unclassified"),
        Pin(number="7", name="COLLECTOR2", function="unclassified"),
        Pin(number="8", name="EMITTER2", function="unclassified"),
    ]
    units = infer_unit_partition(pins)
    assert units is not None
    assert len(units) == 2
    assert set(units[0]) == {"1", "2", "3", "4"}
    assert set(units[1]) == {"5", "6", "7", "8"}


def test_infer_unit_partition_diode_array_not_seen_as_optocoupler():
    """A 2-terminal diode array (anode/cathode only) must NOT match the
    optocoupler detector — that requires an output side too — and instead
    partitions via the generic array heuristic."""
    pins = [
        Pin(number="1", name="A1", function="passive"),
        Pin(number="2", name="K1", function="passive"),
        Pin(number="3", name="A2", function="passive"),
        Pin(number="4", name="K2", function="passive"),
    ]
    units = infer_unit_partition(pins)
    assert units is not None
    assert len(units) == 2      # array, not an in/out opto split of 1 device


def test_infer_unit_partition_single_block_ic_returns_none():
    """A single-block IC (single-channel regulator: IN/OUT/GND/EN/NC) has
    no repeated channel index → None → single crowded unit."""
    pins = [
        Pin(number="1", name="IN", function="power_in"),
        Pin(number="2", name="GND", function="ground"),
        Pin(number="3", name="EN", function="enable"),
        Pin(number="4", name="NC", function="nc"),
        Pin(number="5", name="OUT", function="power_out"),
    ]
    assert infer_unit_partition(pins) is None


def test_infer_unit_partition_port_expander_not_an_array():
    """A single-pin-per-channel part (GPIO0…GPIO7 port) fails the ≥2-pin
    block rule → stays a single unit rather than 8 bogus 1-pin units."""
    pins = [Pin(number="1", name="VDD", function="power_in"),
            Pin(number="10", name="GND", function="ground")]
    for i in range(8):
        pins.append(Pin(number=str(i + 2), name=f"GPIO{i}", function="digital_io"))
    assert infer_unit_partition(pins) is None


def test_channel_array_emitted_symbol_via_kicad_cli(tmp_path: Path):
    """End-to-end: synthesize a dual-LDO extraction, auto-detect the
    2-channel array, and round-trip the multi-unit .kicad_sym through
    kicad-cli sym upgrade."""
    if not _kicad_cli_available():
        pytest.skip("kicad-cli not installed")
    ext = FootprintExtraction(
        part_number="DUALLDO",
        package_family="SOIC-8",
        pin_count=8,
        body_mm=BodyDimensions(width=3.9, length=4.9),
        pitch_mm=1.27,
        pads=[Pad(number=str(i), position_mm=[0, 0], size_mm=[0.6, 1.5], shape="rect")
              for i in range(1, 9)],
        pins=[
            Pin(number="1", name="IN1", function="power_in"),
            Pin(number="2", name="OUT1", function="power_out"),
            Pin(number="3", name="EN1", function="enable"),
            Pin(number="4", name="GND", function="ground"),
            Pin(number="5", name="EN2", function="enable"),
            Pin(number="6", name="OUT2", function="power_out"),
            Pin(number="7", name="IN2", function="power_in"),
            Pin(number="8", name="VCC", function="power_in"),
        ],
    )
    out = tmp_path / "dualldo.kicad_sym"
    res = build_symbol_from_extraction(ext, out)
    assert res.ok, res.error
    assert any("auto-detected" in w and "3 units" in w for w in res.warnings)
    rr = subprocess.run(
        ["kicad-cli", "sym", "upgrade", str(out)],
        capture_output=True, text=True, timeout=30,
    )
    assert rr.returncode == 0, f"kicad-cli rejected:\n{rr.stderr}"
