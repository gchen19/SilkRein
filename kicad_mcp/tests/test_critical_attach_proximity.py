"""Critical-net proximity rule: the boundary_score `critical_attach_far`
kind + the pin-aware K11 decoupler snap.

The rule (user-stated 2026-05-24): impedance-critical parts must be placed
near the pin they attach to — decouplers near their power pin, crystals/
oscillators (+ load caps) near the OSC pins — because the schematic
placement carries that intent to PCB layout. boundary_score was blind to
it (no overlap = no violation); this exercises the new detector and the
K11 fix that produces the good placement.
"""
import json
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb_writer import PartSpec, NetSpec
from kicad_mcp.authoring.sch.boundary_score import (
    Tier,
    ViolationKind,
    derive_critical_attachments,
    score_pool,
)
from kicad_mcp.authoring.sch.geometry import pin_world_position
from kicad_mcp.authoring.sch.obstacle_pool import ObstaclePool
from kicad_mcp.authoring.sch.placement.decoupler_snap import (
    snap_decouplers_to_consumers,
)
from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog

FIXTURES = Path(__file__).parent / "datasets" / "hand_authored_references"


# ----------------------------------------------------------------
# Scorer: derive_critical_attachments + critical_attach_far
# ----------------------------------------------------------------

def _kinds(score, tier=None):
    return [v for v in score.all()
            if v.kind == ViolationKind.CRITICAL_ATTACH_FAR
            and (tier is None or v.tier == tier)]


def test_decoupler_far_from_power_pin_flags_soft():
    # Cap C1 (pin1=VDD, pin2=GND) 30 mm from U1's only Vcc pin.
    parts = [
        {"ref": "U1", "value": "IC", "symbol": "X:IC"},
        {"ref": "C1", "value": "100nF", "symbol": "Device:C"},
    ]
    nets = [
        {"name": "VDD", "nodes": [["U1", "1"], ["C1", "1"]]},
        {"name": "GND", "nodes": [["U1", "8"], ["C1", "2"]]},
        # pad out U1 so it counts as an IC (>=3 net memberships)
        {"name": "A", "nodes": [["U1", "2"]]},
        {"name": "B", "nodes": [["U1", "3"]]},
    ]
    pin_xy = {"U1.0": (0.0, 0.0), "C1.0": (30.0, 0.0)}  # 0-based: pin1->.0
    atts = derive_critical_attachments(parts, nets, pin_xy)
    assert len(atts) == 1
    assert atts[0].klass == "decoupler" and atts[0].tier == Tier.SOFT

    score = score_pool(ObstaclePool(), critical_attachments=atts)
    viol = _kinds(score, Tier.SOFT)
    assert len(viol) == 1
    assert "C1" in viol[0].description and "U1" in viol[0].description


def test_decoupler_close_to_pin_passes():
    parts = [
        {"ref": "U1", "value": "IC", "symbol": "X:IC"},
        {"ref": "C1", "value": "100nF", "symbol": "Device:C"},
    ]
    nets = [
        {"name": "VDD", "nodes": [["U1", "1"], ["C1", "1"]]},
        {"name": "GND", "nodes": [["U1", "8"], ["C1", "2"]]},
        {"name": "A", "nodes": [["U1", "2"]]},
        {"name": "B", "nodes": [["U1", "3"]]},
    ]
    pin_xy = {"U1.0": (0.0, 0.0), "C1.0": (5.0, 0.0)}  # 5 mm — within 20
    atts = derive_critical_attachments(parts, nets, pin_xy)
    assert score_pool(ObstaclePool(), critical_attachments=atts).lex_tuple() == (0, 0, 0, 0)


