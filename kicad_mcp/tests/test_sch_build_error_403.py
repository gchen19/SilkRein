"""#403 — a schematic that cannot be built is a structured error, and an authored
pose the shipped sheet did not keep is reported.

* The schematic-path refusals raise :class:`SchematicBuildError` (still a
  ``ValueError``, same message): the ``strict_net_merge`` open / short gates and the
  sheet-planning refusals. ``code``, ``nets``, ``parts`` and ``detail`` carry what
  used to live only in the sentence.
* The MCP ``build_project`` tool returns it as a result, ``error`` being
  ``as_dict()``.
* ``schematic_overrides`` names each authored ``at_mm`` / ``rotation_deg`` the
  shipped sheet did not keep.

The end-to-end case cuts a wire of the sheet the build just emitted, so kicad-cli's
netlist finds a real open (#565). It used to be the #397 board, whose open #493
removed; that board is now held to building whole (a ~2 min build, so ``slow``).
The raise path itself is held without KiCad below.
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
from silkroute.authoring.authoring import project_builder_stages as stages
from silkroute.authoring.authoring import schematic_overrides as so
from silkroute.authoring.authoring.emit_scans import (
    EmitBlockRefusal,
    _refuse_partition_split,
    _scan_net_merge,
    _scan_netlist_partition,
)
from silkroute.authoring.authoring.project_builder_options import (
    _multi_sheet_multi_unit_gate,
)
from silkroute.authoring.authoring.project_builder_stages import refusal_with_context
from silkroute.authoring.authoring.sch_refusals import (
    SchematicEmitRefusal,
    SheetPlanRefusal,
    refusal_result,
)
from silkroute.core.authoring.netlist_partition import check_netlist_partition
from silkroute.core.sch_build_error import SchematicBuildError

from kicad_mcp import server
from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb_writer import parse_spec

needs_kicad = pytest.mark.skipif(
    shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")

_REPO = Path(__file__).resolve().parents[2]
_HAND = Path(__file__).parent / "datasets" / "hand_authored_references"

_SPLIT = {"checked": True, "ok": False, "spec_nets": 2, "merged": [],
          "split": [{"spec_net": "AIN2_F",
                     "groups": [["C3.1", "R5.2", "U1.5"], ["D3.3"]]}],
          "unverified_pins": 0}
_MERGED = {**_SPLIT, "split": [],
           "merged": [{"emitted_net": "X", "spec_nets": ["A", "B"],
                       "pins": {"A": ["R1.1"], "B": ["R2.1", "R3.2"]}}]}


def _circuit(**sheets):
    return SimpleNamespace(parts=[SimpleNamespace(ref=r, sheet=s) for r, s in sheets.items()])


# ── the open / short gates ─────────────────────────────────────────────────────

def test_a_split_raises_net_split_with_both_halves():
    with pytest.raises(SchematicBuildError) as info:
        _scan_netlist_partition("unused.kicad_sch", None, True, precomputed=_SPLIT)
    exc = info.value
    assert isinstance(exc, ValueError)                       # every old except holds
    assert str(exc).endswith("First: spec net AIN2_F is 2 nets [C3.1, R5.2, U1.5 | D3.3]")
    assert exc.code == "net_split" and exc.nets == ("AIN2_F",)
    assert exc.parts == ("C3", "R5", "U1", "D3")
    assert exc.detail["split"][0]["groups"] == [["C3.1", "R5.2", "U1.5"], ["D3.3"]]
    assert exc.sheet is None and exc.hint
    d = exc.as_dict()
    assert d["code"] == "net_split" and d["message"] == str(exc)
    json.dumps(d)                                            # JSON-serialisable


def test_a_split_names_its_sheet_when_every_pin_sits_on_one():
    one = _circuit(C3="afe", R5="afe", U1="afe", D3="afe")
    with pytest.raises(SchematicBuildError) as info:
        _refuse_partition_split(_SPLIT, one)
    assert info.value.sheet == "afe"
    two = _circuit(C3="afe", R5="afe", U1="afe", D3="prot")
    with pytest.raises(SchematicBuildError) as info:
        _refuse_partition_split(_SPLIT, two)
    assert info.value.sheet is None


def test_a_merge_raises_net_merged():
    with pytest.raises(SchematicBuildError, match="merges 1 group") as info:
        _scan_netlist_partition("unused.kicad_sch", _circuit(R1="a", R2="a", R3="a"),
                                True, precomputed=_MERGED)
    exc = info.value
    assert exc.code == "net_merged" and exc.nets == ("A", "B")
    assert exc.parts == ("R1", "R2", "R3") and exc.sheet == "a"
    assert exc.detail["merged"] == _MERGED["merged"]


def test_no_gate_no_error():
    assert _scan_netlist_partition("u", None, False, precomputed=_SPLIT) is _SPLIT
    assert _scan_netlist_partition("u", None, False, precomputed=_MERGED) is _MERGED


def test_the_geometric_net_merge_scan_raises_net_merged(tmp_path, monkeypatch):
    from silkroute.schematic.authoring.sch.boundary_score import ViolationKind
    (tmp_path / "p.kicad_sch").write_text("(kicad_sch)")
    hit = SimpleNamespace(kind=ViolationKind.NET_MERGE, description="XL1 and XL2 bonded",
                          location=(1.0, 2.0))
    monkeypatch.setattr("silkroute.schematic.authoring.sch.boundary_score.score_schematic",
                        lambda path, **kw: SimpleNamespace(lethal=[hit]))
    monkeypatch.setattr("silkroute.schematic.authoring.sch.offwire_merge."
                        "_detect_offwire_label_merge", lambda pool: [])
    with pytest.raises(SchematicBuildError, match="1 NET-MERGE short") as info:
        _scan_net_merge(tmp_path, strict_net_merge=True)
    assert info.value.code == "net_merged" and info.value.sheet == "p.kicad_sch"
    assert info.value.detail["items"][0]["description"] == "XL1 and XL2 bonded"
    assert _scan_net_merge(tmp_path, strict_net_merge=False)["total"] == 1


def test_a_declash_bound_refusal_keeps_the_code():
    """SR-3114 wraps a merge the declash left as an EmitBlockRefusal; #403 keeps it a
    SchematicBuildError too, message unchanged."""
    with pytest.raises(SchematicBuildError) as info:
        _scan_netlist_partition("u", None, True, precomputed=_MERGED)
    hits = [{"stage": "pin_tip_declash", "count": 0, "limit": 0, "unit": "pipeline re-runs"}]
    out = refusal_with_context(info.value, {"hits": hits}, {"sch": "p.kicad_sch"})
    assert isinstance(out, SchematicEmitRefusal)
    assert isinstance(out, EmitBlockRefusal) and isinstance(out, SchematicBuildError)
    bound = " (schematic work bound: the pin-tip declash used all 0 re-runs)"
    assert str(out) == f"{info.value}{bound}"
    assert out.stage == "pin_tip_declash" and out.code == "net_merged"
    res = refusal_result(out)
    assert res["refused"] is True and res["stage"] == "pin_tip_declash"
    assert res["pin_tip_declash"] == hits and res["files"] == {"sch": "p.kicad_sch"}
    assert res["error"]["code"] == "net_merged" and res["error"]["message"] == str(out)


def test_a_refusal_without_a_bound_hit_is_the_same_error_with_its_files():
    with pytest.raises(SchematicBuildError) as info:
        _scan_netlist_partition("u", None, True, precomputed=_SPLIT)
    out = refusal_with_context(info.value, {"hits": []}, {"sch": "p.kicad_sch"})
    assert out is info.value and out.files == {"sch": "p.kicad_sch"}
    res = refusal_result(out)
    assert res == {"ok": False, "refused": True, "error": out.as_dict(),
                   "files": {"sch": "p.kicad_sch"}, "work_bound": {"hits": []}}


def test_an_emit_block_refusal_result_is_unchanged():
    exc = EmitBlockRefusal("rakes", gate="strict_wire_on_pin", stage="lethal_wire_on_pin",
                           items=[])
    assert refusal_result(exc) == exc.as_result() and refusal_result(exc)["error"] == "rakes"


# ── sheet planning ─────────────────────────────────────────────────────────────

def test_the_multi_unit_sheet_gate_is_sheet_plan_and_still_not_implemented():
    with pytest.raises(NotImplementedError, match="units span sheets") as info:
        _multi_sheet_multi_unit_gate(SimpleNamespace(schematic=True),
                                     {"U1": ["amp", "bias"]}, [])
    exc = info.value
    assert isinstance(exc, SheetPlanRefusal) and isinstance(exc, ValueError)
    assert exc.code == "sheet_plan" and exc.parts == ("U1",)
    assert exc.detail == {"unit_sheets": {"U1": ["amp", "bias"]}}
    warnings: list = []
    _multi_sheet_multi_unit_gate(SimpleNamespace(schematic=False), {"U1": ["a", "b"]},
                                 warnings)                  # board-only: a warning
    assert len(warnings) == 1


def test_a_direct_hierarchy_call_with_root_level_parts_is_sheet_plan(tmp_path):
    from silkroute.schematic.authoring.sch.hierarchy import build_multi_sheet_project
    spec = json.loads((_HAND / "opamp_inverter" / "spec.json").read_text())
    spec["parts"][0]["sheet"] = "amp"
    for part in spec["parts"][1:]:
        part.pop("sheet", None)                              # root-level
    with pytest.raises(SchematicBuildError, match="root-level parts") as info:
        build_multi_sheet_project(parse_spec(spec, strict=False), tmp_path,
                                  project_name="p", spec_dict=spec)
    assert info.value.code == "sheet_plan"
    assert set(info.value.parts) == {p["ref"] for p in spec["parts"][1:]}


# ── the MCP seam ───────────────────────────────────────────────────────────────

def test_the_mcp_tool_returns_a_schematic_build_error_as_a_result(tmp_path, monkeypatch):
    def _refuse(spec, out_dir, **kwargs):
        _scan_netlist_partition("u", None, True, precomputed=_SPLIT)

    monkeypatch.setattr("kicad_mcp.tools.authoring._build_project", _refuse)
    res = server.build_project({"parts": [], "nets": []}, str(tmp_path / "p"))
    assert res["ok"] is False and res["refused"] is True
    err = res["error"]
    assert err["code"] == "net_split" and err["nets"] == ["AIN2_F"]
    assert err["detail"]["split"][0]["groups"][1] == ["D3.3"]
    assert "splits 1 spec net" in err["message"]
    assert "build_s" in res                                   # the cost still rides on it


def test_a_plain_value_error_still_raises_through_the_tool(tmp_path, monkeypatch):
    def _boom(spec, out_dir, **kwargs):
        msg = "not a schematic refusal"
        raise ValueError(msg)

    monkeypatch.setattr("kicad_mcp.tools.authoring._build_project", _boom)
    with pytest.raises(ValueError, match="not a schematic refusal"):
        server.build_project({"parts": [], "nets": []}, str(tmp_path / "p"))


# ── schematic_overrides ────────────────────────────────────────────────────────

def _lock(path: Path, poses: dict) -> str:
    path.write_text(json.dumps({"version": 1, "parts": {
        r: {"at_mm": list(at), "rotation_deg": rot} for r, (at, rot) in poses.items()}}))
    return str(path)


def test_overrides_see_through_the_sheet_shift(tmp_path):
    spec = {"parts": [{"ref": "R1", "at_mm": [10, 10]}, {"ref": "R2", "at_mm": [20, 10]},
                      {"ref": "R3", "at_mm": [30, 10], "rotation_deg": 90},
                      {"ref": "R4"}]}                        # nothing authored
    lock = _lock(tmp_path / "l.json", {"R1": ((110, 60), 0.0), "R2": ((120.5, 60), 0.0),
                                       "R3": ((150, 75), 0.0), "R4": ((1, 1), 0.0)})
    rows = so.schematic_overrides(spec, {"files": {"lock": lock}, "preserved_refs": []})
    assert [(r["part"], r["key"]) for r in rows] == [("R3", "at_mm"), ("R3", "rotation_deg")]
    assert rows[0]["asked"] == [30.0, 10.0] and rows[0]["got"] == [150.0, 75.0]
    assert "+100.00, +50.00" in rows[0]["reason"] and rows[0]["sheet"] is None
    assert rows[1]["asked"] == 90.0 and rows[1]["got"] == 0.0


def test_overrides_report_every_position_when_none_kept_its_place(tmp_path):
    spec = {"parts": [{"ref": "A", "at_mm": [0, 0]}, {"ref": "B", "at_mm": [10, 0]},
                      {"ref": "C", "at_mm": [20, 0]}]}
    lock = _lock(tmp_path / "l.json", {"A": ((50, 50), 0.0), "B": ((40, 90), 0.0),
                                       "C": ((90, 10), 0.0)})
    rows = so.schematic_overrides(spec, {"files": {"lock": lock}})
    assert [r["part"] for r in rows] == ["A", "B", "C"]
    assert all("no two authored positions" in r["reason"] for r in rows)


def test_overrides_skip_preserved_doubled_and_lone_refs(tmp_path):
    spec = {"parts": [{"ref": "U1", "unit": 1, "at_mm": [0, 0]},
                      {"ref": "U1", "unit": 2, "at_mm": [9, 9]},   # per-unit form
                      {"ref": "R1", "at_mm": [0, 0], "rotation_deg": 450},
                      {"ref": "R2", "at_mm": [5, 5]}]}
    lock = _lock(tmp_path / "l.json", {"U1": ((70, 70), 0.0), "R1": ((40, 40), 90.0),
                                       "R2": ((99, 1), 0.0)})
    rows = so.schematic_overrides(spec, {"files": {"lock": lock}, "preserved_refs": ["R2"]})
    assert rows == []     # R1 alone on the sheet once R2 is preserved; 450 == 90
    assert so.schematic_overrides(spec, {"files": {"lock": None}}) == []
    assert so.schematic_overrides(None, {"files": {}}) == []


def test_overrides_are_per_sub_sheet(tmp_path):
    spec = {"parts": [{"ref": r, "at_mm": [i * 10, 0]} for i, r in enumerate("ABCD")]}
    la = _lock(tmp_path / "a.json", {"A": ((0, 0), 0.0), "B": ((10, 0), 0.0)})
    lb = _lock(tmp_path / "b.json", {"C": ((5, 5), 0.0), "D": ((80, 80), 0.0)})
    result = {"files": {"lock": None, "sub_sheets": [{"name": "a", "lock": la},
                                                     {"name": "b", "lock": lb}]},
              "sub_sheets": [{"name": "a", "preserved_refs": []}]}
    rows = so.schematic_overrides(spec, result)
    assert [(r["part"], r["sheet"]) for r in rows] == [("C", "b"), ("D", "b")]


@needs_kicad
def test_a_multi_block_sheet_lists_every_discarded_position(tmp_path):
    """signal_chain_3block: three subsystems on one sheet, so sch_gd band-seeds and
    every authored ``at_mm`` is discarded — each one is a row."""
    spec = json.loads((_HAND / "signal_chain_3block" / "spec.json").read_text())
    res = build_project(spec, tmp_path, project_name="p", strict_footprints=False)
    assert res["ok"]
    authored = sorted(p["ref"] for p in spec["parts"] if "at_mm" in p)
    assert len(authored) == 7
    rows = [r for r in res["schematic_overrides"] if r["key"] == "at_mm"]
    assert sorted(r["part"] for r in rows) == authored
    assert all(r["reason"].startswith("not kept") for r in rows)


# ── an open in the emitted sheet, end to end ───────────────────────────────────

_RC = Path(__file__).parent / "data" / "build_latency_3260" / "rc_filter_masked.json"


def _cut_a_wire(sch: Path, nets) -> dict:
    """Delete the first wire of ``sch`` whose loss opens a net; kicad-cli's report."""
    text = sch.read_text()
    for m in re.finditer(r"\n[ \t]*\(wire\b", text):
        depth, end = 0, text.index("(", m.start())
        while True:
            depth += {"(": 1, ")": -1}.get(text[end], 0)
            end += 1
            if depth == 0:
                break
        sch.write_text(text[:m.start()] + text[end:])
        report = check_netlist_partition(sch, nets)
        if report["split"]:
            return report
    pytest.fail("no wire of the emitted sheet carries a net on its own")


