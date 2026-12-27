"""Each kind of change must land in the right place of ``report.compare``.

    python -m pytest experiments/rules_train/test_report.py     # no CI lane runs this folder
"""
import copy

import pytest
import report

ROW = {"id": "a", "parts": 5, "joined_pins": 60, "drawn_by": "rule", "cut_short": "", "sha": "0", "netlist": True,
       "erc_new": 0, "limits": dict.fromkeys(("crossings", *report.ZERO, *report.SHOWN, *report.OVERLAPS), 0),
       "rules": {"O1": "met", "O4": "n/a", "O5": "met"}, "engine_rules": {"O1": "met", "O11": "n/a", "O13": "missed"}}


def _said(change, base=None) -> dict:
    """The lines of ``compare`` under each of its titles, for one sheet with ``change`` made to it."""
    base = base or ROW
    head = copy.deepcopy(base) | {"sha": "1"}
    change(head)
    out, title = {"": []}, ""
    for line in report.compare({"a": base}, {"a": head}).splitlines():
        if line.endswith("):") and " (" in line:
            title = line.split(" (")[0].split(" ")[0]
            out[title] = []
        elif line:
            out[title].append(line)
    return out


@pytest.mark.parametrize("change", [
    lambda r: r["rules"].update(O4="missed"),
    lambda r: r["rules"].update(O5="n/a"),
    lambda r: r["rules"].update(O5="unchecked"),
    lambda r: r["engine_rules"].update(O11="missed"),
    lambda r: r["engine_rules"].update(O13="n/a"),
    lambda r: r["limits"].update(text_text=1),
    lambda r: r["limits"].update(crossings=6),
    lambda r: r["limits"].update(crossings=2, wire_overlap=1),
    lambda r: r.update(netlist=False),
    lambda r: r.update(netlist=None),
    lambda r: r.update(erc_new=1),
    lambda r: r.update(limits=None),
    lambda r: r.update(repeat=False),
    lambda r: (r.update(drawn_by="fallback", why="x"), r.pop("limits"), r.pop("rules")),
    lambda r: (r.update(drawn_by="crashed", why="x"), r.pop("limits"), r.pop("rules")),
])
def test_what_got_worse_is_to_be_explained(change):
    assert len(_said(change)["To"]) == 1


def test_the_engines_word_is_not_asked_where_the_file_is_read():
    assert not _said(lambda r: r["engine_rules"].update(O1="missed"))["To"]


def test_a_few_crossings_on_a_dense_sheet_are_told_apart_and_on_a_small_one_are_not():
    more = lambda r: r["limits"].update(crossings=4)
    said = _said(more)
    assert (len(said["At"]), said["To"]) == (1, [])
    assert len(_said(more, ROW | {"joined_pins": 20})["To"]) == 1


def test_a_better_sheet_is_not_to_be_explained():
    bad = copy.deepcopy(ROW)
    bad["limits"]["crossings"] = 40
    said = _said(lambda r: r["limits"].update(crossings=2), bad)
    assert (said["To"], len(said["Better"])) == ([], 1)
    back = {"id": "a", "parts": 5, "joined_pins": 60, "drawn_by": "fallback", "why": "x"}
    assert not _said(lambda r: r.update(copy.deepcopy(ROW)), back)["To"]


@pytest.mark.parametrize("fault", [{"netlist": False}, {"netlist": None}, {"erc_new": 1}])
def test_a_fallback_that_is_now_drawn_wrong_is_to_be_explained(fault):
    back = {"id": "a", "parts": 5, "joined_pins": 60, "drawn_by": "fallback", "why": "x"}
    said = _said(lambda r: r.update(copy.deepcopy(ROW) | fault), back)
    assert (len(said["To"]), said["Better"]) == (1, [])


def test_a_sheet_the_clock_cut_short_is_unresolved():
    said = _said(lambda r: (r.update(cut_short="deadline"), r["limits"].update(crossings=90)))
    assert not said["To"] and any(s.startswith("UNRESOLVED") for s in said[""])
    assert report.graded(ROW | {"cut_short": "deadline"})[0] == "not assessed"


def test_only_the_sheets_that_changed_widen_the_band():
    base = {str(i): copy.deepcopy(ROW) for i in range(100)}
    head = copy.deepcopy(base)
    head["7"]["limits"]["crossings"], head["7"]["sha"] = 5, "1"
    assert "WORSE beyond chance (+-4)" in report.compare(base, head)
