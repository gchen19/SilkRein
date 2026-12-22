"""#559 — ``legibility_refine`` pass 1 does not nudge a cap onto label text its cost
cannot see (text past the pool box). Driven like ``test_2154``: scripted frames."""
from __future__ import annotations

import pytest

from tests.test_1956_caption_overlap_counts import _LEX, _pass1


@pytest.mark.parametrize(("gol", "accepted"), [
    ((0, 0, 0), 1),
    ((0, 0, 1), 0),     # the cheaper nudge draws the cap over a label
    ((0, 1, 0), 1),     # label-inside-body alone stays ungated in pass 1 (SR-2125)
])
def test_a_cheaper_nudge_onto_drawn_label_text_is_refused(monkeypatch, gol, accepted):
    r, _moves, reverts = _pass1(monkeypatch, [(_LEX, 3, 10.0, (0, 0)), (_LEX, 3, 9.0, (0, 0))],
                                active=False)
    score = r._score

    def _score():
        out = score()
        r._gol["v"] = gol
        return out
    r._score = _score
    r.pass1()
    assert r.n_accepted == accepted
    assert r.n_gol_vetoes == 1 - accepted
    assert len(reverts) == 1 - accepted
