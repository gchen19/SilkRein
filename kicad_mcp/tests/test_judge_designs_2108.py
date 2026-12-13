"""SR-2108 — the judge DESIGNS added to judge_api.py (rubric, absolute, context) keep the file
contract the analyzers and the budget depend on: <judge>.json / .reasons.json in the pair frame,
the sealed key never opened, idempotent re-runs, and a half-answered design left MISSING rather
than guessed.
No live API call: the client answers each request from its own JSON schema.
"""

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from PIL import Image, ImageDraw

HARNESS = (
    Path(__file__).resolve().parents[2]
    / "experiments"
    / "authoring_ab_1792"
    / "harness"
    / "judge_api.py"
)
spec = importlib.util.spec_from_file_location("judge_api_2108", HARNESS)
judge_api = importlib.util.module_from_spec(spec)
spec.loader.exec_module(judge_api)

JUDGES = "j1=claude-opus-5-5,j2_mirrored=claude-sonnet-5-5"


def load(path):
    return json.loads(Path(path).read_text())


class SchemaClient:
    """Answers every request from its output schema.

    `script[custom_id]` overrides fields or fails the request.
    """

    def __init__(self, script=None):
        self.script, self.submitted, self.results = script or {}, [], {}
        self.messages = NS(
            batches=NS(create=self._create, retrieve=self._retrieve, results=self._results)
        )

    def _create(self, requests):
        bid = f"batch_{len(self.submitted) + 1}"
        self.submitted.append(requests)
        self.results[bid] = [self._answer(r) for r in requests]
        return NS(id=bid)

    def _retrieve(self, bid):
        return NS(processing_status="ended", request_counts=NS(processing=0))

    def _results(self, bid):
        return self.results[bid]

    def _answer(self, r):
        cid, schema = r["custom_id"], r["params"]["output_config"]["format"]["schema"]
        over = self.script.pop(cid, {})
        if over == "errored":
            return NS(custom_id=cid, result=NS(type="errored"))
        props = schema["properties"]
        if "criteria" in props:
            d = {
                "criteria": dict.fromkeys(props["criteria"]["properties"], "LEFT"),
                "verdict": "LEFT",
                "reason": cid,
            }
        elif "overall" in props:
            d = {
                "scores": dict.fromkeys(props["scores"]["properties"], 5),
                "overall": 5,
                "reason": cid,
            }
        elif "verdicts" in props:
            d = {
                "verdicts": {
                    p: {"verdict": "RIGHT", "reason": cid} for p in props["verdicts"]["properties"]
                }
            }
        else:
            d = {"verdict": "TIE", "reason": cid}
        d.update(over)
        msg = NS(
            stop_reason="end_turn",
            usage=NS(input_tokens=1000, output_tokens=200),
            content=[NS(type="text", text=json.dumps(d))],
        )
        return NS(custom_id=cid, result=NS(type="succeeded", message=msg))


@pytest.fixture
def batch_dir(tmp_path):
    manifest = {"b1_pair_01": "pcb", "b1_pair_02": "schematic"}
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))
    for pid in manifest:
        for suffix, (lc, rc) in (("", ("red", "blue")), ("_m", ("blue", "red"))):
            im = Image.new("RGB", (460, 260), "white")
            ImageDraw.Draw(im).line(
                [(230, 0), (230, 260)], fill="black", width=3
            )  # compose.py's divider
            im.paste(lc, (10, 70, 190, 250))
            im.paste(rc, (270, 70, 450, 250))
            if manifest[pid] == "pcb":  # SR-2540: a PCB pair names its panel stacks in the PNG
                stim = judge_api.pcb_stimulus
                panels = ["FRONT VIEW", "F.Cu", "B.Cu"]
                stim.save_png(
                    im,
                    tmp_path / f"{pid}{suffix}.png",
                    {"kind": stim.STIMULUS_KIND, "LEFT": panels, "RIGHT": panels},
                )
            else:
                im.save(tmp_path / f"{pid}{suffix}.png")
    (tmp_path / "key.json").write_text("{}")
    return tmp_path


def run(batch_dir, client, *extra):
    return judge_api.main(
        [str(batch_dir), "--judges", JUDGES, "--max-usd", "9", "--poll-s", "0", *extra],
        client=client,
    )


