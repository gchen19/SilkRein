"""SR-1956 — legibility_refine's caption term measures what ships, not caption × caption alone.

Two halves:

* :func:`caption_overlap_counts` on a hand-built pool scored by the real
  ``score_pool`` — the first slot is the scorer's own caption × foreign verdicts
  at a defect tier (a graze is not one), the second the caption × caption
  keep-out pairs through the shared touch tolerance (SR-2369), both excluding a
  part's own Reference-on-Value stack;
* the pass-1 gate driven directly (the ``test_2154`` pattern: scripted
  ``_score``, stubbed geometry), pinning that under ``caption_decrowd`` a nudge
  that lowers caption × caption while putting a caption on foreign ink is a
  REFUSAL — the trade the issue measured being accepted as ``capt→0`` — and that
  the default arm (term inert) is unchanged.
"""
from __future__ import annotations

from kicad_mcp.authoring.sch.boundary_score import score_pool
from kicad_mcp.authoring.sch.boundary_score_model import Tier, ViolationKind
from kicad_mcp.authoring.sch.caption_overlaps import caption_overlap_counts, is_caption, owner
from kicad_mcp.authoring.sch.obstacle_pool import Kind, Obstacle, ObstaclePool
from kicad_mcp.authoring.sch_gd.layer1_geometry import legibility_refine as lr

# --- the counter -------------------------------------------------------------