def test_oscillator_far_is_hard():
    parts = [
        {"ref": "U1", "value": "MCU", "symbol": "X:MCU"},
        {"ref": "Y1", "value": "12MHz", "symbol": "Device:Crystal"},
    ]
    nets = [
        {"name": "XTAL1", "nodes": [["U1", "5"], ["Y1", "1"]]},
        {"name": "XTAL2", "nodes": [["U1", "6"], ["Y1", "2"]]},
        {"name": "A", "nodes": [["U1", "1"]]},
        {"name": "B", "nodes": [["U1", "2"]]},
    ]
    # Y1 25 mm from the OSC pins.
    pin_xy = {
        "U1.4": (0.0, 0.0), "U1.5": (0.0, 2.5),   # pins 5,6 (0-based)
        "Y1.0": (25.0, 0.0), "Y1.1": (25.0, 2.5),
    }
    atts = derive_critical_attachments(parts, nets, pin_xy)
    osc = [a for a in atts if a.klass == "oscillator"]
    assert osc and all(a.tier == Tier.HARD for a in osc)
    score = score_pool(ObstaclePool(), critical_attachments=atts)
    assert len(_kinds(score, Tier.HARD)) >= 1


# SR-2019 — the reduced rs485_node supply/clock block: a ferrite bead feeding
# the MCU's AVCC pin beside the real crystal. "600R@100MHz" is the bead's
# impedance AT a frequency; ``"hz" in value`` read it as a crystal.
_BEAD_PARTS = [
    {"ref": "U1", "value": "ATmega328P-A", "symbol": "MCU_Microchip_ATmega:ATmega328P-A"},
    {"ref": "Y1", "value": "16MHz", "symbol": "Device:Crystal"},
    {"ref": "L1", "value": "600R@100MHz", "symbol": "Device:FerriteBead"},
    {"ref": "C1", "value": "22pF", "symbol": "Device:C"},
    {"ref": "C2", "value": "22pF", "symbol": "Device:C"},
    {"ref": "C3", "value": "100nF", "symbol": "Device:C"},
    {"ref": "C5", "value": "100nF", "symbol": "Device:C"},
    {"ref": "C9", "value": "10uF", "symbol": "Device:C"},
]
_BEAD_NETS = [
    {"name": "+5V", "nodes": [["C9", "1"], ["U1", "4"], ["C3", "1"], ["L1", "1"]]},
    {"name": "AVCC", "nodes": [["L1", "2"], ["U1", "18"], ["C5", "1"]]},
    {"name": "XTAL1", "nodes": [["U1", "7"], ["Y1", "1"], ["C1", "1"]]},
    {"name": "XTAL2", "nodes": [["U1", "8"], ["Y1", "2"], ["C2", "1"]]},
    {"name": "GND", "nodes": [["U1", "3"], ["C1", "2"], ["C2", "2"], ["C3", "2"],
                              ["C5", "2"], ["C9", "2"]]},
]
# Everything 50 mm from U1, so any relationship the rule derives also fires.
_BEAD_PIN_XY = {
    "U1.3": (0.0, 0.0), "U1.4": (0.0, 2.5), "U1.18": (0.0, 5.0),
    "U1.7": (0.0, 7.5), "U1.8": (0.0, 10.0),
    "Y1.1": (50.0, 7.5), "Y1.2": (50.0, 10.0),
    "C1.1": (100.0, 7.5), "C2.1": (100.0, 10.0),
    "L1.1": (50.0, 2.5), "L1.2": (50.0, 5.0),
    "C3.1": (100.0, 0.0), "C5.1": (100.0, 5.0), "C9.1": (100.0, 2.5),
}


def test_ferrite_bead_rated_at_a_frequency_is_not_an_oscillator():
    """SR-2019: 7 phantom HARDs on rs485_node — "oscillator L1 is 22.5 mm from
    U1", "load_cap C9 is 129.6 mm from L1" — for a bead and +5V decoupling."""
    atts = derive_critical_attachments(_BEAD_PARTS, _BEAD_NETS, _BEAD_PIN_XY)
    by_klass = {}
    for a in atts:
        by_klass.setdefault(a.klass, set()).add((a.comp_ref, a.anchor_ref))
    # The real crystal block is still recognised, both legs + both load caps.
    assert by_klass["oscillator"] == {("Y1", "U1")}
    assert by_klass["load_cap"] == {("C1", "Y1"), ("C2", "Y1")}
    assert sum(a.klass == "oscillator" for a in atts) == 2
    # The bead's rails are supply rails again: their caps are decouplers of
    # U1 (SOFT), which the oscillator reading had also been suppressing.
    assert by_klass["decoupler"] == {("C3", "U1"), ("C5", "U1"), ("C9", "U1")}
    assert all(a.tier == Tier.SOFT for a in atts if a.klass == "decoupler")
    score = score_pool(ObstaclePool(), critical_attachments=atts)
    hard = _kinds(score, Tier.HARD)
    assert sorted(v.items for v in hard) == [
        ("C1", "Y1"), ("C2", "Y1"), ("Y1", "U1"), ("Y1", "U1")]


