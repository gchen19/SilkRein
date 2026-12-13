"""SR-3179 — the self-review calibration set, its scoring and its runner.

Hermetic: no kicad-cli, no anthropic SDK, no key, no network. Building is a
stub builder, ``_load_spec`` / ``_ensure_png`` are patched so a "project" is
just the case's spec, and every model call goes to a fake client that counts
its calls. The dry-run tests assert the fake was never touched.
"""
from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from kicad_mcp.review import calibration as cal
from kicad_mcp.review import calibration_run as runner
from kicad_mcp.review import reviewer
from kicad_mcp.review.models import Mismatch

_MANIFEST = Path(__file__).parent / "datasets" / "review_calibration_3179" / "manifest.json"


@pytest.fixture(scope="module")
def cases():
    return cal.build_cases()


def _by_id(cases):
    return {c.case_id: c for c in cases}


def _nodes(spec):
    return {(n["name"], nd[0], str(nd[1])) for n in spec["nets"] for nd in n["nodes"]}


# --- the set --------------------------------------------------------------


def test_build_is_deterministic_and_matches_the_committed_manifest(cases):
    again = cal.build_cases()
    assert [c.spec for c in cases] == [c.spec for c in again]
    manifest = cal.build_manifest(cases)
    assert cal.dump_manifest(manifest) == cal.dump_manifest(cal.build_manifest(again))
    # Regenerate with: build_manifest(build_cases()) -> dump_manifest. A diff here
    # means a fixture or a mutation changed: bump CALIBRATION_VERSION.
    assert json.loads(_MANIFEST.read_text()) == manifest


def test_every_defect_class_is_covered_twice_and_every_base_has_a_control(cases):
    defects = [c for c in cases if c.kind == "defect"]
    for cls in cal.DEFECT_CLASSES:
        assert sum(c.defect_class == cls for c in defects) >= 2, cls
    bases = {c.base for c in cases}
    controls = {c.base for c in cases if c.kind == "control"}
    assert bases == controls
    assert len({c.case_id for c in cases}) == len(cases)


def test_case_ids_are_valid_batch_custom_ids(cases):
    for c in cases:
        assert re.fullmatch(r"[A-Za-z0-9_-]{1,64}", c.case_id), c.case_id


def test_each_defect_differs_from_its_control_in_exactly_one_planted_way(cases):
    by_id = _by_id(cases)
    for c in cases:
        if c.kind != "defect":
            continue
        ctrl = by_id[f"{c.base}__control"]
        # Purposes (the claims) are identical between control and defect.
        purposes = {p["ref"]: p.get("purpose") for p in ctrl.spec["parts"]}
        for p in c.spec["parts"]:
            assert p.get("purpose") == purposes[p["ref"]], (c.case_id, p["ref"])
        ctrl_parts = {p["ref"]: p for p in ctrl.spec["parts"]}
        def_parts = {p["ref"]: p for p in c.spec["parts"]}
        removed = set(ctrl_parts) - set(def_parts)
        revalued = {r for r in def_parts if def_parts[r]["value"] != ctrl_parts[r]["value"]}
        rewired = _nodes(ctrl.spec) ^ _nodes(c.spec)
        if c.defect_class in ("missing_pullup", "missing_decoupling"):
            assert len(removed) == 1 and not revalued
            (gone,) = removed
            assert all(ref == gone for _, ref, _ in rewired)
        elif c.defect_class in ("divider_value", "led_resistor_value"):
            assert not removed and len(revalued) == 1 and not rewired
        elif c.defect_class == "swapped_polarity":
            assert not removed and not revalued
            assert {ref for _, ref, _ in rewired} == {"D1"} and len(rewired) == 4
        else:
            pytest.fail(f"unknown class {c.defect_class}")
        # The defect names its subjects; at least one is a real ref or net of
        # the control (so a finding can name it).
        names = set(ctrl_parts) | {n["name"] for n in ctrl.spec["nets"]}
        assert set(c.expected_subjects) & names, c.case_id


def test_controls_carry_the_claims_and_the_reviewer_never_sees_comments(cases):
    by_id = _by_id(cases)
    lmr = by_id["lmr33630__control"].spec
    assert "5.0 V" in next(p["purpose"] for p in lmr["parts"] if p["ref"] == "R1")
    i2c = by_id["i2c_pullup_pair__control"].spec
    assert "R2" in next(n["purpose"] for n in i2c["nets"] if n["name"] == "SCL")
    assert all("_comment" not in c.spec for c in cases)


