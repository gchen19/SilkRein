"""SR-3180 — the targeted PCB questions (crystal, connector) and the judge's --dry-run estimate.

No live API call: the client is a stub, and the dry-run tests use a client that fails on
ANY attribute access. What is asserted: the targeted ask is off by default and reaches PCB
pairs only; its fields are parsed, recorded as seen and tallied in the original frame; a
control preference on a targeted field fails the batch exactly as a holistic one does; the
request stays Opus-5.5-safe; and a dry run calls nothing.
"""

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from PIL import Image

HARNESS = Path(__file__).resolve().parents[2] / "experiments" / "authoring_ab_1792" / "harness"


def load_module(name):
    spec = importlib.util.spec_from_file_location(name + "_3180", HARNESS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


judge_api, judge_report = load_module("judge_api"), load_module("judge_report")
FLIP = {"LEFT": "RIGHT", "RIGHT": "LEFT", "TIE": "TIE"}
PER_PR = "j1=claude-opus-5-5,j1_mirrored=claude-opus-5-5"


def load(path):
    return json.loads(Path(path).read_text())


class StubClient:
    """Answers every request; a targeted request (schema has crystal_verdict) gets the
    targeted shape."""

    def __init__(self, script=None):
        self.script, self.submitted, self.results_by_batch = script or {}, [], {}
        self.messages = NS(
            batches=NS(create=self._create, retrieve=self._retrieve, results=self._results)
        )

    def _create(self, requests):
        bid = f"batch_{len(self.submitted) + 1}"
        self.submitted.append(requests)
        self.results_by_batch[bid] = [self._answer(r) for r in requests]
        return NS(id=bid)

    def _retrieve(self, bid):
        return NS(processing_status="ended", request_counts=NS(processing=0))

    def _results(self, bid):
        return self.results_by_batch[bid]

    def _answer(self, req):
        cid = req["custom_id"]
        d = {"verdict": "LEFT", "reason": f"why {cid}"}
        if "crystal_verdict" in req["params"]["output_config"]["format"]["schema"]["properties"]:
            d |= {
                "crystal_verdict": "RIGHT",
                "crystal_reason": f"xtal {cid}",
                "connector_verdict": "TIE",
                "connector_reason": f"conn {cid}",
            }
        d |= self.script.pop(cid, {})
        msg = NS(
            stop_reason="end_turn",
            usage=NS(input_tokens=1000, output_tokens=200),
            content=[NS(type="text", text=json.dumps(d))],
        )
        return NS(custom_id=cid, result=NS(type="succeeded", message=msg))


class NoCalls:
    """A client any use of which fails the test: a dry run must not touch it."""

    def __getattr__(self, name):
        msg = f"dry run touched the client: .{name}"
        raise AssertionError(msg)


@pytest.fixture
def batch_dir(tmp_path):
    (tmp_path / "manifest.json").write_text(
        json.dumps({"b1_pair_01": "pcb", "b1_pair_02": "schematic"})
    )
    stim = judge_api.pcb_stimulus
    for sfx, colour in (("", "white"), ("_m", "black")):
        stim.save_png(
            Image.new("RGB", (400, 200), colour),
            tmp_path / f"b1_pair_01{sfx}.png",
            {
                "kind": stim.STIMULUS_KIND,
                "LEFT": ["FRONT VIEW", "F.Cu", "B.Cu"],
                "RIGHT": ["FRONT VIEW", "F.Cu", "B.Cu"],
            },
        )
        Image.new("RGB", (400, 200), colour).save(tmp_path / f"b1_pair_02{sfx}.png")
    return tmp_path


def run(batch_dir, client, *extra, out="judges"):
    argv = [
        str(batch_dir),
        "--out",
        str(batch_dir / out),
        "--judges",
        PER_PR,
        "--max-usd",
        "5",
        "--poll-s",
        "0",
        *extra,
    ]
    return judge_api.main(argv, client=client)


def by_id(client):
    return {r["custom_id"]: r["params"] for reqs in client.submitted for r in reqs}


def test_off_by_default_the_request_is_the_measured_one(batch_dir):
    client = StubClient()
    assert run(batch_dir, client) == 0
    for params in by_id(client).values():
        assert params["messages"][0]["content"][-1]["text"] == judge_api.ASK
        assert params["output_config"]["format"]["schema"] == judge_api.VERDICT_SCHEMA
    assert not list((batch_dir / "judges").glob("*.targeted*"))


def test_targeted_reaches_pcb_pairs_only_and_stays_opus_safe(batch_dir):
    client = StubClient()
    assert run(batch_dir, client, "--targeted") == 0
    reqs = by_id(client)
    assert len(reqs) == 4
    for cid, params in reqs.items():
        ask = params["messages"][0]["content"][-1]["text"]
        schema = params["output_config"]["format"]["schema"]
        if "pair_01" in cid:  # PCB: the holistic ask, then the targeted one, holistic field first
            assert ask == judge_api.ASK + judge_api.ASK_TARGETED
            assert schema == judge_api.TARGETED_SCHEMA and schema["required"][:2] == [
                "verdict",
                "reason",
            ]
        else:  # schematic: untouched
            assert ask == judge_api.ASK and schema == judge_api.VERDICT_SCHEMA
        # Opus 5.5 rejects these with a 400; effort must be explicit (its default is medium)
        for banned in ("temperature", "top_p", "top_k", "tool_choice", "tools", "thinking"):
            assert banned not in params
        assert params["output_config"]["effort"] == "high"
        assert params["messages"][-1]["role"] == "user"  # no assistant prefill
    log = load(batch_dir / "judges" / "api_run.json")
    assert (
        log["runs"][0]["targeted"] is True
        and log["runs"][0]["ask_targeted"] == judge_api.ASK_TARGETED
    )


def test_targeted_fields_are_parsed_and_recorded_as_seen(batch_dir):
    client = StubClient(
        {"j1_mirrored__b1_pair_01": {"crystal_verdict": "LEFT", "connector_verdict": "RIGHT"}}
    )
    assert run(batch_dir, client, "--targeted") == 0
    out = batch_dir / "judges"
    assert load(out / "j1.json") == {"b1_pair_01": "LEFT", "b1_pair_02": "LEFT"}
    assert load(out / "j1.targeted.json") == {
        "b1_pair_01": {"crystal": "RIGHT", "connector": "TIE"}
    }
    # the mirrored judge's answer is AS SEEN on <pair>_m.png; judge_report does the flip
    assert load(out / "j1_mirrored.targeted.json") == {
        "b1_pair_01": {"crystal": "LEFT", "connector": "RIGHT"}
    }
    assert load(out / "j1.targeted.reasons.json")["b1_pair_01"] == {
        "crystal": "xtal j1__b1_pair_01",
        "connector": "conn j1__b1_pair_01",
    }


def test_a_bad_targeted_field_leaves_the_ballot_missing_and_a_rerun_buys_it(batch_dir):
    client = StubClient({"j1__b1_pair_01": {"crystal_verdict": "MAYBE"}})
    assert run(batch_dir, client, "--targeted") == 1
    out = batch_dir / "judges"
    assert "b1_pair_01" not in load(out / "j1.json")
    log = load(out / "api_run.json")
    assert any(b["failure"] == "crystal_verdict='MAYBE'" for b in log["ballots"])
    assert run(batch_dir, client, "--targeted") == 0
    assert [r["custom_id"] for r in client.submitted[1]] == ["j1__b1_pair_01"]


def test_targeted_and_untargeted_ballots_are_never_mixed_in_one_out(batch_dir, capsys):
    client = StubClient()
    assert run(batch_dir, client) == 0
    assert run(batch_dir, client, "--targeted") == 2
    assert "REFUSED" in capsys.readouterr().out and len(client.submitted) == 1
    with pytest.raises(SystemExit, match="'pair' design"):
        run(batch_dir, client, "--targeted", "--design", "rubric", out="r")


def test_dry_run_calls_nothing_and_prices_from_the_measurements(batch_dir, capsys):
    assert run(batch_dir, NoCalls(), "--targeted", "--dry-run") == 1
    text = capsys.readouterr().out
    # 2 PCB ballots at the measured $0.015 + the assumed targeted allowance, 2 schematic at $0.0125
    extra = judge_api.usd("claude-opus-5-5", 0, judge_api.TARGETED_EXTRA_OUTPUT_TOKENS)
    assert f"estimate ${2 * (0.015 + extra) + 2 * 0.0125:.2f} for 4 ballots" in text
    assert "not measured" in text and "measured: claude-opus-5-5 pcb" in text
    assert (
        not (batch_dir / "judges" / "j1.json").exists()
        and not (batch_dir / "judges" / "api_run.json").exists()
    )
    # a batch an earlier run submitted is NOT collected by a dry run
    (batch_dir / "judges" / "api_state.json").write_text(
        json.dumps({"batch": "b_x", "meta": {}, "judges": {}})
    )
    run(batch_dir, NoCalls(), "--targeted", "--dry-run")
    assert "pending" in capsys.readouterr().out


def test_dry_run_token_estimate_for_an_unmeasured_judge(batch_dir, capsys):
    assert (
        judge_api.main(
            [str(batch_dir), "--judges", "j2=claude-sonnet-5-5", "--max-usd", "5", "--dry-run"],
            client=NoCalls(),
        )
        == 1
    )
    text = capsys.readouterr().out
    assert "token-estimated" in text and "estimate $" in text


# ----------------------------------------------------------------------------- judge_report


def report_fixture(tmp_path, std, mir, std_t, mir_t):
    """key.json for 3 PCB pairs (2 scored, 1 control) + 1 schematic pair, and per-PR ballots."""
    key = {
        "b1_pair_01": {
            "fixture": "rp2040_min",
            "modality": "pcb",
            "left": "head",
            "right": "base",
            "control": False,
        },
        "b1_pair_02": {
            "fixture": "daq_node",
            "modality": "pcb",
            "left": "base",
            "right": "head",
            "control": False,
        },
        "b1_pair_03": {
            "fixture": "afe4ch",
            "modality": "pcb",
            "left": "head",
            "right": "head",
            "control": True,
        },
        "b1_pair_04": {
            "fixture": "sch",
            "modality": "schematic",
            "left": "base",
            "right": "head",
            "control": False,
        },
    }
    root = tmp_path / "pairs"
    root.mkdir()
    (root / "key.json").write_text(json.dumps(key))
    for run_dir, judge, votes, tvotes in (
        ("j_std", "j1", std, std_t),
        ("j_mir", "j1_mirrored", mir, mir_t),
    ):
        d = tmp_path / run_dir / "batch1"
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{judge}.json").write_text(json.dumps(votes))
        (d / f"{judge}.reasons.json").write_text(json.dumps(dict.fromkeys(votes, "r")))
        (d / f"{judge}.targeted.json").write_text(json.dumps(tvotes))
        (d / f"{judge}.targeted.reasons.json").write_text(
            json.dumps({p: {"crystal": "x", "connector": "c"} for p in tvotes})
        )
    return [str(root), "--head", "head", "--runs", str(tmp_path / "j_std"), str(tmp_path / "j_mir")]


HOLISTIC = {"b1_pair_01": "TIE", "b1_pair_02": "TIE", "b1_pair_03": "TIE", "b1_pair_04": "TIE"}


def test_report_tallies_targeted_fields_in_the_original_frame(tmp_path, capsys):
    # original frame: head is LEFT on pair_01, RIGHT on pair_02. The std judge prefers head on the
    # crystal for both; the mirrored judge, which saw the sides swapped, says the same in its frame.
    std_t = {
        "b1_pair_01": {"crystal": "LEFT", "connector": "LEFT"},
        "b1_pair_02": {"crystal": "RIGHT", "connector": "LEFT"},
        "b1_pair_03": {"crystal": "TIE", "connector": "TIE"},
    }
    mir_t = {
        "b1_pair_01": {
            "crystal": "RIGHT",
            "connector": "LEFT",
        },  # crystal: head; connector: position bias
        "b1_pair_02": {
            "crystal": "LEFT",
            "connector": "RIGHT",
        },  # crystal: head; connector: base, agreed
        "b1_pair_03": {"crystal": "TIE", "connector": "TIE"},
    }
    argv = report_fixture(tmp_path, HOLISTIC, HOLISTIC, std_t, mir_t)
    assert judge_report.main(argv) == 0
    text = capsys.readouterr().out
    assert "targeted crystal: head wins 2, ties 0, base wins 0 (of 2 scored PCB pairs)" in text
    # pair_01 connector: LEFT in both frames is a position bias -> TIE; pair_02: base in both orders
    assert "targeted connector: head wins 0, ties 1, base wins 1" in text
    assert "targeted crystal controls (1): panel false preferences 0" in text
    assert "sch" not in text.split("targeted crystal")[1]  # schematic pairs have no targeted tally


@pytest.mark.parametrize("field", judge_report.TARGETED_FIELDS)
def test_a_control_preference_on_a_targeted_field_fails_the_batch(tmp_path, capsys, field):
    clean = {
        p: {"crystal": "TIE", "connector": "TIE"}
        for p in ("b1_pair_01", "b1_pair_02", "b1_pair_03")
    }
    std_t = {p: dict(v) for p, v in clean.items()}
    mir_t = {p: dict(v) for p, v in clean.items()}
    std_t["b1_pair_03"][field], mir_t["b1_pair_03"][field] = (
        "LEFT",
        "RIGHT",
    )  # the same side, seen mirrored
    argv = report_fixture(tmp_path, HOLISTIC, HOLISTIC, std_t, mir_t)
    assert judge_report.main(argv) == 1
    text = capsys.readouterr().out
    assert (
        "\ncontrols (1): panel false preferences 0; per judge j1 0" in text
    )  # the holistic one is clean
    assert f"targeted {field} controls (1): panel false preferences 1; per judge j1 1" in text


def test_a_position_bias_on_a_control_is_a_tie_not_a_failure(tmp_path):
    std_t = {p: {"crystal": "TIE", "connector": "TIE"} for p in ("b1_pair_01", "b1_pair_02")}
    mir_t = {p: dict(v) for p, v in std_t.items()}
    std_t["b1_pair_03"] = {"crystal": "LEFT", "connector": "TIE"}
    mir_t["b1_pair_03"] = {
        "crystal": "LEFT",
        "connector": "TIE",
    }  # LEFT both times = opposite sides
    assert judge_report.main(report_fixture(tmp_path, HOLISTIC, HOLISTIC, std_t, mir_t)) == 0


def test_holistic_control_still_fails_and_no_targeted_files_means_no_targeted_section(
    tmp_path, capsys
):
    hol_std, hol_mir = dict(HOLISTIC), dict(HOLISTIC)
    hol_std["b1_pair_03"], hol_mir["b1_pair_03"] = "LEFT", "RIGHT"
    argv = report_fixture(tmp_path, hol_std, hol_mir, {}, {})
    for f in tmp_path.glob("j_*/batch1/*.targeted*"):
        f.unlink()
    assert judge_report.main(argv) == 1
    assert "targeted" not in capsys.readouterr().out


def test_missing_targeted_ballots_are_reported_not_guessed(tmp_path, capsys):
    std_t = {
        p: {"crystal": "TIE", "connector": "TIE"}
        for p in ("b1_pair_01", "b1_pair_02", "b1_pair_03")
    }
    std_t.pop("b1_pair_02")
    mir_t = {p: dict(v) for p, v in std_t.items()}
    assert judge_report.main(report_fixture(tmp_path, HOLISTIC, HOLISTIC, std_t, mir_t)) == 0
    text = capsys.readouterr().out
    assert "b1_pair_02 daq_node: MISSING crystal ballots" in text
    assert "targeted crystal: head wins 0, ties 1, base wins 0 (of 1 scored PCB pairs)" in text
