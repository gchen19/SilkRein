"""#597 — the record of a chosen part, and the check that the design still uses it."""
from __future__ import annotations

import hashlib
import json
import re

import pytest
from silkroute.parts.footprints.compare import selection as S
from silkroute.parts.footprints.compare.selection import check_selections, record_selection
from silkroute.parts.footprints.compare.surface import compare_parts

from tests._compare_parts import AMPS, DAY, TABLES, amps, listing, merged, spec

WHO = "sourcing agent, on the rule 'cheapest that meets'"


@pytest.fixture
def saved(tmp_path):
    res = compare_parts(spec(), amps(), out_dir=tmp_path / "cmp", name="amps",
                        electrical_characteristics=str(TABLES))
    assert res["verdict"]["best"] == ["TLV9001"]
    return res["files"]["json"]


def record(saved, tmp_path, chosen="TLV9001", **kw) -> dict:
    folder = tmp_path / "board"
    folder.mkdir(exist_ok=True)
    return record_selection(saved, chosen, **{
        "project_path": folder / "amp.kicad_pro", "refs": ["U3"], "decided_by": WHO, **kw})


def read(res: dict) -> dict:
    assert res["ok"], res
    with open(res["path"], encoding="utf-8") as f:
        return json.load(f)


def design(**mpns) -> dict:
    return {"parts": [{"ref": r, "mpn": m} if m else {"ref": r} for r, m in mpns.items()]}


# --- the record ----------------------------------------------------------------

def test_the_record_names_the_rejected_parts_and_why(saved, tmp_path):
    r = read(record(saved, tmp_path))
    assert r["schema"] == "kicad_mcp.part_selection/1"
    assert r["chosen"]["mpn"] == "TLV9001"
    assert r["candidates"] == sorted(AMPS)
    out = {x["mpn"]: x for x in r["rejected"]}
    assert sorted(out) == sorted(set(AMPS) - {"TLV9001"})
    assert all(x["reasons"] for x in out.values())
    assert "must be ≥ 1 MHz; it has 350 kHz" in out["OPA333"]["reasons"][0]
    assert out["OPA333"]["status"] == "fails"
    assert "cheaper" in out["TLV9062"]["reasons"][0]


def test_the_record_has_the_requirement_the_dates_and_who_decided(saved, tmp_path):
    r = read(record(saved, tmp_path))
    assert r["requirement"]["constraints"][0]["field"] == "gain_bandwidth_hz"
    assert r["operating_point"]["supply"]["value"] == 5
    assert r["supply_data"]["retrieved"] == {"DigiKey": [DAY]}
    assert r["decided_by"] == WHO
    assert "person" not in json.dumps({k: v for k, v in r.items() if "decided" in k})
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00", r["decided_at"])
    with open(saved, "rb") as f:
        assert r["comparison"]["sha256"] == hashlib.sha256(f.read()).hexdigest()
    assert str(tmp_path) not in json.dumps(r)


def test_the_record_can_be_named_in_the_design_record_index(saved, tmp_path):
    res = record(saved, tmp_path, slot="front_end")
    entry = res["index_entry"]
    # the names and hashes that the index of #471 takes
    assert re.fullmatch(r"[a-z][a-z0-9_]*(\.[A-Za-z0-9_.-]+)?", entry["record"])
    assert entry["record"] == "part_selection.front_end"
    assert entry["path"] == "amp.part_selection.front_end.json"
    assert (entry["kind"], entry["hash_of"]) == ("intent", "bytes")
    with open(res["path"], "rb") as f:
        assert entry["sha256"] == hashlib.sha256(f.read()).hexdigest()


@pytest.mark.parametrize("who", [None, "", "  ", 7])
def test_who_decided_is_never_assumed(saved, tmp_path, who):
    res = record(saved, tmp_path, decided_by=who)
    assert res["ok"] is False
    assert "decided_by" in res["error"]
    assert not list((tmp_path / "board").iterdir())


@pytest.mark.parametrize(("chosen", "words"), [
    ("TLV9062", "not the comparison's first choice, TLV9001"), ("OPA333", "fails")])