@needs_kicad
def test_an_open_in_the_emitted_sheet_is_a_net_split_through_the_library_and_the_tool(
        tmp_path, monkeypatch):
    spec = json.loads(_RC.read_text())["spec"]
    whole = build_project(spec, tmp_path / "whole", project_name="proj")
    assert whole["netlist_partition"]["checked"] and whole["netlist_partition"]["ok"]
    real, cuts = stages._scan_netlist_partition, []

    def cut_then_scan(root_sch, circuit, strict, precomputed=None):
        nets = [(n.name, n.nodes) for n in circuit.nets]
        cuts.append(_cut_a_wire(Path(root_sch), nets))
        return real(root_sch, circuit, strict)       # its own kicad-cli netlist
    monkeypatch.setattr(stages, "_scan_netlist_partition", cut_then_scan)

    with pytest.raises(SchematicBuildError) as info:
        build_project(spec, tmp_path / "lib", project_name="proj")
    exc, split = info.value, cuts[0]["split"]
    assert len(split) == 1 and len(split[0]["groups"]) == 2
    net, groups = split[0]["spec_net"], split[0]["groups"]
    wanted = next(n for n in parse_spec(spec).nets if n.name == net)
    pins = sorted(pin for half in groups for pin in half)
    assert pins == sorted(f"{r}.{p}" for r, p in wanted.nodes)
    assert exc.code == "net_split" and exc.nets == (net,)
    assert f"spec net {net} is 2 nets" in str(exc)
    assert exc.detail["split"][0]["groups"] == groups
    res = server.build_project(spec, str(tmp_path / "mcp"), project_name="proj")
    assert len(cuts) == 2
    assert res["ok"] is False and res["refused"] is True
    assert res["error"]["code"] == "net_split" and res["error"]["nets"] == [net]
    assert res["error"]["detail"]["split"][0]["groups"] == groups
    assert Path(res["files"]["sch"]).is_file()


