"""Phase 4c-text-2 R23/R24/R25 — criticality + length_class +
driver/consumers + R8 driver-aware shape upgrade + MCP_* BOM stripper.

Second slice of the closed-loop text-driven layout system. R22
(4c-text-1) gave the agent structured prose for *placement*; this slice
adds:

* ``PartSpec.criticality`` (R23) — high pins ``at_mm`` exactly, medium
  boosts attractive-edge weights 1.5x, low is metadata only.
* ``NetSpec.length_class`` (R24) — round-trips as a ``(netclass_flag …)``
  directive label on the net's copper (SR-1799). Closes R12's deferred status.
* ``NetSpec.driver`` + ``NetSpec.consumers`` (R25) — round-trip as
  ``Driver`` / ``Consumers`` properties; explicit driver upgrades R8's
  hierarchical_label shape inference (output on driver's home sheet,
  input elsewhere).
* ``MCP_*`` BOM stripper in ``cli.py::export_bom`` (Decision #5) —
  drops agent-only columns from the manufacturer-facing CSV.
* Conflict-priority order (highest first): caller-pinned →
  ``criticality="high"`` → ``placement_hint`` hard cue → role seed →
  FR convergence.
"""
from __future__ import annotations

import csv
import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project, parse_spec
from kicad_mcp.authoring.pcb_writer import (
    CRITICALITY_ENUM, LENGTH_CLASS_ENUM, NetSpec, PartSpec,
)
from kicad_mcp.authoring.sch_extractor import extract_multi_sheet_spec, extract_spec
from kicad_mcp.authoring.sch.symbol_catalog import (
    SymbolCatalog as _SymbolCatalog,
)
from kicad_mcp.authoring.sch_writer import _place_parts
from kicad_mcp.cli import _strip_mcp_columns


# --- 1. Validation tests ----------------------------------------------------


def test_criticality_enum_typo_raises():
    spec = {
        "parts": [{"ref": "R1", "value": "10k", "footprint": "0603",
                   "criticality": "extreme"}],
        "nets": [],
    }
    with pytest.raises(ValueError, match="criticality.*CRITICALITY_ENUM"):
        parse_spec(spec)


def test_length_class_enum_typo_raises():
    spec = {
        "parts": [{"ref": "R1", "value": "10k", "footprint": "0603"}],
        "nets": [{"name": "X", "nodes": [["R1", "1"]],
                  "length_class": "fast"}],
    }
    with pytest.raises(ValueError, match="length_class.*LENGTH_CLASS_ENUM"):
        parse_spec(spec)


def test_driver_must_be_ref_slash_pad():
    spec = {
        "parts": [{"ref": "R1", "value": "10k", "footprint": "0603"}],
        "nets": [{"name": "X", "nodes": [["R1", "1"]], "driver": "R1pad1"}],
    }
    with pytest.raises(ValueError, match=r'driver.*must be "<ref>/<pad>"'):
        parse_spec(spec)


def test_driver_ref_must_appear_in_nodes():
    """Catches stale spec edits — a ref renamed in nodes but not in the
    driver field."""
    spec = {
        "parts": [{"ref": "R1", "value": "10k", "footprint": "0603"}],
        "nets": [{"name": "X", "nodes": [["R1", "1"]], "driver": "R99/1"}],
    }
    with pytest.raises(ValueError, match=r"driver 'R99/1' not in net's nodes"):
        parse_spec(spec)


def test_consumer_pad_must_appear_in_nodes():
    spec = {
        "parts": [{"ref": "R1", "value": "10k", "footprint": "0603"}],
        "nets": [{"name": "X", "nodes": [["R1", "1"]],
                  "consumers": ["R1/99"]}],
    }
    with pytest.raises(ValueError, match=r"consumers\[0\] 'R1/99' not in"):
        parse_spec(spec)


def test_enum_constants_are_what_strategy_doc_says():
    assert CRITICALITY_ENUM == frozenset({"high", "medium", "low"})
    assert LENGTH_CLASS_ENUM == frozenset({"short", "matched", "long_ok"})


# --- 2. Placer integration: criticality -------------------------------------


def _catalog() -> _SymbolCatalog:
    return _SymbolCatalog()


