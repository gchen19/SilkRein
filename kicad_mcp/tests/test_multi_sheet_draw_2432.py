"""SR-2432 — a hierarchical build runs each ``draw`` entry on ONE sheet and reports it.

``_subset_spec_dict_for_sheet`` carried the spec's ``draw`` list verbatim to
every sub-sheet, so each sheet's run also received the other sheets' entries
and declined them by name; and ``build_multi_sheet_project`` dropped every
sub-sheet's ``draw`` report, so ``build_project`` returned ``ok`` with no
``draw`` key and no warning while the lock files showed the poses had fired.

Now the list is partitioned by the sheet of the parts each entry names, every
sub-sheet carries its own report (``sub_sheets[i]["draw"]``), the result carries
the merge in the spec's own index space with each row tagged ``sheet``, and the
SR-1854 warnings read the merge. An entry whose parts span two sheets is declined
with a reason naming both.
"""
from __future__ import annotations

import json
from pathlib import Path

from kicad_mcp.authoring.sch.hierarchy import _partition_draw_by_sheet, _with_sheet_draw
from kicad_mcp.authoring.sch_gd.draw_report import (
    draw_entry_refs,
    draw_report_warnings,
    merge_sheet_draw_reports,
)

_FIXTURE = Path(__file__).parent / "datasets" / "cross_sheet" / "two_sheet_signal_clean.spec.json"
_PART_SHEET = {"U1": "sheet_a", "R1": "sheet_a", "U2": "sheet_b", "R2": "sheet_b"}

_PLACE_A = {"place": "R1", "relative_to": "U1", "side": "left", "gap_mm": 12.7}
_PLACE_B = {"place": "R2", "relative_to": "U2", "side": "left", "gap_mm": 12.7}
_CROSS = {"place": "R1", "relative_to": "U2", "side": "left", "gap_mm": 12.7}


def _spec(draw):
    spec = json.loads(_FIXTURE.read_text())
    spec["draw"] = draw
    return spec


# --- the partition (no build) -------------------------------------------------

def test_entry_refs_cover_every_verb():
    assert draw_entry_refs(_CROSS) == ["R1", "U2"]
    assert draw_entry_refs({"place": "U2", "relative_to": "U1",
                            "align": "pin:U1.4=U2.1"}) == ["U2", "U1"]
    assert draw_entry_refs({"place": "J1", "relative_to": "sheet"}) == ["J1"]
    chain = {"anchor": "U1#u2.6", "chain": [
        {"gap_mm": 5}, {"shunt_down": "C2"}, {"series": "R11"},
        {"branch": [[{"to": "U3.2"}], [{"series": "R4"}, {"label": True}]]}]}
    assert draw_entry_refs(chain) == ["U1", "C2", "R11", "U3", "R4"]
    assert draw_entry_refs("nonsense") == [] and draw_entry_refs({}) == []


def test_two_place_entries_land_one_per_sheet():
    by_sheet, declined = _partition_draw_by_sheet([_PLACE_A, _PLACE_B], _PART_SHEET)
    assert by_sheet == {"sheet_a": [0], "sheet_b": [1]}
    assert declined == []


def test_cross_sheet_entry_is_declined_naming_both_sheets():
    by_sheet, declined = _partition_draw_by_sheet([_CROSS, _PLACE_B], _PART_SHEET)
    assert by_sheet == {"sheet_b": [1]}
    (row,) = declined
    assert (row["index"], row["verb"], row["ref"], row["decision"], row["sheet"]) \
        == (0, "place", "R1", "declined", "sheet_a")
    assert "R1 on 'sheet_a'" in row["rationale"] and "U2 on 'sheet_b'" in row["rationale"]


def test_entry_naming_no_part_is_declined_not_dropped():
    by_sheet, declined = _partition_draw_by_sheet(
        [{"place": "R9", "relative_to": "U9"}, {"gap_mm": 3}], _PART_SHEET)
    assert by_sheet == {}
    assert [r["decision"] for r in declined] == ["declined", "declined"]
    assert "R9" in declined[0]["rationale"] and declined[1]["sheet"] is None


def test_unknown_ref_beside_a_known_one_goes_to_that_sheet():
    # the sheet's own run declines it by name — the partition does not pre-empt that
    by_sheet, declined = _partition_draw_by_sheet(
        [{"place": "R9", "relative_to": "U1"}], _PART_SHEET)
    assert by_sheet == {"sheet_a": [0]} and declined == []


def test_sheet_slice_keeps_list_order_and_drops_an_empty_key():
    draw = [_PLACE_B, _PLACE_A, _CROSS]
    sub = {"parts": [], "nets": [], "draw": draw, "_lib_symbols": {}}
    assert _with_sheet_draw(sub, draw, [1])["draw"] == [_PLACE_A]
    assert "draw" not in _with_sheet_draw(sub, draw, [])
    no_draw = {"parts": [], "nets": []}
    assert _with_sheet_draw(no_draw, None, []) is no_draw