def test_divider_defects_really_move_vout(cases):
    def k(v: str) -> float:
        return float(v.rstrip("k")) * 1e3

    def vout(spec, top, bot, vref):
        vals = {p["ref"]: p["value"] for p in spec["parts"]}
        return vref * (1 + k(vals[top]) / k(vals[bot]))

    by_id = _by_id(cases)
    assert vout(by_id["lmr33630__control"].spec, "R1", "R2", 1.0) == pytest.approx(5.0, abs=0.05)
    assert vout(by_id["lmr33630__r2_10k"].spec, "R1", "R2", 1.0) == pytest.approx(11.0)
    reg = "regulator_with_fb_and_indicator"
    assert vout(by_id[f"{reg}__control"].spec, "Rfb1", "Rfb2", 0.6) == pytest.approx(6.6)
    assert vout(by_id[f"{reg}__rfb2_33k"].spec, "Rfb1", "Rfb2", 0.6) < 3.0


def test_delete_part_drops_driver_and_consumers_that_named_it():
    spec = {"parts": [{"ref": "U1", "value": "x"}, {"ref": "R1", "value": "1k"}],
            "nets": [{"name": "A", "nodes": [["R1", "1"], ["U1", "1"]],
                      "driver": "R1/1", "consumers": ["U1/1", "R1/1"]},
                     {"name": "B", "nodes": [["R1", "2"]]}]}
    cal.delete_part(spec, "R1")
    assert [p["ref"] for p in spec["parts"]] == ["U1"]
    assert spec["nets"] == [{"name": "A", "nodes": [["U1", "1"]], "consumers": ["U1/1"]}]


def test_swap_pins_refuses_a_part_not_wired_on_both_pads():
    spec = {"parts": [{"ref": "D1", "value": "LED"}],
            "nets": [{"name": "A", "nodes": [["D1", "1"]]}]}
    with pytest.raises(ValueError, match="touched 1"):
        cal.swap_pins(spec, "D1", "1", "2")


def test_write_calibration_set_writes_manifest_and_specs(tmp_path, cases):
    written, manifest = cal.write_calibration_set(tmp_path)
    assert (tmp_path / "manifest.json").read_text() == cal.dump_manifest(manifest)
    for c in written:
        spec = json.loads((tmp_path / "cases" / c.case_id / "spec.json").read_text())
        assert cal.spec_sha256(spec) == c.manifest_row()["spec_sha256"]


# --- scoring --------------------------------------------------------------


def _finding(cat, subject, *, sev=None, claim="", observed=""):
    sev = sev or {"connectivity_violation": "error", "style_drift": "info",
                  "placement_cosmetic": "info"}.get(cat, "warning")
    return {"category": cat, "severity": sev, "confidence": 0.9,
            "subject": subject, "claim": claim, "observed": observed}


def _review(*findings):
    return {"ok": True, "mismatches": list(findings)}


def test_score_case_detects_by_subject_or_text_in_a_detecting_category():
    row = {"case_id": "x", "kind": "defect", "defect_class": "divider_value",
           "expected_subjects": ["R2", "FB"],
           "expected_categories": list(cal.DETECTING_CATEGORIES)}
    assert cal.score_case(row, _review(_finding("purpose_drift", "R2")))["detected"]
    assert cal.score_case(row, _review(_finding(
        "purpose_drift", "U1", observed="the FB divider gives 11 V")))["detected"]
    # Named, but only as cosmetic: not credited (lenient column still sees it).
    cosmetic = cal.score_case(row, _review(_finding("style_drift", "R2")))
    assert not cosmetic["detected"] and cosmetic["detected_any_category"]
    # A substring is not a name: R21 / FB2 do not name R2 / FB.
    assert not cal.score_case(row, _review(_finding(
        "purpose_drift", "R21", observed="FB2 off")))["detected"]
    missed = cal.score_case(row, _review(_finding("purpose_drift", "C7")))
    assert not missed["detected"] and missed["unrelated_findings"] == 1


def test_net_names_with_plus_signs_match():
    assert cal.finding_names(_finding("purpose_drift", "U1",
                                      observed="nothing on +3V3 output"), ["+3V3"])
    assert not cal.finding_names(_finding("purpose_drift", "U1",
                                          observed="nothing on 3V3"), ["+3V3"])