def test_criticality_high_pins_at_mm_exactly():
    """``criticality="high"`` joins the existing ``pinned_positions``
    set — placer emits the part's ``at_mm`` verbatim, no FR drift, no
    grid snap."""
    parts = [
        PartSpec(ref="R1", value="10k", footprint="0603",
                 at_mm=(123.0, 88.0), criticality="high"),
        PartSpec(ref="U1", value="MCU", footprint="SOIC-8"),
        PartSpec(ref="C1", value="100n", footprint="0603"),
    ]
    placed = _place_parts(parts, [], _catalog())
    assert placed["R1"].at_mm == (123.0, 88.0)


def test_criticality_medium_tightens_neighbor_distance():
    """Medium criticality multiplies attractive-edge weights by 1.5x.

    Post-keepout-tighten-1, both layouts get pushed to at least the
    keepout floor (sum of half-extents + clearance), so a 2-part case
    where natural FR equilibrium is already at the floor settles to
    the same distance for medium and baseline. The invariant we still
    care about: medium must never settle FARTHER than baseline — its
    tighter pull either lands closer or hits the same floor.
    """
    nets = [NetSpec(name="CLK", nodes=[("R1", "1"), ("U1", "3")])]
    medium_parts = [
        PartSpec(ref="R1", value="10k", footprint="0603", criticality="medium"),
        PartSpec(ref="U1", value="MCU", footprint="SOIC-8"),
    ]
    placed_medium = _place_parts(medium_parts, nets, _catalog())
    baseline_parts = [
        PartSpec(ref="R1", value="10k", footprint="0603"),
        PartSpec(ref="U1", value="MCU", footprint="SOIC-8"),
    ]
    placed_baseline = _place_parts(baseline_parts, nets, _catalog())

    def dist(d):
        a, b = d["R1"].at_mm, d["U1"].at_mm
        return ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5

    assert dist(placed_medium) <= dist(placed_baseline) + 1e-3, (
        f"medium should not settle farther than baseline: "
        f"medium={dist(placed_medium):.2f} mm, baseline={dist(placed_baseline):.2f} mm"
    )


def test_criticality_high_beats_placement_hint_top_edge():
    """Conflict-priority (Decision #6 + R23): when a part has BOTH
    ``criticality="high"`` (with explicit ``at_mm``) AND
    ``placement_hint="top edge"``, the criticality pin wins because
    the high pin path injects into ``pinned_positions`` and pinned
    refs short-circuit the hard-clamp pass."""
    parts = [
        PartSpec(ref="R1", value="10k", footprint="0603",
                 at_mm=(150.0, 100.0),
                 criticality="high",
                 placement_hint="top edge"),
        PartSpec(ref="U1", value="MCU", footprint="SOIC-8"),
    ]
    placed = _place_parts(parts, [], _catalog())
    assert placed["R1"].at_mm == (150.0, 100.0), (
        f"criticality=high should win over placement_hint=top edge; "
        f"got {placed['R1'].at_mm}"
    )


def test_criticality_low_is_metadata_only():
    """Low criticality must not change placer output vs baseline."""
    nets = [NetSpec(name="CLK", nodes=[("R1", "1"), ("U1", "3")])]
    low = _place_parts(
        [PartSpec(ref="R1", value="10k", footprint="0603", criticality="low"),
         PartSpec(ref="U1", value="MCU", footprint="SOIC-8")],
        nets, _catalog(),
    )
    base = _place_parts(
        [PartSpec(ref="R1", value="10k", footprint="0603"),
         PartSpec(ref="U1", value="MCU", footprint="SOIC-8")],
        nets, _catalog(),
    )
    # Position should be identical to baseline (placer is deterministic).
    assert low["R1"].at_mm == base["R1"].at_mm
    assert low["U1"].at_mm == base["U1"].at_mm


# --- 3. Round-trip: criticality, length_class, driver, consumers ------------


_ROUND_TRIP_SPEC = {
    "parts": [
        {"ref": "R1", "value": "10k", "footprint": "0603", "at_mm": [100, 50],
         "criticality": "high"},
        {"ref": "U1", "value": "MCU", "footprint": "SOIC-8", "at_mm": [120, 60]},
    ],
    "nets": [
        {"name": "CLK",
         "nodes": [["R1", "1"], ["U1", "3"]],
         "driver": "U1/3",
         "consumers": ["R1/1"],
         "length_class": "short",
         "purpose": "10MHz system clock"},
        {"name": "GND",
         "nodes": [["R1", "2"], ["U1", "8"]]},
    ],
}