def test_merge_reindexes_into_the_spec_and_tags_the_sheet():
    rep_b = {"entries": [{"index": 0, "verb": "place", "ref": "R2", "decision": "posed",
                          "rationale": "place R2 left of U2",
                          "order_bound_rerun": {"after": 1, "moved": ["R2"]}},
                         {"index": 1, "verb": "chain", "ref": "U2", "decision": "declined",
                          "rationale": "blocked until draw[0] ran"}],
             "retracted": [{"template": "t", "decision": "retracted", "dropped_nets": [],
                            "kept_nets": [], "cause": 1, "rationale": ""}],
             "drift": {"R2": 3.0}, "stretched": [],
             "anomalies": [{"component": "user_pose", "subject": "draw[1]",
                            "decision": "declined", "rationale": ""}],
             "rewritten_wires": [{"net": "N", "draw": 0, "why": "", "segments": [1, 2]}],
             "counts": {}}
    cross = {"index": 0, "verb": "place", "ref": "R1", "sheet": "sheet_a",
             "decision": "declined", "rationale": "parts span sheets"}
    merged = merge_sheet_draw_reports(
        [("sheet_a", [], None), ("sheet_b", [1, 2], rep_b)], [cross])
    assert [(e["index"], e["sheet"], e["decision"]) for e in merged["entries"]] == [
        (0, "sheet_a", "declined"), (1, "sheet_b", "posed"), (2, "sheet_b", "declined")]
    assert merged["entries"][1]["order_bound_rerun"]["after"] == 2
    assert merged["entries"][2]["rationale"] == "blocked until draw[1] ran"
    assert merged["retracted"][0]["cause"] == 2 and merged["retracted"][0]["sheet"] == "sheet_b"
    assert merged["anomalies"][0]["subject"] == "draw[2]"
    assert merged["rewritten_wires"][0]["draw"] == 1
    assert merged["drift"] == {"R2": 3.0}
    c = merged["counts"]
    assert (c["entries"], c["posed"], c["declined"], c["retracted"], c["drifted"],
            c["anomalies"], c["rewritten_wires"]) == (3, 1, 2, 1, 1, 1, 2)
    assert any(w.startswith("draw: 2 of 3 entries not honoured")
               for w in draw_report_warnings(merged))


def test_merge_of_sheets_without_a_report_is_empty_not_none():
    merged = merge_sheet_draw_reports([("a", [], None), ("b", [], None)], [])
    assert merged["entries"] == [] and merged["drift"] is None
    assert merged["counts"]["entries"] == 0


# --- the build ----------------------------------------------------------------

def _build(draw, tmp_path):
    from kicad_mcp.authoring.project_builder import build_project
    return build_project(_spec(draw), tmp_path, project_name="t2432", engine="sch_gd")


def _draw_warnings(result):
    return [w for w in result["warnings"] if w.startswith("draw:")]


def test_each_sheet_poses_its_own_entry(tmp_path):
    r = _build([_PLACE_A, _PLACE_B], tmp_path)
    assert r["ok"]
    per_sheet = {s["name"]: s["draw"] for s in r["sub_sheets"]}
    assert set(per_sheet) == {"sheet_a", "sheet_b"}
    for name, rep in per_sheet.items():
        assert (rep["counts"]["entries"], rep["counts"]["posed"], rep["counts"]["declined"]) \
            == (1, 1, 0), name
    assert {s["name"]: s["draw_indices"] for s in r["sub_sheets"]} == {
        "sheet_a": [0], "sheet_b": [1]}
    merged = r["draw"]
    assert [(e["index"], e["sheet"], e["ref"], e["decision"]) for e in merged["entries"]] == [
        (0, "sheet_a", "R1", "posed"), (1, "sheet_b", "R2", "posed")]
    assert (merged["counts"]["entries"], merged["counts"]["posed"],
            merged["counts"]["declined"], merged["counts"]["drifted"]) == (2, 2, 0, 0)
    assert _draw_warnings(r) == []
    # the pose fired on the emitted sheet: R1 stands LEFT of U1 (it starts to its right)
    sch_a = next(s["path"] for s in r["sub_sheets"] if s["name"] == "sheet_a")
    from kicad_mcp.authoring.sch_gd.draw_report import _emitted_positions
    pos = _emitted_positions(Path(sch_a))
    assert pos[("R1", 1)][0] < pos[("U1", 1)][0]


def test_cross_sheet_entry_is_loud_on_a_hierarchical_build(tmp_path):
    r = _build([_CROSS, _PLACE_B], tmp_path)
    assert r["ok"]
    merged = r["draw"]
    assert [(e["index"], e["sheet"], e["decision"]) for e in merged["entries"]] == [
        (0, "sheet_a", "declined"), (1, "sheet_b", "posed")]
    why = merged["entries"][0]["rationale"]
    assert "R1 on 'sheet_a'" in why and "U2 on 'sheet_b'" in why
    assert (merged["counts"]["posed"], merged["counts"]["declined"]) == (1, 1)
    # sheet_a received no entry (its report is None); sheet_b posed spec draw[1] as its draw[0]
    per_sheet = {s["name"]: s for s in r["sub_sheets"]}
    assert per_sheet["sheet_a"]["draw"] is None and per_sheet["sheet_a"]["draw_indices"] == []
    assert per_sheet["sheet_b"]["draw_indices"] == [1]
    assert per_sheet["sheet_b"]["draw"]["entries"][0]["index"] == 0
    (warning,) = _draw_warnings(r)
    assert warning.startswith(
        "draw: 1 of 2 entries not honoured — draw[0] declined: parts span sheets")


def test_no_draw_keeps_the_result_shape(tmp_path):
    from kicad_mcp.authoring.project_builder import build_project
    r = build_project(json.loads(_FIXTURE.read_text()), tmp_path,
                      project_name="t2432", engine="sch_gd")
    assert r["ok"] and "draw" not in r
    assert all("draw" not in s and "draw_indices" not in s for s in r["sub_sheets"])
    assert _draw_warnings(r) == []
