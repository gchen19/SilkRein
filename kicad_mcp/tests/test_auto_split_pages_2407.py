"""SR-2407 — the real-estate planner reports every page's part count, and an authored
partition is still split within each sheet by default.

Found on rp2040_min (40 parts the author put on 4 sheets): the planner rewrote them
into 9 pages, one of them a 3-pin SWD header alone on A4, deciding with the legacy
``Cluster.pack`` dims sch_gd never draws with. Two fixes were built and judged and
did NOT ship (``cluster_sheet_planner``'s module docstring has the numbers): keeping
the authored partition whole by default, and a three-part page floor. What this
file locks:

1. **The default is unchanged**: an authored multi-sheet partition is split WITHIN
   each authored sheet; ``auto_split=False`` keeps it whole; SR-338's single-sheet
   rule holds.
2. **``auto_split["pages"]``** names every page with ``part_count``, ``refs`` and the
   authored sheet it came ``from`` — on a dry run, the pages the planner would have
   made — so a 1-part page is visible without a render.
"""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

import kicad_mcp.authoring.sch.cluster_sheet_planner as planner_mod
from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb_writer import CircuitSpec, PartSpec, parse_spec
from kicad_mcp.authoring.project_builder_options import _BuildOptions
from kicad_mcp.authoring.project_builder_stages import _auto_split_pages, _plan_sheets

_FX = Path(__file__).resolve().parent / "datasets" / "hand_authored_references"


# --- fixtures ---------------------------------------------------------------------------

def _two_sheet_spec() -> dict:
    """Four resistors the author put on two named sheets, two subsystems."""
    parts = [{"ref": "R1", "value": "1k", "footprint": "0402", "subsystem": "A", "sheet": "left"},
             {"ref": "R2", "value": "1k", "footprint": "0402", "subsystem": "A", "sheet": "left"},
             {"ref": "R3", "value": "1k", "footprint": "0402", "subsystem": "B", "sheet": "right"},
             {"ref": "R4", "value": "1k", "footprint": "0402", "subsystem": "B", "sheet": "right"}]
    nets = [{"name": "A1", "nodes": [["R1", "1"], ["R2", "1"]]},
            {"name": "B1", "nodes": [["R3", "1"], ["R4", "1"]]},
            {"name": "GND", "nodes": [["R1", "2"], ["R2", "2"], ["R3", "2"], ["R4", "2"]]}]
    return {"parts": parts, "nets": nets}


def _always_split_planner(calls):
    """Stand-in planner that reports overflow on every sheet and halves it (the
    SR-338 harness; build_project imports the name from the module at call time)."""
    def fake(circuit, half_extents, *, catalog=None):
        calls.append(True)
        by_sheet: dict = {}
        for p in circuit.parts:
            by_sheet.setdefault(p.sheet, []).append(p)
        new_parts, report = [], {}
        for sheet_name, parts in by_sheet.items():
            base = sheet_name or "sheet"
            key = sheet_name if sheet_name is not None else "_flat"
            names = [f"{base}_p1", f"{base}_p2"]
            report[key] = names
            for i, p in enumerate(parts):
                new_parts.append(replace(p, sheet=names[i % 2]))
        return replace(circuit, parts=new_parts), report
    return fake


def _mk(ref, subsystem, sheet=None):
    return PartSpec(ref=ref, value="x", footprint="0603", subsystem=subsystem, sheet=sheet)


# --- 1. the default still splits within an authored sheet; False keeps it ---------------

def test_authored_partition_is_split_within_each_sheet_by_default(monkeypatch):
    """Pre- and post-SR-2407: the planner's rewrite applies to a spec whose parts name two
    sheets, and it never crosses an authored boundary — each page's ``from`` is the
    authored sheet it was carved out of."""
    calls = []
    monkeypatch.setattr(planner_mod, "plan_sheet_assignments", _always_split_planner(calls))
    circuit = parse_spec(_two_sheet_spec(), strict=False)
    out, hierarchical, info = _plan_sheets(_BuildOptions(), circuit, None)
    assert calls and hierarchical is True
    assert info["applied"] is True and info["skipped_reason"] is None
    assert {p.sheet for p in out.parts} == {"left_p1", "left_p2", "right_p1", "right_p2"}
    assert info["split_report"] == {"left": ["left_p1", "left_p2"],
                                    "right": ["right_p1", "right_p2"]}
    assert info["warnings"] == []
    assert [(pg["sheet"], pg["from"], pg["part_count"]) for pg in info["pages"]] == [
        ("left_p1", "left", 1), ("left_p2", "left", 1),
        ("right_p1", "right", 1), ("right_p2", "right", 1)]
    assert info["pages"][0]["refs"] == ["R1"]
    assert all(pg["from"] in {"left", "right"} for pg in info["pages"]), \
        "a page is always carved out of ONE authored sheet"