def test_criticality_round_trips(tmp_path: Path):
    build_project(_ROUND_TRIP_SPEC, tmp_path, project_name="rt2")
    sch = (tmp_path / "rt2.kicad_sch").read_text()
    assert '(property "MCP_Criticality" "high"' in sch
    extracted = extract_spec(tmp_path / "rt2.kicad_sch")
    by_ref = {p["ref"]: p for p in extracted["parts"]}
    assert by_ref["R1"].get("criticality") == "high"
    assert "criticality" not in by_ref["U1"]


def test_driver_round_trips_on_first_label_endpoint(tmp_path: Path):
    build_project(_ROUND_TRIP_SPEC, tmp_path, project_name="rt2")
    sch = (tmp_path / "rt2.kicad_sch").read_text()
    # SR-1102/SR-1411: a HIDDEN property on the driver's symbol, not a free text
    # (KiCad drew the "hidden" text; it honours hide on a property).
    assert '(property "MCP_NetDriver:CLK" "U1/3"' in sch
    assert '(text "Driver:' not in sch
    extracted = extract_spec(tmp_path / "rt2.kicad_sch")
    by_net = {n["name"]: n for n in extracted["nets"]}
    assert by_net["CLK"].get("driver") == "U1/3"
    assert "driver" not in by_net["GND"]


def test_consumers_round_trip_preserves_list_order(tmp_path: Path):
    """Comma-joined emit; comma-split extract — order must survive."""
    spec = {
        "parts": [
            {"ref": "U1", "value": "MCU", "footprint": "SOIC-8",
             "at_mm": [100, 50]},
            {"ref": "U2", "value": "S1", "footprint": "SOIC-8",
             "at_mm": [120, 50]},
            {"ref": "U3", "value": "S2", "footprint": "SOIC-8",
             "at_mm": [140, 50]},
        ],
        "nets": [
            {"name": "BUS",
             "nodes": [["U1", "3"], ["U2", "4"], ["U3", "1"]],
             "driver": "U1/3",
             "consumers": ["U2/4", "U3/1"]},
        ],
    }
    build_project(spec, tmp_path, project_name="rt2_consumers")
    sch = (tmp_path / "rt2_consumers.kicad_sch").read_text()
    assert '(property "MCP_NetConsumers:BUS" "U2/4,U3/1"' in sch
    assert '(text "Consumers:' not in sch
    extracted = extract_spec(tmp_path / "rt2_consumers.kicad_sch")
    by_net = {n["name"]: n for n in extracted["nets"]}
    assert by_net["BUS"].get("consumers") == ["U2/4", "U3/1"]


def test_length_class_emits_property_and_netclass_flag(tmp_path: Path):
    """R24 / SR-1799: ``length_class`` is carried by KiCad's own primitive, a
    ``(netclass_flag …)`` directive label whose ``Netclass`` FIELD names the
    class (KiCad ignores the label text; the legacy writer put the class there
    and KiCad loaded a class-less flag), and ``extract_spec`` reads it back."""
    build_project(_ROUND_TRIP_SPEC, tmp_path, project_name="rt2")
    sch = (tmp_path / "rt2.kicad_sch").read_text()
    # SR-1732: the visible "LengthClass:" legend was a legacy-writer emission; the
    # netclass flag (what KiCad assigns the class from) and the round-trip are
    # the contract.
    assert sch.count("(netclass_flag ") == 1
    assert '(netclass_flag ""' in sch
    assert '(property "Netclass" "short"' in sch
    assert "LengthClass:" not in sch
    extracted = extract_spec(tmp_path / "rt2.kicad_sch")
    by_net = {n["name"]: n for n in extracted["nets"]}
    assert by_net["CLK"].get("length_class") == "short"
    assert "length_class" not in by_net["GND"]
    # ERC's ``undefined_netclass`` is an error unless the project declares it.
    pro = json.loads((tmp_path / "rt2.kicad_pro").read_text())
    assert {"name": "short", "priority": 30} in pro["net_settings"]["classes"]


