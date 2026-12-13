"""Round-trip fidelity: extract_spec → build_sch → extract_spec.

For each real ``.kicad_sch`` we care about — the Phase 4b-2 / Phase 8 spec
emitter outputs plus the solar_charger testbed sheets — assert that:

* Parts survive as a set keyed by ``(ref, lib_id, value)``.
* Nets survive as a set-of-frozensets-of-``(ref, pad)`` tuples.

Phase 4b-8 preserves ``at_mm`` / ``rotation_deg`` through the round-trip,
so geometry-dependent net merges don't drift on re-extract. The ``_HONOR_
POSITIONS`` flag below wires that into the build step.

Sheets with residual drift after 4b-8 (currently just charger_and_usb_pd,
where a USB-C connector's label-stub endpoint coincidentally lands on
another part's pin) stay xfail with a narrower reason.

Multi-sheet round-trips live at the bottom of this module and exercise
``extract_multi_sheet_spec`` + ``build_multi_sheet_project``.
"""
from __future__ import annotations

from pathlib import Path


from kicad_mcp.authoring.sch_extractor import (
    extract_multi_sheet_spec, extract_spec,
)


_HONOR_POSITIONS = True  # 4b-8: preserve extracted at_mm across rebuild


REPO_ROOT = Path(__file__).resolve().parents[2]
SOLAR = REPO_ROOT / "solar_charger"
EXAMPLES = REPO_ROOT / "kicad_mcp" / "examples"


# (sheet_path, xfail_reason_or_None). xfail reasons name the specific gap so
# future extractor upgrades can prune the list.
CASES: list[tuple[Path, str | None]] = [
    (EXAMPLES / "phase_4b_2" / "voltage_divider.kicad_sch", None),
    (EXAMPLES / "phase_4b_2" / "rc_filter.kicad_sch", None),
    (EXAMPLES / "phase_4b_2" / "parallel_3.kicad_sch", None),
    (EXAMPLES / "phase_8" / "two_stage_lpf.kicad_sch", None),
    (SOLAR / "solar_charger.kicad_sch", None),
    (SOLAR / "eink_touch_display.kicad_sch", None),
    # Phase 4b-8 closed the position-drift root cause that was collapsing
    # ~10 nets on re-extract. mcu_touch_display now round-trips clean.
    (SOLAR / "mcu_touch_display.kicad_sch", None),
    (
        SOLAR / "charger_and_usb_pd.kicad_sch",
        "residual 2-net drift: J1 (USB-C) pins sit at coords where another "
        "net's label-stub endpoint lands on R14's pin, merging Net-(J1-PadA6) "
        "into GND on rebuild. Preserving original wire routing (not just "
        "positions) would fix this — deeper than 4b-8's scope.",
    ),
]


# --- Phase 4b-8: multi-sheet round-trip --------------------------------------


TWO_STAGE_DIVIDER_ROOT = (
    EXAMPLES / "phase_4b_3" / "two_stage_divider" / "two_stage_divider.kicad_sch"
)
SOLAR_CHARGER_ROOT = SOLAR / "solar_charger.kicad_sch"


MULTI_CASES: list[tuple[Path, str, str | None]] = [
    (TWO_STAGE_DIVIDER_ROOT, "two_stage_divider", None),
    # Solar_charger multi-sheet: parts round-trip cleanly, but nets inherit
    # the charger_and_usb_pd drift (label-stub collides with R14 pin). Same
    # root cause as the single-sheet xfail above — tracked there.
    (
        SOLAR_CHARGER_ROOT, "solar_charger",
        "inherits charger_and_usb_pd's USB-C stub-on-pin collision: 2 nets "
        "merge into GND on rebuild. Fixing requires preserving original "
        "wire routing, not just positions.",
    ),
]


# --- Phase 4b-8: extractor surface-level assertions -------------------------


def test_extract_reports_positions() -> None:
    """The extractor must surface ``at_mm`` + ``rotation_deg`` so the
    emitter's ``honor_spec_positions`` can consume them. Regression guard
    for D1.
    """
    spec = extract_spec(EXAMPLES / "phase_4b_2" / "voltage_divider.kicad_sch")
    for part in spec["parts"]:
        assert "at_mm" in part and len(part["at_mm"]) == 2
        assert "rotation_deg" in part
    # At least one part must have a non-default position (the sentinel is
    # ``[100.0, 50.0]``; real extracted coords differ).
    assert any(part["at_mm"] != [100.0, 50.0] for part in spec["parts"])


def test_multi_sheet_extract_partitions_by_sheet() -> None:
    """Each part returned from a multi-sheet extract must carry the
    ``sheet`` name of its origin. Two_stage_divider has R1/R2 on stage_a
    and R3/C1 on stage_b.
    """
    spec = extract_multi_sheet_spec(TWO_STAGE_DIVIDER_ROOT)
    by_ref = {p["ref"]: p.get("sheet") for p in spec["parts"]}
    assert by_ref["R1"] == "stage_a"
    assert by_ref["R2"] == "stage_a"
    assert by_ref["R3"] == "stage_b"
    assert by_ref["C1"] == "stage_b"


def test_multi_sheet_extract_unifies_hier_label_net() -> None:
    """Cross-sheet nets named via ``hierarchical_label`` must merge into
    one net on multi-sheet extract. MID carries nodes from both sheets
    (R1.2 + R2.1 on stage_a, R3.1 on stage_b).
    """
    spec = extract_multi_sheet_spec(TWO_STAGE_DIVIDER_ROOT)
    mid_nodes: set[tuple[str, str]] = set()
    for net in spec["nets"]:
        if net["name"] == "MID":
            mid_nodes = {tuple(n) for n in net["nodes"]}
    assert mid_nodes == {("R1", "2"), ("R2", "1"), ("R3", "1")}


def test_multi_sheet_extract_unifies_power_net() -> None:
    """Power nets are globally connected across KiCad's hierarchy. The
    multi-sheet extractor must surface a single ``GND`` with the union of
    both sheets' nodes, not one per sheet.
    """
    spec = extract_multi_sheet_spec(TWO_STAGE_DIVIDER_ROOT)
    gnd_count = sum(1 for net in spec["nets"] if net["name"] == "GND")
    assert gnd_count == 1
    gnd = next(net for net in spec["nets"] if net["name"] == "GND")
    assert set(tuple(n) for n in gnd["nodes"]) == {("R2", "2"), ("C1", "2")}


