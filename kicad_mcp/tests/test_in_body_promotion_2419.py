"""SR-2419 — a label printed into a part body used to take the net's hex flag whenever it
came first in the file: one HARD as a plain label, one HARD as a flag, so the promotion
was "free" and the finding doubled in size. Now such a net has all its promotions scored
and, of equals, the flag goes to a label that is not in a body."""
from __future__ import annotations

from kicad_mcp.authoring.sch import in_body_promotion as ibp
from kicad_mcp.authoring.sch import one_global_label as ogl
from kicad_mcp.authoring.sch.emit import emit_label, emit_wire_segment

_U = "00000000-0000-4000-8000-{:012d}"
A, B, C = _U.format(100), _U.format(101), _U.format(102)   # A is the label in the body


def _sheet(tmp_path, *labels):
    """BUS0 as plain labels at ``labels`` (uuid, x), each on a short stub of its own."""
    blocks = []
    for i, (uuid, x) in enumerate(labels, 1):
        blocks.append(emit_wire_segment((x, 20.32), (x + 2.54, 20.32), _U.format(i)))
        blocks.append(emit_label("BUS0", (x, 20.32), uuid, justify="right", rotation_deg=180))
    sch = tmp_path / "s.kicad_sch"
    sch.write_text("(kicad_sch\n" + "".join(b + "\n" for b in blocks) + ")\n")
    return sch


def _fake_scorer(monkeypatch, hard_when_global: dict, in_body=(A,), lethal_unless=None):
    """The sheet scored without a symbol on it: ``in_body`` labels are HARD
    ``label_inside_body`` whatever their kind, and promoting uuid ``u`` adds
    ``hard_when_global[u]`` more HARDs. ``lethal_unless``: the sheet carries one LETHAL
    that goes only when that uuid takes the flag. Returns the list of scored texts."""
    scored = []

    def reports(text, scratch, score_kws):
        scored.append(text)
        flag = ibp._promoted(text, "BUS0")
        extra = hard_when_global.get(flag, 0)
        hard = [{"kind": "label_inside_body", "tier": "HARD", "items": [u, "body"]}
                for u in in_body]
        hard += [{"kind": "label_over_label", "tier": "HARD", "items": ["x", "y"]}] * extra
        lethal = ([{"kind": "label_over_label", "tier": "LETHAL", "items": ["p", "q"]}]
                  if lethal_unless is not None and flag != lethal_unless else [])
        return [{"summary": {"lethal": len(lethal), "hard": len(hard), "soft": 0,
                             "cosmetic": 0},
                 "violations": {"lethal": lethal, "hard": hard, "soft": [], "cosmetic": []}}]
    monkeypatch.setattr(ogl, "_reports", reports)
    return scored


def _promotions_scored(scored) -> set:
    return {ibp._promoted(t, "BUS0") for t in scored}


def _run(sch):
    rep = ogl.promote_one_label_per_net(sch, {"BUS0": "bidirectional"})
    return rep, ibp._promoted(sch.read_text(), "BUS0")


def test_of_equals_the_flag_goes_to_the_label_that_is_not_in_a_body(tmp_path, monkeypatch):
    _fake_scorer(monkeypatch, {})
    rep, promoted = _run(_sheet(tmp_path, (A, 10.16), (B, 50.8)))
    assert promoted == B and rep["in_body_scored"] == ["BUS0"] and rep["costly"] == []
    assert rep["lex_after"] == rep["lex_before"]


def test_off_the_first_free_label_takes_the_flag_as_before(tmp_path, monkeypatch):
    monkeypatch.setattr(ibp, "IN_BODY_SCORES_ALL", False)
    scored = _fake_scorer(monkeypatch, {})
    rep, promoted = _run(_sheet(tmp_path, (A, 10.16), (B, 50.8)))
    assert promoted == A and rep["in_body_scored"] == []
    assert B not in _promotions_scored(scored)   # first-free: the second is never scored


def test_a_dearer_clear_label_does_not_take_the_flag(tmp_path, monkeypatch):
    """The flag on the clear label costs a HARD the in-body one does not: the pass's
    pick stands — the lex never rises to move a flag out of a body."""
    _fake_scorer(monkeypatch, {B: 1})
    rep, promoted = _run(_sheet(tmp_path, (A, 10.16), (B, 50.8)))
    assert promoted == A and rep["in_body_scored"] == ["BUS0"]
    assert rep["lex_after"] == rep["lex_before"]


def test_only_equals_of_the_pick_are_considered(tmp_path, monkeypatch):
    """A (in body) is free and first; B costs one; C is free too. C takes the flag, not
    B — and a promotion merely CHEAPER than the pick is not this rule's business."""
    _fake_scorer(monkeypatch, {B: 1})
    rep, promoted = _run(_sheet(tmp_path, (A, 10.16), (B, 50.8), (C, 91.44)))
    assert promoted == C
    _fake_scorer(monkeypatch, {A: 1, B: 2, C: 1})           # every promotion costs
    rep, promoted = _run(_sheet(tmp_path, (A, 10.16), (B, 50.8), (C, 91.44)))
    assert promoted == C and [c["net"] for c in rep["costly"]] == ["BUS0"]


