"""SR-2540 / SR-2541 / SR-2544 — the PCB judge stimulus is one labelled panel stack per board.

What is asserted: the stack has the front view plus one panel per copper layer whatever the layer
count; a side image that is not such a stack is refused by compose_pairs.py and by judge_api.py; the
request names each side's panels and the run log records the stimulus kind beside the prompt hash;
the committed prompts describe the stack; and the front view does not draw back-side footprints.
The composer tests use synthetic PNGs (no KiCad, no API); the render tests need kicad-cli and
pdftoppm.
"""

import importlib.util
import itertools
import json
import shutil
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from PIL import Image

from kicad_mcp import rendering

EXP = Path(__file__).resolve().parents[2] / "experiments" / "authoring_ab_1792"
HARNESS = EXP / "harness"


def load_module(name):
    spec = importlib.util.spec_from_file_location(name + "_2541", HARNESS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


stim, compose, compose_pairs, judge_api = (
    load_module(n) for n in ("pcb_stimulus", "compose", "compose_pairs", "judge_api")
)
COPPER = {
    2: ["F.Cu", "B.Cu"],
    4: ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"],
    6: ["F.Cu", "In1.Cu", "In2.Cu", "In3.Cu", "In4.Cu", "B.Cu"],
}


def stack(n_layers, colour="red", size=(300, 200), back=0):
    panels = [(stim.FRONT, Image.new("RGB", size, colour))]
    panels += [(name, Image.new("RGB", size, colour)) for name in COPPER[n_layers]]
    return stim.stack_image(panels, back)


# ---------------- the composer ----------------
@pytest.mark.parametrize("n_layers", [2, 4, 6])
def test_stack_has_the_front_view_plus_one_panel_per_copper_layer(n_layers):
    im, meta = stack(n_layers)
    assert meta == {
        "kind": "pcb_stack_v1",
        "panels": [stim.FRONT, *COPPER[n_layers]],
        "back_footprints": 0,
    }
    n = n_layers + 1
    # n drawings of 200 px, each under its label band, n - 1 gaps
    labels = im.height - n * 200 - (n - 1) * stim.GAP
    assert im.width == 300 and labels >= n * 14
    # every panel is in the image: n red blocks down the left edge
    col = [im.getpixel((5, y)) == (255, 0, 0) for y in range(im.height)]
    assert sum(col) == n * 200
    assert sum(1 for a, b in itertools.pairwise(col) if b and not a) == n


def test_panel_labels_name_the_layer_and_the_bottom_view():
    assert stim.panel_label(stim.FRONT).startswith("FRONT VIEW")
    assert stim.panel_label("In2.Cu") == "In2.Cu: inner copper layer 2"
    assert "not mirrored" in stim.panel_label("B.Cu")
    assert "8 back-side parts drawn here" in stim.panel_label("B.Cu", 8)
    assert "back-side" not in stim.panel_label("B.Cu", 0)


@pytest.mark.parametrize(
    "names",
    [
        ["F.Cu", "B.Cu"],  # no front view
        [stim.FRONT, "B.Cu", "F.Cu"],  # not stackup order
        [stim.FRONT, "F.Cu", "In1.Cu"],  # bottom copper missing
        [stim.FRONT, "F.Cu", "F.SilkS", "B.Cu"],  # not a copper layer
    ],
)
def test_stack_refuses_anything_that_is_not_front_view_then_the_copper_layers(names):
    with pytest.raises(SystemExit, match="not a panel stack"):
        stim.stack_image([(n, Image.new("RGB", (50, 50))) for n in names])


def test_the_stack_png_says_what_it_is_and_a_bare_composite_does_not(tmp_path):
    im, meta = stack(4, back=8)
    stim.save_png(im, tmp_path / "pcb_stack.png", meta)
    assert stim.require_stack(tmp_path / "pcb_stack.png") == meta
    # rounds 5-7 sent this: the composite alone
    Image.new("RGB", (300, 200), "red").save(tmp_path / "pcb.png")
    assert stim.read_meta(tmp_path / "pcb.png") is None
    with pytest.raises(SystemExit, match=r"REFUSED.*not a pcb_stack_v1 panel stack"):
        stim.require_stack(tmp_path / "pcb.png")


def test_compose_pcb_stack_reads_the_evaluated_stack_and_pcb_panel_is_unchanged(tmp_path):
    ev = tmp_path / "_eval"
    ev.mkdir()
    for sfx in ("", "_F_Cu", "_B_Cu"):
        Image.new("RGB", (300, 200), "red").save(ev / f"pcb{sfx}.png")
    # the rounds 1-4 entry point still builds its three unlabelled panels
    assert compose.pcb_panel(str(tmp_path)).size == (300, 3 * 200 + 2 * 30)
    with pytest.raises(SystemExit, match=r"REFUSED.*pcb_stack\.png is missing"):
        compose.pcb_stack(str(tmp_path))
    im, meta = stack(2)
    stim.save_png(im, ev / "pcb_stack.png", meta)
    assert compose.pcb_stack(str(tmp_path)).size == im.size


@pytest.fixture
def arms(tmp_path):
    """base: a 2-layer board per fixture; head: the same circuit on 4 layers."""
    for arm, colour, n_layers in (("base", "red", 2), ("head", "blue", 4)):
        d = tmp_path / arm
        d.mkdir()
        for fx in ("daq_node", "afe4ch"):
            im, meta = stack(n_layers, colour)
            stim.save_png(im, d / f"{fx}.png", meta)
    return tmp_path


def compose_pcb(arms, *extra, controls="2"):
    out = arms / "pairs"
    argv = [str(out), "--modality", "pcb", "--controls", controls, "--seed", "7", *extra]
    compose_pairs.main([*argv, f"base={arms / 'base'}", f"head={arms / 'head'}"])
    return out, json.loads((out / "key.json").read_text())


def test_compose_pairs_records_each_sides_panels_in_the_pair_png(arms):
    out, key = compose_pcb(arms)
    panels = {"base": [stim.FRONT, *COPPER[2]], "head": [stim.FRONT, *COPPER[4]]}
    assert len(key) == 4
    for pid, k in key.items():
        meta = stim.require_pair(out / "batch1" / f"{pid}.png")
        assert (meta["LEFT"], meta["RIGHT"]) == (panels[k["left"]], panels[k["right"]])
        mirrored = stim.require_pair(out / "batch1" / f"{pid}_m.png")
        assert (mirrored["LEFT"], mirrored["RIGHT"]) == (meta["RIGHT"], meta["LEFT"])


def test_compose_pairs_refuses_a_pcb_side_that_is_not_the_stack(arms):
    # one arm delivers the bare composite, as the round 5-7 pipelines did
    Image.new("RGB", (300, 200), "red").save(arms / "base" / "daq_node.png")
    with pytest.raises(SystemExit, match=r"REFUSED.*daq_node\.png is not a pcb_stack_v1"):
        compose_pcb(arms)
    # the same PNGs are fine as schematic sheets: the check is the PCB prompt's
    compose_pairs.main(
        [
            str(arms / "sch"),
            "--modality",
            "schematic",
            f"base={arms / 'base'}",
            f"head={arms / 'head'}",
        ]
    )
    assert (arms / "sch" / "key.json").exists()


def test_controls_are_capped_at_the_fixture_count_unless_both_arms_are_asked_for(arms):
    _, key = compose_pcb(arms, controls="4")
    assert sum(k["control"] for k in key.values()) == 2
    _, key = compose_pcb(arms, "--controls-both-arms", controls="4")
    controls = [(k["fixture"], k["left"]) for k in key.values() if k["control"]]
    assert len(controls) == 4 and len(set(controls)) == 4
    assert all(k["left"] == k["right"] for k in key.values() if k["control"])


# ---------------- the judge runner ----------------
class StubClient:
    def __init__(self):
        self.submitted = []
        self.messages = NS(
            batches=NS(create=self._create, retrieve=self._retrieve, results=self._results)
        )

    def _create(self, requests):
        self.submitted.append(requests)
        return NS(id="batch_1")

    def _retrieve(self, bid):
        return NS(processing_status="ended", request_counts=NS(processing=0))

    def _results(self, bid):
        text = json.dumps({"verdict": "TIE", "reason": "same"})
        msg = NS(
            stop_reason="end_turn",
            usage=NS(input_tokens=1000, output_tokens=200),
            content=[NS(type="text", text=text)],
        )
        return [
            NS(custom_id=r["custom_id"], result=NS(type="succeeded", message=msg))
            for r in self.submitted[0]
        ]


JUDGES = "j1=claude-opus-5-5,j2_mirrored=claude-sonnet-5-5"


def test_the_request_names_each_sides_panels_and_the_run_records_the_stimulus_kind(arms):
    out, key = compose_pcb(arms, controls="0")
    client = StubClient()
    argv = [str(out / "batch1"), "--judges", JUDGES, "--max-usd", "5", "--poll-s", "0"]
    assert judge_api.main(argv, client=client) == 0
    by_id = {r["custom_id"]: r["params"] for r in client.submitted[0]}
    pid, k = min(key.items())
    names = {"base": "FRONT VIEW, F.Cu, B.Cu", "head": "FRONT VIEW, F.Cu, In1.Cu, In2.Cu, B.Cu"}
    as_built = f"Panels, top to bottom — LEFT: {names[k['left']]}. RIGHT: {names[k['right']]}."
    mirrored = f"Panels, top to bottom — LEFT: {names[k['right']]}. RIGHT: {names[k['left']]}."
    content = by_id[f"j1__{pid}"]["messages"][0]["content"]
    assert [c["type"] for c in content] == ["image", "text", "text"]
    assert content[1]["text"] == as_built and content[2]["text"] == judge_api.ASK
    # the mirrored judge is told the panels of the sides as IT sees them
    assert by_id[f"j2_mirrored__{pid}"]["messages"][0]["content"][1]["text"] == mirrored
    log = json.loads((out / "batch1" / "judges" / "api_run.json").read_text())
    (run,) = log["runs"]
    assert run["stimulus_kind"] == {"pcb": "pcb_stack_v1"}
    assert set(run["system_sha256"]) == {"pcb"}
    assert log["ballots"][0]["panels"]["LEFT"][0] == "FRONT VIEW"


def test_judge_api_refuses_a_pcb_pair_that_is_not_a_pair_of_stacks(arms, capsys):
    out, key = compose_pcb(arms, controls="0")
    pid = min(key)
    # strip the stimulus record: what a pair composed from _eval/pcb.png looks like to the runner
    Image.open(out / "batch1" / f"{pid}.png").convert("RGB").save(out / "batch1" / f"{pid}.png")
    client = StubClient()
    argv = [str(out / "batch1"), "--judges", JUDGES, "--max-usd", "5", "--poll-s", "0"]
    assert judge_api.main(argv, client=client) == 2
    assert not client.submitted
    assert "REFUSED" in capsys.readouterr().out


def test_the_committed_pcb_prompts_describe_the_stack_and_the_old_wording_does_not():
    for name in ("judge_pcb.md", "judge_pcb_absolute.md"):
        text = (EXP / "prompts" / name).read_text()
        stim.check_prompt(text, name)
        assert "both sides" in text  # parts on both faces are said to be normal (SR-2544)
    old = (
        "Each side is a vertical stack: all layers, then top copper (F.Cu), "
        "then bottom copper (B.Cu)."
    )
    with pytest.raises(SystemExit, match=r"REFUSED.*does not describe the pcb_stack_v1"):
        stim.check_prompt(old)


def test_judge_api_refuses_when_the_prompt_stops_describing_the_stack(arms, monkeypatch, capsys):
    out, _ = compose_pcb(arms, controls="0")
    monkeypatch.setattr(judge_api, "system_prompt", lambda modality: "Each side is one composite.")
    argv = [str(out / "batch1"), "--judges", JUDGES, "--max-usd", "5", "--dry-run"]
    assert judge_api.main(argv) == 2
    assert "does not describe the pcb_stack_v1 stimulus" in capsys.readouterr().out


# ---------------- the render (SR-2544) ----------------
BOARD = """(kicad_pcb (version 20241229)
 (layers (0 "F.Cu" signal) (2 "B.Cu" signal))
 (footprint "Package:QFN" (layer "F.Cu") (uuid "a") (at 20 20 90)
  (property "Reference" "U1" (at 0 -4) (layer "F.SilkS"))
  (fp_rect (start -3 -2) (end 3 2) (layer "F.CrtYd"))
  (pad "1" smd rect (at -2 0) (size 0.5 0.5) (layers "F.Cu")))
 (footprint "C:0402" (layer "B.Cu") (uuid "b") (at 20 22)
  (property "Reference" "C1" (at 0 1) (layer "B.SilkS"))
  (fp_rect (start -1 -0.5) (end 1 0.5) (layer "B.CrtYd"))
  (pad "1" smd rect (at -0.5 0) (size 0.5 0.5) (layers "B.Cu")))
 (footprint "C:0402" (layer "B.Cu") (uuid "c") (at 40 40)
  (property "Reference" "C2 (far)" (at 0 1) (layer "B.SilkS"))
  (pad "1" smd rect (at -0.5 0) (size 0.5 0.5) (layers "B.Cu")))
 (footprint "C:0402" (layer "F.Cu") (uuid "d") (at 20 30)
  (property "Reference" "C3" (at 0 1) (layer "F.SilkS"))
  (fp_rect (start -1 -0.5) (end 1 0.5) (layer "F.CrtYd")))
 (segment (start 0 0) (end 1 0) (width 0.2) (layer "B.Cu") (net 1))
)
"""


def test_back_side_footprints_are_counted_and_only_they_are_stripped():
    so = rendering._front_back_overlaps(BOARD)
    # U1 is rotated 90: its 6 x 4 courtyard covers y 17..23, so the cap at y 22 is under it
    assert so == {"back_footprints": 2, "front_back_overlaps": 1, "pairs": [["U1", "C1"]]}
    front = rendering._strip_pcb_items(BOARD, back_footprints=True)
    assert '"C1"' not in front and "C2 (far)" not in front
    assert '"U1"' in front and '"C3"' in front
    assert '(segment (start 0 0) (end 1 0) (width 0.2) (layer "B.Cu")' in front  # copper stays
    assert rendering._strip_pcb_items(BOARD) == BOARD


needs_kicad = pytest.mark.skipif(
    shutil.which("pdftoppm") is None or shutil.which("kicad-cli") is None,
    reason="kicad-cli / pdftoppm not on PATH",
)
# Round 6's Fable daq_node arm: 4 copper layers, 8 decoupling caps on B.Cu under the QFN — the
# board the round-6 judges called "parts piled onto the MCU footprint ... could not be built".
R6_DAQ = EXP / "runs_r6" / "daq_node" / "E_fable" / "daq_node.kicad_pcb"


@needs_kicad
def test_front_view_leaves_out_the_back_side_parts_and_the_stack_shows_every_layer(tmp_path):
    shutil.copy(R6_DAQ, tmp_path / "daq_node.kicad_pcb")
    pcb = tmp_path / "daq_node.kicad_pcb"
    both = rendering.render_pcb(pcb, tmp_path / "both.png", dpi=150, crop=True, side_check=True)
    if not both["ok"]:
        pytest.skip(f"kicad-cli unavailable: {both.get('reason')}")
    # the historical composite draws the 8 back-side caps on the QFN
    so = both["side_overlap"]
    assert so["back_footprints"] == 8 and so["front_back_overlaps"] == 8
    assert all(front == "U1" for front, _ in so["pairs"])
    assert so["back_px"] > 500, so

    ev = tmp_path / "_eval"
    ev.mkdir()
    out = stim.render(str(pcb), str(ev), dpi=150)
    assert out["refuse"] is None
    assert out["pcb_side_overlap"]["back_px"] == 0
    assert out["pcb_side_overlap"]["front_back_overlaps"] == 8  # still reported
    assert out["pcb_stimulus"]["panels"] == [stim.FRONT, "F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
    assert out["pcb_stimulus"]["back_footprints"] == 8
    assert stim.require_stack(ev / "pcb_stack.png")["panels"] == out["pcb_stimulus"]["panels"]

    # the front view is the plot of the board with its back-side footprints deleted
    bare = tmp_path / "bare" / "daq_node.kicad_pcb"
    bare.parent.mkdir()
    bare.write_text(rendering._strip_pcb_items(pcb.read_text(), back_footprints=True))
    ref = rendering.render_pcb(bare, tmp_path / "bare.png", dpi=150, crop=True, pour_alpha=0.35)
    with Image.open(ev / "pcb.png") as a, Image.open(ref["png_path"]) as b:
        assert a.size == b.size
        assert rendering._changed_px(a.convert("RGB"), b.convert("RGB")) == 0
    # ... and the back-side parts are on the B.Cu panel instead
    plain = rendering.render_pcb(
        pcb, tmp_path / "plain.png", dpi=150, crop=True, per_layer=True, pour_alpha=0.35
    )
    with Image.open(ev / "pcb_B_Cu.png") as a, Image.open(plain["layers"]["B.Cu"]) as b:
        assert a.size == b.size
        assert rendering._changed_px(a.convert("RGB"), b.convert("RGB")) > 100
    with Image.open(ev / "pcb_F_Cu.png") as a, Image.open(plain["layers"]["F.Cu"]) as b:
        assert rendering._changed_px(a.convert("RGB"), b.convert("RGB")) == 0


# ---------------- old stimulus vs new: which verdicts moved ----------------
def write_set(root, key, votes):
    """A pair set with a std run and a mirrored run that agree (ballots in the original frame)."""
    flip = {"LEFT": "RIGHT", "RIGHT": "LEFT", "TIE": "TIE"}
    (root / "pairs").mkdir(parents=True)
    (root / "pairs" / "key.json").write_text(json.dumps(key))
    for run, mirror in (("std", False), ("mir", True)):
        d = root / run / "batch1"
        d.mkdir(parents=True)
        for j in ("j1", "j2", "j3"):
            name = j + ("_mirrored" if mirror else "")
            seen = {p: flip[v] if mirror else v for p, v in votes.items()}
            (d / f"{name}.json").write_text(json.dumps(seen))
    return f"{root / 'pairs'}:{root / 'std'}+{root / 'mir'}"


def test_compare_stimulus_matches_pairs_across_differently_cut_sets(tmp_path, capsys):
    compare = load_module("compare_stimulus")

    def k(fixture, left, right):
        return {"fixture": fixture, "left": left, "right": right, "control": left == right}

    old = write_set(
        tmp_path / "old",
        {
            "p1": k("daq_node__fable", "A", "E7"),
            "p2": k("afe4ch__fable", "E7", "A"),
            "p3": k("afe4ch__fable", "A", "A"),
        },
        {"p1": "LEFT", "p2": "LEFT", "p3": "TIE"},
    )
    # the new set spells the same arms differently and has the sides the other way round
    new = write_set(
        tmp_path / "new",
        {
            "q1": k("daq_node__A_fable", "E7_fable", "ref"),
            "q2": k("afe4ch__A_fable", "ref", "E7_fable"),
            "q3": k("afe4ch__A_fable", "ref", "ref"),
        },
        {"q1": "LEFT", "q2": "RIGHT", "q3": "LEFT"},
    )
    assert compare.main(["--old", f"{old}:arm_tag", "--new", f"{new}:ref_tag"]) == 1
    text = capsys.readouterr().out
    # daq_node: A under the old stimulus, E7 under the new; afe4ch: E7 both times
    assert "| daq_node | A_fable vs E7_fable | A_fable [" in text and "| opposite |" in text
    assert "2 pairs judged under both stimuli: 1 same, 1 moved" in text
    assert "(0 to TIE, 0 from TIE, 1 opposite)" in text
    assert "old controls (1): panel false preferences 0" in text
    assert "new controls (1): panel false preferences 1" in text  # hence exit 1