# ── the #397 board ─────────────────────────────────────────────────────────────

_AFE4CH = _REPO / "experiments" / "authoring_ab_1792" / "runs" / "afe4ch" / "C" / \
    "afe4ch.spec.orig.json"
_ROT_397 = {"D1": 180, "R18": 270, "R19": 270, "R20": 270, "C9": 180, "C10": 180,
            "C11": 90, "R1": 180, "R3": 270, "R4": 90, "C1": 90, "R6": 90, "R8": 90,
            "C3": 90, "C4": 270, "R9": 180, "R11": 90, "R12": 180, "C5": 90, "R15": 270,
            "R16": 90, "C7": 90, "C8": 270}


def _spec_397() -> dict:
    spec = json.loads(_AFE4CH.read_text())
    for part in spec["parts"]:
        if part["ref"] in _ROT_397:
            part["rotation_deg"] = _ROT_397[part["ref"]]
    return spec


@pytest.mark.slow
@needs_kicad
@pytest.mark.skipif(not _AFE4CH.is_file(), reason="afe4ch experiment spec not present")
def test_the_397_board_builds_with_every_net_whole(tmp_path):
    """Its authored rotations opened AIN2_F (C3.1, R5.2, U1.5 | D3.3) until #493."""
    res = build_project(_spec_397(), tmp_path, project_name="proj",
                        schematic=True, place_board=True)
    rep = res["netlist_partition"]
    assert res["ok"] and rep["checked"] and rep["ok"], rep
    assert rep["split"] == [] and rep["merged"] == []
    assert rep["spec_nets"] == 27 and rep["pins_compared"] == 115