def test_rubric_writes_the_pair_files_plus_per_criterion_verdicts(batch_dir):
    client = SchemaClient(
        {
            "j1__b1_pair_02": {
                "criteria": {"connectivity": "TIE", "text": "RIGHT", "flow": "LEFT"},
                "verdict": "RIGHT",
            }
        }
    )
    assert run(batch_dir, client, "--design", "rubric") == 0
    out = batch_dir / "judges"
    assert load(out / "j1.json") == {"b1_pair_01": "LEFT", "b1_pair_02": "RIGHT"}
    assert load(out / "j1.rubric.json")["b1_pair_02"] == {
        "connectivity": "TIE",
        "text": "RIGHT",
        "flow": "LEFT",
    }
    assert set(load(out / "j1.rubric.json")["b1_pair_01"]) == {
        "manufacturable",
        "electrical",
        "craft",
    }
    (requests,) = client.submitted
    by_id = {r["custom_id"]: r["params"] for r in requests}
    assert (
        "each priority on its own" in by_id["j1__b1_pair_01"]["messages"][0]["content"][-1]["text"]
    )
    assert (
        "printed-circuit-board" in by_id["j1__b1_pair_01"]["system"]
    )  # the committed prompt, unchanged


def test_absolute_scores_each_side_alone_and_derives_the_pair_verdict(batch_dir):
    client = SchemaClient(
        {
            "j1__b1_pair_01__LEFT": {"overall": 7},
            "j1__b1_pair_01__RIGHT": {"overall": 4},
            "j2_mirrored__b1_pair_02__RIGHT": {"overall": 9},
        }
    )
    assert run(batch_dir, client, "--design", "absolute") == 0
    out = batch_dir / "judges"
    assert load(out / "j1.json") == {"b1_pair_01": "LEFT", "b1_pair_02": "TIE"}
    # the mirrored judge scored sides of <pair>_m.png and its verdict is recorded AS SEEN
    assert load(out / "j2_mirrored.json") == {"b1_pair_01": "TIE", "b1_pair_02": "RIGHT"}
    sc = load(out / "j1.scores.json")
    assert sc["b1_pair_01"]["LEFT"]["overall"] == 7 and sc["b1_pair_01"]["RIGHT"]["overall"] == 4
    assert load(out / "j1.reasons.json")["b1_pair_01"].startswith("overall L 7 vs R 4")
    (requests,) = client.submitted
    assert len(requests) == 8  # 2 judges x 2 pairs x 2 sides
    by_id = {r["custom_id"]: r["params"] for r in requests}
    assert "ONE circuit drawing" in by_id["j1__b1_pair_02__LEFT"]["system"]
    assert "LEFT" not in by_id["j1__b1_pair_02__LEFT"]["messages"][0]["content"][-1]["text"]
    # a side crop is one side only: the LEFT crop of the original is red, of the mirrored image blue
    import base64
    import io

    def colour(cid):
        data = by_id[cid]["messages"][0]["content"][0]["source"]["data"]
        return Image.open(io.BytesIO(base64.b64decode(data))).convert("RGB").getpixel((100, 100))

    assert colour("j1__b1_pair_01__LEFT") == (255, 0, 0)
    assert colour("j2_mirrored__b1_pair_01__LEFT") == (0, 0, 255)


def test_absolute_half_scored_pair_stays_missing_and_a_rerun_buys_only_the_other_side(batch_dir):
    client = SchemaClient({"j1__b1_pair_01__RIGHT": "errored"})
    assert run(batch_dir, client, "--design", "absolute") == 1
    out = batch_dir / "judges"
    assert "b1_pair_01" not in load(out / "j1.json")
    assert set(load(out / "j1.scores.json")["b1_pair_01"]) == {"LEFT"}
    assert run(batch_dir, client, "--design", "absolute") == 0
    assert [r["custom_id"] for r in client.submitted[1]] == ["j1__b1_pair_01__RIGHT"]
    assert load(out / "j1.json")["b1_pair_01"] == "TIE"


