"""SR-1553 — ``scripts/calibrate_scorer.py``: the scorer-vs-vision-judge calibration.

The instrument has four contracts a gate leans on, each pinned here without a
render or a VLM call:

* the census enumerates foreign ink pairs from the scorer's OWN pool and never
  pairs an object with its own pieces;
* each pair is joined to the verdict the scorer actually gave it, per lens;
* a re-run carries a judgment forward whenever the pair's geometry is unchanged, and
  flags the pairs whose scorer verdict moved (the rule-edit readout);
* the agreement number is band-based and ``--assert-agreement`` fails below it.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

# Named so `.github/ci_affected.py` selects this ratchet when the scorer, the pool
# it scores or the lens flag sets change — the script imports them lazily, which
# the needle grep cannot see.
import kicad_mcp.authoring.sch.boundary_score
import kicad_mcp.authoring.sch.obstacle_pool
import kicad_mcp.authoring.sch.obstacle_pool_parser
import kicad_mcp.schematic_inspect  # noqa: F401

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

import calibrate_scorer as C  # noqa: E402

HAND = HERE / "datasets" / "hand_authored_references"
LMR_REF = HAND / "lmr33630" / "good_placement.kicad_sch"


# --------------------------------------------------------------------------- census

def test_census_pairs_are_foreign_ink_and_sorted():
    pairs = C.census_pairs(LMR_REF)
    assert pairs, "a hand-drawn buck sheet with no ink overlap at all is implausible"
    ink = {k.value for k in C._ink_kinds()}
    areas = [p["area"] for p in pairs]
    assert areas == sorted(areas, reverse=True)
    for p in pairs:
        assert p["a"]["kind"] in ink and p["b"]["kind"] in ink
        assert C._parent(p["a"]["uuid"]) != C._parent(p["b"]["uuid"])
        assert p["area"] > 0.05
        # the overlap rectangle lies inside both bboxes
        x0, y0, x1, y1 = p["overlap"]
        for side in ("a", "b"):
            bx0, by0, bx1, by1 = p[side]["bbox"]
            assert bx0 - 1e-3 <= x0 < x1 <= bx1 + 1e-3
            assert by0 - 1e-3 <= y0 < y1 <= by1 + 1e-3


def test_parent_groups_pieces_of_one_object():
    assert C._parent("abc/prop/value") == C._parent("abc/0") == "abc"
    assert C._parent("abc:pin3") == "abc"
    assert C._parent("abc") != C._parent("abd/0")


def test_census_min_area_is_a_floor():
    loose = C.census_pairs(LMR_REF, min_area=0.0)
    tight = C.census_pairs(LMR_REF, min_area=1.0)
    assert len(tight) <= len(loose)
    assert all(p["area"] > 1.0 for p in tight)


# --------------------------------------------------------------------------- verdicts

def test_every_priced_pair_joins_to_a_scorer_violation():
    """The join is by item-uuid pair, so every non-``unpriced`` verdict names a
    violation the scorer really emitted for exactly those two obstacles."""
    spec = json.loads((HAND / "lmr33630" / "spec.json").read_text())
    verdicts = C.lens_verdicts(LMR_REF, spec, ["production"])
    idx = verdicts["production"]["index"]
    for p in C.census_pairs(LMR_REF):
        v = C.verdict_for(p, idx)
        if v["tier"] == "unpriced":
            assert frozenset((p["a"]["uuid"], p["b"]["uuid"])) not in idx
        else:
            assert v["tier"] in C.TIERS and v["kind"]


def test_selector_lens_is_the_blind_frame():
    kw = C._lens_kwargs("selector")
    assert kw["detect_ink_overlaps"] is False and kw["detect_overlay_short"] is False
    assert kw["detect_text_eclipse"] is False        # SR-1559 flipped the production default
    assert "detect_ink_overlaps" not in C._lens_kwargs("production")


# --------------------------------------------------------------------------- keys

def _pair(bbox_a=(0, 0, 2, 1), bbox_b=(1, 0, 3, 1)):
    return {"a": {"uuid": "u1", "kind": "label", "name": "VOUT", "bbox": list(bbox_a)},
            "b": {"uuid": "u2", "kind": "body", "name": "Device:R", "bbox": list(bbox_b)},
            "overlap": [1, 0, 2, 1], "area": 1.0}


def test_row_key_moves_with_geometry_or_verdict_only():
    v = {"production": {"tier": "cosmetic", "kind": "sub_threshold_graze"}}
    g = C.geometry_key("fx", _pair())
    assert C.geometry_key("fx", _pair()) == g
    assert C.geometry_key("fx", _pair(bbox_b=(1.5, 0, 3, 1))) != g
    assert C.geometry_key("other", _pair()) != g
    k = C.row_key(g, v)
    assert C.row_key(g, json.loads(json.dumps(v))) == k
    moved = {"production": {"tier": "hard", "kind": "label_inside_body"}}
    assert C.row_key(g, moved) != k


def test_crop_window_is_centred_and_bounded():
    p = _pair()
    x0, y0, x1, y1 = C.crop_window(p)
    assert (x0 + x1) / 2 == pytest.approx(1.5) and (y0 + y1) / 2 == pytest.approx(0.5)
    assert x1 - x0 == pytest.approx(C.WINDOW_MM)
    long = dict(p, overlap=[0, 0, 80, 1])
    x0, _, x1, _ = C.crop_window(long)
    assert x1 - x0 == pytest.approx(C.MAX_WINDOW_MM)


def test_prev_carries_by_geometry_and_flags_moved_verdicts(tmp_path, capsys):
    """A judgment belongs to the crop, so it carries whenever the pair's geometry is
    unchanged; a pair whose scorer VERDICT moved is flagged (the rule-edit readout),
    and ``--rejudge-moved`` sends exactly those back to the judge."""
    out = tmp_path / "run"
    argv = ["sheet", "--out", str(out), "--no-corpus", "--fixtures", "lmr33630",
            "--no-render", "--lenses", "production"]
    assert C.main(argv) == 0
    rows = C._read_jsonl(out / "judgments.jsonl")
    assert len(rows) >= 3 and all(r["vlm"] is None for r in rows)
    for r in rows[:2]:
        r["vlm"] = {"readable": "yes", "tier": "none", "reason": "boxes only"}
    rows[1]["key"] = "verdict-was-different"        # as if a rule edit re-priced it
    rows[1]["scorer"] = {"production": {"tier": "hard", "kind": "label_inside_body"}}
    prev = tmp_path / "prev.jsonl"
    C._write_jsonl(prev, rows)

    def rerun(name, *extra):
        o = tmp_path / name
        assert C.main(["sheet", "--out", str(o), *argv[3:], "--prev", str(prev), *extra]) == 0
        return {r["geom"]: r for r in C._read_jsonl(o / "judgments.jsonl")}

    got = rerun("run2")
    assert sum(1 for r in got.values() if r.get("carried")) == 2
    assert got[rows[0]["geom"]].get("verdict_moved") is None
    moved = got[rows[1]["geom"]]
    assert moved["verdict_moved"] and moved["vlm"]["tier"] == "none"
    assert moved["prev_scorer"]["production"]["tier"] == "hard"
    assert all(r["vlm"] is None for g, r in got.items()
               if g not in (rows[0]["geom"], rows[1]["geom"]))

    got = rerun("run3", "--rejudge-moved")
    assert got[rows[0]["geom"]]["carried"] and not got[rows[1]["geom"]].get("carried")

    # report prints the before/after agreement on the moved pairs
    capsys.readouterr()
    assert C.main(["report", str(tmp_path / "run2" / "judgments.jsonl")]) == 0
    assert "verdict moved since --prev on 1 judged pairs" in capsys.readouterr().out


# --------------------------------------------------------------------------- report

def _row(fx, kinds, scorer_tier, vlm_tier, kind=None):
    return {"fixture": fx, "a": {"kind": kinds[0]}, "b": {"kind": kinds[1]},
            "scorer": {"production": {"tier": scorer_tier, "kind": kind}},
            "vlm": {"readable": "yes", "tier": vlm_tier, "reason": ""}}


def test_agreement_bands_and_directions():
    rows = [
        _row("f1", ("label", "label"), "hard", "hard", "label_over_label"),      # agree
        _row("f1", ("label", "power_symbol"), "unpriced", "hard"),               # UNDER
        _row("f2", ("body", "label"), "cosmetic", "hard", "structural_pin_label"),  # UNDER
        _row("f2", ("body", "label"), "hard", "none", "label_inside_body"),      # OVER
        _row("f3", ("label", "label"), "cosmetic", "none", "sub_threshold_graze"),  # agree
        _row("f3", ("label", "label"), "lethal", "hard", "net_merge"),           # agree (band)
    ]
    rows.append(dict(_row("f3", ("a", "b"), "soft", "soft"), vlm=None))         # unjudged
    ag = C.agreement(rows, "production")
    assert ag["judged"] == 6 and ag["unjudged"] == 1
    assert ag["band_agreement"] == pytest.approx(3 / 6)
    # exact: only hard/hard — cosmetic (a graze) is not "none" (no ink contact)
    assert ag["exact_agreement"] == pytest.approx(1 / 6)
    assert (ag["under_priced"], ag["over_priced"]) == (2, 1)
    assert ag["by_fixture"]["f2"] == 2
    top = ag["disagreements"].most_common()
    assert ("UNDER", "label x power_symbol", "unpriced", "ok", "fix") in dict(top)
    text = C.format_report(ag)
    assert "band agreement 0.500" in text and "UNDER" in text


def test_assert_agreement_exit_code(tmp_path):
    p = tmp_path / "s.jsonl"
    C._write_jsonl(p, [_row("f", ("label", "label"), "hard", "hard"),
                       _row("f", ("label", "label"), "cosmetic", "hard")])
    assert C.main(["report", str(p), "--assert-agreement", "0.5"]) == 0
    assert C.main(["report", str(p), "--assert-agreement", "0.51"]) == 1


def test_export_is_blind_and_ingest_validates(tmp_path):
    p = tmp_path / "judgments.jsonl"
    rows = [dict(_row("f", ("label", "body"), "hard", "none"), key=f"k{i}",
                 crop=str(tmp_path / f"c{i}.png"), vlm=None) for i in range(3)]
    for r in rows:
        r["a"]["name"], r["b"]["name"] = "VOUT", "Device:R"
        Path(r["crop"]).touch()
    missing = dict(rows[0], key="k9", twin="t9", crop=str(tmp_path / "gone.png"))
    rows.append(missing)                     # an unrendered sheet's row is never exported
    C._write_jsonl(p, rows)
    assert C.main(["judge", str(p), "--export", "--batch", "2"]) == 0
    batches = sorted((tmp_path / "batches").glob("batch_*.json"))
    assert len(batches) == 2
    assert "k9" not in "".join(b.read_text() for b in batches)
    exported = json.loads(batches[0].read_text())
    assert set(exported[0]) == {"key", "crop", "pair"}       # no scorer verdict leaks
    assert "hard" not in json.dumps(exported)
    ans = tmp_path / "ans.jsonl"
    C._write_jsonl(ans, [{"key": "k0", "readable": "no", "tier": "hard", "reason": "x"},
                         {"key": "k1", "readable": "maybe", "tier": "hard", "reason": "x"}])
    assert C.main(["judge", str(p), "--ingest", str(ans)]) == 0
    got = {r["key"]: r["vlm"] for r in C._read_jsonl(p)}
    assert got["k0"]["tier"] == "hard" and got["k1"] is None and got["k2"] is None


def test_twins_are_judged_once_and_answers_fan_out(tmp_path):
    p = tmp_path / "judgments.jsonl"
    base = _row("f", ("label", "body"), "hard", "none")
    rows = []
    for i, (fx, twin) in enumerate([("ref/good_placement.kicad_sch", "t1"),
                                    ("ref/good_placement_wip.kicad_sch", "t1"),
                                    ("ref/good_placement.kicad_sch", "t2")]):
        r = json.loads(json.dumps(base))
        r.update(key=f"k{i}", twin=twin, fixture=fx, crop=str(tmp_path / f"c{i}.png"), vlm=None)
        Path(r["crop"]).touch()
        r["a"]["name"], r["b"]["name"] = "VOUT", "Device:R"
        rows.append(r)
    C._write_jsonl(p, rows)
    assert C.main(["judge", str(p), "--export", "--batch", "10"]) == 0
    exported = json.loads((tmp_path / "batches" / "batch_000.json").read_text())
    assert [e["key"] for e in exported] == ["k0", "k2"]
    ans = tmp_path / "ans.jsonl"
    C._write_jsonl(ans, [{"key": "k0", "readable": "no", "tier": "hard", "reason": "x"}])
    assert C.main(["judge", str(p), "--ingest", str(ans)]) == 0
    got = {r["key"]: r["vlm"] for r in C._read_jsonl(p)}
    assert got["k0"]["tier"] == got["k1"]["tier"] == "hard" and got["k2"] is None


def test_twin_key_ignores_the_sheet_name():
    assert C.twin_key(_pair()) == C.twin_key(json.loads(json.dumps(_pair())))
    assert C.geometry_key("a", _pair()) != C.geometry_key("b", _pair())


def test_interjudge_ceiling_counts_only_pairs_judged_twice():
    rows = [dict(_row("f", ("label", "label"), "hard", t), key=f"k{i}")
            for i, t in enumerate(["hard", "soft", "none", "lethal"])]
    second = [{"key": "k0", "readable": "no", "tier": "lethal", "reason": ""},   # band agree
              {"key": "k1", "readable": "yes", "tier": "none", "reason": ""},    # disagree
              {"key": "k2", "readable": "yes", "tier": "none", "reason": ""},    # exact
              {"key": "zz", "readable": "yes", "tier": "none", "reason": ""}]    # not in sheet
    ij = C.interjudge(rows, second)
    assert ij["n"] == 3
    assert ij["band"] == pytest.approx(2 / 3) and ij["exact"] == pytest.approx(1 / 3)


# --------------------------------------------------------------------------- ratchet

# Band agreement of each lens with the committed vision-judge ledger, over the
# hand-authored references (census + verdicts recomputed from THIS tree; no emit, no
# render — a few seconds). First pass 2026-09-10: production 0.649, eyeball 0.719,
# selector 0.354 over 796 pairs; the inter-judge ceiling on a 100-pair re-judge was
# 0.86. SR-1559 (2026-09-11) made ``detect_text_eclipse`` a production default and
# took production to 0.715 — 65 hand-reference pairs moved verdict, 5 of which
# agreed with the judge before and 57 after. ``selector`` is unchanged BY DESIGN
# (the flip is pinned out of every emission-reachable call), which is what proves
# the change did not leak into selection. A scorer rule edit moves these numbers directly:
#   * it went UP   -> raise the floor in the same PR (it is a ratchet);
#   * it went DOWN -> the edit priced something the judge disagrees with; read
#     `calibrate_scorer.py report` for the moved classes before lowering anything.
# ``selector`` is the frame the lever selector optimises (SR-1548 adopts the calibrated
# ruler there, and should raise its floor the most).
# SR-1547 (2026-09-12): POWER_SYMBOL×LABEL priced — on top of SR-1559, hand-reference
# production 0.715 -> 0.734, eyeball 0.719 -> 0.737, selector unchanged (the rule is
# behind detect_ink_overlaps).
# SR-1560 (2026-09-12): label_over_annotation priced by ink and tiered — on top of
# SR-1547, hand-reference production 0.734 -> 0.785, eyeball 0.737 -> 0.789 (86 pairs
# moved verdict, 22 agreed before, 61 after; free_text × label 55 -> 71 of 93,
# free_text × power_symbol 18 -> 43 of 46), selector unchanged (same flag).
# SR-1571 (2026-09-13): the label×label eclipse priced on the TEXT ZONE, not the bbox
# (the SR-1559-measured rule, landed as its own lever re-record because it feeds the
# SR-985 gate) — on top of SR-1560, hand-reference production 0.785 -> 0.789, eyeball
# 0.789 -> 0.793 (5 pairs moved, all label_over_label HARD -> cosmetic graze, judged
# none ×3 / soft ×2; label × label 25 -> 28 of 33), selector unchanged (same flag).
# SR-1552 (2026-09-13): the connector-strip ``structural_pin_label`` demotion priced
# by ink (``label_on_connector_strip`` SOFT/HARD) and an own-axis glyph drawn inside
# a compact body HARD — on top of SR-1571, hand-reference production 0.789 -> 0.807,
# eyeball 0.793 -> 0.809 (corpus+hand 0.705 -> 0.746 / 0.769 -> 0.810; 69 pairs
# moved verdict, 0 agreed before, 57 after), selector unchanged and 0 selector
# sheets moved (same flag).
AGREEMENT_FLOOR = {"production": 0.80, "eyeball": 0.80, "selector": 0.35}
MIN_COVERAGE = 0.95


@pytest.fixture(scope="module")
def gate_rows(tmp_path_factory):
    assert C.LEDGER.exists(), "the committed judgment ledger is missing"
    out = tmp_path_factory.mktemp("gate")
    argv = ["sheet", "--out", str(out), "--no-corpus", "--no-render",
            "--lenses", ",".join(AGREEMENT_FLOOR), "--prev", str(C.LEDGER)]
    assert C.main(argv) == 0
    return C._read_jsonl(out / "judgments.jsonl")


def test_hand_reference_agreement_ratchet(gate_rows):
    rows = gate_rows
    judged = [r for r in rows if C._valid_vlm(r.get("vlm"))]
    coverage = len(judged) / len(rows)
    assert coverage >= MIN_COVERAGE, (
        f"only {coverage:.1%} of the hand-reference overlap pairs carry a judgment: the "
        f"pool geometry moved (a parser/bbox change or an edited reference). Re-run "
        f"`calibrate_scorer.py sheet --prev`, judge the new crops, and re-write the ledger.")
    got = {lens: C.agreement(rows, lens)["band_agreement"] for lens in AGREEMENT_FLOOR}
    low = {lens: round(v, 3) for lens, v in got.items() if v < AGREEMENT_FLOOR[lens]}
    assert not low, (f"scorer/judge band agreement fell below the floor: {low} (floors "
                     f"{AGREEMENT_FLOOR}); run `calibrate_scorer.py report` on the sheet")


def test_instrument_reproduces_the_known_gaps(gate_rows):
    """SR-1553's instrument check: in the BLIND frame (the selector's, ink-overlap rules
    off) the judge must flag the gap classes a human found by eye in 2026-09 —
    SR-1535 structural-pin demotion and SR-1547's unpriced glyph-over-label — as
    under-priced, and SR-1534/SR-1535's ruler must close part of that gap."""
    blind = C.agreement(gate_rows, "selector")["disagreements"]
    under = {(cls, kind): c for (d, cls, kind, _, _), c in blind.items() if d == "UNDER"}
    assert under.get(("body x label", "structural_pin_label"), 0) >= 20      # SR-1535/SR-1552
    assert under.get(("label x power_symbol", "unpriced"), 0) >= 10          # SR-1547
    prod = C.agreement(gate_rows, "production")
    sel = C.agreement(gate_rows, "selector")
    assert prod["band_agreement"] > sel["band_agreement"] + 0.2
