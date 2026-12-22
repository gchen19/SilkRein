"""SR-390 led_indicator — LED+R chains; the BANK is the drawn artifact.

The scope rule from SR-390's audit: single-chain machinery already exists
(stat_fanout lever, _detect_indicator_motif) — this Primitive detects every
chain (variant recorded) but DRAWS only banks (≥2 chains sharing driver +
rail). That bank gate is also the corpus byte-safety proof: every
LED-carrying corpus fixture has exactly one Device:LED (measured), so the
drawer is silent corpus-wide — pinned per fixture below.

The bank acceptance is alignment, not just lex: even horizontal pitch,
identical per-chain geometry (modulo the measured two-row zigzag), shared
rail.
"""
from __future__ import annotations

import copy
import tempfile
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch_gd.verification import golden
from tests._stat_led_parallel import bq25622_with_led_parallel_to_stat

SRC, SNK, BANK = "led_single_source", "led_single_sink", "led_bank4"
ALL = (SRC, SNK, BANK)


def _ctx(spec: dict):
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch.geometry import pin_world_position
    from kicad_mcp.authoring.sch_gd._util import _assign_extra_units, _catalog_for
    from kicad_mcp.authoring.sch_gd.layer2_templates.primitive import TemplateContext

    circuit = parse_spec(spec, strict=False)
    catalog = _catalog_for(circuit, spec.get("_lib_symbols", {}))
    parts = {p.ref: p for p in circuit.parts}
    try:
        _assign_extra_units(parts, circuit, catalog)
    except Exception:
        pass

    def pin_world(ref, pad):
        p = parts.get(ref)
        if p is None:
            return None
        try:
            return pin_world_position(p, pad, catalog)
        except Exception:
            return None

    return TemplateContext(
        circuit=circuit, catalog=catalog, part_at=parts, pin_world=pin_world,
        symbol_of=lambda r: parts[r].symbol if r in parts else None)


def _prim():
    from kicad_mcp.authoring.sch_gd.layer2_templates.led_indicator import (
        LedIndicatorPrimitive)
    return LedIndicatorPrimitive()


@pytest.mark.parametrize("fx", ALL)
def test_fixture_present(fx):
    assert (golden.CORPUS / fx / "spec.json").exists()


# ---------------------------------------------------------------------------
# detection: variants + the bank gate
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("fx,variant", [(SRC, "source"), (SNK, "sink")])
def test_single_detected_not_drawn(fx, variant):
    prim = _prim()
    ctx = _ctx(golden.load_spec(fx))
    (m,) = prim.detect(ctx)
    assert m.meta["variant"] == variant
    assert m.meta["bank"] is False
    loc = prim.emit(m, ctx)
    assert not loc.placed_parts and not loc.wires and not loc.handled_nets


def test_bank_detected_and_drawn():
    prim = _prim()
    ctx = _ctx(golden.load_spec(BANK))
    ms = prim.detect(ctx)
    assert len(ms) == 4
    assert all(m.meta["bank"] and m.meta["bank_size"] == 4 for m in ms)
    for m in ms:
        loc = prim.emit(m, ctx)
        assert set(loc.placed_parts) == set(m.member_refs)
        assert loc.handled_nets == {m.meta["drive_net"], m.meta["mid"]}
        assert "GND" not in loc.handled_nets and "+3V3" not in loc.handled_nets


def test_bank_needs_shared_driver_and_rail():
    """Splitting one cathode onto a different net shrinks the bank. (AGND is
    not in the recognized rail table here, so D4's chain doesn't detect at
    all — the remaining three still form a bank; either way D4 is out.)"""
    spec = copy.deepcopy(golden.load_spec(BANK))
    for n in spec["nets"]:
        if n["name"] == "GND":
            n["nodes"] = [nd for nd in n["nodes"] if nd[0] != "D4"]
    spec["nets"].append({"name": "AGND", "nodes": [["D4", "1"]]})
    ms = _prim().detect(_ctx(spec))
    assert sorted(m.meta["bank_size"] for m in ms) == [3, 3, 3]
    assert all(m.meta["led"] != "D4" for m in ms)


def test_chain_strictness_mid_node():
    """A tap on the mid node (anything beyond {R, LED}) kills the chain."""
    spec = copy.deepcopy(golden.load_spec(SRC))
    spec["parts"].append({
        "ref": "C9", "value": "100nF", "symbol": "Device:C",
        "footprint": "Capacitor_SMD:C_0402_1005Metric", "subsystem": "indicators",
        "sheet": "main", "at_mm": [104.0, 100.0], "purpose": "stray tap"})
    for n in spec["nets"]:
        if n["name"] == "LED_A":
            n["nodes"].append(["C9", "1"])
        if n["name"] == "GND":
            n["nodes"].append(["C9", "2"])
    assert _prim().detect(_ctx(spec)) == []


