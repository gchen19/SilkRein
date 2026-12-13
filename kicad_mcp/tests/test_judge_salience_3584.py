"""SR-3584 — the salience floor on judge pairs: a change no reader sees at whole-sheet scale is a TIE,
reported without buying a ballot.

No KiCad, no API: the drawings are synthetic (boxes, wires and text drawn with PIL). The two
tests at the end read the SR-3432 / SR-3281 human-ballot images from ~/silkroute-eval-data and skip
without them.
"""

import importlib.util
import json
import sys
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont

HARNESS = Path(__file__).resolve().parents[2] / "experiments" / "authoring_ab_1792" / "harness"
sys.path.insert(0, str(HARNESS))  # compose_pairs / judge_report import their siblings by name


def load_module(name):
    spec = importlib.util.spec_from_file_location(name + "_3584", HARNESS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


salience, compose_pairs, judge_report, compose = (
    load_module(n) for n in ("salience", "compose_pairs", "judge_report", "compose")
)

FONT = ImageFont.load_default(size=22)


def sheet(label_dx=0, part_dx=0, extra=None, size=(1400, 900)):
    """A schematic-like drawing: three parts with pins, wires between them, a few labels. label_dx
    nudges one net label (the SR-3432 kind of change); part_dx moves a whole part and its wires."""
    im = Image.new("RGB", size, "white")
    d = ImageDraw.Draw(im)
    for i, (x0, y) in enumerate(((150, 200), (650, 300), (1050, 200))):
        x = x0 + (part_dx if i == 1 else 0)
        d.rectangle((x, y, x + 160, y + 240), outline=(132, 0, 0), width=3)
        for k in range(5):
            d.line((x - 40, y + 30 + 45 * k, x, y + 30 + 45 * k), fill=(132, 0, 0), width=2)
            d.text((x + 10, y + 20 + 45 * k), f"P{k}", fill=(0, 100, 100), font=FONT)
        d.text((x + 40, y - 34), f"U{i + 1}", fill=(0, 100, 100), font=FONT)
    d.line((310, 230, 610 + part_dx, 330), fill=(0, 132, 0), width=2)
    d.line((810 + part_dx, 330, 1010, 230), fill=(0, 132, 0), width=2)
    d.text((300 + label_dx, 600), "VCC_3V3", fill=(0, 0, 132), font=FONT)
    d.text((900, 650), "GND", fill=(0, 0, 132), font=FONT)
    if extra:
        extra(d)
    return im


def test_identical_images_score_zero():
    a = sheet()
    m = salience.measure(a, a.copy())
    assert m["score"] == 0 and m["changed_ink"] == 0 and m["regions"] == 0


def test_a_label_nudged_a_few_pixels_scores_near_zero_and_one_moved_further_stays_below_the_floor():
    a = sheet()
    assert (
        salience.measure(a, sheet(label_dx=2))["score"] < salience.FLOOR / 10
    )  # ~TOL: antialias edges only
    m = salience.measure(a, sheet(label_dx=25))  # the SR-3432 kind: one label moved
    assert 0 < m["score"] < salience.FLOOR
    assert salience.below_floor(m)


def test_a_moved_part_is_above_the_floor():
    m = salience.measure(sheet(), sheet(part_dx=120))
    assert m["score"] >= salience.FLOOR and not salience.below_floor(m)


def test_registration_absorbs_the_crop_rescale_render_sheets_makes():
    """render_sheets crops to the ink and picks a dpi from it: one mark past the old edge
    rescales and shifts the whole drawing. Registered, only the new mark counts."""
    a = sheet()
    b = sheet(extra=lambda d: d.rectangle((1380, 880, 1395, 895), fill="black"))
    b = b.resize((1200, 771), Image.Resampling.LANCZOS)  # a different dpi, as render_sheets picks
    m = salience.measure(a, b)
    assert m["registration"]["scale"] != 1.0
    assert m["score"] < salience.FLOOR, m


def test_split_pair_returns_the_composed_sides():
    left, right = sheet(), sheet(part_dx=120)
    pair = compose.pair_image(left, right, False)
    L, R = salience.split_pair(pair)
    assert salience.measure(L, left)["score"] == 0
    assert salience.measure(R, right)["score"] == 0


@pytest.fixture
def arms(tmp_path):
    """Two arms: `nudge` differs from base by a label nudge only, `moved` by a moved part."""
    for arm in ("base", "head"):
        (tmp_path / arm).mkdir()
    sheet().save(tmp_path / "base" / "nudge.png")
    sheet(label_dx=25).save(tmp_path / "head" / "nudge.png")
    sheet().save(tmp_path / "base" / "moved.png")
    sheet(part_dx=120).save(tmp_path / "head" / "moved.png")
    return tmp_path


def compose_args(arms, *extra):
    return [
        str(arms / "pairs"),
        "--modality",
        "schematic",
        "--controls",
        "1",
        "--seed",
        "3",
        f"base={arms / 'base'}",
        f"head={arms / 'head'}",
        *extra,
    ]


def test_compose_keeps_a_below_floor_pair_out_of_the_batches_and_the_report_scores_it_tie(
    arms, capsys
):
    compose_pairs.main(compose_args(arms, "--salience-floor"))
    out = arms / "pairs"
    key = json.loads((out / "key.json").read_text())
    below = {p: k for p, k in key.items() if k.get("below_salience")}
    assert [k["fixture"] for k in below.values()] == ["nudge"]
    pid = next(iter(below))
    judged = {p for b in out.glob("batch*") for p in json.loads((b / "manifest.json").read_text())}
    assert pid not in judged and not list(out.glob(f"batch*/{pid}.png"))
    assert (out / "below_salience" / f"{pid}.png").exists()  # kept for the eyeball
    assert {key[p]["fixture"] for p in judged if not key[p]["control"]} == {"moved"}
    assert all(
        key[p]["salience"]["score"] >= salience.FLOOR for p in judged if not key[p]["control"]
    )

    # ballots for the judged pairs only: the moved pair to head, the control TIE
    for b in out.glob("batch*"):
        ballots = {}
        for p in json.loads((b / "manifest.json").read_text()):
            k = key[p]
            ballots[p] = "TIE" if k["control"] else ("LEFT" if k["left"] == "head" else "RIGHT")
        (b / "j1.json").write_text(json.dumps(ballots))
    capsys.readouterr()
    assert judge_report.main([str(out), "--runs", str(out), "--head", "head"]) == 0
    text = capsys.readouterr().out
    assert "head wins 1, ties 1, base wins 0" in text
    assert "below salience" in text and "nudge" in text


def test_the_floor_is_off_by_default(arms):
    """SR-3598: 33 of 39 single-defect pairs a human saw scored below the floor, so it is opt-in."""
    compose_pairs.main(compose_args(arms))
    key = json.loads((arms / "pairs" / "key.json").read_text())
    manifest = json.loads((arms / "pairs" / "batch1" / "manifest.json").read_text())
    assert set(manifest) == set(key) and not any(k.get("below_salience") for k in key.values())


def test_no_salience_floor_judges_every_pair(arms):
    compose_pairs.main(compose_args(arms, "--no-salience-floor"))
    key = json.loads((arms / "pairs" / "key.json").read_text())
    manifest = json.loads((arms / "pairs" / "batch1" / "manifest.json").read_text())
    assert set(manifest) == set(key) and not any(k.get("below_salience") for k in key.values())


def test_every_pair_below_the_floor_buys_nothing(arms, capsys):
    (arms / "base" / "moved.png").unlink()
    (arms / "head" / "moved.png").unlink()
    compose_pairs.main(compose_args(arms, "--salience-floor"))
    out = arms / "pairs"
    assert not list(out.glob("batch*"))  # not even the controls: nothing to check
    assert judge_report.main([str(out), "--head", "head"]) == 0
    assert "head wins 0, ties 1, base wins 0" in capsys.readouterr().out


DATA = Path.home() / "silkroute-eval-data"
ANCHORS = Path(__file__).resolve().parents[2] / "experiments"


def ballot_pairs(anchor, store):
    doc = json.loads((ANCHORS / anchor / "pairs.json").read_text())
    for p in doc["pairs"]:
        if p["class"] == "judged":
            yield p["id"], *(DATA / store / p["sides"][s]["png"] for s in ("base", "head"))


@pytest.mark.skipif(
    not (DATA / "sch_anchor2_3432/sources").is_dir(), reason="no SR-3432 ballot images"
)
def test_every_3432_pair_is_below_the_floor():
    """SR-3432: a human called all 36 label-nudge pairs a TIE; the floor was calibrated on them."""
    scores = {
        pid: salience.measure(b, h)["score"]
        for pid, b, h in ballot_pairs("human_anchor_sch2_3432", "sch_anchor2_3432")
    }
    assert len(scores) == 36
    assert max(scores.values()) < salience.FLOOR, scores


@pytest.mark.skipif(
    not (DATA / "sch_anchor_3281/sources").is_dir(), reason="no SR-3281 ballot images"
)
def test_every_3281_pair_the_human_decided_is_above_the_floor():
    """SR-3281: the human picked a side on 35 of 36 crystal-wiring pairs (TIE on r4_nrf52810)."""
    scores = {
        pid: salience.measure(b, h)["score"]
        for pid, b, h in ballot_pairs("human_anchor_sch_3281", "sch_anchor_3281")
    }
    assert len(scores) == 36
    assert min(s for p, s in scores.items() if p != "r4_nrf52810") >= salience.FLOOR, scores
