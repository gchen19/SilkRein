"""SR-2559 — the PCB panel stack is laid out so a 4-layer pair reaches the judge legibly.

What is asserted: the registered stimulus kinds differ only on a board that has inner layers
(a 2-layer stack is the same image under every kind); a half-scale panel is half the pixels,
says so in its label and in the per-pair message; stacks of two kinds never compose or judge
together; `restack` re-composes one render under another kind; and the size judge_api.py sends
is the size the API's documented resize rule would have produced, so nothing is resized twice.
Synthetic PNGs only (no KiCad, no API).
"""

import importlib.util
import json
import math
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageChops

REPO = Path(__file__).resolve().parents[2]
HARNESS = REPO / "experiments" / "authoring_ab_1792" / "harness"
PLANTED = REPO / "experiments" / "judge_planted_defects_2542"


def load_module(name, where=HARNESS):
    spec = importlib.util.spec_from_file_location(name + "_2559", where / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


stim, compose_pairs, judge_api = (
    load_module(n) for n in ("pcb_stimulus", "compose_pairs", "judge_api")
)
COPPER = {
    2: ["F.Cu", "B.Cu"],
    4: ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"],
    5: ["F.Cu", "In1.Cu", "In2.Cu", "In3.Cu", "B.Cu"],
}
SIZE = (1454, 1130)  # daq_node's panel at 400 dpi
KINDS = sorted(stim.LAYOUTS)


def stack(monkeypatch, kind, n_layers, size=SIZE):
    monkeypatch.setattr(stim, "STIMULUS_KIND", kind)
    panels = [(n, Image.new("RGB", size, "red")) for n in [stim.FRONT, *COPPER[n_layers]]]
    return stim.stack_image(panels, 8)


def test_the_production_kind_is_registered_and_the_env_var_selects_one(monkeypatch):
    assert stim.DEFAULT_KIND in stim.LAYOUTS
    monkeypatch.setenv("SILKROUTE_PCB_STIMULUS_KIND", "pcb_stack_v2b")
    assert load_module("pcb_stimulus").STIMULUS_KIND == "pcb_stack_v2b"
    monkeypatch.setenv("SILKROUTE_PCB_STIMULUS_KIND", "pcb_stack_v9")
    with pytest.raises(SystemExit, match="unknown stimulus kind"):
        load_module("pcb_stimulus")


def test_a_two_layer_stack_is_the_same_image_under_every_kind(monkeypatch):
    ims = [stack(monkeypatch, k, 2) for k in KINDS]
    for (im, meta), kind in zip(ims, KINDS, strict=True):
        assert meta == {"kind": kind, "panels": [stim.FRONT, "F.Cu", "B.Cu"], "back_footprints": 8}
        assert im.size == ims[0][0].size
        assert ImageChops.difference(im, ims[0][0]).getbbox() is None


@pytest.mark.parametrize(
    "kind,half,rows",
    [
        ("pcb_stack_v1", [], [[stim.FRONT], ["F.Cu"], ["In1.Cu"], ["In2.Cu"], ["B.Cu"]]),
        (
            "pcb_stack_v2a",
            ["In1.Cu", "In2.Cu"],
            [[stim.FRONT], ["F.Cu"], ["In1.Cu", "In2.Cu"], ["B.Cu"]],
        ),
        ("pcb_stack_v2b", COPPER[4], [[stim.FRONT], ["F.Cu", "In1.Cu"], ["In2.Cu", "B.Cu"]]),
    ],
)
def test_four_layer_layouts(monkeypatch, kind, half, rows):
    im, meta = stack(monkeypatch, kind, 4)
    assert meta.get("half_scale", []) == half
    assert meta["panels"] == [
        stim.FRONT,
        *COPPER[4],
    ]  # the panel list is the board's, whatever the layout
    got = stim.stack_rows(meta["panels"], kind)
    assert [[n for n, _ in row] for row in got] == rows
    assert all(k == (stim.HALF if n in half else 1.0) for row in got for n, k in row)
    # red pixels = panel area: a half-scale panel is a quarter of the pixels
    red = int((np.asarray(im) == (255, 0, 0)).all(axis=2).sum())
    full = SIZE[0] * SIZE[1]
    assert red == pytest.approx((5 - len(half)) * full + len(half) * full / 4, rel=0.002)
    # the area the pair is billed for shrinks with it
    v1, _ = stack(monkeypatch, "pcb_stack_v1", 4)
    assert (im.width * im.height < 0.75 * v1.width * v1.height) == bool(half)


def test_an_odd_inner_layer_takes_a_row_of_its_own(monkeypatch):
    _, meta = stack(monkeypatch, "pcb_stack_v2a", 5)
    rows = [[n for n, _ in row] for row in stim.stack_rows(meta["panels"], "pcb_stack_v2a")]
    assert rows == [[stim.FRONT], ["F.Cu"], ["In1.Cu", "In2.Cu"], ["In3.Cu"], ["B.Cu"]]


def test_a_half_scale_panel_says_so_in_its_label_and_in_the_pair_message():
    assert stim.panel_label("In1.Cu", scale=0.5) == "In1.Cu: inner copper layer 1, half scale"
    assert stim.panel_label("In1.Cu") == "In1.Cu: inner copper layer 1"
    b = stim.panel_label("B.Cu", 8, 0.5)
    assert "not mirrored" in b and "8 back-side parts" in b and b.endswith("half scale")
    four, two = [stim.FRONT, *COPPER[4]], [stim.FRONT, *COPPER[2]]
    note = stim.pair_note({"kind": "pcb_stack_v2a", "LEFT": four, "RIGHT": two})
    assert note == (
        "Panels, top to bottom — LEFT: FRONT VIEW, F.Cu, In1.Cu and In2.Cu (half scale, side by "
        "side), B.Cu. RIGHT: FRONT VIEW, F.Cu, B.Cu."
    )
    note = stim.pair_note({"kind": "pcb_stack_v2b", "LEFT": four, "RIGHT": two})
    assert "F.Cu and In1.Cu (half scale, side by side), In2.Cu and B.Cu (half scale" in note
    # v1 is the SR-2560 sentence, byte for byte
    assert stim.pair_note({"kind": "pcb_stack_v1", "LEFT": four, "RIGHT": two}) == (
        "Panels, top to bottom — LEFT: FRONT VIEW, F.Cu, In1.Cu, In2.Cu, B.Cu. "
        "RIGHT: FRONT VIEW, F.Cu, B.Cu."
    )


def test_stacks_of_two_kinds_are_never_composed_together(monkeypatch, tmp_path):
    for arm, kind in (("base", "pcb_stack_v1"), ("head", "pcb_stack_v2a")):
        (tmp_path / arm).mkdir()
        im, meta = stack(monkeypatch, kind, 4, size=(300, 200))
        stim.save_png(im, tmp_path / arm / "daq_node.png", meta)
    monkeypatch.setattr(compose_pairs.pcb_stimulus, "STIMULUS_KIND", "pcb_stack_v2a")
    argv = [str(tmp_path / "pairs"), "--modality", "pcb", "--controls", "0"]
    with pytest.raises(SystemExit, match=r"REFUSED.*base.daq_node\.png is not a pcb_stack_v2a"):
        compose_pairs.main([*argv, f"base={tmp_path / 'base'}", f"head={tmp_path / 'head'}"])


def test_restack_recomposes_one_render_under_another_kind(monkeypatch, tmp_path):
    for n in [stim.FRONT, *COPPER[4]]:
        name = "pcb.png" if n == stim.FRONT else f"pcb_{n.replace('.', '_')}.png"
        Image.new("RGB", (300, 200), "red").save(tmp_path / name)
    im, meta = stack(monkeypatch, "pcb_stack_v1", 4, size=(300, 200))
    stim.save_png(im, tmp_path / "pcb_stack.png", meta)
    (tmp_path / "pcb_stimulus.json").write_text(
        json.dumps({"pcb_stimulus": {**meta, "px": list(im.size), "dpi": 400}, "refuse": None})
    )
    monkeypatch.setattr(stim, "STIMULUS_KIND", "pcb_stack_v2a")
    out = stim.restack(str(tmp_path))
    want, want_meta = stack(monkeypatch, "pcb_stack_v2a", 4, size=(300, 200))
    assert out == {**want_meta, "px": list(want.size), "dpi": 400}
    assert stim.require_stack(tmp_path / "pcb_stack.png") == want_meta
    with Image.open(tmp_path / "pcb_stack.png") as got:
        assert ImageChops.difference(got.convert("RGB"), want).getbbox() is None
    rec = json.loads((tmp_path / "pcb_stimulus.json").read_text())
    assert rec["pcb_stimulus"]["kind"] == "pcb_stack_v2a" and rec["refuse"] is None


# ---------------- the vision limit ----------------
def patches(w, h):
    return math.ceil(w / 28) * math.ceil(h / 28)


@pytest.mark.parametrize(
    "size,want",
    [
        ((1075, 1520), (1075, 1520)),  # fits the high-resolution tier: not resized
        ((3840, 2160), (2576, 1449)),  # the docs' 4K row
        ((2968, 6142), (1245, 2576)),  # a v1 4-layer pair: edge-limited
        ((2534, 2004), (2160, 1708)),  # a 2-layer pair: token-limited
    ],
)
def test_resized_size_is_the_documented_rule(size, want):
    got = judge_api.resized_size(*size)
    assert got == want
    assert max(got) <= judge_api.MAX_EDGE_PX and patches(*got) <= judge_api.MAX_IMAGE_TOKENS
    # the docs' standard-tier examples, through the same function
    assert judge_api.resized_size(1075, 1520, 1568, 1568) == (924, 1307)
    assert judge_api.resized_size(1920, 1080, 1568, 1568) == (1456, 819)


def test_the_size_sent_is_not_resized_again_by_the_api():
    # 2576 px / 3.75 MP sent this pair at 2177 x 1722 = 4836 patches: over the budget, resized twice
    assert patches(2177, 1722) > judge_api.MAX_IMAGE_TOKENS
    _, sent, disk = judge_api.encode_image(Image.new("RGB", (2534, 2004), "white"))
    assert disk == [2534, 2004] and sent == [2160, 1708]
    assert judge_api.resized_size(*sent) == tuple(sent)


def test_planted_scale_reports_what_is_sent():
    sys.path.insert(0, str(PLANTED))
    planted = load_module("planted", PLANTED)
    assert planted.sent_size(2978, 4359)[:2] == (1588, 2324)
    w, h, k = planted.sent_size(1000, 800)
    assert (w, h, k) == (1000, 800, 1.0)
