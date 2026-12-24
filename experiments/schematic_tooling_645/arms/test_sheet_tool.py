"""The guardrails of the prototype: it must refuse what is electrically wrong and say where. Needs kicad-cli."""
import copy
import json
import sys
import types
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import sheet_tool as T

SPEC = json.loads((HERE.parent / "example/preamp.spec.json").read_text())
SHEET = json.loads((HERE.parent / "example/preamp.sheet.json").read_text())


def drawn(tmp_path, **change):
    sheet = copy.deepcopy(SHEET)
    for k, v in change.items():
        sheet[k] = {**sheet.get(k, {}), **v} if isinstance(v, dict) else v
    return T.draw(SPEC, sheet, tmp_path, "t")


def test_example_is_exact_and_clean(tmp_path):
    r = drawn(tmp_path)
    assert r["accepted"] and r["netlist"]["ok"] and not r["erc_errors"] and (tmp_path / "t.kicad_sch").exists()


def test_a_wire_over_a_foreign_pin_is_refused_with_its_place(tmp_path):
    pins = {q.key: q.at for q in T.Sheet(T.Netspec(SPEC), SHEET).pins.values()}
    x, y = pins["U1.3"]
    r = drawn(tmp_path, wires=[{"net": "OUT", "pts": [[x, y - 5.08], [x, y + 1.27]]}])
    assert not r["accepted"] and any("U1.3" in s["what"] and s["at"] == [x, y] for s in r["shorts"])
    assert not (tmp_path / "t.kicad_sch").exists() and (tmp_path / "t.refused.kicad_sch").exists()


def test_parts_on_top_of_each_other_are_not_accepted_silently(tmp_path):
    r = drawn(tmp_path, parts={"R1": SHEET["parts"]["R2"]})
    assert not r["accepted"] and any(o["kind"] == "symbol on symbol" for o in r["overlaps"])


@pytest.mark.parametrize(("key", "value"), [("parts", {"R1": {}}), ("nets", {"NOPE": {"style": "wire"}}), ("nets", {"OUT": {"groups": [["U1.3"]]}})])
def test_a_sheet_file_that_names_the_wrong_thing_is_refused(tmp_path, key, value):
    with pytest.raises(T.Refused):
        drawn(tmp_path, **{key: value})


def test_every_decision_is_kept(tmp_path):
    d = drawn(tmp_path, nets={"OUT": {"style": "label"}}, parts={"R1": {"at": [58.42, 60.96], "rot": 180, "value_at": [63.5, 58.42]}},
              power={"C2.2": {"at": [99.06, 121.92], "rot": 0}})
    text = Path(d["file"]).read_text()
    assert d["accepted"] and d["nets_drawn_as"]["OUT"] == "label" and text.count('(label "OUT"') == 3
    assert "(at 58.4200 60.9600 180)" in text and "(at 63.5000 58.4200" in text and "(at 99.0600 121.9200 0)" in text


def test_faults_of_both_rule_files_reach_the_report(tmp_path, monkeypatch):
    def rules(name, **rows):
        m = types.ModuleType(name)
        m.RULES = tuple(rows)
        m.check = lambda _sch, _spec: {**rows, "total": {"ok": 0}}             # rows that are no rule are left out
        monkeypatch.setitem(sys.modules, name, m)
    rules("owner_rules", O6={"checked": True, "findings": [{"ref": "R1", "what": "by name"}]})
    rules("owner_rules_support", wires={"checked": False, "why": "no sheet"})
    got = drawn(tmp_path)["drafting_faults"]
    assert got == {"checked": True, "found": [{"rule": "O6", "ref": "R1", "what": "by name"}], "not_judged": {"wires": "no sheet"}}


def test_missing_rule_files_are_told_and_are_no_pass(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "owner_rules", None)
    got = drawn(tmp_path)["drafting_faults"]
    assert got["checked"] is False and "found" not in got
