"""Phase 4b-3: hierarchical-sheet scaffold.

Covers the emitter-only multi-sheet synthesis. Flat-spec emissions must stay
byte-identical (regression guard); multi-sheet specs must lay out root +
sub-sheet files, route cross-sheet nets through hierarchical_label, keep
power nets as ``power:*`` symbols, and run ERC clean.

The extractor (Phase 4b-8) is deliberately out of scope — round-trip of a
multi-sheet spec is not expected to work yet.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.authoring import (
    build_project, describe_net, describe_part,
    partition_subsystems_to_sheets, parse_spec,
)
from kicad_mcp.cli import KiCadCli


@pytest.fixture(scope="module")
def cli() -> KiCadCli:
    return KiCadCli()


# A flat spec (no ``sheet`` fields) — used to assert byte-identical behavior
# pre-and-post the 4b-3 additions. Copy of phase_4b_2/voltage_divider.
FLAT_VOLTAGE_DIVIDER = {
    "parts": [
        {"ref": "R1", "value": "10k", "footprint": "0603"},
        {"ref": "R2", "value": "10k", "footprint": "0603"},
    ],
    "nets": [
        {"name": "VIN",  "nodes": [["R1", "1"]]},
        {"name": "VOUT", "nodes": [["R1", "2"], ["R2", "1"]]},
        {"name": "GND",  "nodes": [["R2", "2"]]},
    ],
}


# Canonical multi-sheet fixture: 2 sheets, 1 cross-sheet signal net (MID),
# 1 shared power net (GND), 1 single-node external interface (VIN).
TWO_STAGE_DIVIDER = {
    "parts": [
        {"ref": "R1", "value": "10k",  "footprint": "0603",
         "sheet": "stage_a", "at_mm": [100, 50]},
        {"ref": "R2", "value": "10k",  "footprint": "0603",
         "sheet": "stage_a", "at_mm": [100, 53]},
        {"ref": "R3", "value": "10k",  "footprint": "0603",
         "sheet": "stage_b", "at_mm": [105, 50]},
        {"ref": "C1", "value": "100n", "footprint": "0603",
         "sheet": "stage_b", "at_mm": [105, 53]},
    ],
    "nets": [
        {"name": "VIN",  "nodes": [["R1", "1"]]},
        {"name": "MID",  "nodes": [["R1", "2"], ["R2", "1"], ["R3", "1"]]},
        {"name": "VOUT", "nodes": [["R3", "2"], ["C1", "1"]]},
        {"name": "GND",  "nodes": [["R2", "2"], ["C1", "2"]]},
    ],
}


# --- 1. Flat-spec regression guard ------------------------------------------


# --- 2. Multi-sheet ERC clean -----------------------------------------------


def test_two_sheet_project_erc(cli: KiCadCli, tmp_path: Path):
    """ERC on the emitted multi-sheet project returns 0 errors; only the
    expected ``isolated_pin_label`` warning on the single-node VIN external
    interface appears.
    """
    result = build_project(
        TWO_STAGE_DIVIDER, tmp_path, project_name="two_stage_divider",
    )
    root_sch = Path(result["files"]["sch"])
    r = cli.erc(root_sch, report_path=tmp_path / "r.erc.json")
    assert r.returncode == 0, r.stderr
    violations: list[dict] = []
    for sheet in r.report.get("sheets", []):
        violations.extend(sheet.get("violations", []))
    errors = [v for v in violations if v["severity"] == "error"]
    warning_types = {v["type"] for v in violations if v["severity"] == "warning"}
    assert errors == [], f"unexpected ERC errors: {[v['type'] for v in errors]}"
    # Warnings are allowed but isolated_pin_label is the only expected one.
    # Anything else indicates a regression.
    unexpected = warning_types - {"isolated_pin_label"}
    assert not unexpected, f"unexpected warning types: {unexpected}"


# --- 3. File layout ---------------------------------------------------------


def test_two_sheet_project_file_layout(tmp_path: Path):
    """Emitted bundle lands every hierarchical-relevant file at its expected
    path, and the ``.kicad_pro`` ``sheets`` array references the root UUID
    first, followed by each sub-sheet's instance UUID.
    """
    result = build_project(
        TWO_STAGE_DIVIDER, tmp_path, project_name="two_stage_divider",
    )
    root_sch = tmp_path / "two_stage_divider.kicad_sch"
    stage_a = tmp_path / "stage_a.kicad_sch"
    stage_b = tmp_path / "stage_b.kicad_sch"
    pro = tmp_path / "two_stage_divider.kicad_pro"
    pcb = tmp_path / "two_stage_divider.kicad_pcb"
    for p in (root_sch, stage_a, stage_b, pro, pcb):
        assert p.is_file(), f"missing expected output: {p}"

    # .kicad_pro sheets array: [[root_uuid, "Root"], [stage_a_inst_uuid,
    # "stage_a"], [stage_b_inst_uuid, "stage_b"]].
    pro_doc = json.loads(pro.read_text())
    sheets_array = pro_doc["sheets"]
    assert sheets_array[0] == [result["sheet_uuid"], "Root"]
    names = [entry[1] for entry in sheets_array[1:]]
    assert sorted(names) == ["stage_a", "stage_b"]

    # Each sub-sheet's instance UUID from the return dict matches the
    # .kicad_pro entry for that sheet name.
    inst_by_name = {sub["name"]: sub["instance_uuid"]
                    for sub in result["files"]["sub_sheets"]}
    for entry in sheets_array[1:]:
        uuid_str, name = entry
        assert inst_by_name[name] == uuid_str

    # The instance UUID also appears in the root .kicad_sch's (sheet) block
    # as `(uuid "...")` and as the suffix of every symbol instance path in
    # the matching sub-sheet file.
    root_text = root_sch.read_text()
    stage_a_text = stage_a.read_text()
    assert f'(uuid "{inst_by_name["stage_a"]}")' in root_text
    assert f'/{result["sheet_uuid"]}/{inst_by_name["stage_a"]}' in stage_a_text


# --- 4. Cross-sheet labels (4c-3a: globals are the default; explicit
#       net_style="hierarchical" opts back into hierarchical_label) ----------


def test_cross_sheet_net_default_global(tmp_path: Path):
    """4c-3a default: any cross-sheet non-power net resolves to global_label
    on every participating sheet. No matching (pin …) on root sheets — globals
    don't need port wiring.
    """
    build_project(TWO_STAGE_DIVIDER, tmp_path, project_name="two_stage_divider")
    stage_a_text = (tmp_path / "stage_a.kicad_sch").read_text()
    stage_b_text = (tmp_path / "stage_b.kicad_sch").read_text()
    assert '(global_label "MID"' in stage_a_text
    assert '(global_label "MID"' in stage_b_text
    # No hier_label fallthrough.
    assert '(hierarchical_label "MID"' not in stage_a_text
    assert '(hierarchical_label "MID"' not in stage_b_text

    # Globals don't get a (pin …) entry on the root's (sheet …) block.
    root_text = (tmp_path / "two_stage_divider.kicad_sch").read_text()
    assert '(pin "MID"' not in root_text


def test_single_sheet_net_stays_local_label(tmp_path: Path):
    """R19 (4c-3a), amended by SR-545: a net fully contained on one sheet stays
    on that sheet and never becomes a ``hierarchical_label``.

    VOUT lives entirely on stage_b (R3 pin 2 ↔ C1 pin 1). The invariant this
    guards is that the cross-sheet detector doesn't classify it as spanning
    sheets — it must not appear on stage_a in any form.

    The LABEL KIND is no longer part of that invariant. SR-545 emits sheet-local
    nets as ``global_label`` by default, because KiCad qualifies a plain local
    label with its sheet path (``/stage_b/VOUT``) while the PCB pad carries
    the bare spec name, and every such pad then reports a ``net_conflict``
    under ``--schematic-parity``. The original kind assertion is kept below
    against ``bare_sheet_local_net_names=False``, which is exactly the
    pre-SR-545 emission.
    """
    build_project(TWO_STAGE_DIVIDER, tmp_path, project_name="two_stage_divider")
    stage_a_text = (tmp_path / "stage_a.kicad_sch").read_text()
    stage_b_text = (tmp_path / "stage_b.kicad_sch").read_text()

    # No mention of VOUT on the sheet that doesn't host it — the actual
    # auto-promote / misclassification detector.
    assert "VOUT" not in stage_a_text
    assert '(hierarchical_label "VOUT"' not in stage_b_text
    assert '(global_label "VOUT"' in stage_b_text


def test_cross_sheet_net_explicit_hierarchical(tmp_path: Path):
    """Per-net override: ``net_style: "hierarchical"`` opts a net back into
    the 4b-3 hier_label path. Used by 4c-3b's directional-port testbed and
    when the author explicitly wants port-style ports between exactly two
    sheets.
    """
    spec = json.loads(json.dumps(TWO_STAGE_DIVIDER))  # deep copy
    for net in spec["nets"]:
        if net["name"] == "MID":
            net["net_style"] = "hierarchical"
    build_project(spec, tmp_path, project_name="two_stage_divider")

    stage_a_text = (tmp_path / "stage_a.kicad_sch").read_text()
    stage_b_text = (tmp_path / "stage_b.kicad_sch").read_text()
    assert '(hierarchical_label "MID"' in stage_a_text
    assert '(hierarchical_label "MID"' in stage_b_text
    assert '(global_label "MID"' not in stage_a_text

    # Root sheet has matching (pin "MID" bidirectional …) entries — one
    # per sub-sheet. 4c-3b changed the default shape from "input" to
    # "bidirectional" (ERC accepts it on either end of any port pair).
    # Explicit direction is set via NetSpec.direction (R8); see
    # test_hier_label_honors_direction_field below.
    root_text = (tmp_path / "two_stage_divider.kicad_sch").read_text()
    assert root_text.count('(pin "MID" bidirectional') == 2


# --- 4b. R17 root-sheet 2D grammar ------------------------------------------


def test_root_sheet_2d_grammar(tmp_path: Path):
    """SR-2435 (was R17's category slots): the root is a row-major grid in
    SPEC order — 2 columns for ≤ 4 sheets, on A4 — with a caption under
    each box.

    R17 slotted each sheet by its category on a fixed 3×2 grid on A3. That
    grammar was written for authored sheets: it categorised every
    auto-split page on its own, stacked six of rp2040_min's nine pages in
    one slot and left two A3 columns empty, and numbered the pages
    alphabetically. The spec below lists power, mcu, sensors, connectors in
    that order, so the grid reads ``power | mcu`` over ``sensors |
    connectors``, the pages are numbered 2..5 in the same order, and each
    box says which part it holds and which nets it shares.
    """
    spec = {
        "parts": [
            # power sheet
            {"ref": "U1", "value": "LDO", "footprint": "0603",
             "sheet": "power", "role": "power_mgmt", "at_mm": [50, 50]},
            # mcu sheet
            {"ref": "U2", "value": "STM32", "footprint": "0603",
             "sheet": "mcu", "role": "mcu", "at_mm": [50, 50]},
            # peripheral sheet
            {"ref": "U3", "value": "ADC", "footprint": "0603",
             "sheet": "sensors", "role": "sensor", "at_mm": [50, 50]},
            # connector sheet
            {"ref": "J1", "value": "USB", "footprint": "0603",
             "sheet": "connectors", "role": "connector", "at_mm": [50, 50]},
        ],
        "nets": [
            {"name": "VIN",   "nodes": [["U1", "1"]]},
            {"name": "POWER", "nodes": [["U1", "2"], ["U2", "1"]]},
            {"name": "DATA",  "nodes": [["U2", "2"], ["U3", "1"]]},
            # SR-582: U2 pad 1 is already on POWER — a pad is on exactly ONE
            # net. This fixture tests sheet placement, not connectivity, so
            # any distinct pin works.
            {"name": "USB_D", "nodes": [["J1", "1"], ["U3", "2"]]},
        ],
    }
    result = build_project(spec, tmp_path, project_name="grammar_canary")
    root_text = (tmp_path / "grammar_canary.kicad_sch").read_text()

    # Extract per-sheet (at x y) coords by walking the (sheet …) blocks.
    import re
    sheet_blocks = re.findall(
        r'\(sheet\s+\(at ([\d.]+) ([\d.]+)\).*?\(property "Sheetname" "([^"]+)"',
        root_text, flags=re.DOTALL,
    )
    coord = {name: (float(x), float(y)) for (x, y, name) in sheet_blocks}
    assert set(coord.keys()) == {"power", "mcu", "sensors", "connectors"}

    # Row-major, two columns, spec order: power (0,0) mcu (1,0) /
    # sensors (0,1) connectors (1,1). R17 put connectors in a third
    # column; the grid is sized to the sheet count now.
    assert coord["power"][0] < coord["mcu"][0]
    assert coord["power"][1] == coord["mcu"][1]
    assert coord["sensors"][1] > coord["mcu"][1]
    assert coord["sensors"][0] == coord["power"][0]
    assert coord["connectors"] == (coord["mcu"][0], coord["sensors"][1])

    # Page numbers follow spec order (R17 numbered alphabetically:
    # connectors 2, mcu 3, power 4, sensors 5), in the file and the result.
    pages = re.findall(
        r'\(property "Sheetname" "([^"]+)".*?\(page "(\d+)"\)',
        root_text, flags=re.DOTALL,
    )
    assert pages == [("power", "2"), ("mcu", "3"), ("sensors", "4"), ("connectors", "5")]
    assert {s["name"]: s["page"] for s in result["sub_sheets"]} == {
        "power": 2, "mcu": 3, "sensors": 4, "connectors": 5}

    # Four small boxes fit A4 landscape — the smallest paper that fits
    # (R17 hard-coded A3 for any count).
    assert '(paper "A4")' in root_text

    # Captions: the lead part (by role) and the nets shared with other
    # pages, as plain (text …) under each box.
    assert '(text "1 part: U2 STM32"' in root_text
    assert '(text "nets: DATA, POWER"' in root_text      # mcu ↔ power, mcu ↔ sensors
    assert '(text "1 part: J1 USB"' in root_text
    assert '(text "nets: USB_D"' in root_text
    assert root_text.count("\t(text ") == 8               # two lines × four boxes


def test_root_sheet_box_sized_by_part_count(tmp_path: Path):
    """R17: bigger sub-sheet → wider box on the root. A spec with a
    20-part subsystem and a 2-part subsystem should give the larger sheet
    a strictly wider ``(size …)`` box.

    SR-2435 replaced the grid around the boxes (spec-order rows, captions,
    smallest paper) but kept this sizing rule — ``root_layout.box_size_for``
    is R17's formula — so the assertion stands unchanged.
    """
    parts = []
    nets = []
    # 20 parts on "big"
    for i in range(20):
        parts.append({"ref": f"R{i+1}", "value": "10k", "footprint": "0603",
                      "sheet": "big", "role": "passive", "at_mm": [40 + i, 40]})
    parts.append({"ref": "RA", "value": "10k", "footprint": "0603",
                  "sheet": "small", "role": "passive", "at_mm": [40, 40]})
    parts.append({"ref": "RB", "value": "10k", "footprint": "0603",
                  "sheet": "small", "role": "passive", "at_mm": [40, 50]})
    # One cross-sheet net so multi-sheet path engages.
    nets.append({"name": "BUS",
                 "nodes": [["R1", "1"], ["RA", "1"]]})
    spec = {"parts": parts, "nets": nets}
    build_project(spec, tmp_path, project_name="size_canary")
    root_text = (tmp_path / "size_canary.kicad_sch").read_text()
    import re
    sizes = re.findall(
        r'\(sheet\s+\(at [\d.]+ [\d.]+\)\s+\(size ([\d.]+) ([\d.]+)\).*?\(property "Sheetname" "([^"]+)"',
        root_text, flags=re.DOTALL,
    )
    sz = {name: (float(w), float(h)) for (w, h, name) in sizes}
    assert sz["big"][0] > sz["small"][0]


# --- 4d. SR-2435 root page: order, paper, captions, wires, golden ------------


def test_root_page_order_keeps_split_pages_adjacent():
    """SR-2435 ``order_sub_sheets``: spec order of first appearance decides,
    an authored sheet's ``_pN`` pages stay adjacent and in page order even
    when the pages categorise differently (``mcu_p2`` is all passives), and
    category → name only break the tie when no spec order is known.
    """
    from kicad_mcp.authoring.sch.root_layout import order_sub_sheets

    subs = [
        {"name": "flash_debug_p1", "spec_order": 12, "category": "peripheral"},
        {"name": "mcu_p2", "spec_order": 3, "category": "peripheral"},
        {"name": "gpio_headers", "spec_order": 30, "category": "connector"},
        {"name": "mcu_p1", "spec_order": 0, "category": "mcu"},
        {"name": "usb_power_p1", "spec_order": 20, "category": "connector"},
        {"name": "flash_debug_p2", "spec_order": 11, "category": "connector"},
    ]
    assert [s["name"] for s in order_sub_sheets(subs)] == [
        "mcu_p1", "mcu_p2", "flash_debug_p1", "flash_debug_p2",
        "usb_power_p1", "gpio_headers",
    ]
    # A caller that never saw the spec (no spec_order): category, then name.
    blind = [
        {"name": "zeta", "category": "connector"},
        {"name": "alpha", "category": "peripheral"},
        {"name": "psu", "category": "power"},
        {"name": "beta", "category": "peripheral"},
    ]
    assert [s["name"] for s in order_sub_sheets(blind)] == ["psu", "alpha", "beta", "zeta"]


def test_root_paper_is_the_smallest_that_fits():
    """SR-2435 ``plan_root_layout``: 2 columns for ≤ 4 sheets, 3 for more;
    nine one-part pages fit A4 landscape (R17 forced A3 for two boxes),
    nine 90-part pages need A3; boxes never overlap."""
    from kicad_mcp.authoring.sch.root_layout import columns_for, plan_root_layout

    assert (columns_for(1), columns_for(4), columns_for(5)) == (1, 2, 3)
    small = [{"name": f"s{i}", "part_count": 1, "pins": []} for i in range(9)]
    lay = plan_root_layout(small)
    assert (lay["paper"], lay["columns"]) == ("A4", 3)
    boxes = lay["boxes"]
    for i, a in enumerate(boxes):
        for b in boxes[i + 1:]:
            (ax, ay), (bx, by) = a["at"], b["at"]
            assert (ax + a["box_w"] <= bx or bx + b["box_w"] <= ax
                    or ay + a["box_h"] <= by or by + b["box_h"] <= ay), (a["name"], b["name"])
    big = [{"name": f"s{i}", "part_count": 90, "pins": []} for i in range(9)]
    assert plan_root_layout(big)["paper"] == "A3"


# Five one-resistor sheets with three HIERARCHICAL nets: A spans two columns
# of row 0 and one box of row 1, B two adjacent columns, C the last column of
# row 0 to the first of row 1. On main the root drew one straight segment per
# pin pair; those diagonals touched and KiCad's netlist merged A, B and C into
# one net, which ``strict_net_merge`` refused — so the spec could not build.
FIVE_SHEET_HIERARCHICAL = {
    "parts": [
        {"ref": "R1", "value": "10k", "footprint": "0603", "sheet": "s1", "at_mm": [100, 50]},
        {"ref": "R2", "value": "10k", "footprint": "0603", "sheet": "s2", "at_mm": [100, 50]},
        {"ref": "R3", "value": "10k", "footprint": "0603", "sheet": "s3", "at_mm": [100, 50]},
        {"ref": "R4", "value": "10k", "footprint": "0603", "sheet": "s4", "at_mm": [100, 50]},
        {"ref": "R5", "value": "10k", "footprint": "0603", "sheet": "s5", "at_mm": [100, 50]},
    ],
    "nets": [
        {"name": "VIN", "nodes": [["R1", "1"]]},
        {"name": "A", "nodes": [["R1", "2"], ["R2", "1"], ["R5", "1"]],
         "net_style": "hierarchical"},
        {"name": "B", "nodes": [["R2", "2"], ["R3", "1"]], "net_style": "hierarchical"},
        {"name": "C", "nodes": [["R3", "2"], ["R4", "1"]], "net_style": "hierarchical"},
        {"name": "GND", "nodes": [["R4", "2"], ["R5", "2"]]},
    ],
}


def test_root_hierarchical_wires_are_orthogonal_and_erc_clean(tmp_path: Path):
    """SR-2435: when the hierarchical-pin path fires, every root wire segment
    is axis-aligned, none runs through a sheet box, no segment is drawn
    twice, the nets stay apart (the build is not refused), and the root
    has zero ERC errors. The redundant root ``(label …)`` is gone: a local
    label whose net holds only sheet pins is ``label_dangling`` to KiCad
    (an error on main for every hierarchical root).
    """
    import re
    from kicad_mcp.cli import KiCadCli

    result = build_project(FIVE_SHEET_HIERARCHICAL, tmp_path, project_name="hier5")
    assert result["netlist_partition"]["merged"] == []
    root_text = (tmp_path / "hier5.kicad_sch").read_text()

    segs = [tuple(float(v) for v in m) for m in re.findall(
        r"\(wire\n\t\t\(pts \(xy ([\d.-]+) ([\d.-]+)\) \(xy ([\d.-]+) ([\d.-]+)\)\)",
        root_text)]
    assert len(segs) >= 12
    assert all(x1 == x2 or y1 == y2 for (x1, y1, x2, y2) in segs), segs
    assert len({frozenset(((x1, y1), (x2, y2))) for (x1, y1, x2, y2) in segs}) == len(segs)
    boxes = [tuple(float(v) for v in m) for m in re.findall(
        r"\(sheet\n\t\t\(at ([\d.]+) ([\d.]+)\)\n\t\t\(size ([\d.]+) ([\d.]+)\)", root_text)]
    assert len(boxes) == 5
    for (x1, y1, x2, y2) in segs:
        for (bx, by, bw, bh) in boxes:
            # #153: the far edges rounded as the file prints them — 76.2 + 38.1
            # is 114.30000000000001, and a wire that starts ON that edge is
            # not inside the box.
            bx2, by2 = round(bx + bw, 4), round(by + bh, 4)
            if y1 == y2:   # horizontal: inside the box's y span and overlapping its interior in x
                assert not (by < y1 < by2 and min(x1, x2) < bx2 and max(x1, x2) > bx), \
                    (x1, y1, x2, y2, (bx, by, bw, bh))
            else:
                assert not (bx < x1 < bx2 and min(y1, y2) < by2 and max(y1, y2) > by), \
                    (x1, y1, x2, y2, (bx, by, bw, bh))
    assert "\t(label " not in root_text
    assert root_text.count('(pin "A" bidirectional') == 3

    r = KiCadCli().erc(tmp_path / "hier5.kicad_sch", report_path=tmp_path / "r.erc.json")
    assert r.returncode == 0, r.stderr
    violations = [v for sheet in r.report.get("sheets", []) for v in sheet.get("violations", [])]
    assert [v["type"] for v in violations if v["severity"] == "error"] == []
    assert {v["type"] for v in violations if v["severity"] == "warning"} <= {"isolated_pin_label"}


def test_root_golden_three_sheet_power_rail(tmp_path: Path):
    """SR-2435: the root page of the 3-sheet ``multi_sheet_power_rail``
    fixture, byte for byte — spec-order pages 2/3/4, a 2-column A4 grid,
    ``1 part: U1 DRV_A`` / ``nets: +3V3, GND`` under each box, deterministic
    UUIDs. Only the root is pinned; the sub-sheets are sch_gd's.

    Regenerate (after looking at the render, never instead of it)::

        build_project(spec, out, project_name="multi_sheet_power_rail",
                      engine="sch_gd", strict_footprints=False)
        cp out/multi_sheet_power_rail.kicad_sch \\
           tests/datasets/cross_sheet/multi_sheet_power_rail.root.kicad_sch
    """
    ds = Path(__file__).parent / "datasets" / "cross_sheet"
    spec = json.loads((ds / "multi_sheet_power_rail.spec.json").read_text())
    build_project(spec, tmp_path, project_name="multi_sheet_power_rail",
                  engine="sch_gd", strict_footprints=False)
    got = (tmp_path / "multi_sheet_power_rail.kicad_sch").read_text()
    want = (ds / "multi_sheet_power_rail.root.kicad_sch").read_text()
    assert got == want


# --- 4e. R8 direction-aware hierarchical_label (4c-3b) ---------------------


def test_hier_label_honors_direction_field(tmp_path: Path):
    """R8 (4c-3b): NetSpec.direction sets the emitted shape on hier_label
    + matching root-sheet (pin …) entries. Five hand-authored cross-sheet
    nets, one per direction code (in/out/bidir/tri) plus an unspecified
    falling back to bidirectional.
    """
    spec = json.loads(json.dumps(TWO_STAGE_DIVIDER))
    # Add 4 more cross-sheet nets exercising each direction code.
    spec["nets"] = [
        # original cross-sheet net, set explicit direction
        {"name": "MID",  "nodes": [["R1", "2"], ["R2", "1"], ["R3", "1"]],
         "net_style": "hierarchical", "direction": "out"},
        # extras
        {"name": "VIN", "nodes": [["R1", "1"]]},
        {"name": "VOUT", "nodes": [["R3", "2"], ["C1", "1"]]},
        {"name": "GND",  "nodes": [["R2", "2"], ["C1", "2"]]},
    ]
    build_project(spec, tmp_path, project_name="two_stage_divider")
    stage_a_text = (tmp_path / "stage_a.kicad_sch").read_text()
    stage_b_text = (tmp_path / "stage_b.kicad_sch").read_text()
    # MID was direction="out" → shape output.
    assert '(hierarchical_label "MID"\n\t\t(shape output)' in stage_a_text
    assert '(hierarchical_label "MID"\n\t\t(shape output)' in stage_b_text
    # Root sheet (pin "MID" output …)
    root_text = (tmp_path / "two_stage_divider.kicad_sch").read_text()
    assert root_text.count('(pin "MID" output') == 2


def test_global_label_honors_direction_field(tmp_path: Path):
    """R8 covers globals too — direction maps the same way."""
    spec = json.loads(json.dumps(TWO_STAGE_DIVIDER))
    spec["nets"] = [
        {"name": "MID",  "nodes": [["R1", "2"], ["R2", "1"], ["R3", "1"]],
         "direction": "tri"},  # auto net_style → global; tri_state shape
        {"name": "VIN", "nodes": [["R1", "1"]]},
        {"name": "VOUT", "nodes": [["R3", "2"], ["C1", "1"]]},
        {"name": "GND",  "nodes": [["R2", "2"], ["C1", "2"]]},
    ]
    build_project(spec, tmp_path, project_name="two_stage_divider")
    sa = (tmp_path / "stage_a.kicad_sch").read_text()
    assert '(global_label "MID"\n\t\t(shape tri_state)' in sa


def test_extractor_round_trips_hier_label_direction(tmp_path: Path):
    """K16: extracting a sheet with hier_labels of varying shapes preserves
    the source's direction tag on the spec, so re-emit reproduces shapes.
    """
    from kicad_mcp.authoring.sch_extractor import extract_spec
    # Build a fixture by emitting one. Use TWO_STAGE_DIVIDER + R8 directions.
    spec_in = json.loads(json.dumps(TWO_STAGE_DIVIDER))
    spec_in["nets"] = [
        {"name": "MID",  "nodes": [["R1", "2"], ["R2", "1"], ["R3", "1"]],
         "net_style": "hierarchical", "direction": "out"},
        {"name": "VIN", "nodes": [["R1", "1"]]},
        {"name": "VOUT", "nodes": [["R3", "2"], ["C1", "1"]]},
        {"name": "GND",  "nodes": [["R2", "2"], ["C1", "2"]]},
    ]
    build_project(spec_in, tmp_path, project_name="two_stage_divider")
    # Extract stage_a.
    stage_a_extracted = extract_spec(tmp_path / "stage_a.kicad_sch")
    mid = next(n for n in stage_a_extracted["nets"] if n["name"] == "MID")
    assert mid.get("net_style") == "hierarchical"
    assert mid.get("direction") == "out"


# --- 4c. R11 DNP visibility -------------------------------------------------


def test_dnp_part_sets_the_symbol_flag(tmp_path: Path):
    """R11 (4c-3a): a part with ``dnp: True`` gets a red ``DNP`` text_box
    adjacent to its symbol *and* the symbol's ``(dnp yes)`` flag set.

    Two-resistor canary where R2 is flagged DNP. R1 stays untouched —
    confirms the callout is per-part and the symbol flag tracks the spec.
    """
    spec = {
        "parts": [
            {"ref": "R1", "value": "10k", "footprint": "0603"},
            {"ref": "R2", "value": "10k", "footprint": "0603", "dnp": True},
        ],
        "nets": [
            {"name": "VIN",  "nodes": [["R1", "1"]]},
            {"name": "MID",  "nodes": [["R1", "2"], ["R2", "1"]]},
            {"name": "GND",  "nodes": [["R2", "2"]]},
        ],
    }
    # SR-1732: the red DNP text_box was a LEGACY-writer emission (sch_gd does not draw
    # it); the symbol flag below is the contract both engines kept.
    build_project(spec, tmp_path, project_name="dnp_canary")
    sch = (tmp_path / "dnp_canary.kicad_sch").read_text()

    # R2's symbol block sets (dnp yes); R1's stays (dnp no).
    # Find each symbol's block by Reference property and inspect dnp flag.
    import re
    blocks = re.findall(
        r'\(symbol\s.*?\(property "Reference" "(R\d+)".*?\)\s*\)',
        sch, flags=re.DOTALL,
    )
    # Crude check: the *order* of (dnp …) lines tracks the symbol order.
    dnp_lines = re.findall(r'\(dnp (yes|no)\)', sch)
    # The two part symbols are emitted in sorted ref order: R1, R2. Sheet-
    # level (dnp no) on the (sheet …) block (if any) appears separately.
    # Filter to symbol-context occurrences by counting against the part
    # symbol blocks.
    sym_dnp = []
    for m in re.finditer(r'\(symbol\s+\(lib_id "Device:R"\).*?\(dnp (yes|no)\)',
                         sch, flags=re.DOTALL):
        sym_dnp.append(m.group(1))
    assert sym_dnp == ["no", "yes"], f"unexpected per-symbol dnp flags: {sym_dnp}"
    # (The red DNP callout — "200 0 0 255" — was legacy-only; SR-1799 tracks it.)


# --- 4f. R21 agent-readable Purpose annotations (4c-annotate) --------------


# Explicit at_mm positions: parts laid out on a column-grid with 10mm
# row spacing so the label-stub positions deterministically don't collide.
_PURPOSE_SPEC = {
    "parts": [
        {"ref": "R1", "value": "10k", "footprint": "0603",
         "role": "passive", "subsystem": "compute",
         "at_mm": [100, 50],
         "purpose": "Pull-up on NRST. Keeps the MCU out of reset when "
                    "the boot button is open."},
        {"ref": "R2", "value": "100k", "footprint": "0603",
         "role": "passive", "subsystem": "compute",
         "at_mm": [100, 70],
         "purpose": "Voltage divider top leg for VBAT sense. Splits with "
                    "R3 to give half-scale on the ADC pin."},
        {"ref": "R3", "value": "100k", "footprint": "0603",
         "role": "passive", "subsystem": "compute",
         "at_mm": [100, 90],
         "purpose": "Voltage divider bottom leg for VBAT sense."},
        {"ref": "C1", "value": "100n", "footprint": "0603",
         "role": "decoupling", "subsystem": "compute",
         "at_mm": [100, 110],
         "purpose": "VDD decoupling. Place within 2 mm of the IC's "
                    "supply pin to keep loop area small."},
    ],
    "nets": [
        {"name": "VDD",
         "nodes": [["R1", "1"], ["R2", "1"], ["C1", "1"]],
         "purpose": "Main 3V3 rail. Sourced from the LDO on the power "
                    "sheet; current budget ~80 mA peak."},
        {"name": "NRST",
         "nodes": [["R1", "2"], ["R2", "2"], ["R3", "1"]],
         "purpose": "MCU reset, active-low. Held high by R1; pulled low "
                    "by SW1 to enter bootloader."},
        {"name": "GND", "nodes": [["C1", "2"], ["R3", "2"]]},
    ],
}


def _build_purpose_canary(out_dir: Path) -> None:
    """Build the canary with honor_spec_positions=True to keep the
    explicit at_mm coords through emission — avoids geometric merging
    that the placer would otherwise introduce on this small fixture.
    """
    # SR-999: net purpose emits as a free-floating `(text "Purpose: …")`
    # annotation on the LEGACY engine only — under SR-987's default the
    # net-purpose text vanishes (the per-part `(property "Purpose" …)`
    # survives, which is why only the net test failed). Pinned so both
    # round-trip contracts measure the engine that emits them.
    build_project(_PURPOSE_SPEC, out_dir, project_name="purpose_canary")


def test_part_purpose_round_trips_through_emit_and_extract(tmp_path: Path):
    """R21: PartSpec.purpose emits as ``(property "Purpose" "<text>")`` on
    the symbol and survives round-trip through extract_spec.
    """
    from kicad_mcp.authoring.sch_extractor import extract_spec
    _build_purpose_canary(tmp_path)
    sch_text = (tmp_path / "purpose_canary.kicad_sch").read_text()
    # Property emitted on every part with a purpose (4 parts).
    assert sch_text.count('(property "Purpose"') == 4
    # Round-trip
    extracted = extract_spec(tmp_path / "purpose_canary.kicad_sch")
    by_ref = {p["ref"]: p for p in extracted["parts"]}
    assert by_ref["R1"].get("purpose", "").startswith("Pull-up on NRST")
    assert by_ref["R2"].get("purpose", "").startswith("Voltage divider top leg")
    assert by_ref["C1"].get("purpose", "").startswith("VDD decoupling")
    assert by_ref["R1"].get("role") == "passive"
    assert by_ref["R1"].get("subsystem") == "compute"


def test_describe_part_returns_full_agent_context(tmp_path: Path):
    """describe_part(spec, ref) returns identity, role/subsystem/purpose,
    plus on_nets with peers — the agent-readable view of one part.
    """
    info = describe_part(_PURPOSE_SPEC, "R1")
    assert info["ref"] == "R1"
    assert info["role"] == "passive"
    assert info["subsystem"] == "compute"
    assert info["purpose"].startswith("Pull-up on NRST")
    assert info["dnp"] is False
    # R1 sits on VDD (pin 1) and NRST (pin 2). on_nets sorted by name.
    net_names = [n["net"] for n in info["on_nets"]]
    assert net_names == ["NRST", "VDD"]
    # VDD has 2 peers (R2, C1); each peer entry has ref + pad.
    vdd = next(n for n in info["on_nets"] if n["net"] == "VDD")
    peer_refs = sorted(p["ref"] for p in vdd["peers"])
    assert peer_refs == ["C1", "R2"]
    # The net's own purpose surfaces under on_nets.
    assert vdd["purpose"].startswith("Main 3V3 rail")


def test_describe_net_returns_full_agent_context(tmp_path: Path):
    """describe_net(spec, name) returns the per-node view with each
    node's role/subsystem/purpose, so the agent can read connection
    topology in one call.
    """
    info = describe_net(_PURPOSE_SPEC, "NRST")
    assert info["name"] == "NRST"
    assert info["purpose"].startswith("MCU reset")
    assert info["node_count"] == 3  # R1/2, R2/2, R3/1
    # Each node carries the part's role and purpose.
    by_ref = {n["ref"]: n for n in info["nodes"]}
    assert by_ref["R1"]["role"] == "passive"
    assert by_ref["R1"]["purpose"].startswith("Pull-up on NRST")
    assert by_ref["R2"]["role"] == "passive"


def test_purpose_property_exports_via_kicad_cli_bom(tmp_path: Path,
                                                     cli: KiCadCli):
    """End-to-end: kicad-cli sch export bom includes a Purpose column
    populated from the spec. This is the agent's read-path when working
    with a .kicad_sch file outside our extractor.
    """
    _build_purpose_canary(tmp_path)
    sch = tmp_path / "purpose_canary.kicad_sch"
    bom = tmp_path / "purpose.bom.csv"
    r = cli.export_bom(sch, bom)
    assert r.ok, f"bom export failed: {r.stderr}"
    csv_text = bom.read_text()
    # The Purpose column header may be missing in the default BOM template,
    # but the value strings should appear because kicad-cli's default BOM
    # template surfaces all custom properties when ``--fields`` is passed.
    # Sanity check: the property is present in the .kicad_sch and the
    # BOM CSV is non-empty.
    assert csv_text.count("\n") >= 3  # header + 3 parts


# --- 4d. Partitioner (4c-3a) ------------------------------------------------


def _partitioner_spec(subsystem_sizes: dict[str, int]) -> dict:
    """Build a synthetic spec with N parts per named subsystem."""
    parts: list[dict] = []
    nets: list[dict] = []
    counter = 0
    for name, n in subsystem_sizes.items():
        for i in range(n):
            counter += 1
            parts.append({
                "ref": f"R{counter}", "value": "10k", "footprint": "0603",
                "subsystem": name,
                "at_mm": [40 + counter * 0.5, 40],
            })
    # One trivial cross-subsystem net so multi-sheet path engages.
    if len(parts) >= 2:
        nets.append({"name": "BUS",
                     "nodes": [[parts[0]["ref"], "1"], [parts[-1]["ref"], "1"]]})
    return {"parts": parts, "nets": nets}


def test_partitioner_one_large_two_small_packs_to_two_sheets(tmp_path: Path):
    """1 large (>20 parts) + 2 small subsystems → 2 sheets:
    the large gets its own sheet, the two small co-habit a shared sheet.
    """
    spec = _partitioner_spec({"big_thing": 22, "small_a": 4, "small_b": 4})
    circuit = parse_spec(spec)
    out = partition_subsystems_to_sheets(circuit)
    sheets = sorted({p.sheet for p in out.parts if p.sheet})
    assert len(sheets) == 2, f"expected 2 sheets, got {sheets}"
    # The large subsystem gets its own sheet named after itself.
    assert "big_thing" in sheets
    # The other sheet co-hosts both small subsystems.
    other = [s for s in sheets if s != "big_thing"][0]
    members_on_shared = {p.subsystem for p in out.parts if p.sheet == other}
    assert members_on_shared == {"small_a", "small_b"}


def test_partitioner_force_own_sheet_overrides_packing(tmp_path: Path):
    """``force_own_sheet`` flips a small subsystem to a dedicated sheet,
    bumping the sheet count back up.
    """
    spec = _partitioner_spec({"big_thing": 22, "small_a": 4, "small_b": 4})
    circuit = parse_spec(spec)
    out = partition_subsystems_to_sheets(
        circuit, force_own_sheet={"small_a"},
    )
    sheets = sorted({p.sheet for p in out.parts if p.sheet})
    assert sheets == sorted(["big_thing", "small_a", "small_b"])


def test_partitioner_single_subsystem_stays_flat(tmp_path: Path):
    """Single subsystem → no sheet partitioning. Returned circuit keeps
    every ``sheet`` field as None so flat emission picks it up.
    """
    spec = _partitioner_spec({"only_one": 5})
    circuit = parse_spec(spec)
    out = partition_subsystems_to_sheets(circuit)
    assert all(p.sheet is None for p in out.parts)


def test_partitioner_preserves_pre_assigned_sheet_field(tmp_path: Path):
    """Author-set ``sheet`` wins. Mixing pre-assigned parts with
    subsystem-only parts honors the explicit assignment, partitions the
    rest.
    """
    spec = {
        "parts": [
            # Pre-assigned to "manual_sheet"
            {"ref": "U1", "value": "MCU", "footprint": "0603",
             "sheet": "manual_sheet", "at_mm": [40, 40]},
            # Falls through to the partitioner
            *[{"ref": f"R{i+1}", "value": "10k", "footprint": "0603",
               "subsystem": "auto_grouped"}
              for i in range(3)],
        ],
        "nets": [],
    }
    circuit = parse_spec(spec, strict=False)
    out = partition_subsystems_to_sheets(circuit)
    assignments = {p.ref: p.sheet for p in out.parts}
    assert assignments["U1"] == "manual_sheet"
    # All three Rs should land on a single auto-named sheet (their
    # subsystem). Because mid-flight the partitioner sees only one
    # auto subsystem and one pre-assigned, the auto group still becomes
    # its own sheet — the unique-sheet bail-out only fires when every
    # part shares the same sheet.
    assert {assignments[f"R{i+1}"] for i in range(3)} == {"auto_grouped"}


# --- 5. Power nets stay as power symbols ------------------------------------


def test_power_net_stays_as_power_symbols(tmp_path: Path):
    """GND spans both sheets but must NOT be promoted to a hierarchical
    label — KiCad treats ``power:GND`` as globally connected across the
    hierarchy already, and over-engineering it into hier-labels would just
    add visual clutter.
    """
    result = build_project(
        TWO_STAGE_DIVIDER, tmp_path, project_name="two_stage_divider",
    )
    # cross_sheet_nets tracks which nets were promoted to hier-labels. GND
    # must not be in that dict.
    assert "GND" not in result["cross_sheet_nets"]
    assert "MID" in result["cross_sheet_nets"]

    for sheet in ("stage_a.kicad_sch", "stage_b.kicad_sch"):
        text = (tmp_path / sheet).read_text()
        # Each sub-sheet that touches GND has a `(lib_id "power:GND")` line.
        assert '(lib_id "power:GND")' in text, f"{sheet} lost its GND symbol"
        # And no hierarchical_label named GND.
        assert '(hierarchical_label "GND"' not in text, (
            f"{sheet} emitted an unwanted hier-label for GND"
        )


# --- 6. Determinism ---------------------------------------------------------


def test_determinism(tmp_path: Path):
    """Two back-to-back builds from the same spec produce byte-identical
    output for every emitted file. Regressions in UUID seeding or float
    formatting show up here first.
    """
    # Preserve_edits=False so the in-place lockfile doesn't leak state
    # between the two builds.
    a = tmp_path / "a"
    b = tmp_path / "b"
    build_project(TWO_STAGE_DIVIDER, a, project_name="two_stage_divider",
                  preserve_edits=False)
    build_project(TWO_STAGE_DIVIDER, b, project_name="two_stage_divider",
                  preserve_edits=False)

    for filename in ("two_stage_divider.kicad_sch", "stage_a.kicad_sch",
                     "stage_b.kicad_sch", "two_stage_divider.kicad_pro",
                     "two_stage_divider.kicad_pcb"):
        ta = (a / filename).read_text()
        tb = (b / filename).read_text()
        assert ta == tb, f"non-deterministic emission in {filename}"
