"""#829 — a design review that relied on a waiver reads ``pass_with_waivers``, and no
reader of the verdict takes that word, or one it does not know, for a ``pass``."""
from __future__ import annotations

import ast
import inspect
import json
import shutil
from pathlib import Path

import pytest
from silkrein.analysis import design_records as records
from silkrein.analysis.traceability import model, verdicts
from silkrein.server import design_review as dr
from silkrein.server import design_review_table as table
from silkrein.server import instructions, review_entry
from silkrein.server.tools import core

BY = {"by": "Reviewer A", "reason": "no analog part"}
PIN = {"by": "Reviewer A", "reason": "bench use only"}


def _stub(monkeypatch, **got):
    """Every row passes, except those named in ``got``."""
    for name, (tool, _check) in list(dr.CHECKS.items()):
        monkeypatch.setitem(dr.CHECKS, name,
                            (tool, lambda _r, n=name: dict(got.get(n, table.row(0)))))


@pytest.mark.parametrize(("statuses", "verdict"), [
    (["pass", "pass"], "pass"),
    (["pass", "waived"], "pass_with_waivers"),
    (["waived", "waived"], "pass_with_waivers"),
    (["waived", "not_assessed"], "incomplete"),
    (["waived", "partly_assessed"], "incomplete"),
    (["waived", "failed"], "incomplete"),
    (["waived", "not_assessed", "findings"], "findings"),
    (["pass", "a status nobody declared"], "incomplete"),
])
def test_the_verdict_of_a_table(statuses, verdict):
    assert table.overall(statuses) == verdict


def test_one_waived_row_is_enough_and_an_unused_waiver_is_not(monkeypatch):
    _stub(monkeypatch, spice=table.na("no bench"))
    review = dr.Review(None, None, waivers={"spice": BY})
    got = dr.run(review)
    assert (got["verdict"], got["waived"]) == ("pass_with_waivers", {"spice": BY})
    # the entry point adds hints and changes no verdict; an accepted row waits for nothing
    full = review_entry.with_unlocks(got, review)
    assert full["verdict"] == "pass_with_waivers"
    assert "unlock" not in full["checks"]["spice"]
    # a waiver given for a row that passed was not relied on
    _stub(monkeypatch)
    unused = dr.run(review)
    assert unused["verdict"] == "pass"
    assert "waived" not in unused
    assert set(unused["unused_waivers"]) == {"spice"}


def _board(props: dict | None = None):
    """A logic part whose input leaves on J1 with nothing to protect it."""
    def pin(ref, num, name, kind):
        return {"ref": ref, "pin": num, "pinfunction": name, "pintype": kind}
    return {
        "components": [{"ref": "U1", "value": "SOMELOGIC", "lib_id": "x:y"},
                       {"ref": "J1", "value": "USB_C", "lib_id": "Connector:USB_C_Receptacle",
                        "properties": props or {}}],
        "nets": [{"name": "+3V3", "nodes": [pin("U1", "1", "VCC", "power_in")]},
                 {"name": "GND", "nodes": [pin("U1", "2", "GND", "power_in")]},
                 {"name": "SENSE", "nodes": [pin("U1", "3", "A", "input"),
                                             pin("J1", "A5", "CC1", "bidirectional")]}]}


def _pin_review(monkeypatch, tmp_path, props=None, waivers=None, **stubs):
    """The real connector row on ``_board``; every other row passes, or is in ``stubs``."""
    real = dr.CHECKS["connector_protection"]
    _stub(monkeypatch, **stubs)
    monkeypatch.setitem(dr.CHECKS, "connector_protection", real)
    given = {"connector_protection": {"waivers": waivers}} if waivers else {}
    got = dr.run(dr.Review(tmp_path / "a.kicad_sch", None, inputs=given,
                           describe=lambda _p: _board(props)))
    monkeypatch.undo()
    return got


@pytest.mark.parametrize(("props", "waivers", "source"), [
    (None, {"J1.A5": PIN}, "inputs.connector_protection.waivers"),
    ({"ESD_Waiver": "A5=bench use only | by Reviewer A"}, None, "ESD_Waiver property of J1"),
])
def test_a_waived_connector_pin_is_no_plain_pass(monkeypatch, tmp_path, props, waivers, source):
    assert _pin_review(monkeypatch, tmp_path)["verdict"] == "findings"
    got = _pin_review(monkeypatch, tmp_path, props, waivers)
    assert got["verdict"] == "pass_with_waivers"
    assert got["waived_items"] == {"connector_protection": [
        {"of": ["J1.A5"], "count": 1, **PIN, "source": source}]}
    assert "waived" not in got              # no row was
    row = got["checks"]["connector_protection"]
    assert (row["status"], row["waived_pins"]) == ("pass", 1)
    assert "waived_items" not in row        # said once


def test_a_pin_waiver_with_no_name_is_refused_and_says_the_form(monkeypatch, tmp_path):
    got = _pin_review(monkeypatch, tmp_path, waivers={"J1.A5": "bench use only"})
    assert (got["ok"], '{"by": "<name>", "reason": "<why>"}' in got["reason"]) == (False, True)
    got = _pin_review(monkeypatch, tmp_path, {"ESD_Waiver": "A5=bench use only"})
    assert (got["verdict"], got.get("waived_items")) == ("findings", None)
    refused = got["checks"]["connector_protection"]["refused_waivers"]
    assert (refused[0]["entry"], "| by name" in refused[0]["detail"]) == ("A5=bench use only", True)