def _ob(kind, uuid, name, bbox, anchor=None):
    return Obstacle(uuid=uuid, kind=kind, name=name,
                    anchor=anchor or ((bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2),
                    bbox=bbox)


def _body(sym, x0, y0, x1, y1):
    return _ob(Kind.BODY, sym, "Device:C", (x0, y0, x1, y1))


def _caption(sym, field, text, x0, y0, x1, y1):
    return _ob(Kind.FREE_TEXT, f"{sym}/prop/{field}", f"[{field.title()}] {text}",
               (x0, y0, x1, y1))


def _pool(*obs):
    p = ObstaclePool()
    for o in obs:
        p.add(o)
    return p


def _counts(*obs):
    pool = _pool(*obs)
    return caption_overlap_counts(pool, score_pool(pool)), pool


def test_is_caption_and_owner():
    assert is_caption(_caption("sym/1", "reference", "C1", 0, 0, 4, 2))
    assert is_caption(_caption("sym/1", "value", "100n", 0, 0, 4, 2))
    assert not is_caption(_ob(Kind.FREE_TEXT, "t1", "Power stage", (0, 0, 4, 2)))  # a title
    assert not is_caption(_body("sym/1", 0, 0, 1, 1))
    assert not is_caption(None)
    # the geometry builder's symbol uuids are ``sym/<n>`` — a slash INSIDE the owner
    for u in ("sym/2", "sym/2/prop/reference", "sym/2/prop/value", "sym/2/pinstub/0",
              "sym/2/pintip/1", "sym/2/pinnum/1", "sym/2/pin/1", "sym/2/pwrpin/1"):
        assert owner(u) == "sym/2", u
    assert owner("sym/12/prop/value") == "sym/12"
    assert owner("301468f6-5d11-59fd-863a-e6d26eb5c1d9") == "301468f6-5d11-59fd-863a-e6d26eb5c1d9"


def test_caption_on_foreign_body_is_counted_through_the_scorers_verdict():
    body1, body2 = _body("sym/1", 0, 0, 10, 10), _body("sym/2", 20, 0, 30, 10)
    # P2's Reference sits 2 x 2 mm inside P1's footprint: HARD annotation_over_foreign_body.
    cap = _caption("sym/2", "reference", "C2", 8, 4, 12, 6)
    (foreign, cc), pool = _counts(body1, body2, cap)
    sc = score_pool(pool)
    assert [(v.tier, v.kind) for v in sc.hard] == [
        (Tier.HARD, ViolationKind.ANNOTATION_OVER_FOREIGN_BODY)]
    assert (foreign, cc) == (1, 0)


def test_caption_on_its_own_body_is_not_counted():
    body1 = _body("sym/1", 0, 0, 10, 10)
    own = _caption("sym/1", "reference", "C1", 2, 2, 6, 4)   # the symbol library's default spot
    assert _counts(body1, own)[0] == (0, 0)


def test_caption_on_foreign_wire_graze_is_not_a_defect_but_a_label_overprint_is():
    cap = _caption("sym/3", "value", "100n", 62, 0, 64, 2)
    # a 0.1 mm wire box across the caption: 0.2 mm² -> COSMETIC sub_threshold_graze
    wire = _ob(Kind.WIRE_SEGMENT, "w1", "GND", (60, 0.95, 70, 1.05))
    (foreign, cc), pool = _counts(cap, wire)
    assert [v.kind for v in score_pool(pool).cosmetic] == [ViolationKind.SUB_THRESHOLD_GRAZE]
    assert (foreign, cc) == (0, 0)
    # a net label overprinting 1 x 2 mm of the same caption: HARD label_over_annotation
    label = _ob(Kind.LABEL, "l1", "VOUT", (63, 0, 67, 2), anchor=(63.0, 1.0))
    (foreign, cc), pool = _counts(cap, wire, label)
    assert [v.kind for v in score_pool(pool).hard] == [ViolationKind.LABEL_OVER_ANNOTATION]
    assert (foreign, cc) == (1, 0)


def test_caption_x_caption_counts_distinct_parts_only_and_not_a_touch():
    a = _caption("sym/1", "value", "100n", 40, 0, 44, 2)
    b = _caption("sym/2", "value", "10u", 43, 0, 47, 2)       # 1 x 2 mm overlap
    assert _counts(a, b)[0] == (0, 1)
    # a part's own Reference-on-Value stack is the final-emit de-stack's, not ours
    own_ref = _caption("sym/1", "reference", "C1", 40, 0, 44, 2)
    assert _counts(a, own_ref)[0] == (0, 0)
    # SR-2369: a shared edge is a TOUCH, including the float-noise sliver a strict
    # ``x0 < x1`` comparison counted — the pair the old counter descended on.
    touch = _caption("sym/3", "value", "1u", 44, 0, 48, 2)
    noise = _caption("sym/4", "value", "2u", 44 - 1e-9, 0, 48, 2)
    assert _counts(a, touch)[0] == (0, 0)
    assert _counts(a, noise)[0] == (0, 0)
    assert a.bbox[2] > noise.bbox[0], "the strict comparison would have counted this pair"


# --- the gate ---------------------------------------------------------------

def _pass1(monkeypatch, frames, *, active):
    """A ``_RefinePass`` with pass 1's collaborators stubbed. ``frames`` is the
    scripted ``_score`` sequence ``[(lex, soft, cost, capt), …]``: frame 0 is
    the baseline, each later one a candidate's frame. One cap, one candidate,
    one iteration."""
    r = object.__new__(lr._RefinePass)
    it = iter(frames)
    r._hyg, r._capt = {"v": 0}, {"v": (0, 0)}
    r._gol, r.cur_gol, r.n_gol_vetoes = {"v": (0, 0, 0)}, (0, 0, 0), 0
    r.max_scores, r.n_scores, r.budget_exhausted = None, 0, False
    r.diag = None
    r.geometry = r.parts = r.catalog = r.lib_id_of = None
    r.max_iters, r.cap_refs = 1, ["C6"]
    r.cost1 = r.cuts1 = r.gate_ok = r.lex1 = r.soft1 = None
    r.p1_accepts = r.p1_converged = r.p1_iters = None
    r.n_accepted = 0
    moves, reverts = [], []
    r._translate_cap = lambda ref, dx, dy: (moves.append((ref, dx, dy)), ["undo"])[1]
    r._revert = reverts.append
    r._packs_pins_into_another_cap = lambda ref: False
    # SR-2845's keep-out is not what these tests script: no power glyphs here.
    r._stub_zone_baseline = lambda ref: (frozenset(), 0)
    r._enters_stub_zone = lambda ref, baseline, reason, d: False
    r.candidates_for = lambda ref: [(0.0, 2.54, "clearance_y")]
    monkeypatch.setattr(lr, "pin_census", lambda *a, **k: None)
    monkeypatch.setattr(lr, "connectivity_veto", lambda *a, **k: False)

    def _score():
        r.n_scores += 1
        lex, soft, cost, capt = next(it)
        r._capt["v"] = capt
        return lex, soft, cost
    r._score = _score
    # pass1_start's job, without its scorer: the baseline frame
    lex0, soft0, cost0 = _score()
    r.lex0, r.lethal0, r.hard0, r.soft0, r.cost0 = lex0, lex0[0], lex0[1], soft0, cost0
    r.cur_soft, r.cur_cost, r.cur_capt, r.cur_cuts = soft0, cost0, r._capt["v"], 0
    r._capt_active = active
    return r, moves, reverts


_LEX = (0, 0, 40, 30)
_HARD1 = (0, 1, 40, 30)


def test_decrowd_refuses_a_caption_moved_off_a_caption_onto_foreign_ink(monkeypatch):
    # The issue's trade: caption x caption 2 -> 1 (the old ``capt→1`` win) while a
    # caption lands on a wire / body / label the scorer tiers HARD. The sheet's
    # HARD count is FLAT (another HARD cleared in the same move — a swap the
    # pass-start lex hold cannot see, SR-2154) and the cost drops, so every other
    # term would have taken it; only the caption pair's first slot refuses.
    r, moves, reverts = _pass1(monkeypatch, [
        (_HARD1, 3, 10.0, (0, 2)),
        (_HARD1, 3, 9.0, (1, 1)),
    ], active=True)
    r.pass1()
    assert r.n_accepted == 0
    assert moves and reverts == [["undo"]]
    assert r.cur_capt == (0, 2)


def test_decrowd_takes_the_same_nudge_when_no_caption_lands_on_foreign_ink(monkeypatch):
    # Control: caption x caption 2 -> 1 with the first slot flat is the win it always was.
    r, _moves, reverts = _pass1(monkeypatch, [
        (_LEX, 3, 10.0, (0, 2)),
        (_LEX, 3, 9.0, (0, 1)),
    ], active=True)
    r.pass1()
    assert r.n_accepted == 1 and reverts == []
    assert r.cur_capt == (0, 1)


def test_the_foreign_slot_is_a_veto_not_an_objective(monkeypatch):
    # Taking a caption off a wire does not buy a caption x caption pair: the
    # second slot is still the objective and may not rise ...
    r, *_ = _pass1(monkeypatch, [
        (_HARD1, 3, 10.0, (1, 0)),
        (_LEX, 3, 10.0, (0, 1)),
    ], active=True)
    r.pass1()
    assert r.n_accepted == 0 and r.cur_capt == (1, 0)
    # ... and clearing the foreign slot is not by itself an improvement either:
    # with both caption slots flat-or-better the (soft, cost) objective decides.
    r, *_ = _pass1(monkeypatch, [
        (_HARD1, 3, 10.0, (1, 0)),
        (_LEX, 3, 10.0, (0, 0)),
    ], active=True)
    r.pass1()
    assert r.n_accepted == 0
    r, *_ = _pass1(monkeypatch, [
        (_HARD1, 3, 10.0, (1, 0)),
        (_LEX, 3, 9.0, (0, 0)),
    ], active=True)
    r.pass1()
    assert r.n_accepted == 1 and r.cur_capt == (0, 0)


def test_default_arm_is_unchanged_the_term_is_inert(monkeypatch):
    # ``cap_caption_decrowd`` OFF: the descent is the original (pin_text_soft, cost)
    # objective and the caption pair is never consulted — every default build stays
    # byte-identical. (The lex HARD hold is the pass-start bound, SR-2154.)
    r, *_ = _pass1(monkeypatch, [
        (_HARD1, 3, 10.0, (0, 2)),
        (_HARD1, 3, 9.0, (1, 1)),
    ], active=False)
    r.pass1()
    assert r.n_accepted == 1


# --- the wiring ---------------------------------------------------------------

def test_the_pass_records_the_caption_pair_on_a_real_build():
    """End to end on the smallest decrowd golden: the accepted nudges' diag records
    carry the PAIR the counter now returns (the two halves above pin the counter and
    the comparison separately; this pins that ``_score`` feeds one into the other).
    dual_ldo_power_tree under ``cap_caption_decrowd`` accepts 11 nudges (~5 s)."""
    import json
    import re
    from pathlib import Path

    from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
    from kicad_mcp.authoring.sch_gd.glue import _run_once
    spec = json.loads((Path(__file__).parent / "datasets" / "hand_authored_references"
                       / "dual_ldo_power_tree" / "spec.json").read_text())
    diag = Diagnostics()
    _run_once(spec, cap_caption_decrowd=True, diag=diag)
    nudged = [r for r in diag.records
              if r.component == "legibility_refine" and r.decision == "nudged"]
    assert nudged, "the decrowd arm accepted no nudge on dual_ldo — fixture drifted?"
    pairs = [re.search(r"capt→\((\d+), (\d+)\)", r.rationale) for r in nudged]
    assert all(pairs), [r.rationale for r in nudged if "capt→(" not in r.rationale]
    # and the pass ends caption-clean on this fixture (measured: (0, 0))
    assert tuple(int(g) for g in pairs[-1].groups()) == (0, 0)