def test_no_length_class_emits_no_flag_and_no_net_settings(tmp_path: Path):
    """SR-1799 is opt-in per net: a spec without ``length_class`` gets no flag and
    no ``net_settings`` block (the corpus carries none — byte-identical)."""
    spec = {**_ROUND_TRIP_SPEC,
            "nets": [{k: v for k, v in n.items() if k != "length_class"}
                     for n in _ROUND_TRIP_SPEC["nets"]]}
    build_project(spec, tmp_path, project_name="rt2")
    assert "netclass_flag" not in (tmp_path / "rt2.kicad_sch").read_text()
    assert "net_settings" not in json.loads((tmp_path / "rt2.kicad_pro").read_text())


_LENGTH_CLASS_SPEC = {
    "parts": [
        {"ref": "U1", "value": "MCU", "footprint": "SOIC-8"},
        {"ref": "R1", "value": "33", "footprint": "0603"},
        {"ref": "R2", "value": "33", "footprint": "0603"},
        {"ref": "R3", "value": "10k", "footprint": "0603"},
        {"ref": "J1", "value": "CONN", "footprint": "PinHeader_1x04",
         "symbol": "Connector_Generic:Conn_01x04"},
    ],
    "nets": [
        {"name": "CLK", "nodes": [["U1", "1"], ["R1", "1"]], "length_class": "short"},
        {"name": "CLK_OUT", "nodes": [["R1", "2"], ["J1", "1"]],
         "length_class": "matched"},
        {"name": "DAT", "nodes": [["U1", "2"], ["R2", "1"], ["R3", "1"]],
         "length_class": "matched"},
        {"name": "DAT_OUT", "nodes": [["R2", "2"], ["J1", "2"]],
         "length_class": "long_ok"},
        {"name": "VCC", "nodes": [["U1", "8"], ["R3", "2"], ["J1", "3"]]},
        {"name": "GND", "nodes": [["U1", "4"], ["J1", "4"]]},
    ],
}


def _flag_anchors(sch: str) -> list[tuple[float, float]]:
    return [(float(x), float(y)) for x, y in re.findall(
        r'\(netclass_flag ""\s*\(length [\d.]+\)\s*\(shape round\)\s*'
        r"\(at ([-\d.]+) ([-\d.]+) \d+\)", sch)]


def test_length_class_round_trips_every_net(tmp_path: Path):
    """spec -> build -> extract: every net comes back with the class it was
    given, nets without one come back without, and each flag sits on the
    1.27 mm connection grid."""
    build_project(_LENGTH_CLASS_SPEC, tmp_path, project_name="lc",
                  sheet_layout="search")                 # #366: read back by the spec's names
    sch = (tmp_path / "lc.kicad_sch").read_text()
    anchors = _flag_anchors(sch)
    assert len(anchors) == 4
    for x, y in anchors:
        assert abs(x / 1.27 - round(x / 1.27)) < 1e-3, (x, y)
        assert abs(y / 1.27 - round(y / 1.27)) < 1e-3, (x, y)
    extracted = extract_spec(tmp_path / "lc.kicad_sch")
    got = {n["name"]: n.get("length_class") for n in extracted["nets"]}
    want = {n["name"]: n.get("length_class") for n in _LENGTH_CLASS_SPEC["nets"]}
    assert got == want


_KICAD_CLI = shutil.which("kicad-cli")


@pytest.mark.skipif(_KICAD_CLI is None, reason="kicad-cli not on PATH")
def test_length_class_is_erc_clean_and_reaches_the_kicad_netlist(tmp_path: Path):
    """KiCad itself must see the class: ERC raises no ``undefined_netclass`` (or
    any other error), and ``kicad-cli sch export netlist`` puts each flagged net
    in its class (KiCad 10 writes the composite ``"<class>,Default"``)."""
    build_project(_LENGTH_CLASS_SPEC, tmp_path, project_name="lc",
                  sheet_layout="search")                 # #366: read back by the spec's names
    sch_path = tmp_path / "lc.kicad_sch"
    report = tmp_path / "erc.json"
    subprocess.run([_KICAD_CLI, "sch", "erc", "--format", "json", "--severity-all",
                    "-o", str(report), str(sch_path)], capture_output=True, check=False)
    erc = json.loads(report.read_text())
    errors = [(v["type"], v["description"]) for sh in erc["sheets"]
              for v in sh["violations"] if v["severity"] == "error"]
    assert errors == []
    kinds = {v["type"] for sh in erc["sheets"] for v in sh["violations"]}
    assert not kinds & {"undefined_netclass", "label_dangling", "unconnected_wire_endpoint"}
    netlist = tmp_path / "lc.net"
    subprocess.run([_KICAD_CLI, "sch", "export", "netlist", "-o", str(netlist),
                    str(sch_path)], capture_output=True, check=True)
    classes = dict(re.findall(
        r'\(name "([^"]+)"\)\s*\(class "([^"]+)"\)', netlist.read_text()))
    for net in _LENGTH_CLASS_SPEC["nets"]:
        first = classes[net["name"]].split(",")[0]
        assert first == (net.get("length_class") or "Default"), (net["name"], classes)