def test_two_people_who_give_one_reason_are_two_entries():
    got = table.items_by_reason([("J1.1", "A", "r", "s"), ("J1.2", "B", "r", "s")])
    assert [(g["by"], g["count"]) for g in got] == [("A", 1), ("B", 1)]


def test_a_pin_waiver_hides_no_gap_and_is_listed_all_the_same(monkeypatch, tmp_path):
    got = _pin_review(monkeypatch, tmp_path, waivers={"J1.A5": PIN},
                      spice=table.na("no bench"))
    assert got["verdict"] == "incomplete"
    assert "connector_protection" in got["waived_items"]


def test_a_pin_waiver_that_covered_nothing_was_not_relied_on(monkeypatch, tmp_path):
    got = _pin_review(monkeypatch, tmp_path, waivers={"J1.A5": PIN, "J1.Z9": PIN})
    assert got["waived_items"]["connector_protection"][0]["of"] == ["J1.A5"]
    _stub(monkeypatch, connector_protection=table.row(0, waived_pins=0))
    assert dr.run(dr.Review(None, None))["verdict"] == "pass"


def test_many_pin_waivers_stay_short_and_are_all_counted():
    one = table.items_by_reason((f"J1.{i}", "A", "same", "s") for i in range(40))
    assert (len(one), one[0]["count"], len(one[0]["of"])) == (1, 40, 6)
    many = table.items_by_reason((f"J1.{i}", "A", f"why {i}", "s") for i in range(40))
    assert sum(g["count"] for g in many) == 40
    assert len(many) == 7


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")
def test_a_violation_excluded_in_kicad_is_still_a_finding(tmp_path):
    """KiCad's own per-item acceptance does not let the ``erc`` row pass."""
    home = Path(__file__).resolve().parents[2] / "solar_charger"
    for f in (*home.glob("*.kicad_sch"), *home.glob("*.kicad_pro")):
        shutil.copy(f, tmp_path)
    sch, pro = tmp_path / "solar_charger.kicad_sch", tmp_path / "solar_charger.kicad_pro"
    review = dr.Review(sch, None, cli=core._cli)
    before = dr._erc(review)
    assert before["findings"] > 0
    report = core._cli.erc(sch).report
    nil = "00000000-0000-0000-0000-000000000000"
    keys = []
    for sheet in report["sheets"]:
        for v in sheet["violations"]:
            if v["type"] == "pin_not_connected":
                item, path = v["items"][0], sheet["uuid_path"]
                x, y = (round(item["pos"][k] * 1e4) for k in "xy")      # KiCad's own units
                keys.append([f"{v['type']}|{x}|{y}|{item['uuid']}|{nil}|{path}|{path}|",
                             "accepted"])
    assert keys
    project = json.loads(pro.read_text())
    project.setdefault("erc", {})["erc_exclusions"] = keys
    pro.write_text(json.dumps(project))
    after = core._cli.erc(sch).report
    marked = [v for s in after["sheets"] for v in s["violations"] if v.get("excluded")]
    assert len(marked) == len(keys)
    assert dr._erc(review)["findings"] == before["findings"]


def test_the_records_keep_the_word_and_who_waived(monkeypatch, tmp_path):
    (tmp_path / "p.kicad_pro").write_text("{}")
    (tmp_path / "p.kicad_sch").write_text("(kicad_sch (version 20250114))")
    project = records.project_of(tmp_path / "p.kicad_pro")
    project.index.mkdir(parents=True)
    _stub(monkeypatch, spice=table.na("no bench"))
    got = core.design_review(str(tmp_path), waivers={"spice": BY})
    assert got["verdict"] == "pass_with_waivers"
    # and the pins waived one by one
    _stub(monkeypatch, connector_protection={**table.row(0), table.ITEMS: [{"of": ["J1.1"]}]})
    outcome = records.read_index(project)[0]["design_review"]["outcome"]
    assert (outcome["verdict"], outcome["waived"]) == ("pass_with_waivers", {"spice": BY})
    core.design_review(str(tmp_path))
    outcome = records.read_index(project)[0]["design_review"]["outcome"]
    assert outcome["waived_items"] == {"connector_protection": [{"of": ["J1.1"]}]}


def test_a_requirement_takes_waivers_only_when_its_criterion_says_so():
    word = "pass_with_waivers"
    assert model.decide(word, {"op": "eq", "value": "pass"}) == "fail"
    assert model.decide(word, {"op": "in", "value": ["pass", word]}) == "pass"
    assert model.decide(word, None) == "inconclusive"
    # and the refusal of a bare ``ok`` names both words
    said = verdicts.pass_refusal("design_review", {"ok": True, "verdict": word}, "ok")
    assert '"pass"' in said
    assert word in said


def test_the_description_defines_every_verdict_within_the_limit():
    # as written: Python 3.12 sends the indentation too, 3.13 strips it
    tree = ast.parse(Path(inspect.getsourcefile(core)).read_text(encoding="utf-8"))
    raw = next(ast.get_docstring(n, clean=False) for n in tree.body
               if isinstance(n, ast.FunctionDef) and n.name == "design_review")
    assert len(raw) < 2000
    said = raw[raw.index("``verdict``:"):]
    for word in (table.FINDINGS, table.INCOMPLETE, table.PASS_WITH_WAIVERS, table.PASS):
        assert f"``{word}``" in said


def test_the_sign_off_step_asks_for_the_waivers():
    text = instructions.render({"design_review", "check_design_records",
                                "record_design_change"})
    assert "`design_review` (name each waiver)" in text