def test_another_choice_than_the_first_needs_a_reason(saved, tmp_path, chosen, words):
    res = record(saved, tmp_path, chosen)
    assert res["ok"] is False
    assert words in res["error"]
    r = read(record(saved, tmp_path, chosen, reason="Already in stock here"))
    assert r["reason"] == "Already in stock here"
    first = next(x for x in r["rejected"] if x["mpn"] == "TLV9001")
    [said] = first["reasons"]
    assert said.endswith(f"first choices; {chosen} was chosen instead: Already in stock here")
    assert any("fails" in w for w in r["warnings"]) is (chosen == "OPA333")


def test_a_choice_that_was_not_shown_to_fit_carries_a_warning(tmp_path):
    res = compare_parts(spec(), [listing("AAA111", day=None)], out_dir=tmp_path)
    r = read(record(res["files"]["json"], tmp_path, "AAA111"))
    assert "AAA111 was not shown to meet every requirement" in r["warnings"]
    assert "DigiKey: figures without a retrieval date" in r["warnings"]


@pytest.mark.parametrize(("kw", "words"), [
    ({"chosen": "TLV9061"}, "not one part of the comparison"), ({"refs": []}, "refs must be"),
    ({"refs": ["../U3"]}, "refs must be"), ({"slot": "a/b"}, "slot"),
    ({"project_path": "x.kicad_pcb"}, "must be a .kicad_pro"),
    ({"project_path": "/no/such/folder/x.kicad_pro"}, "folder does not exist"),
    ({"reason": "x" * 2001}, "longer than")])
def test_a_faulty_call_records_nothing(saved, tmp_path, kw, words):
    res = record(saved, tmp_path, **kw)
    assert res["ok"] is False
    assert words in res["error"]
    assert not list((tmp_path / "board").iterdir())


def test_a_file_that_is_no_comparison_is_refused(tmp_path):
    for text in ("{", "[]", '{"schema": "other/1"}'):
        (tmp_path / "x.json").write_text(text, encoding="utf-8")
        assert record(tmp_path / "x.json", tmp_path)["ok"] is False
    assert record(tmp_path / "none.json", tmp_path)["ok"] is False


def test_a_record_is_replaced_only_on_request_and_says_what_it_replaced(saved, tmp_path):
    first = record(saved, tmp_path)
    again = record(saved, tmp_path, "TLV9062", reason="Two channels")
    assert again["ok"] is False
    assert "replace=True" in again["error"]
    r = read(record(saved, tmp_path, "TLV9062", reason="Two channels", replace=True))
    assert r["replaces"]["mpn"] == "TLV9001"
    assert r["replaces"]["sha256"] == first["index_entry"]["sha256"]


def test_one_reference_has_one_record(saved, tmp_path):
    assert record(saved, tmp_path, refs=["U3", "U4"])["ok"]
    res = record(saved, tmp_path, refs=["U4"])
    assert res["ok"] is False
    assert "U4 already has a selection, in amp.part_selection.U3.json" in res["error"]
    assert record(saved, tmp_path, refs=["U5"])["ok"]


# --- Mouser ----------------------------------------------------------------------

@pytest.fixture
def held(tmp_path):
    mouser = {**listing("AAA111", 0.31, 77123, source="mouser")}
    res = compare_parts(spec(), [merged(listing("AAA111", 1.75), mouser), listing("BBB222", 1.5)],
                        out_dir=tmp_path / "cmp")
    assert res["withheld_from_files"] is True
    return res["files"]["json"]


@pytest.mark.parametrize("reason", [
    "Mouser has it cheaper", "0.31 USD each", "only 0,31 dollars", "$.31 in tens",
    "77,123 in stock", "77123 on the shelf", "MOUSER ELECTRONICS"])
@pytest.mark.parametrize("field", ["reason", "decided_by"])
def test_words_that_quote_mouser_are_not_recorded(held, tmp_path, reason, field):
    res = record(held, tmp_path, "AAA111", **{"reason": "Known part", field: reason})
    assert res["ok"] is False
    assert not list((tmp_path / "board").iterdir())


def test_words_without_such_a_figure_are(held, tmp_path):
    r = read(record(held, tmp_path, "AAA111",
                    reason="AAA111 is in our library for U3; 1.75 USD is acceptable"))
    assert r["comparison"]["withheld"] is True
    assert "mouser" not in json.dumps(r).lower()