def test_length_class_round_trips_across_sheets(tmp_path: Path):
    """Each sub-sheet flags the nets it draws (a cross-sheet net on every sheet
    it reaches) and ``extract_multi_sheet_spec`` carries the class through the
    cross-sheet merge, which used to drop it.

    Not asserted here: ``kicad-cli sch export netlist`` on a HIERARCHY reports a
    class only for nets that reach the root sheet — measured, it ignores a
    ``.kicad_pro`` ``netclass_patterns`` entry for a sub-sheet-only net just the
    same — while the same sub-sheet exported on its own reports every flag."""
    spec = {
        "parts": [
            {"ref": "U1", "value": "MCU", "footprint": "SOIC-8", "sheet": "sheet_a"},
            {"ref": "R1", "value": "33", "footprint": "0603", "sheet": "sheet_a"},
            {"ref": "U2", "value": "SENSOR", "footprint": "SOIC-8", "sheet": "sheet_b"},
            {"ref": "R2", "value": "33", "footprint": "0603", "sheet": "sheet_b"},
        ],
        "nets": [
            {"name": "CLK", "nodes": [["U1", "3"], ["U2", "5"]],
             "net_style": "hierarchical", "length_class": "matched"},
            {"name": "LOC_A", "nodes": [["U1", "2"], ["R1", "1"]], "length_class": "short"},
            {"name": "LOC_B", "nodes": [["U2", "2"], ["R2", "1"]],
             "length_class": "long_ok"},
            {"name": "GND", "nodes": [["U1", "8"], ["U2", "8"], ["R1", "2"], ["R2", "2"]]},
        ],
    }
    build_project(spec, tmp_path, project_name="ms")
    flags = {f: (tmp_path / f).read_text().count("(netclass_flag ")
             for f in ("ms.kicad_sch", "sheet_a.kicad_sch", "sheet_b.kicad_sch")}
    assert flags == {"ms.kicad_sch": 0, "sheet_a.kicad_sch": 2, "sheet_b.kicad_sch": 2}
    got = {n["name"]: n.get("length_class")
           for n in extract_multi_sheet_spec(tmp_path / "ms.kicad_sch")["nets"]}
    assert got == {"CLK": "matched", "LOC_A": "short", "LOC_B": "long_ok", "GND": None}