def test_a_pick_that_is_already_clear_is_kept(tmp_path, monkeypatch):
    _fake_scorer(monkeypatch, {})
    rep, promoted = _run(_sheet(tmp_path, (B, 10.16), (A, 50.8), (C, 91.44)))
    assert promoted == B and rep["in_body_scored"] == ["BUS0"]


def test_a_net_with_no_label_in_a_body_is_not_scored_twice(tmp_path, monkeypatch):
    scored = _fake_scorer(monkeypatch, {}, in_body=())
    rep, promoted = _run(_sheet(tmp_path, (A, 10.16), (B, 50.8)))
    assert promoted == A and rep["in_body_scored"] == []
    assert B not in _promotions_scored(scored)


def test_in_body_labels_reads_plain_labels_only(tmp_path):
    text = _sheet(tmp_path, (A, 10.16), (B, 50.8)).read_text()
    rep = {"violations": {"hard": [
        {"kind": "label_inside_body", "items": [A, "body-uuid"]},
        {"kind": "label_over_label", "items": [B, "other"]}]}}
    assert ibp.in_body_labels(text, [rep, rep]) == frozenset({A})


# --- the wider rule (round 4): such a net takes its smallest lex outright -------------

def test_wider_a_cheaper_promotion_beats_the_free_in_body_one(tmp_path, monkeypatch):
    """solar sheet_p1's ``Net-(D4-Pad1)``: the flag on the in-body label A is free and
    first; on B it costs a HARD and clears the sheet's LETHAL. (1, 1) -> (0, 2) is a
    smaller lex, so B takes it — a LETHAL for a HARD is the trade this rule accepts."""
    monkeypatch.setattr(ibp, "IN_BODY_TAKES_SMALLEST", True)
    _fake_scorer(monkeypatch, {B: 1}, lethal_unless=B)
    rep, promoted = _run(_sheet(tmp_path, (A, 10.16), (B, 50.8)))
    assert promoted == B and rep["in_body_scored"] == ["BUS0"] and rep["costly"] == []
    assert rep["lex_before"] == [1, 1, 0, 0] and rep["lex_after"] == [0, 2, 0, 0]


def test_wider_off_the_free_in_body_pick_stands(tmp_path, monkeypatch):
    """The same sheet under SR-2960's rule: B is not an EQUAL of the pick, so A keeps it."""
    monkeypatch.setattr(ibp, "IN_BODY_TAKES_SMALLEST", False)
    _fake_scorer(monkeypatch, {B: 1}, lethal_unless=B)
    rep, promoted = _run(_sheet(tmp_path, (A, 10.16), (B, 50.8)))
    assert promoted == A and rep["lex_after"] == rep["lex_before"] == [1, 1, 0, 0]


def test_wider_of_the_smallest_a_clear_label_then_file_order(tmp_path, monkeypatch):
    monkeypatch.setattr(ibp, "IN_BODY_TAKES_SMALLEST", True)
    _fake_scorer(monkeypatch, {B: 1})                        # A (in body), C, D all free
    D = _U.format(103)
    rep, promoted = _run(_sheet(tmp_path, (A, 10.16), (B, 50.8), (C, 91.44), (D, 132.08)))
    assert promoted == C
    _fake_scorer(monkeypatch, {B: 1, C: 1})                  # only the in-body one is free
    rep, promoted = _run(_sheet(tmp_path, (A, 10.16), (B, 50.8), (C, 91.44)))
    assert promoted == A and rep["lex_after"] == rep["lex_before"]


def test_wider_every_promotion_costly_takes_the_cheapest(tmp_path, monkeypatch):
    monkeypatch.setattr(ibp, "IN_BODY_TAKES_SMALLEST", True)
    _fake_scorer(monkeypatch, {A: 1, B: 2, C: 1})
    rep, promoted = _run(_sheet(tmp_path, (A, 10.16), (B, 50.8), (C, 91.44)))
    assert promoted == C and [c["net"] for c in rep["costly"]] == ["BUS0"]


def test_wider_a_net_with_no_label_in_a_body_keeps_first_free(tmp_path, monkeypatch):
    """The trigger is unchanged: without an in-body label the net is first-free even when
    a later promotion would be cheaper, and that one is never scored."""
    monkeypatch.setattr(ibp, "IN_BODY_TAKES_SMALLEST", True)
    scored = _fake_scorer(monkeypatch, {}, in_body=(), lethal_unless=B)
    rep, promoted = _run(_sheet(tmp_path, (A, 10.16), (B, 50.8)))
    assert promoted == A and rep["in_body_scored"] == []
    assert B not in _promotions_scored(scored)


def test_wider_needs_the_scoring_knob(tmp_path, monkeypatch):
    monkeypatch.setattr(ibp, "IN_BODY_TAKES_SMALLEST", True)
    monkeypatch.setattr(ibp, "IN_BODY_SCORES_ALL", False)
    _fake_scorer(monkeypatch, {B: 1}, lethal_unless=B)
    rep, promoted = _run(_sheet(tmp_path, (A, 10.16), (B, 50.8)))
    assert promoted == A and rep["in_body_scored"] == []


def test_the_lever_ships_on():
    assert ibp.IN_BODY_SCORES_ALL is True and ibp.IN_BODY_TAKES_SMALLEST is True
