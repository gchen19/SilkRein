"""SR-1554 — ``scripts/audit_selector_vlm.py``: pairwise VLM audit of selector picks.

Hermetic — no emit, no render, no VLM. What a nightly report leans on is pinned:

* the ``{}`` arm is an EXPLICIT ``emit_fixed`` build, never the auto-select sweep;
* left/right order is independent of which arm is the pick, reproducible, recorded,
  and the exported batch is BLIND (no arm name, no lex);
* a judgment is joined back to the ARM it preferred, and a blind spot is exactly
  "the judge prefers the arm the ruler ranked strictly lower" (or the ruler ties);
* low-confidence judgments never count, identical emits are never judged;
* ``--assert-no-blind-spots`` fails on an unfiled blind spot or an unjudged row and
  passes once every exception names an issue;
* a re-run carries a judgment only while both sheets are byte-identical.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

import audit_selector_vlm as A  # noqa: E402


def _row(fixture="fx", comparison="pick_vs_empty", *, key="k0", left="pick", right="empty",
         lex_pick=(0, 0, 1, 2), lex_other=(0, 0, 1, 5), vlm=None, identical=False):
    other = right if left == "pick" else left
    ruler = A.ruler_prefers(list(lex_pick), list(lex_other), "pick", other)
    r = {"key": key, "fixture": fixture, "comparison": comparison, "left": left, "right": right,
         "lex": {"pick": {"production": list(lex_pick)}, other: {"production": list(lex_other)}},
         "ruler": {"production": ruler}, "combo": {"port_labels": True},
         "image": None, "vlm": vlm}
    if identical:
        r["identical"] = True
    return r


def test_ruler_prefers_the_strictly_smaller_lex_tuple():
    assert A.ruler_prefers([0, 1, 0, 0], [0, 0, 9, 9], "pick", "empty") == "empty"
    assert A.ruler_prefers([0, 0, 1, 2], [0, 0, 1, 5], "pick", "empty") == "pick"
    assert A.ruler_prefers([0, 0, 1, 2], [0, 0, 1, 2], "pick", "hand") == "tie"


def test_side_order_is_reproducible_and_not_tied_to_the_pick():
    keys = [A.row_key(f"fx{i}", "pick_vs_empty", "a" * 40, "b" * 40) for i in range(64)]
    orders = [A.side_order(k, "pick", "empty") for k in keys]
    assert orders == [A.side_order(k, "pick", "empty") for k in keys]      # reproducible
    lefts = {o[0] for o in orders}
    assert lefts == {"pick", "empty"}                                      # both sides occur
    assert 16 <= sum(1 for o in orders if o[0] == "pick") <= 48            # roughly balanced


def test_row_key_moves_when_either_sheet_moves():
    k = A.row_key("fx", "pick_vs_hand", "s1", "s2")
    assert k != A.row_key("fx", "pick_vs_hand", "s1", "s3")
    assert k != A.row_key("fx", "pick_vs_hand", "s0", "s2")
    assert k != A.row_key("fx", "pick_vs_empty", "s1", "s2")


def test_a_judgment_is_joined_to_the_arm_not_the_side():
    v = {"prefer": "right", "confidence": "high", "reason": "x"}
    assert A.vlm_prefers(_row(left="pick", right="empty", vlm=v)) == "empty"
    assert A.vlm_prefers(_row(left="empty", right="pick", vlm=v)) == "pick"
    assert A.vlm_prefers(_row(vlm={"prefer": "tie", "confidence": "low"})) == "tie"
    assert A.vlm_prefers(_row(vlm=None)) is None
    assert A.vlm_prefers(_row(identical=True)) == "tie"


def test_blind_spot_inverted_unseen_and_confidence_floor():
    # ruler ranks pick better (lex 2 < 5 cosmetic); judge prefers {} with confidence
    inv = _row(left="empty", right="pick",
               vlm={"prefer": "left", "confidence": "high", "reason": "glyph on label"})
    assert A.blind_spot(inv, "production") == "inverted"
    # same preference at LOW confidence is not evidence
    low = dict(inv, vlm={"prefer": "left", "confidence": "low"})
    assert A.blind_spot(low, "production") is None
    assert A.blind_spot(low, "production", min_confidence="low") == "inverted"
    # ruler ties, judge picks one: the ruler cannot see the difference
    unseen = _row(lex_pick=(0, 0, 1, 2), lex_other=(0, 0, 1, 2),
                  vlm={"prefer": "left", "confidence": "medium"})
    assert A.blind_spot(unseen, "production") == "unseen"
    # agreement and ties are not blind spots
    agree = _row(left="pick", right="empty", vlm={"prefer": "left", "confidence": "high"})
    assert A.blind_spot(agree, "production") is None
    assert A.blind_spot(_row(vlm={"prefer": "tie", "confidence": "high"}), "production") is None


def test_summarise_rates_and_blind_spot_list():
    rows = [
        _row("a", key="1", left="pick", right="empty",
             vlm={"prefer": "left", "confidence": "high"}),
        _row("b", key="2", left="empty", right="pick", vlm={"prefer": "left", "confidence": "high",
                                                            "reason": "wires cross U1"}),
        _row("c", key="3", identical=True),
        _row("d", key="4", vlm=None),
        _row("a", "pick_vs_hand", key="5", left="hand", right="pick",
             lex_pick=(0, 0, 0, 1), lex_other=(0, 0, 0, 3),
             vlm={"prefer": "tie", "confidence": "medium"}),
    ]
    s = A.summarise(rows, "production")
    e = s["pick_vs_empty"]
    assert (e["pick"], e["empty"], e["tie"], e["identical"], e["unjudged"]) == (1, 1, 0, 1, 1)
    assert e["pick_wins_rate"] == 0.5 and e["ruler_agrees_rate"] == 0.5
    h = s["pick_vs_hand"]
    assert (h["pick"], h["tie"], h["hand"]) == (0, 1, 0) and h["pick_wins_or_ties_rate"] == 1.0
    assert [b["id"] for b in s["blind_spots"]] == ["b/pick_vs_empty"]
    assert s["blind_spots"][0]["reason"] == "wires cross U1"
    assert "b/pick_vs_empty" in A.format_report(s)


def test_export_is_blind_and_ingest_fills_by_key(tmp_path):
    img = tmp_path / "p.png"
    img.write_bytes(b"png")
    rows = [_row("a", key="k1", vlm=None), _row("b", key="k2", identical=True),
            _row("c", key="k3", vlm={"prefer": "left", "confidence": "high"})]
    for r in rows:
        r["image"] = str(img)
    sheet = tmp_path / "audit.jsonl"
    A._write_jsonl(sheet, rows)
    args = type("a", (), {"sheet": str(sheet), "export": True, "batch": 20, "ingest": None,
                          "slot": "vlm"})
    assert A.judge(args) == 0
    batch = json.loads((tmp_path / "batches" / "batch_000.json").read_text())
    assert [b["key"] for b in batch] == ["k1"]            # identical + already-judged skipped
    assert set(batch[0]) == {"key", "image"}              # no arm, no lex, no combo
    assert Path(batch[0]["image"]).name == "k1.png"       # the path names nothing either
    rubric = (tmp_path / "batches" / "RUBRIC.txt").read_text()
    assert "pick" not in rubric.lower() and "selector" not in rubric.lower()

    ans = tmp_path / "answers.jsonl"
    A._write_jsonl(ans, [{"key": "k1", "prefer": "right", "confidence": "medium", "reason": "r"},
                         # k2 is an identical pair: its answer is ignored
                         {"key": "k2", "prefer": "left", "confidence": "high"},
                         {"key": "zz", "prefer": "sideways", "confidence": "high"}])
    args = type("a", (), {"sheet": str(sheet), "export": False, "ingest": [str(ans)],
                          "slot": "vlm"})
    assert A.judge(args) == 0
    got = {r["key"]: r for r in A._read_jsonl(sheet)}
    assert got["k1"]["vlm"] == {"prefer": "right", "confidence": "medium", "reason": "r"}
    assert got["k2"]["vlm"] is None


def _report_args(sheet, **kw):
    base = {"sheet": str(sheet), "lens": "production", "fixtures": None, "guard11": False,
            "min_confidence": "medium", "assert_no_blind_spots": True, "exceptions": None,
            "json": None, "judges": "vlm"}
    base.update(kw)
    return type("a", (), base)


def test_assert_no_blind_spots_fails_until_each_is_filed(tmp_path, capsys):
    rows = [_row("b", key="2", left="empty", right="pick",
                 vlm={"prefer": "left", "confidence": "high", "reason": "x"}),
            _row("a", key="1", vlm={"prefer": "tie", "confidence": "high"})]
    sheet = tmp_path / "audit.jsonl"
    A._write_jsonl(sheet, rows)
    assert A.report(_report_args(sheet)) == 1
    assert "b/pick_vs_empty" in capsys.readouterr().err
    exc = tmp_path / "exc.json"
    exc.write_text(json.dumps({"b/pick_vs_empty": "SR-9999"}))
    out = tmp_path / "r.json"
    assert A.report(_report_args(sheet, exceptions=str(exc), json=str(out))) == 0
    assert json.loads(out.read_text())[0]["blind_spots"][0]["id"] == "b/pick_vs_empty"


def test_assert_fails_while_a_comparison_is_unjudged(tmp_path):
    sheet = tmp_path / "audit.jsonl"
    A._write_jsonl(sheet, [_row("a", key="1", vlm=None)])
    assert A.report(_report_args(sheet)) == 1


def test_compose_pair_keeps_both_panels_at_their_own_scale(tmp_path):
    from PIL import Image
    Image.new("RGB", (300, 120), (255, 0, 0)).save(tmp_path / "l.png")
    Image.new("RGB", (100, 400), (0, 0, 255)).save(tmp_path / "r.png")
    w, h = A.compose_pair(tmp_path / "l.png", tmp_path / "r.png", tmp_path / "pair.png")
    assert (w, h) == (300 + 100 + A.PANEL_GAP_PX, 400 + A.HEADER_PX)
    img = Image.open(tmp_path / "pair.png")
    assert img.getpixel((150, A.HEADER_PX + 60)) == (255, 0, 0)                   # left, unscaled
    assert img.getpixel((300 + A.PANEL_GAP_PX + 50, A.HEADER_PX + 300)) == (0, 0, 255)


def test_empty_arm_is_an_explicit_emit_never_the_sweep(tmp_path, monkeypatch):
    from kicad_mcp.authoring.sch_gd.verification import golden
    calls = []
    monkeypatch.setattr(golden, "emit_fixed",
                        lambda fx, combo: calls.append(combo) or f"(sch {combo})")
    monkeypatch.setattr(golden, "emit_auto",
                        lambda fx: pytest.fail("the {} arm must not run the auto-select sweep"))
    fx = next(f for f in A.GUARD_11 if A.hand_reference(f) is not None)
    arms = A.emit_arms(fx, tmp_path)
    assert calls[1] == {} and calls[0] == arms["pick"]["combo"]
    assert set(arms) == {"pick", "empty", "hand"}
    A.emit_arms(fx, tmp_path)
    assert len(calls) == 2                                  # reused on a re-run


def test_guard11_all_have_recorded_combos():
    assert A._corpus_fixtures(list(A.GUARD_11)) == sorted(A.GUARD_11)


def test_sheet_marks_identical_emits_and_carries_only_unchanged_pairs(tmp_path, monkeypatch):
    from kicad_mcp.authoring.sch_gd.verification import golden

    contents = {"pick": "(sch pick)", "empty": "(sch pick)"}   # the lever changed nothing

    def fake_emit_arms(fx, sheets_dir):
        arms = {}
        for arm in ("pick", "empty"):
            p = sheets_dir / fx / f"{arm}.kicad_sch"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(contents[arm])
            arms[arm] = {"sch": p, "combo": {} if arm == "empty" else {"port_labels": True}}
        return arms

    monkeypatch.setattr(A, "emit_arms", fake_emit_arms)
    monkeypatch.setattr(A, "_corpus_fixtures", lambda wanted: ["fx"])
    monkeypatch.setattr(A, "ruler_lex", lambda sch, spec, lenses: {"production": [0, 0, 0, 1]})
    monkeypatch.setattr(golden, "load_spec", lambda fx: {})

    def args(out, prev=None):
        return type("a", (), {"out": str(out), "guard11": False, "fixtures": None,
                              "lenses": "production", "prev": prev, "no_render": True,
                              "dpi": 150})

    A.build_sheet(args(tmp_path / "r1"))
    (row,) = A._read_jsonl(tmp_path / "r1" / "audit.jsonl")
    assert row["identical"] is True and A.vlm_prefers(row) == "tie"

    contents["empty"] = "(sch empty)"                       # now they differ
    A.build_sheet(args(tmp_path / "r2"))
    (row,) = A._read_jsonl(tmp_path / "r2" / "audit.jsonl")
    assert not row.get("identical") and row["vlm"] is None
    row["vlm"] = {"prefer": "left", "confidence": "high"}
    A._write_jsonl(tmp_path / "r2" / "audit.jsonl", [row])

    A.build_sheet(args(tmp_path / "r3", prev=str(tmp_path / "r2" / "audit.jsonl")))
    (carried,) = A._read_jsonl(tmp_path / "r3" / "audit.jsonl")
    assert carried["carried"] and carried["vlm"] == row["vlm"]

    contents["pick"] = "(sch pick v2)"                      # the pick's picture moved
    A.build_sheet(args(tmp_path / "r4", prev=str(tmp_path / "r2" / "audit.jsonl")))
    (moved,) = A._read_jsonl(tmp_path / "r4" / "audit.jsonl")
    assert moved["vlm"] is None and not moved.get("carried")


# --------------------------------------------------------------------------- two judges (SR-1548)

def test_second_judge_sees_the_mirror_and_is_stored_in_recorded_order(tmp_path):
    from PIL import Image
    Image.new("RGB", (50, 40), (255, 0, 0)).save(tmp_path / "L.png")      # recorded LEFT panel
    Image.new("RGB", (50, 40), (0, 0, 255)).save(tmp_path / "R.png")      # recorded RIGHT panel
    row = _row("a", key="k1", left="pick", right="empty")
    row["image"] = str(tmp_path / "pair.png")
    A.compose_pair(tmp_path / "L.png", tmp_path / "R.png", Path(row["image"]))
    row["panels"] = {"left": str(tmp_path / "L.png"), "right": str(tmp_path / "R.png")}
    sheet = tmp_path / "audit.jsonl"
    A._write_jsonl(sheet, [row])

    args = type("a", (), {"sheet": str(sheet), "export": True, "batch": 20, "ingest": None,
                          "slot": "vlm_b"})
    assert A.judge(args) == 0
    (item,) = json.loads((tmp_path / "batches_vlm_b" / "batch_000.json").read_text())
    assert set(item) == {"key", "image"}                    # blind: not told it is mirrored
    shown = Image.open(item["image"])
    assert shown.getpixel((10, A.HEADER_PX + 10)) == (0, 0, 255)          # RIGHT panel shown left

    # judge B says "left" about the mirrored view = the recorded RIGHT arm (empty)
    ans = tmp_path / "b.jsonl"
    A._write_jsonl(ans, [{"key": "k1", "prefer": "left", "confidence": "high", "reason": "r"}])
    args = type("a", (), {"sheet": str(sheet), "export": False, "ingest": [str(ans)],
                          "slot": "vlm_b"})
    assert A.judge(args) == 0
    (got,) = A._read_jsonl(sheet)
    assert got["vlm_b"]["prefer"] == "right" and got["vlm"] is None
    assert A.vlm_prefers(got, "vlm_b") == "empty"


def test_consensus_agrees_contests_and_waits():
    both = _row(vlm={"prefer": "left", "confidence": "high", "reason": "a"})
    both["vlm_b"] = {"prefer": "left", "confidence": "low", "reason": "b"}
    c = A.consensus(both)
    assert c["prefer"] == "left" and c["confidence"] == "low"          # the LOWER confidence
    assert c["reason"] == "vlm: a | vlm_b (mirrored view): b"
    split = dict(both, vlm_b={"prefer": "right", "confidence": "high"})
    assert A.consensus(split)["contested"] is True
    assert A.consensus(_row(vlm={"prefer": "left", "confidence": "high"})) is None   # one judge

    rows = A.with_consensus([both, dict(split, key="k9")])
    s = A.summarise(rows, "production", min_confidence="low")
    assert s["pick_vs_empty"]["contested"] == 1 and s["pick_vs_empty"]["unjudged"] == 0
    assert s["pick_vs_empty"]["pick"] == 1


def test_judge_agreement_and_position_bias_readout():
    def r(a, b):
        x = _row(vlm={"prefer": a, "confidence": "high"})
        x["vlm_b"] = {"prefer": b, "confidence": "high"}        # stored in recorded order
        return x
    rows = [r("left", "left"), r("left", "right"), r("tie", "tie"), r("right", "right")]
    j = A.judge_agreement(rows)
    assert j["both_judged"] == 4 and j["agreement"] == 0.75
    assert j["strict_agreement"] == round(2 / 3, 3) and j["opposite"] == 1
    # judge A answered left 2 of 3 non-ties; judge B SAW the mirror, so its recorded
    # "left","right","right" were shown as right,left,left
    assert j["left_rate"] == {"vlm": round(2 / 3, 3), "vlm_b": round(2 / 3, 3)}


def test_ledger_strips_local_paths_and_carries_back(tmp_path):
    row = _row(vlm={"prefer": "left", "confidence": "high"})
    row.update(sch={"pick": "/x/pick.kicad_sch"}, image="/x/p.png",
               panels={"left": "/x/l.png"}, vlm_b={"prefer": "tie", "confidence": "low"})
    sheet, out = tmp_path / "audit.jsonl", tmp_path / "baseline.jsonl"
    A._write_jsonl(sheet, [row])
    assert A.ledger(type("a", (), {"sheet": str(sheet), "out": str(out)})) == 0
    (got,) = A._read_jsonl(out)
    assert not {"sch", "image", "panels"} & set(got)
    assert got["vlm"] == row["vlm"] and got["vlm_b"] == row["vlm_b"]


def test_an_unparseable_hand_reference_drops_only_its_own_comparison(tmp_path, monkeypatch):
    # tps56a37's checked-in good_placement.kicad_sch does not load (SR-1548 baseline run):
    # its pick-vs-{} comparison must still be audited.
    from kicad_mcp.authoring.sch_gd.verification import golden

    def fake_emit_arms(fx, sheets_dir):
        arms = {}
        for arm in ("pick", "empty", "hand"):
            p = sheets_dir / fx / f"{arm}.kicad_sch"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(f"(sch {arm})")
            arms[arm] = {"sch": p, "combo": {}}
        return arms

    def fake_lex(sch, spec, lenses):
        if sch.stem == "hand":
            msg = "Too many closing brackets"
            raise ValueError(msg)
        return {"production": [0, 0, 0, len(sch.stem)]}

    monkeypatch.setattr(A, "emit_arms", fake_emit_arms)
    monkeypatch.setattr(A, "_corpus_fixtures", lambda wanted: ["fx"])
    monkeypatch.setattr(A, "ruler_lex", fake_lex)
    monkeypatch.setattr(golden, "load_spec", lambda fx: {})
    args = type("a", (), {"out": str(tmp_path), "guard11": False, "fixtures": None,
                          "lenses": "production", "prev": None, "no_render": True, "dpi": 150})
    assert A.build_sheet(args) == 0
    rows = A._read_jsonl(tmp_path / "audit.jsonl")
    assert [r["comparison"] for r in rows] == ["pick_vs_empty"]
    (summary,) = json.loads((tmp_path / "summary.json").read_text())
    assert "Too many closing brackets" in summary["arm_errors"]["hand"]
