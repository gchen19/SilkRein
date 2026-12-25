"""#829 — a design review that relied on a waiver reads ``pass_with_waivers``, and no
reader of the verdict takes that word, or one it does not know, for a ``pass``."""
from __future__ import annotations

import ast
import inspect
from pathlib import Path

import pytest
from silkrein.analysis import design_records as records
from silkrein.analysis.traceability import model, verdicts
from silkrein.server import design_review as dr
from silkrein.server import design_review_table as table
from silkrein.server import instructions, review_entry
from silkrein.server.tools import core

BY = {"by": "Reviewer A", "reason": "no analog part"}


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


def test_the_records_keep_the_word_and_who_waived(monkeypatch, tmp_path):
    (tmp_path / "p.kicad_pro").write_text("{}")
    (tmp_path / "p.kicad_sch").write_text("(kicad_sch (version 20250114))")
    project = records.project_of(tmp_path / "p.kicad_pro")
    project.index.mkdir(parents=True)
    _stub(monkeypatch, spice=table.na("no bench"))
    got = core.design_review(str(tmp_path), waivers={"spice": BY})
    assert got["verdict"] == "pass_with_waivers"
    outcome = records.read_index(project)[0]["design_review"]["outcome"]
    assert (outcome["verdict"], outcome["waived"]) == ("pass_with_waivers", {"spice": BY})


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