def test_extractor_reads_a_mid_wire_flag_and_the_legacy_legend(tmp_path: Path):
    """The extractor accepts what KiCad accepts — a flag dropped mid-wire joins
    that wire's net — and keeps reading the pre-SR-1799 ``LengthClass:`` legend."""
    build_project(_ROUND_TRIP_SPEC, tmp_path, project_name="rt2")
    path = tmp_path / "rt2.kicad_sch"
    sch = path.read_text()
    flag = re.search(r'\t\(netclass_flag ""\n.*?\n\t\)\n', sch, re.DOTALL).group(0)
    (fx, fy), = _flag_anchors(flag)
    stripped = sch.replace(flag, "")
    # A CLK wire that ends at the flag; move the flag to that wire's middle.
    wires = [tuple(float(v) for v in w) for w in re.findall(
        r"\(pts \(xy ([-\d.]+) ([-\d.]+)\) \(xy ([-\d.]+) ([-\d.]+)\)\)", sch)]
    ax, ay, bx, by = next(w for w in wires if (fx, fy) in ((w[0], w[1]), (w[2], w[3]))
                          and abs(w[0] - w[2]) + abs(w[1] - w[3]) > 5.0)
    mid = ((ax + bx) / 2, (ay + by) / 2)
    moved = re.sub(r"\(at [-\d.]+ [-\d.]+ (\d+)\)",
                   f"(at {mid[0]:.4f} {mid[1]:.4f} \\1)", flag, count=1)
    path.write_text(stripped.replace("\t(sheet_instances", moved + "\t(sheet_instances"))
    by_net = {n["name"]: n for n in extract_spec(path)["nets"]}
    assert by_net["CLK"].get("length_class") == "short"
    assert "length_class" not in by_net["GND"]
    # Legacy: no flag at all, only the visible legend the old writer drew.
    legend = ('\t(text "LengthClass: CLK: short"\n\t\t(at 20 20 0)\n'
              "\t\t(effects (font (size 1.0 1.0)))\n"
              '\t\t(uuid "5b0c3f8e-1799-4d3a-9e0b-000000001799")\n\t)\n')
    path.write_text(stripped.replace("\t(sheet_instances", legend + "\t(sheet_instances"))
    by_net = {n["name"]: n for n in extract_spec(path)["nets"]}
    assert by_net["CLK"].get("length_class") == "short"
    assert not [a for a in extract_spec(path).get("annotations", ())
                if "LengthClass" in a["text"]]


# --- 4. R8 driver-aware shape upgrade --------------------------------------


def test_r8_driver_forces_output_input_across_sheets(tmp_path: Path):
    """``driver: "U1/3"`` on a 2-sheet hierarchical net produces
    ``output`` shape on U1's sheet and ``input`` on the consumer
    sheet — overrides the bidirectional default from 4c-3b."""
    spec = {
        "parts": [
            {"ref": "U1", "value": "MCU", "footprint": "SOIC-8",
             "sheet": "sheet_a", "at_mm": [100, 50]},
            {"ref": "U2", "value": "SENSOR", "footprint": "SOIC-8",
             "sheet": "sheet_b", "at_mm": [100, 50]},
        ],
        "nets": [
            {"name": "CLK_OUT",
             "nodes": [["U1", "3"], ["U2", "5"]],
             "net_style": "hierarchical",
             "driver": "U1/3"},
            {"name": "GND",
             "nodes": [["U1", "8"], ["U2", "8"]]},
        ],
    }
    build_project(spec, tmp_path, project_name="r8_driver")
    import re
    pattern = re.compile(
        r'\(hierarchical_label "CLK_OUT"(.*?)\(shape (\w+)\)',
        re.DOTALL,
    )
    sheet_a = (tmp_path / "sheet_a.kicad_sch").read_text()
    sheet_b = (tmp_path / "sheet_b.kicad_sch").read_text()
    m_a = pattern.search(sheet_a)
    m_b = pattern.search(sheet_b)
    assert m_a is not None and m_a.group(2) == "output", (
        f"sheet_a shape: {m_a.group(2) if m_a else 'NO MATCH'}"
    )
    assert m_b is not None and m_b.group(2) == "input", (
        f"sheet_b shape: {m_b.group(2) if m_b else 'NO MATCH'}"
    )


# --- 5. MCP_* BOM stripper ---------------------------------------------------


def test_strip_mcp_columns_removes_mcp_prefixed_only():
    """Helper-level test: ``MCP_*`` columns drop, others survive."""
    with tempfile.TemporaryDirectory() as td:
        csv_path = Path(td) / "bom.csv"
        csv_path.write_text(
            "Reference,Value,Footprint,Purpose,MCP_PlacementHint,"
            "MCP_Criticality,LengthClass,Driver,Consumers\n"
            "R1,10k,0603,Pull-up,near U7,high,short,U1/3,R1/1\n"
            "C1,100n,0603,Decoupling,top edge,medium,,,\n"
        )
        _strip_mcp_columns(csv_path)
        rows = list(csv.reader(csv_path.read_text().splitlines()))
        assert rows[0] == [
            "Reference", "Value", "Footprint", "Purpose",
            "LengthClass", "Driver", "Consumers",
        ]
        # Data rows preserve corresponding columns
        assert rows[1] == [
            "R1", "10k", "0603", "Pull-up", "short", "U1/3", "R1/1",
        ]


