"""SR-2154 — refine's pass-2 label slide holds LETHAL/HARD at the CURRENT state.

Pass 2 gated a slide on ``lex1[0] <= lethal0 and lex1[1] <= hard0`` where
``lethal0``/``hard0`` are the counts when PASS 1 started. Once pass 1 had cleared
a HARD, a slide could put it back and still pass (tps546c23 under the parked
SR-2125 branch: pass 2 accepted lex (0,0,39,28) -> (0,1,37,27)), while SOFT and
COSMETIC were already judged against where the sheet actually is.

Pass 1 deliberately keeps its start bound (see the comment at its gate): holding
it at the current count too was measured on the 101 goldens (main 54e271a1) and
turns a bounded exploration into a strict greedy descent that ends worse —
adp5052 ships HARD 0 -> 1, ltm4644 1 more HARD in the refine frame.

The gate is driven directly: ``_score`` returns a scripted lex sequence and the
geometry callbacks are stubs, so each test isolates the comparison and nothing
else.
"""
from __future__ import annotations

from types import SimpleNamespace

from kicad_mcp.authoring.sch_gd.layer1_geometry import legibility_refine as lr


def _bare_pass(scores):
    """A ``_RefinePass`` with every input stubbed; ``_score`` replays ``scores``."""
    r = object.__new__(lr._RefinePass)
    it = iter(scores)
    r._hyg, r._capt = {"v": 0}, {"v": 0}
    r.max_scores, r.n_scores, r.budget_exhausted = None, 0, False
    r.diag = None
    # SR-2166/SR-2125 side-channel (glyph_on_label, label_inside_body), inert here
    r._gol, r.cur_gol, r.n_gol_vetoes = {"v": (0, 0, 0)}, (0, 0, 0), 0

    def _score():
        r.n_scores += 1
        return next(it)
    r._score = _score
    return r


def _pass2(scores, lethal0, hard0):
    r = _bare_pass(scores)
    r.lethal0, r.hard0 = lethal0, hard0
    r.cur_soft, r.cur_cost, r.cur_cuts = 5, 10.0, 0
    r.cost1 = r.costf = r.cuts1 = r.gate_ok = r.lex1 = r.lexf = None
    r.soft1 = r.softf = r.ow = None
    r.n_accepted = 0
    lab = SimpleNamespace(at=(0.0, 0.0), rotation=0, net="N1")
    r.geometry = SimpleNamespace(labels=[lab], wires=[])
    r._label_pin = lambda _lab: (1.0, 0.0)
    r._label_candidates = lambda _lab, _ow: [((2.54, 0.0), 0, False)]
    return r, lab


def test_pass2_slide_at_the_current_hard_is_still_taken():
    # Control: the same SOFT win at an unchanged HARD is accepted.
    r, lab = _pass2([((0, 0, 5, 3), 5, 10.0), ((0, 0, 4, 3), 4, 9.0),
                     ((0, 0, 4, 3), 4, 9.0)], 0, 1)
    r.pass2()
    assert r.n_accepted == 1 and lab.at == (2.54, 0.0)


def test_pass2_slide_may_not_reraise_a_hard_pass1_cleared():
    # Pass 1 started at HARD 1 and cleared it; pass 2 starts at HARD 0. The only
    # candidate slide lowers SOFT but brings the HARD back.
    r = _bare_pass([
        ((0, 0, 5, 3), 5, 10.0),   # pass-2 baseline (cur_lex)
        ((0, 1, 4, 3), 4, 9.0),    # candidate: SOFT 5->4, HARD 0->1
        ((0, 0, 5, 3), 5, 10.0),   # final report score
    ])
    r.lethal0, r.hard0 = 0, 1
    r.cur_soft, r.cur_cost, r.cur_cuts = 5, 10.0, 0
    r.cost1 = r.costf = r.cuts1 = r.gate_ok = r.lex1 = r.lexf = None
    r.soft1 = r.softf = r.ow = None
    r.n_accepted = 0
    lab = SimpleNamespace(at=(0.0, 0.0), rotation=0, net="N1")
    r.geometry = SimpleNamespace(labels=[lab], wires=[])
    r._label_pin = lambda _lab: (1.0, 0.0)
    r._label_candidates = lambda _lab, _ow: [((2.54, 0.0), 0, False)]

    r.pass2()

    assert r.n_accepted == 0, "pass 2 accepted a slide that raised HARD 0 -> 1"
    assert lab.at == (0.0, 0.0)