# ---------------------------------------------------------------------------
# corpus byte-safety: detect-only on every LED-carrying fixture
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("fx,n_chains", [
    ("indicator_not_anchored", 0),
    ("regulator_with_fb_and_indicator", 1),
    ("mosfet_gate_drive", 1),
    # 0 -> 1 with #366: the LED is now in series between R3 and the open-drain STAT
    # pin, a sink chain; it used to sit parallel to the pin (its own test below).
    ("bq25622_charger", 1),
])
def test_corpus_fixtures_never_drawn(fx, n_chains):
    """Every LED-carrying corpus fixture has ONE Device:LED (measured
    2026-07-21) ⇒ no bank ⇒ zero emission. If a fixture ever grows a second
    chain this fails and the byte-safety claim must be re-measured."""
    prim = _prim()
    ctx = _ctx(golden.load_spec(fx))
    ms = prim.detect(ctx)
    assert len(ms) == n_chains
    for m in ms:
        assert m.meta["bank"] is False
        loc = prim.emit(m, ctx)
        assert not loc.placed_parts and not loc.handled_nets


def test_led_parallel_to_a_status_pin_is_not_a_chain():
    """R, LED and the IC pin on ONE net is not a series R + LED chain. Until #366 the
    corpus carried that shape as ``bq25622_charger``; the test builds it now."""
    assert _prim().detect(_ctx(bq25622_with_led_parallel_to_stat())) == []


# ---------------------------------------------------------------------------
# bank alignment — the SR-390 acceptance criterion
# ---------------------------------------------------------------------------

def test_bank_alignment_even_pitch_shared_rail():
    """Even horizontal pitch; identical chain geometry modulo the measured
    two-row zigzag (a flat row of 4 GND glyphs chains into a
    dense_anchor_cluster HARD — same measurement as SR-393); shared GND rail.
    Verified on FINAL pipeline positions, not just the emission."""
    from kicad_mcp.authoring.sch_gd.glue import run_on_spec

    res = run_on_spec(golden.load_spec(BANK))
    parts = {p.ref: p for p in (res.parts.values() if isinstance(res.parts, dict)
                                else res.parts)}
    r_xs = sorted(parts[f"R{i}"].at_mm[0] for i in (1, 2, 3, 4))
    pitches = {round(b - a, 2) for a, b in zip(r_xs, r_xs[1:])}
    assert pitches == {7.62}, f"uneven pitch: {r_xs}"
    for i in (1, 2, 3, 4):
        rx, ry = parts[f"R{i}"].at_mm
        dx, dy = parts[f"D{i}"].at_mm
        assert abs(dx - rx) < 0.01              # LED directly under its R
        assert abs((dy - ry) - 12.7) < 0.01     # identical chain geometry
    r_ys = {round(parts[f"R{i}"].at_mm[1], 2) for i in (1, 2, 3, 4)}
    assert len(r_ys) == 2                       # the two-row zigzag


# Named work items (the corpus floor's KNOWN_LETHAL_CARRIERS idiom, SR-1534-SR-1536,
# 2026-09-08): the ink-priced ruler found the fixture is NOT clean — the defect
# is real ink the pad-strip structural demotion hid, and the emitter must clear
# it. A fixture listed here xfails with its defect named; fixing the emitter
# turns the xfail into a pass and the entry is deleted. Never a silent
# assertion change.
KNOWN_LETHAL_HARD_CARRIERS: dict[str, str] = {
    SNK: (
        "led_single_sink: the STAT net label's text is printed straight across "
        "D1's diode symbol — HARD label_inside_body, 6.80 mm² of text at "
        "(128.8, 118.9); render: renders/schematic/2026-09-08/1534-scorer-rules/"
        "adj_led_single_sink_0.png. Emitter lane: the sink LED's label must be "
        "justified away from the body (label_outward_justify does not fire here)."
    ),
}


@pytest.mark.parametrize("fx", ALL)
def test_fixture_is_clean(fx):
    if fx in KNOWN_LETHAL_HARD_CARRIERS:
        pytest.xfail(f"named work item: {KNOWN_LETHAL_HARD_CARRIERS[fx]}")
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.glue import run_on_spec
    from kicad_mcp.authoring.sch_gd.serialize import serialize
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose

    spec = golden.load_spec(fx)
    res = run_on_spec(spec)
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "c.kicad_sch"
        p.write_text(serialize(res.geometry, res.parts, res.catalog,
                               **golden.SERIALIZE_KW))
        lex = tuple(diagnose(p, parse_spec(spec, strict=False))["lex"])
    assert lex[:2] == (0, 0), f"{fx} carries lethal/HARD: {lex}"