def test_strip_mcp_columns_no_op_when_no_mcp_columns():
    """If the BOM has no MCP_ columns, the file is left byte-identical."""
    with tempfile.TemporaryDirectory() as td:
        csv_path = Path(td) / "bom.csv"
        original = "Reference,Value,Footprint\nR1,10k,0603\n"
        csv_path.write_text(original)
        _strip_mcp_columns(csv_path)
        assert csv_path.read_text() == original


def test_strip_mcp_columns_handles_empty_file_gracefully():
    """Best-effort: empty / malformed file leaves no error."""
    with tempfile.TemporaryDirectory() as td:
        csv_path = Path(td) / "bom.csv"
        csv_path.write_text("")
        _strip_mcp_columns(csv_path)  # should not raise


# --- 6. SR-1085: R25 endpoints are PARTITIONED by the multi-sheet split -------

# Two sheets, one cross-sheet net whose driver lives on sheet_a and whose
# consumer lives on sheet_b. The driver/consumers fields name endpoints of the
# net, so the per-sheet subset must project them the same way it projects
# ``nodes`` — carrying the parent net's driver onto sheet_b made sch_gd's
# re-parse trip R25 and ``build_project`` raise (SR-1085).
CROSS_SHEET_DRIVER_SPEC = {
    "parts": [
        {"ref": "U1", "value": "MCU", "footprint": "SOIC-8",
         "sheet": "sheet_a", "at_mm": [100, 50]},
        {"ref": "U2", "value": "SENSOR", "footprint": "SOIC-8",
         "sheet": "sheet_b", "at_mm": [100, 50]},
    ],
    "nets": [
        {"name": "CLK_OUT",
         "nodes": [["U1", "3"], ["U2", "5"]],
         "net_style": "hierarchical",
         "driver": "U1/3",
         "consumers": ["U2/5"]},
        {"name": "GND", "nodes": [["U1", "8"], ["U2", "8"]]},
    ],
}


def test_subset_spec_dict_partitions_driver_and_consumers():
    """``_subset_spec_dict_for_sheet`` narrows ``driver``/``consumers`` to the
    endpoints that landed on this sheet — the driver stays on the fragment that
    owns the driving pin, and every other fragment declares no local driver
    (rather than inheriting a driver it doesn't contain)."""
    from kicad_mcp.authoring.sch.hierarchy import _subset_spec_dict_for_sheet

    part_sheet = {"U1": "sheet_a", "U2": "sheet_b"}
    sub_a = _subset_spec_dict_for_sheet(
        CROSS_SHEET_DRIVER_SPEC, "sheet_a", part_sheet)
    sub_b = _subset_spec_dict_for_sheet(
        CROSS_SHEET_DRIVER_SPEC, "sheet_b", part_sheet)
    clk_a = next(n for n in sub_a["nets"] if n["name"] == "CLK_OUT")
    clk_b = next(n for n in sub_b["nets"] if n["name"] == "CLK_OUT")

    assert clk_a["nodes"] == [["U1", "3"]]
    assert clk_a["driver"] == "U1/3"          # driving pin is on this sheet
    assert "consumers" not in clk_a           # consumer is not
    assert clk_b["nodes"] == [["U2", "5"]]
    assert "driver" not in clk_b              # driving pin is NOT on this sheet
    assert clk_b["consumers"] == ["U2/5"]

    # The projection is a partition, so the fragments re-merge (by union, the
    # way extract_multi_sheet_spec unifies same-name nets) to the original.
    drivers = [n.get("driver") for n in (clk_a, clk_b)]
    assert drivers.count("U1/3") == 1
    merged_consumers = [c for n in (clk_a, clk_b) for c in n.get("consumers", [])]
    assert merged_consumers == ["U2/5"]

    # Every emitted fragment must satisfy R25 on re-parse — that is the check
    # gd_bridge runs, and the one that used to raise.
    for sub in (sub_a, sub_b):
        parse_spec(sub, strict=False)


