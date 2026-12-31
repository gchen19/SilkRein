"""SR-2082 — the API judge runner: manifest in, judge files out, the sealed key never opened.

No live API call: the client is a stub that answers a Message Batch from a script. What is
asserted is the contract the analyzers and the budget depend on — file shapes, the mirrored
image, idempotent re-runs,
the budget refusal, and that a failed ballot is left MISSING rather than guessed.
"""
import builtins
import importlib.util
import io
import json
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from PIL import Image

HARNESS = (Path(__file__).resolve().parents[2]
           / "experiments" / "authoring_ab_1792" / "harness" / "judge_api.py")
spec = importlib.util.spec_from_file_location("judge_api_2082", HARNESS)
judge_api = importlib.util.module_from_spec(spec)
spec.loader.exec_module(judge_api)

def load(path):
    return json.loads(Path(path).read_text())


JUDGES = "j1=claude-opus-5-5,j2_mirrored=claude-sonnet-5-5,j3=claude-fable-5-1"


class StubClient:
    """Answers every request LEFT unless `script[custom_id]` says otherwise."""

    def __init__(self, script=None):
        self.script, self.submitted, self.results_by_batch = script or {}, [], {}
        self.messages = NS(batches=NS(
            create=self._create, retrieve=self._retrieve, results=self._results))

    def _create(self, requests):
        bid = f"batch_{len(self.submitted) + 1}"
        self.submitted.append(requests)
        self.results_by_batch[bid] = [self._answer(r["custom_id"]) for r in requests]
        return NS(id=bid)

    def _retrieve(self, bid):
        return NS(processing_status="ended", request_counts=NS(processing=0))

    def _results(self, bid):
        return self.results_by_batch[bid]

    def _answer(self, cid):
        kind = self.script.pop(cid, "LEFT")
        if kind == "errored":
            return NS(custom_id=cid, result=NS(type="errored"))
        stop = "refusal" if kind == "refusal" else "end_turn"
        text = json.dumps({"verdict": kind, "reason": f"why {cid}"})
        if kind == "garbage":
            text = "not json"
        msg = NS(stop_reason=stop, usage=NS(input_tokens=1000, output_tokens=200),
                 content=[NS(type="thinking"), NS(type="text", text=text)])
        return NS(custom_id=cid, result=NS(type="succeeded", message=msg))


@pytest.fixture
def batch_dir(tmp_path):
    manifest = {"b1_pair_01": "pcb", "b1_pair_02": "schematic"}
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))
    for pid in ("b1_pair_01", "b1_pair_02"):
        Image.new("RGB", (400, 200), "white").save(tmp_path / f"{pid}.png")
        Image.new("RGB", (400, 200), "black").save(tmp_path / f"{pid}_m.png")
    # SR-2540: a PCB pair is a pair of panel stacks and says so in the PNG; anything else is refused
    stim = judge_api.pcb_stimulus
    for sfx, colour in (("", "white"), ("_m", "black")):
        stim.save_png(Image.new("RGB", (400, 200), colour), tmp_path / f"b1_pair_01{sfx}.png",
                      {"kind": stim.STIMULUS_KIND, "LEFT": ["FRONT VIEW", "F.Cu", "B.Cu"],
                       "RIGHT": ["FRONT VIEW", "F.Cu", "B.Cu"]})
    (tmp_path / "key.json").write_text('{"b1_pair_01": {"left": "A", "right": "E"}}')
    return tmp_path


def run(batch_dir, client, *extra):
    argv = [str(batch_dir), "--judges", JUDGES, "--max-usd", "5", "--poll-s", "0", *extra]
    return judge_api.main(argv, client=client)


def test_judge_files_have_the_shape_the_analyzers_read(batch_dir):
    client = StubClient({"j2_mirrored__b1_pair_01": "RIGHT", "j3__b1_pair_02": "TIE"})
    assert run(batch_dir, client) == 0
    out = batch_dir / "judges"
    assert load(out / "j1.json") == {"b1_pair_01": "LEFT", "b1_pair_02": "LEFT"}
    # a mirrored judge's answer is recorded AS SEEN; the analyzer does the flip
    assert load(out / "j2_mirrored.json") == {"b1_pair_01": "RIGHT", "b1_pair_02": "LEFT"}
    assert load(out / "j3.json")["b1_pair_02"] == "TIE"
    assert load(out / "j1.reasons.json")["b1_pair_01"] == "why j1__b1_pair_01"
    assert (out / "j3.model.txt").read_text().strip() == "claude-fable-5-1"
    # the name analyze_r4.py opens
    assert (out / "j2.model.txt").read_text().strip() == "claude-sonnet-5-5"
    assert not (out / "api_state.json").exists()


def test_each_request_pins_its_model_and_the_mirrored_judge_gets_the_mirrored_image(batch_dir):
    client = StubClient()
    run(batch_dir, client)
    (requests,) = client.submitted
    by_id = {r["custom_id"]: r["params"] for r in requests}
    assert len(by_id) == 6
    assert by_id["j1__b1_pair_01"]["model"] == "claude-opus-5-5"
    assert by_id["j3__b1_pair_01"]["model"] == "claude-fable-5-1"

    def image(cid):
        return by_id[cid]["messages"][0]["content"][0]["source"]["data"]

    assert image("j1__b1_pair_01") != image("j2_mirrored__b1_pair_01")
    assert image("j1__b1_pair_01") == image("j3__b1_pair_01")
    # modality picks the prompt, and the in-session "write a file" sentence is gone
    assert "printed-circuit-board" in by_id["j1__b1_pair_01"]["system"]
    assert "schematic drawings" in by_id["j1__b1_pair_02"]["system"]
    assert all("Write your answer as JSON" not in p["system"] for p in by_id.values())
    # a fallback would silently swap the judge
    assert all("fallbacks" not in p for p in by_id.values())


