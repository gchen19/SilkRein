"""Offline tests for the tool-description hill-climb (SR-3181).

No API key, no SDK, no server: the proposer's client is a fake, and the tool
surfaces are synthetic. What is protected:

* **The split never moves silently.** It is a pure function of the case id,
  ``split.json`` records it, every case is recorded, and the recorded salt
  stratifies the recorded corpus exactly by profile.
* **The proposer only ever sees train misses.** A held-out case's prompt and id
  never reach the request, and a dry run (or a run over budget) builds no
  client at all.
* **The request is the repo's pattern on Opus 5.5:** ``messages.parse`` with a
  pydantic ``output_format``, adaptive thinking, effort high, the system prompt
  cached, and none of the parameters Opus 5.5 rejects.
* **The keep rule** keeps a rewrite only when train rose and held-out did not
  fall, and refuses to compare reports that are not like for like.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
PAID = REPO / "evals" / "paid"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"paid3181_{name}", PAID / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(PAID))
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.path.remove(str(PAID))
    return mod


cs = _load("case_split")
ts = _load("tool_selection")
hc = _load("hillclimb_descriptions")
cr = _load("compare_reports")
CASES = _load("tool_selection_cases").CASES
RECORD = json.loads((PAID / "split.json").read_text())

TRAIN = [c for c in CASES if cs.split_of(c["id"]) == "train"]
HELD = [c for c in CASES if cs.split_of(c["id"]) == "heldout"]


# --- the split ----------------------------------------------------------------

def test_split_is_a_pure_function_of_the_id():
    first = {c["id"]: cs.split_of(c["id"]) for c in CASES}
    assert first == {c["id"]: cs.split_of(c["id"]) for c in reversed(CASES)}
    # a case's side does not depend on which other cases exist
    subset = CASES[::3]
    assert [c["id"] for c in cs.split_cases(subset, "heldout")] == [
        c["id"] for c in subset if first[c["id"]] == "heldout"]
    assert 0.0 <= cs.bucket("x") < 1.0
    assert cs.bucket("x") == cs.bucket("x") != cs.bucket("x", salt="other")


def test_split_partitions_the_corpus():
    train, held = cs.split_cases(CASES, "train"), cs.split_cases(CASES, "heldout")
    assert not {c["id"] for c in train} & {c["id"] for c in held}
    assert len(train) + len(held) == len(CASES) == len(cs.split_cases(CASES, "all"))
    assert 0.25 <= len(held) / len(CASES) <= 0.35
    with pytest.raises(ValueError):
        cs.split_cases(CASES, "test")


def test_recorded_salt_stratifies_the_recorded_corpus_by_profile():
    recorded = [{"id": i, "profile": v["profile"]} for i, v in RECORD["cases"].items()]
    assert RECORD["salt"] == cs.SALT
    assert cs.is_balanced(recorded, cs.SALT)
    for row in cs.table(recorded):
        assert row["heldout"] == round(cs.HELDOUT_FRACTION * row["cases"]), row
        assert row["train"] >= 1 and row["heldout"] >= 1, row


def test_split_record_matches_the_code_and_the_corpus():
    """Fails when the split function changed or a case was added unrecorded;
    ``python3 evals/paid/case_split.py --record`` (and a review) fixes the latter."""
    assert cs.record_problems(CASES, RECORD) == []


def test_record_problems_catch_a_moved_case_and_an_unrecorded_one():
    rec = json.loads(json.dumps(RECORD))
    cid = next(iter(rec["cases"]))
    flipped = "train" if rec["cases"][cid]["split"] == "heldout" else "heldout"
    rec["cases"][cid]["split"] = flipped
    new_case = {"id": "zz_new_case", "profile": "fab"}
    problems = cs.record_problems([*CASES, new_case], rec)
    assert any(p.startswith(f"{cid}:") for p in problems)
    assert any(p.startswith("zz_new_case:") for p in problems)
    assert cs.record_problems(CASES, {**RECORD, "salt": "other"})


def test_dump_record_round_trips():
    rec = cs.make_record(CASES)
    assert json.loads(cs.dump_record(rec)) == rec


# --- tool_selection --split ------------------------------------------------------

def test_tool_selection_split_option_selects_one_side(monkeypatch, capsys):
    fake = [{"name": "verify", "description": "ERC and DRC.", "inputSchema": {"type": "object"}}]
    monkeypatch.setattr(ts, "surface_tools", lambda prof: fake)
    for side, want in (("heldout", HELD), ("train", TRAIN), ("all", CASES)):
        assert ts.main(["--dry-run", "--split", side]) == 0
        est = json.loads(capsys.readouterr().out)
        assert est["cases"] == len(want)


def test_report_rows_and_summary_carry_the_split():
    case_t, case_h = TRAIN[0], HELD[0]
    rows = [{**ts.grade(c, {"content": [{"type": "tool_use", "name": c["accept"][0]}]}),
             "usage": {}, "cached": True} for c in (case_t, case_h)]
    assert [r["split"] for r in rows] == ["train", "heldout"]
    rep = ts.summarize(rows, "claude-haiku-5-5", "profile", split="all")
    assert rep["split"] == "all"
    assert rep["by_split"]["train"]["passed"] == rep["by_split"]["heldout"]["passed"] == 1
    assert rep["by_split"]["heldout"]["by_profile"] == {
        case_h["profile"]: {"n": 1, "passed": 1, "rate": 1.0}}


# --- the proposer ----------------------------------------------------------------

def _row(case: dict, picked: str | None, surface: str | None = None) -> dict:
    ok = picked in case["accept"]
    return {"id": case["id"], "profile": case["profile"],
            "surface": surface or case["profile"],
            "outcome": "pass" if ok else ("wrong" if picked else "no_tool"),
            "picked": picked, "accept": case["accept"], "cached": False}


def _report(rows: list[dict], **kw) -> dict:
    return {"suite": "tool_selection", "surface": "profile", "model": "claude-haiku-5-5",
            "n": len(rows), "partial": False, "results": rows, **kw}


def _mixed_report() -> dict:
    """Two train misses (one wrong, one no tool), one held-out miss, passes."""
    t1, t2, t3 = TRAIN[0], TRAIN[1], TRAIN[2]
    h1, h2 = HELD[0], HELD[1]
    return _report([_row(t1, t1["confusable"][0]), _row(t2, None),
                    _row(t3, t3["accept"][0]), _row(h1, h1["confusable"][0]),
                    _row(h2, h2["accept"][0])])


def _surface(names: set[str]) -> list[dict]:
    return [{"name": n, "description": f"Current description of {n}.",
             "inputSchema": {"type": "object"}} for n in sorted(names)]


def _tools_for_all(surface: str) -> list[dict]:
    names = {t for c in CASES for t in c["accept"] + c["confusable"]}
    return _surface(names)


def test_train_misses_never_include_heldout_cases():
    misses, notes = hc.train_misses(_mixed_report())
    assert [m["id"] for m in misses] == [TRAIN[0]["id"], TRAIN[1]["id"]]
    assert all(cs.split_of(m["id"]) == "train" for m in misses)
    assert misses[0]["prompt"] == TRAIN[0]["prompt"]
    assert misses[1]["picked"] is None and misses[1]["outcome"] == "no_tool"
    assert notes == []
    # the report's own split field is not trusted
    rep = _mixed_report()
    for r in rep["results"]:
        r["split"] = "train"
    assert [m["id"] for m in hc.train_misses(rep)[0]] == [TRAIN[0]["id"], TRAIN[1]["id"]]


def test_a_case_gone_from_the_corpus_is_skipped_with_a_note():
    ghost = next(f"ghost{i}" for i in range(1000) if cs.split_of(f"ghost{i}") == "train")
    rep = _report([{"id": ghost, "profile": "fab", "outcome": "wrong", "picked": "x",
                    "accept": ["y"]}])
    misses, notes = hc.train_misses(rep)
    assert misses == [] and ghost in notes[0]


def test_descriptions_come_from_each_miss_surface():
    misses, _ = hc.train_misses(_mixed_report())
    asked = []
    expected, picked = TRAIN[0]["accept"][0], TRAIN[0]["confusable"][0]

    def tools_for(surface):
        asked.append(surface)
        return _surface({expected, picked})       # TRAIN[1]'s tools are not served

    got = hc.gather_descriptions(misses, tools_for)
    assert sorted(asked) == sorted({m["surface"] for m in misses})
    assert got[expected]["description"] == f"Current description of {expected}."
    assert got[picked]["surfaces"] == [TRAIN[0]["profile"]]
    missing = [t for t in TRAIN[1]["accept"] if t not in {expected, picked}]
    assert all(got[t]["description"] is None for t in missing)


def test_tool_source_finds_the_docstring_to_edit():
    src = hc.tool_source("stitch_planes")
    assert src["path"] == "packages/silkroute/src/silkroute/server/tools/routing.py"
    line = (REPO / src["path"]).read_text().splitlines()[src["line"] - 1]
    assert line.startswith("def stitch_planes(")
    assert hc.tool_source("no_such_tool") is None


class _Usage:
    input_tokens, cache_creation_input_tokens, cache_read_input_tokens = 900, 1200, 0
    output_tokens = 3000


class _Parsed:
    def __init__(self, data):
        self.data = data

    def model_dump(self):
        return self.data


class _ParseResp:
    def __init__(self, data):
        self.parsed_output = _Parsed(data) if data is not None else None
        self.stop_reason, self.usage = "end_turn", _Usage()


class FakeParseClient:
    def __init__(self, data=None, exc=None):
        self.data, self.exc, self.calls = data, exc, []
        self.messages = self

    def parse(self, **kw):
        self.calls.append(kw)
        if self.exc:
            raise self.exc
        return _ParseResp(self.data)


def _write(tmp_path, rep) -> Path:
    p = tmp_path / "report.json"
    p.write_text(json.dumps(rep))
    return p


def test_dry_run_builds_no_client_and_writes_nothing(tmp_path, capsys):
    def no_client():
        pytest.fail("dry run built a client")

    out = tmp_path / "proposals.json"
    rc = hc.run(_write(tmp_path, _mixed_report()), model="claude-opus-5-5", dry_run=True,
                max_usd=None, out=out, tools_for=_tools_for_all, client_factory=no_client)
    assert rc == 0 and not out.exists()
    est = json.loads(capsys.readouterr().out.split("\n", 1)[1])
    assert est["model"] == "claude-opus-5-5" and 0 < est["usd"] <= est["worst_case_usd"]


def test_over_budget_refuses_before_any_client(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "not-a-real-key")

    def no_client():
        pytest.fail("over-budget run built a client")

    rc = hc.run(_write(tmp_path, _mixed_report()), model="claude-opus-5-5", dry_run=False,
                max_usd=0.01, out=tmp_path / "p.json", tools_for=_tools_for_all,
                client_factory=no_client)
    assert rc == 2 and not (tmp_path / "p.json").exists()


def test_no_train_miss_means_no_call(tmp_path):
    h1 = HELD[0]
    rep = _report([_row(h1, h1["confusable"][0])])

    def no_client():
        pytest.fail("called with nothing to propose")

    assert hc.run(_write(tmp_path, rep), model="claude-opus-5-5", dry_run=False,
                  max_usd=None, out=None, tools_for=_tools_for_all,
                  client_factory=no_client) == 0


def test_proposer_request_shape_and_review(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "not-a-real-key")
    t1 = TRAIN[0]
    expected = t1["accept"][0]
    copied = " ".join(t1["prompt"].split()[:8])
    data = {"diagnosis": "two tools answer the same question",
            "rewrites": [
                {"tool": expected, "new_description": "Use this to do the general thing.",
                 "rationale": "boundary", "addresses_cases": [t1["id"]], "risk": "low"},
                {"tool": t1["confusable"][0],
                 "new_description": f"Current description. {copied}",
                 "rationale": "overfit", "addresses_cases": [HELD[0]["id"]], "risk": "?"},
                {"tool": "not_shown_tool", "new_description": "x", "rationale": "",
                 "addresses_cases": [], "risk": ""}],
            "unaddressed": [{"case_id": TRAIN[1]["id"], "reason": "ambiguous"}]}
    client = FakeParseClient(data)
    out = tmp_path / "proposals.json"
    rc = hc.run(_write(tmp_path, _mixed_report()), model="claude-opus-5-5", dry_run=False,
                max_usd=5.0, out=out, tools_for=_tools_for_all, client_factory=lambda: client)
    assert rc == 0 and len(client.calls) == 1
    kw = client.calls[0]
    assert kw["model"] == "claude-opus-5-5"
    assert kw["output_format"] is hc.Proposal
    assert kw["output_config"] == {"effort": "high"}
    assert kw["thinking"] == {"type": "adaptive"}
    assert kw["system"][0]["cache_control"] == {"type": "ephemeral"}
    for banned in ("temperature", "top_p", "tool_choice", "budget_tokens"):
        assert banned not in kw
    assert kw["messages"][-1]["role"] == "user"
    text = kw["messages"][0]["content"]
    # the request is JSON, so a prompt with quotes appears escaped: compare that
    # form, or a held-out prompt would never match and the leak check would pass
    # on nothing
    def shown(s: str) -> str:
        return json.dumps(s)[1:-1]
    for h in HELD:
        assert h["id"] not in text and shown(h["prompt"]) not in text
    assert shown(TRAIN[0]["prompt"]) in text and shown(TRAIN[1]["prompt"]) in text

    doc = json.loads(out.read_text())
    assert doc["ok"] and doc["shown_cases"] == [TRAIN[0]["id"], TRAIN[1]["id"]]
    assert doc["billed_usd"] > 0
    good, leaky, unknown = doc["rewrites"]
    assert good["problems"] == [] and good["leaks"] == []
    assert good["diff"].startswith(f"--- {expected} (current)")
    assert good["source"] == hc.tool_source(expected)
    assert leaky["leaks"] and "copies request wording (overfit)" in leaky["problems"]
    assert any("not shown" in p for p in leaky["problems"])
    assert "not a tool whose description was shown" in unknown["problems"]
    assert doc["unaddressed"] == [{"case_id": TRAIN[1]["id"], "reason": "ambiguous"}]


def test_a_failed_call_is_recorded_not_raised(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "not-a-real-key")
    out = tmp_path / "p.json"
    rc = hc.run(_write(tmp_path, _mixed_report()), model="claude-opus-5-5", dry_run=False,
                max_usd=None, out=out, tools_for=_tools_for_all,
                client_factory=lambda: FakeParseClient(exc=RuntimeError("overloaded")))
    doc = json.loads(out.read_text())
    assert rc == 1 and not doc["ok"] and "overloaded" in doc["error"]
    assert hc.propose(FakeParseClient(data=None), {"model": "m"})["ok"] is False


def test_leaks_only_count_words_the_rewrite_added():
    prompt = "route the usb pair on the board as a differential pair please"
    old = "Routes the usb pair on the board as a differential pair."
    assert hc.leaks(old + " Extra.", old, [prompt]) == []
    assert hc.leaks("Use it when you route the usb pair on the board.", "", [prompt])


# --- the keep rule ----------------------------------------------------------------

def _ids(side: str, n: int) -> list[str]:
    return [i for i in (f"k{j}" for j in range(500)) if cs.split_of(i) == side][:n]


def _flat(passes: dict[str, bool], cached: bool = False) -> dict:
    return _report([{"id": i, "profile": "fab", "outcome": "pass" if ok else "wrong",
                     "picked": "a" if ok else "b", "accept": ["a"], "cached": cached}
                    for i, ok in passes.items()])


def test_keep_when_train_rises_and_heldout_holds():
    t, h = _ids("train", 3), _ids("heldout", 2)
    before = _flat({t[0]: False, t[1]: False, t[2]: True, h[0]: True, h[1]: False})
    after = _flat({t[0]: True, t[1]: False, t[2]: True, h[0]: True, h[1]: False})
    res = cr.compare(before, after)
    assert res["keep"] and res["train"]["delta"] == 1 and res["heldout"]["delta"] == 0
    assert res["train"]["flips"][0]["id"] == t[0] and res["train"]["flips"][0]["resampled"]
    assert cr.render(res).startswith("KEEP")


def test_reject_when_heldout_falls_even_if_train_rises():
    t, h = _ids("train", 2), _ids("heldout", 2)
    before = _flat({t[0]: False, t[1]: False, h[0]: True, h[1]: True})
    after = _flat({t[0]: True, t[1]: True, h[0]: False, h[1]: True})
    res = cr.compare(before, after)
    assert not res["keep"] and res["heldout_profiles_down"] == ["fab"]
    assert any("held-out fell" in r for r in res["reasons"])


def test_reject_when_train_does_not_rise():
    t, h = _ids("train", 2), _ids("heldout", 1)
    before = _flat({t[0]: False, t[1]: True, h[0]: False})
    after = _flat({t[0]: False, t[1]: True, h[0]: True})
    res = cr.compare(before, after)
    assert not res["keep"] and any("train did not improve" in r for r in res["reasons"])


def test_compare_uses_shared_cases_only():
    t, h = _ids("train", 2), _ids("heldout", 1)
    before = _flat({t[0]: False, h[0]: True})
    after = _flat({t[0]: True, t[1]: True, h[0]: True})
    res = cr.compare(before, after)
    assert res["shared"] == 2 and res["only_after"] == [t[1]] and res["keep"]


@pytest.mark.parametrize("change", [{"model": "claude-sonnet-5-5"}, {"surface": "full"},
                                    {"partial": True}, {"results": []}])
def test_not_comparable(change):
    t = _ids("train", 1)
    before = _flat({t[0]: False})
    with pytest.raises(cr.NotComparableError):
        cr.compare(before, {**_flat({t[0]: True}), **change})


def test_not_comparable_without_a_shared_heldout_case():
    """The keep rule must not pass on a train-only overlap: held-out would be 0/0."""
    t, h = _ids("train", 2), _ids("heldout", 1)
    before = _flat({t[0]: False, t[1]: True, h[0]: True})
    after = _flat({t[0]: True, t[1]: True})
    with pytest.raises(cr.NotComparableError, match="no heldout case"):
        cr.compare(before, after)
    with pytest.raises(cr.NotComparableError, match="no train case"):
        cr.compare(_flat({h[0]: True}), _flat({h[0]: True}))


@pytest.mark.parametrize("split", ["train", "heldout"])
def test_not_comparable_when_a_report_ran_one_side(split):
    t, h = _ids("train", 1), _ids("heldout", 1)
    before = _flat({t[0]: False, h[0]: True})
    after = {**_flat({t[0]: True, h[0]: True}), "split": split}
    with pytest.raises(cr.NotComparableError, match="--split"):
        cr.compare(before, after)
    assert cr.compare(before, {**after, "split": "all"})["keep"]


def test_compare_cli_exit_codes(tmp_path):
    t, h = _ids("train", 1), _ids("heldout", 1)
    b, a = tmp_path / "b.json", tmp_path / "a.json"
    b.write_text(json.dumps(_flat({t[0]: False, h[0]: True})))
    a.write_text(json.dumps(_flat({t[0]: True, h[0]: True})))
    assert cr.main([str(b), str(a), "--json", str(tmp_path / "r.json")]) == 0
    assert json.loads((tmp_path / "r.json").read_text())["keep"] is True
    assert cr.main([str(a), str(b)]) == 1
    a.write_text(json.dumps({**_flat({t[0]: True}), "model": "other"}))
    assert cr.main([str(b), str(a)]) == 2