@pytest.mark.parametrize("engine", ["sch_gd"])   # legacy removed, SR-1732
def test_cross_sheet_driver_builds_on_both_engines(tmp_path: Path, engine: str):
    """SR-1085: a driver/consumers-carrying multi-sheet spec builds on the sch_gd
    engine (it raised ``ValueError: driver … not in net's nodes``), and the R8
    shape upgrade lands identically on both engines — shapes are derived at the
    parent level from the FULL circuit, so partitioning the sub-spec's endpoints
    cannot move them."""
    import re
    build_project(CROSS_SHEET_DRIVER_SPEC, tmp_path,
                  project_name="x_driver", engine=engine)
    pattern = re.compile(
        r'\(hierarchical_label "CLK_OUT"(.*?)\(shape (\w+)\)', re.DOTALL)
    m_a = pattern.search((tmp_path / "sheet_a.kicad_sch").read_text())
    m_b = pattern.search((tmp_path / "sheet_b.kicad_sch").read_text())
    assert m_a is not None and m_a.group(2) == "output", (
        f"[{engine}] sheet_a shape: {m_a.group(2) if m_a else 'NO MATCH'}")
    assert m_b is not None and m_b.group(2) == "input", (
        f"[{engine}] sheet_b shape: {m_b.group(2) if m_b else 'NO MATCH'}")


# Real-symbol two-sheet fixture (the canonical 4b-3 TWO_STAGE_DIVIDER) with the
# R25 endpoint fields added: R1/2 drives MID, R2/1 + R3/1 consume it, and the
# split puts R3 on the other sheet. This one is genuinely ERC-clean, so it can
# carry the completeness gate the placeholder-symbol fixture above cannot.
TWO_STAGE_DIVIDER_WITH_DRIVER = {
    "parts": [
        {"ref": "R1", "value": "10k", "footprint": "0603",
         "sheet": "stage_a", "at_mm": [100, 50]},
        {"ref": "R2", "value": "10k", "footprint": "0603",
         "sheet": "stage_a", "at_mm": [100, 53]},
        {"ref": "R3", "value": "10k", "footprint": "0603",
         "sheet": "stage_b", "at_mm": [105, 50]},
        {"ref": "C1", "value": "100n", "footprint": "0603",
         "sheet": "stage_b", "at_mm": [105, 53]},
    ],
    "nets": [
        {"name": "VIN", "nodes": [["R1", "1"]]},
        {"name": "MID", "nodes": [["R1", "2"], ["R2", "1"], ["R3", "1"]],
         "driver": "R1/2", "consumers": ["R2/1", "R3/1"]},
        {"name": "VOUT", "nodes": [["R3", "2"], ["C1", "1"]]},
        {"name": "GND", "nodes": [["R2", "2"], ["C1", "2"]]},
    ],
}


def test_cross_sheet_driver_erc_and_netlist_clean_on_default_engine(
        tmp_path: Path):
    """The SR-1085 fix has to be ERC- and netlist-complete, not merely
    non-raising: on the DEFAULT engine, a driver/consumers-carrying two-sheet
    spec runs ERC with zero errors (only the expected isolated_pin_label on the
    single-node VIN interface) and the multi-sheet extraction re-merges to
    exactly the spec's connectivity."""
    from kicad_mcp.authoring.sch_extractor import extract_multi_sheet_spec
    from kicad_mcp.cli import KiCadCli

    result = build_project(TWO_STAGE_DIVIDER_WITH_DRIVER, tmp_path,
                           project_name="x_driver_erc")
    root_sch = Path(result["files"]["sch"])
    r = KiCadCli().erc(root_sch, report_path=tmp_path / "r.erc.json")
    assert r.returncode == 0, r.stderr
    violations: list[dict] = []
    for sheet in r.report.get("sheets", []):
        violations.extend(sheet.get("violations", []))
    errors = [v for v in violations if v["severity"] == "error"]
    assert errors == [], f"ERC errors: {[v['type'] for v in errors]}"
    warning_types = {v["type"] for v in violations if v["severity"] == "warning"}
    assert not warning_types - {"isolated_pin_label"}, (
        f"unexpected ERC warnings: {warning_types}")

    # netlist_ok: the emitted hierarchy carries the spec's nets, node for node.
    extracted = extract_multi_sheet_spec(root_sch)
    got = {n["name"]: sorted(tuple(x) for x in n["nodes"])
           for n in extracted["nets"]}
    want = {n["name"]: sorted(tuple(x) for x in n["nodes"])
            for n in TWO_STAGE_DIVIDER_WITH_DRIVER["nets"]}
    assert got == want, f"netlist diverged: {got} != {want}"