def test_context_sends_every_pair_in_one_request_and_unpacks_the_reply(batch_dir):
    client = SchemaClient(
        {
            f"j1__ctx__{batch_dir.name}": {
                "verdicts": {
                    "b1_pair_01": {"verdict": "LEFT", "reason": "a"},
                    "b1_pair_02": {"verdict": "TIE", "reason": "b"},
                }
            }
        }
    )
    assert run(batch_dir, client, "--design", "context", "--max-tokens", "4000") == 0
    out = batch_dir / "judges"
    assert load(out / "j1.json") == {"b1_pair_01": "LEFT", "b1_pair_02": "TIE"}
    assert load(out / "j2_mirrored.json") == {"b1_pair_01": "RIGHT", "b1_pair_02": "RIGHT"}
    assert load(out / "j1.reasons.json") == {"b1_pair_01": "a", "b1_pair_02": "b"}
    (requests,) = client.submitted
    assert len(requests) == 2  # one per judge, not per pair
    p = requests[0]["params"]
    content = p["messages"][0]["content"]
    assert [b["type"] for b in content] == ["text", "image", "text", "image", "text"]
    assert (
        content[0]["text"] == "b1_pair_01 (pcb)" and content[2]["text"] == "b1_pair_02 (schematic)"
    )
    assert (
        "Instructions for PCB pairs" in p["system"]
        and "Instructions for SCHEMATIC pairs" in p["system"]
    )
    assert set(p["output_config"]["format"]["schema"]["properties"]["verdicts"]["required"]) == {
        "b1_pair_01",
        "b1_pair_02",
    }
    # answered: nothing to buy on a re-run
    assert (
        run(batch_dir, client, "--design", "context", "--max-tokens", "4000") == 0
        and len(client.submitted) == 1
    )


def test_context_reply_missing_a_pair_leaves_that_pair_missing(batch_dir):
    client = SchemaClient(
        {
            f"j1__ctx__{batch_dir.name}": {
                "verdicts": {"b1_pair_01": {"verdict": "LEFT", "reason": "a"}}
            }
        }
    )
    assert run(batch_dir, client, "--design", "context", "--max-tokens", "4000") == 1
    assert load(batch_dir / "judges" / "j1.json") == {"b1_pair_01": "LEFT"}
    log = load(batch_dir / "judges" / "api_run.json")
    assert [b["failure"] for b in log["ballots"] if b["judge"] == "j1"] == ["1 pairs unanswered"]


def test_sealed_key_is_never_opened_by_any_design(batch_dir, monkeypatch):
    import builtins
    import io

    opened, real_open = [], builtins.open

    def spy(path, *args, **kwargs):
        opened.append(Path(str(path)).name)
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", spy)
    monkeypatch.setattr(io, "open", spy)
    for design in ("rubric", "absolute", "context"):
        run(
            batch_dir,
            SchemaClient(),
            "--design",
            design,
            "--out",
            str(batch_dir / design),
            "--max-tokens",
            "4000",
        )
    assert "key.json" not in opened and "forfeits.json" not in opened


def test_tiles_is_a_pair_option(batch_dir):
    with pytest.raises(SystemExit):
        run(batch_dir, SchemaClient(), "--design", "rubric", "--tiles")


def test_absolute_schema_has_no_integer_bounds_and_an_out_of_range_score_is_left_missing(batch_dir):
    # The live API refused every ballot of the first absolute batch: "For 'integer' type, properties
    # maximum, minimum are not supported". The range is enforced on read instead.
    client = SchemaClient({"j1__b1_pair_01__LEFT": {"overall": 11}})
    assert run(batch_dir, client, "--design", "absolute") == 1
    (requests,) = client.submitted
    for r in requests:
        props = r["params"]["output_config"]["format"]["schema"]["properties"]
        assert set(props["overall"]) == {"type"}
        assert all(set(v) == {"type"} for v in props["scores"]["properties"].values())
    out = batch_dir / "judges"
    assert "b1_pair_01" not in load(out / "j1.json")
    assert set(load(out / "j1.scores.json")["b1_pair_01"]) == {"RIGHT"}
    log = load(out / "api_run.json")
    assert [
        b["failure"]
        for b in log["ballots"]
        if b["judge"] == "j1" and b["pair"] == "b1_pair_01" and b["side"] == "LEFT"
    ] == ["score out of range: [11, 5, 5, 5]"]