@pytest.mark.parametrize("value, expected", [
    ("16MHz", True), ("32.768kHz", True), ("8 MHz", True),
    ("12MHz 18pF", True), ("ABM8-16.000MHZ-B2-T", True),
    ("600R@100MHz", False), ("120R @ 100 MHz", False),
    ("100nF", False), ("10uH", False), ("", False), (None, False),
])
def test_value_is_frequency(value, expected):
    from kicad_mcp.authoring.sch.crystal_predicate import value_is_frequency
    assert value_is_frequency(value) is expected


def test_crystal_known_only_by_its_frequency_value_is_still_an_oscillator():
    """The value fallback survives SR-2019: no crystal symbol, no Y/X ref."""
    parts = [{"ref": "U1", "value": "MCU", "symbol": "X:MCU"},
             {"ref": "Q1", "value": "8 MHz", "symbol": "X:TwoPin"}]
    nets = [{"name": "OSC_IN", "nodes": [["U1", "5"], ["Q1", "1"]]},
            {"name": "OSC_OUT", "nodes": [["U1", "6"], ["Q1", "2"]]},
            {"name": "A", "nodes": [["U1", "1"]]}]
    pin_xy = {"U1.5": (0.0, 0.0), "U1.6": (0.0, 2.5),
              "Q1.1": (25.0, 0.0), "Q1.2": (25.0, 2.5)}
    atts = derive_critical_attachments(parts, nets, pin_xy)
    assert [a.klass for a in atts] == ["oscillator", "oscillator"]


def test_bulk_cap_gets_relaxed_threshold():
    # A 10 µF bulk cap at 30 mm passes (bulk threshold 40), but the same
    # geometry as a 100 nF bypass cap would flag.
    parts = [
        {"ref": "U1", "value": "IC", "symbol": "X:IC"},
        {"ref": "Cb", "value": "10uF", "symbol": "Device:C"},
    ]
    nets = [
        {"name": "VDD", "nodes": [["U1", "1"], ["Cb", "1"]]},
        {"name": "GND", "nodes": [["U1", "8"], ["Cb", "2"]]},
        {"name": "A", "nodes": [["U1", "2"]]},
        {"name": "B", "nodes": [["U1", "3"]]},
    ]
    pin_xy = {"U1.0": (0.0, 0.0), "Cb.0": (30.0, 0.0)}
    atts = derive_critical_attachments(parts, nets, pin_xy)
    assert atts[0].threshold_mm == 40.0
    assert score_pool(ObstaclePool(), critical_attachments=atts).lex_tuple() == (0, 0, 0, 0)


def test_derive_accepts_dataclass_spec():
    parts = [
        PartSpec(ref="U1", value="IC", footprint="QFN", properties={}, symbol="X:IC"),
        PartSpec(ref="C1", value="100nF", footprint="0402", properties={}, symbol="Device:C"),
    ]
    nets = [
        NetSpec(name="VDD", nodes=[("U1", "1"), ("C1", "1")]),
        NetSpec(name="GND", nodes=[("U1", "8"), ("C1", "2")]),
        NetSpec(name="A", nodes=[("U1", "2")]),
        NetSpec(name="B", nodes=[("U1", "3")]),
    ]
    pin_xy = {"U1.0": (0.0, 0.0), "C1.0": (30.0, 0.0)}
    atts = derive_critical_attachments(parts, nets, pin_xy)
    assert len(atts) == 1 and atts[0].comp_ref == "C1"


def test_bare_pool_scoring_unchanged_without_attachments():
    # No attachments passed -> the kind never fires.
    score = score_pool(ObstaclePool())
    assert all(v.kind != ViolationKind.CRITICAL_ATTACH_FAR for v in score.all())


# ----------------------------------------------------------------
# K11 pin-aware snap: caps spread to their own Vcc pin (Y + side)
# ----------------------------------------------------------------