def test_auto_split_false_keeps_an_authored_partition(monkeypatch):
    """The opt-out that keeps an authored partition whole is ``auto_split=False`` (the
    SR-2389 nosplit arm): the planner dry-runs, the author's sheets are emitted, the
    would-be pages are reported with their counts, and the warning names the overflow."""
    monkeypatch.setattr(planner_mod, "plan_sheet_assignments", _always_split_planner([]))
    circuit = parse_spec(_two_sheet_spec(), strict=False)
    out, hierarchical, info = _plan_sheets(_BuildOptions(auto_split=False), circuit, None)
    assert hierarchical is True
    assert {p.sheet for p in out.parts} == {"left", "right"}, "author's sheets kept"
    assert info["applied"] is False and info["skipped_reason"] == "auto_split=False"
    assert len(info["warnings"]) == 2
    for w in info["warnings"]:
        assert "auto_split=False" in w and "overflows" in w
    assert sum(pg["part_count"] for pg in info["pages"]) == 4
    assert {pg["from"] for pg in info["pages"]} == {"left", "right"}


def test_single_named_sheet_is_still_author_explicit(monkeypatch):
    """SR-338's rule is untouched: one named sheet on every part is never split."""
    monkeypatch.setattr(planner_mod, "plan_sheet_assignments", _always_split_planner([]))
    spec = _two_sheet_spec()
    for p in spec["parts"]:
        p["sheet"] = "main"
    _, hier, info = _plan_sheets(_BuildOptions(), parse_spec(spec, strict=False), None)
    assert hier is False and info["skipped_reason"] == "author_explicit_single_sheet"
    assert info["applied"] is False


def test_build_project_result_carries_pages(tmp_path, monkeypatch):
    """End to end: the result's ``auto_split.pages`` exists on a dry run, names the
    would-be pages and their counts, and the emitted project is the author's."""
    monkeypatch.setattr(planner_mod, "plan_sheet_assignments", _always_split_planner([]))
    spec = json.loads((_FX / "opamp_inverter" / "spec.json").read_text())
    assert all(p.get("sheet") == "main" for p in spec["parts"])
    r = build_project(spec, tmp_path, project_name="afe")
    assert r["ok"] is True
    a = r["auto_split"]
    assert a["applied"] is False and a["skipped_reason"] == "author_explicit_single_sheet"
    assert [pg["sheet"] for pg in a["pages"]] == ["main_p1", "main_p2"]
    assert sum(pg["part_count"] for pg in a["pages"]) == len(spec["parts"])
    assert all(pg["from"] == "main" for pg in a["pages"])
    assert "sub_sheets" not in r


# --- 2. pages ---------------------------------------------------------------------------

def test_auto_split_pages_rows():
    c = CircuitSpec(parts=[_mk("R1", "A", "s_p1"), _mk("R2", "A", "s_p1"), _mk("R3", "B", "s_p2"),
                           _mk("R4", "B")], nets=[])
    rows = _auto_split_pages(c, {"s": ["s_p1", "s_p2"], "_flat": ["_flat"]})
    assert rows == [
        {"sheet": "s_p1", "from": "s", "part_count": 2, "refs": ["R1", "R2"]},
        {"sheet": "s_p2", "from": "s", "part_count": 1, "refs": ["R3"]},
        {"sheet": "_flat", "from": "_flat", "part_count": 1, "refs": ["R4"]},
    ]


@pytest.mark.parametrize("knob", [True, False])
def test_pages_present_for_every_knob(knob):
    _, _, info = _plan_sheets(_BuildOptions(auto_split=knob),
                              parse_spec(_two_sheet_spec(), strict=False), None)
    assert isinstance(info["pages"], list) and info["pages"]
    assert sum(pg["part_count"] for pg in info["pages"]) == 4