def test_sealed_key_is_never_opened(batch_dir, monkeypatch):
    opened, real_open = [], builtins.open

    def spy(path, *args, **kwargs):
        opened.append(Path(str(path)).name)
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", spy)
    monkeypatch.setattr(io, "open", spy)   # pathlib reads go through io.open
    run(batch_dir, StubClient())
    assert "manifest.json" in opened
    assert "key.json" not in opened and "forfeits.json" not in opened


def test_failed_ballots_stay_missing_and_a_rerun_buys_only_those(batch_dir):
    failing = {"j1__b1_pair_01": "errored", "j3__b1_pair_01": "refusal",
               "j3__b1_pair_02": "garbage"}
    client = StubClient(dict(failing))
    assert run(batch_dir, client) == 1
    out = batch_dir / "judges"
    assert load(out / "j1.json") == {"b1_pair_02": "LEFT"}
    assert load(out / "j3.json") == {}
    assert run(batch_dir, client) == 0
    assert sorted(r["custom_id"] for r in client.submitted[1]) == sorted(failing)
    assert run(batch_dir, client) == 0 and len(client.submitted) == 2   # nothing left to buy
    log = load(out / "api_run.json")
    assert len(log["ballots"]) == 9 and sum(1 for b in log["ballots"] if b["failure"]) == 3
    # a refusal and a garbled reply were still billed; an errored request carries no usage
    assert log["usd_total"] == pytest.approx(sum(
        judge_api.usd(b["model"], 1000, 200) for b in log["ballots"] if b.get("input_tokens")))


def test_budget_cap_refuses_before_anything_is_submitted(batch_dir):
    client = StubClient()
    rc = judge_api.main([str(batch_dir), "--judges", JUDGES, "--max-usd", "0.01"], client=client)
    assert rc == 2 and client.submitted == []
    assert not (batch_dir / "judges" / "j1.json").exists()


def test_a_batch_submitted_by_a_killed_run_is_collected_not_rebought(batch_dir):
    client = StubClient()
    assert run(batch_dir, client, "--no-wait") == 1
    assert (batch_dir / "judges" / "api_state.json").exists()
    assert run(batch_dir, client) == 0
    assert len(client.submitted) == 1
    assert len(load(batch_dir / "judges" / "j1.json")) == 2


def test_batch_price_and_unknown_model():
    # batches bill at half list price: 1M in + 1M out on Opus 5.5 and 5.6 = (4 + 20) / 2
    for opus in ("claude-opus-5-5", "claude-opus-5-6"):
        assert judge_api.usd(opus, 1_000_000, 1_000_000) == pytest.approx(12.0)
    assert judge_api.parse_judges(judge_api.DEFAULT_JUDGES)["j1"] == "claude-opus-5-6"
    with pytest.raises(SystemExit, match="no price"):
        judge_api.parse_judges("j1=claude-unknown-9")


def test_oversize_image_is_downscaled_here_and_the_sent_size_recorded(tmp_path):
    Image.new("RGB", (2268, 3939), "white").save(tmp_path / "big.png")
    _, sent, disk = judge_api.encode_image(str(tmp_path / "big.png"))
    assert disk == [2268, 3939]
    assert max(sent) <= judge_api.MAX_EDGE_PX and sent[0] * sent[1] <= judge_api.MAX_AREA_PX
    assert sent[0] / sent[1] == pytest.approx(2268 / 3939, rel=0.01)
    Image.new("RGB", (800, 600), "white").save(tmp_path / "small.png")
    assert judge_api.encode_image(str(tmp_path / "small.png"))[1] == [800, 600]


def test_tiles_cut_each_side_at_the_divider_at_full_resolution(tmp_path):
    from PIL import ImageDraw
    w, h, div = 2400, 3900, 1100        # over the limit: the overview is reduced
    im = Image.new("RGB", (w, h), "white")
    ImageDraw.Draw(im).line([(div, 0), (div, h)], fill="black", width=3)
    im.save(tmp_path / "pair.png")
    content, info = judge_api.user_content(str(tmp_path / "pair.png"), tiles=True)
    assert info["px_sent"] != info["px_disk"]
    labels = [b["text"] for b in content if b["type"] == "text"]
    assert labels[-1] == judge_api.ASK_TILES
    assert sum(lab.startswith("LEFT") for lab in labels) == 2      # 1098 x 3900 needs two bands
    assert sum(lab.startswith("RIGHT") for lab in labels) == 2
    assert info["images"] == 5 == sum(b["type"] == "image" for b in content)
    covered = {"LEFT": 0, "RIGHT": 0}
    for label, (x0, y0, x1, y1) in info["tiles"]:
        assert x1 - x0 <= judge_api.MAX_EDGE_PX and y1 - y0 <= judge_api.MAX_EDGE_PX
        assert (x1 - x0) * (y1 - y0) <= judge_api.MAX_AREA_PX       # sent unscaled
        assert (x1 < div) if label.startswith("LEFT") else (x0 > div)
        covered[label.split()[0]] += y1 - y0
    assert covered == {"LEFT": h, "RIGHT": h}
    # the bound grows with the images sent, so the budget cap still holds
    assert judge_api.worst_case_usd("claude-opus-5-5", "", 8000, 5) > \
        judge_api.worst_case_usd("claude-opus-5-5", "", 8000, 1)
    # a pair that already fits is sent exactly as without --tiles
    Image.new("RGB", (800, 600), "white").save(tmp_path / "small.png")
    content, info = judge_api.user_content(str(tmp_path / "small.png"), tiles=True)
    assert info["images"] == 1 and content[-1]["text"] == judge_api.ASK