def _four_sided_catalog():
    spec = json.loads((FIXTURES / "four_sided_chip" / "spec.json").read_text())
    return SymbolCatalog(preloaded=spec["_lib_symbols"]), spec


def _mk_part(ref, symbol, at, role=None):
    return PartSpec(ref=ref, value="x", footprint="f", properties={},
                    symbol=symbol, at_mm=at, role=role)


def test_k11_pin_aware_spreads_caps_to_distinct_vcc_pins():
    """four_sided_chip: 4 caps stacked at one point should fan out to the
    chip's 4 Vcc pins (different Y AND different side) when a catalog is
    supplied."""
    catalog, spec = _four_sided_catalog()
    qfn = "QFN16_SYM:QFN16"
    u1 = _mk_part("U1", qfn, (100.0, 95.0))
    # All four decouplers START stacked (the Y-blind bug's symptom).
    caps = {f"C{i}": _mk_part(f"C{i}", "Device:C", (115.0, 95.0)) for i in range(1, 5)}
    parts_by_ref = {"U1": u1, **caps}
    refs = list(parts_by_ref)
    nets = [
        NetSpec(name="VCC", nodes=[("U1", "3"), ("U1", "6"), ("U1", "10"),
                                   ("U1", "15"), ("C1", "1"), ("C2", "1"),
                                   ("C3", "1"), ("C4", "1")]),
        NetSpec(name="GND", nodes=[("U1", "2"), ("U1", "7"), ("U1", "11"),
                                   ("U1", "14"), ("C1", "2"), ("C2", "2"),
                                   ("C3", "2"), ("C4", "2")]),
    ]
    positions = {r: [p.at_mm[0], p.at_mm[1]] for r, p in parts_by_ref.items()}

    snap_decouplers_to_consumers(
        positions, refs, parts_by_ref, nets, pinned_positions={},
        half_extents={}, catalog=catalog,
    )

    # World tips of U1's 4 Vcc pins.
    vcc_tips = {pn: pin_world_position(u1, pn, catalog) for pn in ("3", "6", "10", "15")}

    # Each cap should now sit within ~7 mm of a Vcc pin tip, and the four
    # caps should map to FOUR DISTINCT pins (one per Vcc pin).
    assigned = {}
    for c in ("C1", "C2", "C3", "C4"):
        cx, cy = positions[c]
        pin, d = min(((pn, ((cx - t[0]) ** 2 + (cy - t[1]) ** 2) ** 0.5)
                      for pn, t in vcc_tips.items()), key=lambda kv: kv[1])
        assigned[c] = pin
        assert d <= 7.5, f"{c} is {d:.1f} mm from nearest Vcc pin {pin}"
    assert len(set(assigned.values())) == 4, f"caps not spread 1:1: {assigned}"

    # And they must no longer be stacked at one point.
    ys = {round(positions[c][1], 1) for c in ("C1", "C2", "C3", "C4")}
    assert len(ys) >= 3


def test_k11_legacy_unchanged_without_catalog():
    """No catalog -> the old body-centre stack-east behaviour: all caps at
    the same X, fanned down in Y by the sibling gap."""
    _, spec = _four_sided_catalog()
    qfn = "QFN16_SYM:QFN16"
    u1 = _mk_part("U1", qfn, (100.0, 95.0))
    caps = {f"C{i}": _mk_part(f"C{i}", "Device:C", (115.0, 95.0)) for i in range(1, 5)}
    parts_by_ref = {"U1": u1, **caps}
    nets = [
        NetSpec(name="VCC", nodes=[("U1", "3"), ("C1", "1"), ("C2", "1"),
                                   ("C3", "1"), ("C4", "1")]),
        NetSpec(name="GND", nodes=[("U1", "2"), ("C1", "2"), ("C2", "2"),
                                   ("C3", "2"), ("C4", "2")]),
    ]
    positions = {r: [p.at_mm[0], p.at_mm[1]] for r, p in parts_by_ref.items()}
    snap_decouplers_to_consumers(
        positions, list(parts_by_ref), parts_by_ref, nets,
        pinned_positions={}, half_extents={}, catalog=None,
    )
    xs = {round(positions[c][0], 2) for c in ("C1", "C2", "C3", "C4")}
    assert len(xs) == 1, "legacy path should stack all caps at one X"