def test_a_comparison_edited_to_name_mouser_is_refused(saved, tmp_path):
    with open(saved, encoding="utf-8") as f:
        m = json.load(f)
    m["warnings"].append("cheaper at Mouser")
    with open(saved, "w", encoding="utf-8") as f:
        json.dump(m, f)
    assert record(saved, tmp_path)["ok"] is False


# --- the check -------------------------------------------------------------------

def test_a_changed_part_number_is_reported(saved, tmp_path):
    record(saved, tmp_path)
    folder = tmp_path / "board"
    assert check_selections(design(U3="TLV9001"), folder)["ok"] is True
    res = check_selections(design(U3="LM358B", U4="X"), folder)
    assert res["ok"] is False
    assert res["changed"] == ["U3"]
    [part] = res["parts"]
    assert (part["chosen"], part["found"], part["decided_by"]) == ("TLV9001", "LM358B", WHO)
    assert part["supply_data"]["retrieved"] == {"DigiKey": [DAY]}
    assert res["messages"] == ["U3 is LM358B in the design, but TLV9001 was chosen"]


@pytest.mark.parametrize(("parts", "status", "words"), [
    ({"U3": "tlv-9001"}, "unchanged", None),
    ({"U3": "TLV9001IDBVR"}, "changed", "differ in their ending"),
    ({"U3": None}, "unknown", "no part number"),
    ({"U4": "TLV9001"}, "missing", "not in the design")])
def test_what_the_design_may_say(saved, tmp_path, parts, status, words):
    record(saved, tmp_path)
    res = check_selections(design(**parts), tmp_path / "board")
    assert res["parts"][0]["status"] == status
    assert res["ok"] is (status == "unchanged")
    if words:
        assert words in res["messages"][0]


def test_two_part_number_properties_that_disagree_are_a_change(saved, tmp_path):
    record(saved, tmp_path)
    sp = {"parts": [{"ref": "U3", "properties": {"MPN": "TLV9001", "MFR_PN": "LM358B"}}]}
    res = check_selections(sp, tmp_path / "board")
    assert res["changed"] == ["U3"]
    assert "do not agree" in res["messages"][0]


def test_nothing_checked_is_no_pass(tmp_path, saved):
    res = check_selections(design(U3="TLV9001"), tmp_path)
    assert (res["ok"], res["checked"]) == (False, 0)
    assert check_selections(design(U3="TLV9001"))["ok"] is False
    record(saved, tmp_path)
    broken = tmp_path / "board" / "amp.part_selection.U9.json"
    broken.write_text("{", encoding="utf-8")
    res = check_selections(design(U3="TLV9001"), tmp_path / "board")
    assert res["ok"] is False
    assert "U9.json cannot be read" in res["messages"][0]


def test_a_projects_schematic_is_checked_against_its_own_records(saved, tmp_path, monkeypatch):
    record(saved, tmp_path)
    folder = tmp_path / "board"
    # another project's record in the same folder is not this one's
    record(saved, tmp_path, project_path=folder / "other.kicad_pro", refs=["U9"])
    found = {"components": [{"ref": "U3", "properties": {"Manufacturer Part Number": "OPA333"}}]}
    monkeypatch.setattr(S, "describe_project", lambda path: found)
    res = check_selections(str(folder / "amp.kicad_pro"))
    assert [p["ref"] for p in res["parts"]] == ["U3"]
    assert res["parts"][0]["found"] == "OPA333"


def test_a_schematic_that_cannot_be_read_is_not_a_pass(saved, tmp_path, monkeypatch):
    record(saved, tmp_path)

    def fail(path):
        msg = "netlist export failed"
        raise RuntimeError(msg)
    monkeypatch.setattr(S, "describe_project", fail)
    res = check_selections(tmp_path / "board" / "amp.kicad_pro")
    assert res["ok"] is False
    assert "nothing was checked" in res["error"]


def test_the_tools_record_and_check(saved, tmp_path):
    from silkroute.server.tools.part_selection import (
        check_part_selections,
        record_part_selection,
    )

    res = record_part_selection(saved, "TLV9001", str(tmp_path / "amp.kicad_pro"), ["U3"], WHO)
    assert res["ok"] is True
    assert check_part_selections(design(U3="TLV9001"), str(tmp_path))["ok"] is True
    assert check_part_selections(design(U3="OPA333"), str(tmp_path))["changed"] == ["U3"]