def test_score_case_controls_count_only_actionable_findings():
    row = {"case_id": "c", "kind": "control", "defect_class": None,
           "expected_subjects": [], "expected_categories": []}
    clean = cal.score_case(row, _review())
    assert clean["false_positive"] is False and clean["any_finding"] is False
    info_only = cal.score_case(row, _review(_finding("placement_cosmetic", "C1")))
    assert info_only["false_positive"] is False and info_only["any_finding"] is True
    noisy = cal.score_case(row, _review(_finding("purpose_drift", "R1")))
    assert noisy["false_positive"] is True and noisy["fp_categories"] == ["purpose_drift"]


def test_score_run_reports_recall_per_class_fp_rate_and_errors(cases):
    manifest = cal.build_manifest(cases)
    reviews = {}
    for row in manifest["cases"]:
        if row["kind"] == "control":
            reviews[row["case_id"]] = _review()
        elif row["defect_class"] == "missing_pullup":
            reviews[row["case_id"]] = _review()            # missed
        else:
            reviews[row["case_id"]] = _review(_finding(
                "purpose_drift", row["expected_subjects"][0]))
    reviews["tlv70033__control"] = _review(_finding("purpose_drift", "C2"))
    reviews["ldo_3v3_board__no_c2"] = {"ok": False, "error": "build failed"}
    score = cal.score_run(manifest, reviews)
    assert score["per_class"]["missing_pullup"]["recall"] == 0.0
    assert score["per_class"]["divider_value"]["recall"] == 1.0
    assert score["per_class"]["missing_decoupling"] == {"cases": 1, "detected": 1, "recall": 1.0}
    assert score["errors"] == ["ldo_3v3_board__no_c2"]
    assert score["recall"] == pytest.approx(7 / 9, abs=1e-4)
    assert score["false_positives"] == 1
    assert score["false_positive_rate"] == pytest.approx(1 / 6, abs=1e-4)
    md = cal.render_score_markdown(score)
    assert "missing_pullup | 2 | 0 | 0%" in md


# --- cost -----------------------------------------------------------------


def test_estimate_is_batch_half_price_and_worst_case_bounds_typical(cases):
    b = cal.estimate_cost(cases, model="claude-opus-5-5", max_tokens=16000, batch=True)
    s = cal.estimate_cost(cases, model="claude-opus-5-5", max_tokens=16000, batch=False)
    assert b["worst_usd"] == pytest.approx(s["worst_usd"] / 2, rel=1e-3)
    assert b["typical_usd"] < b["worst_usd"]
    assert b["requests"] == len(cases)
    # One v1 pass sits far under the lane's $10 cap.
    assert b["worst_usd"] < 10


def test_estimate_refuses_an_unpriced_model(cases):
    with pytest.raises(cal.UnknownModelError):
        cal.estimate_cost(cases, model="claude-opus-4-7", max_tokens=16000)


def test_usage_cost_prices_every_token_kind():
    usd = cal.usage_cost((1_000_000, 1_000_000, 1_000_000, 1_000_000),
                         "claude-opus-5-5", batch=False)
    assert usd == pytest.approx(4 + 20 + 0.2 + 5)
    assert cal.usage_cost((1_000_000, 0, 0, 0), "claude-opus-5-5", batch=True) == 2.0


# --- reviewer request shape (Opus 5.5 safety) --------------------------------


def _inputs(spec, tmp_path, png=None):
    return reviewer.ReviewInputs(
        project_path=tmp_path, project_name="p", spec=spec, strictness="medium",
        structural_rows=[], low_confidence_refs=[], png_path=png,
    )


def test_default_model_is_opus_5_5_with_explicit_high_effort():
    assert reviewer.DEFAULT_MODEL == "claude-opus-5-5"
    assert reviewer.DEFAULT_EFFORT == "high"


def test_rubric_request_sends_nothing_opus_5_5_rejects(tmp_path, cases):
    params = reviewer.build_rubric_request(_inputs(cases[0].spec, tmp_path))
    for banned in ("temperature", "top_p", "top_k", "tool_choice", "tools"):
        assert banned not in params
    assert params["thinking"] == {"type": "adaptive"}
    assert params["output_config"]["effort"] == "high"
    assert [m["role"] for m in params["messages"]] == ["user"]   # no prefill
    assert params["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert params["model"] == "claude-opus-5-5"


def test_batch_request_carries_custom_id_and_json_schema(tmp_path, cases):
    req = reviewer.build_batch_request(_inputs(cases[0].spec, tmp_path),
                                       custom_id=cases[0].case_id)
    assert req["custom_id"] == cases[0].case_id
    fmt = req["params"]["output_config"]["format"]
    assert fmt["type"] == "json_schema" and fmt["schema"] is reviewer.RUBRIC_JSON_SCHEMA
    assert req["params"]["output_config"]["effort"] == "high"
    item = fmt["schema"]["properties"]["mismatches"]["items"]
    assert set(item["required"]) == set(Mismatch.model_fields)


def _msg(text, *, stop="end_turn", usage=(100, 50, 10, 20)):
    return SimpleNamespace(
        stop_reason=stop,
        content=[SimpleNamespace(type="thinking", thinking=""),
                 SimpleNamespace(type="text", text=text)],
        usage=SimpleNamespace(input_tokens=usage[0], output_tokens=usage[1],
                              cache_read_input_tokens=usage[2],
                              cache_creation_input_tokens=usage[3]),
    )


def test_parse_rubric_message_validates_and_maps_empty_recommendation():
    row = {"category": "purpose_drift", "severity": "warning", "confidence": 0.9,
           "subject": "R2", "claim": "5 V", "observed": "11 V", "recommendation": ""}
    rows, usage = reviewer.parse_rubric_message(_msg(json.dumps({"mismatches": [row]})))
    assert rows[0].subject == "R2" and rows[0].recommendation is None
    assert usage == (100, 50, 10, 20)
    with pytest.raises(RuntimeError, match="max_tokens"):
        reviewer.parse_rubric_message(_msg("{", stop="max_tokens"))
    with pytest.raises(RuntimeError, match="schema"):
        reviewer.parse_rubric_message(_msg(json.dumps(
            {"mismatches": [{**row, "confidence": 3.0}]})))


# --- runner ---------------------------------------------------------------


class _Boom:
    """A client that fails the test on any attribute access."""

    def __getattr__(self, name):
        pytest.fail(f"dry run touched the client ({name})")


def test_dry_run_builds_and_calls_nothing(tmp_path, capsys):
    def builder(_case, _dir):
        pytest.fail("dry run built a project")

    rc = runner.run(tmp_path, max_usd=10, dry_run=True, client=_Boom(), builder=builder)
    assert rc == runner.EXIT_OK
    out = capsys.readouterr().out
    assert "worst case $" in out and "nothing billed" in out
    est = json.loads((tmp_path / "estimate.json").read_text())
    assert est["batch"] is True and est["requests"] == 16
    assert not (tmp_path / "projects").exists()


def test_over_cap_refuses_before_building(tmp_path, capsys):
    def builder(_case, _dir):
        pytest.fail("over-cap run built a project")

    rc = runner.run(tmp_path, max_usd=0.01, client=_Boom(), builder=builder)
    assert rc == runner.EXIT_OVER_CAP
    assert "over --max-usd" in capsys.readouterr().out


def test_main_requires_max_usd():
    with pytest.raises(SystemExit):
        runner.main(["--out-dir", "x", "--dry-run"])


@pytest.fixture
def stub_projects(monkeypatch):
    """A built "project" is a directory whose spec.json the patched
    ``_load_spec`` returns; no PNG is rendered."""
    def load(path: Path):
        return path.name, json.loads((path / "spec.json").read_text())

    monkeypatch.setattr(reviewer, "_load_spec", load)
    monkeypatch.setattr(reviewer, "_ensure_png", lambda *_a, **_k: None)

    def builder(case, project_dir):
        if case.case_id == "tlv70033__no_c1":
            return "build_project refused: stub"
        (project_dir / "spec.json").write_text(json.dumps(case.spec))
        return None

    return builder


def _answer_for(prompt: str) -> list[dict]:
    """Flag the divider defects and nothing else."""
    if "PROJECT: lmr33630__r2_10k" in prompt:
        return [{"category": "purpose_drift", "severity": "warning", "confidence": 0.9,
                 "subject": "R2", "claim": "VOUT 5.0 V", "observed": "11 V",
                 "recommendation": "R2 = 24.9k"}]
    return []


def _prompt_of(params):
    return next(b["text"] for b in params["messages"][0]["content"] if b["type"] == "text")


class _FakeBatches:
    def __init__(self):
        self.created = []
        self.retrieves = 0

    def create(self, *, requests):
        self.created.append(copy.deepcopy(requests))
        return SimpleNamespace(id="msgbatch_test")

    def retrieve(self, batch_id):
        self.retrieves += 1
        return SimpleNamespace(processing_status="in_progress" if self.retrieves < 2 else "ended")

    def results(self, batch_id):
        # Reverse order: results are matched by custom_id, never position.
        for req in reversed(self.created[-1]):
            body = json.dumps({"mismatches": _answer_for(_prompt_of(req["params"]))})
            yield SimpleNamespace(custom_id=req["custom_id"], result=SimpleNamespace(
                type="succeeded", message=_msg(body)))


class _FakeClient:
    def __init__(self):
        self.messages = SimpleNamespace(batches=_FakeBatches(), parse=self._parse)
        self.parse_calls = 0

    def _parse(self, **params):
        from kicad_mcp.review.models import _LLMRubricOutput
        self.parse_calls += 1
        rows = [Mismatch(**r) for r in _answer_for(_prompt_of(params))]
        return SimpleNamespace(
            parsed_output=_LLMRubricOutput(mismatches=rows),
            usage=SimpleNamespace(input_tokens=1000, output_tokens=500,
                                  cache_read_input_tokens=0,
                                  cache_creation_input_tokens=0))


def test_batch_run_submits_one_batch_and_scores_by_custom_id(tmp_path, stub_projects):
    client = _FakeClient()
    sleeps = []
    rc = runner.run(tmp_path, max_usd=10, client=client, builder=stub_projects,
                    sleep=sleeps.append, poll_seconds=5)
    assert rc == runner.EXIT_OK
    batches = client.messages.batches
    assert len(batches.created) == 1 and client.parse_calls == 0
    ids = [r["custom_id"] for r in batches.created[0]]
    assert "tlv70033__no_c1" not in ids and len(ids) == 15
    assert sleeps == [5]
    for req in batches.created[0]:
        assert req["params"]["model"] == "claude-opus-5-5"
        assert "temperature" not in req["params"]
    assert json.loads((tmp_path / "batch.json").read_text())["batch_id"] == "msgbatch_test"
    score = json.loads((tmp_path / "score.json").read_text())
    assert score["per_class"]["divider_value"]["detected"] == 1
    assert score["errors"] == ["tlv70033__no_c1"]
    assert score["false_positives"] == 0
    assert score["billed_usd"] > 0


def test_batch_resume_collects_without_resubmitting(tmp_path, stub_projects):
    client = _FakeClient()
    runner.run(tmp_path / "a", max_usd=10, client=client, builder=stub_projects,
               sleep=lambda _s: None)
    rc = runner.run(tmp_path / "b", max_usd=10, client=client, builder=stub_projects,
                    sleep=lambda _s: None, batch_id="msgbatch_test")
    assert rc == runner.EXIT_OK
    assert len(client.messages.batches.created) == 1


def test_sync_run_calls_parse_once_per_built_case(tmp_path, stub_projects):
    client = _FakeClient()
    rc = runner.run(tmp_path, max_usd=10, mode="sync", client=client,
                    builder=stub_projects)
    assert rc == runner.EXIT_OK
    assert client.parse_calls == 15 and not client.messages.batches.created
    score = json.loads((tmp_path / "score.json").read_text())
    assert score["per_class"]["divider_value"]["detected"] == 1
    assert score["mode"] == "sync"


def test_sync_run_stops_at_the_spend_cap(tmp_path, stub_projects, monkeypatch):
    # Each fake reply bills $0.014 sync; a $0.02 cap allows two calls. The
    # worst-case pre-check is lifted so the running stop is what is tested.
    monkeypatch.setattr(runner, "estimate_cost", lambda *a, **k: {
        "input_tokens": 0, "typical_usd": 0.0, "worst_usd": 0.0})
    client = _FakeClient()
    runner.run(tmp_path, max_usd=0.02, mode="sync", client=client, builder=stub_projects)
    assert client.parse_calls == 2
    reviews = json.loads((tmp_path / "reviews.json").read_text())
    assert sum("--max-usd" in (r.get("error") or "") for r in reviews.values()) == 13
