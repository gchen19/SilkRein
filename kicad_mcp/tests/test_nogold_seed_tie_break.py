"""SR-594 — the gold-free seed selector must be TOTAL, not enumeration-ordered.

``_best_seed`` (render_nogold_wiring) and ``main`` (render_nogold_placements)
both pick the best of ``N_SEEDS`` placements by a float quality score. Before
this, both compared with strict ``>`` and first-max-wins, so two candidates that
score EQUAL were separated by nothing but the order the loop generated them in.

That is not a stable order across machines. Measured on ``tps59124``, seeds 0 and
1 score bit-identically — ``0.7899253800031358`` (``0x1.94711972c9a58p-1``) — so
a last-ulp difference in that score on another platform's libm silently hands the
build to a different seed, a different placement, and a different verdict. That
is how ``test_overcrowded_multirail_boards_place_short_free[tps59124]`` came to
pass on the Linux runner and fail on the macOS one while being perfectly
reproducible on each box alone.

These tests pin the ORDER, not the geometry: they feed ``_selection_key``
candidates in several enumeration orders and assert the same winner every time.
They are pure key arithmetic — no build, no KiCad — so they are cheap enough to
sit in the fast gate that the 30-minute placement test cannot.
"""
import sys
from pathlib import Path

import pytest

_SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

try:
    from render_nogold_placements import _selection_key
except ImportError as exc:  # pragma: no cover - harness absent
    pytest.skip(f"no-gold build harness unavailable: {exc}",
                allow_module_level=True)


def _winner(candidates):
    """Reproduce the selectors' loop: keep the strictly-greater key."""
    best = best_cand = None
    for cand in candidates:
        key = _selection_key(*cand)
        if best is None or key > best:
            best, best_cand = key, cand
    return best_cand


# The measured tps59124 tie: seeds 0 and 1, same score to the last bit.
_TIED_SCORE = 0.7899253800031358


def test_exact_tie_goes_to_the_lowest_seed_in_any_order():
    """Two bit-identical scores must resolve to the lower seed either way round.

    Without the stable tail key this passes in generation order and FAILS in
    reverse order — which is precisely the platform-dependence SR-594 describes.
    """
    a = (0.0, _TIED_SCORE, 0, None)
    b = (0.0, _TIED_SCORE, 1, None)
    assert _winner([a, b]) == a
    assert _winner([b, a]) == a


def test_ulp_difference_does_not_flip_the_winner():
    """A one-ulp score difference is float noise, not a quality difference.

    This is the cross-platform case: the same two candidates score EQUAL on one
    box and differ in the last bit on another. Quantizing to ``SCORE_TIE_DIGITS``
    collapses that back to a tie so the stable key — not the noise — decides.
    """
    import math
    nudged = math.nextafter(_TIED_SCORE, 1.0)
    assert nudged != _TIED_SCORE                      # genuinely a different float
    a = (0.0, _TIED_SCORE, 0, None)
    b = (0.0, nudged, 1, None)                        # seed 1 "wins" by 1 ulp
    assert _winner([a, b]) == a
    assert _winner([b, a]) == a


def test_a_real_score_difference_still_wins():
    """The tie-break must not swallow genuine quality differences."""
    a = (0.0, 0.70, 0, None)
    b = (0.0, 0.80, 3, None)
    assert _winner([a, b]) == b
    assert _winner([b, a]) == b


def test_tie_prefers_the_unstripped_arm_in_any_order():
    """SR-308 arbiter path: equal score + equal seed ⇒ ``strip=False`` wins.

    Same rule as the seed tie — the un-stripped arm is what the enumeration
    ``(False, True)`` happens to yield first today; now it holds by construction.
    """
    keep = (0.0, _TIED_SCORE, 2, False)
    strip = (0.0, _TIED_SCORE, 2, True)
    assert _winner([keep, strip]) == keep
    assert _winner([strip, keep]) == keep


def test_arbiter_key_still_dominates_the_score():
    """Routability (``krt_sort``) outranks the quality score, as before."""
    routable = (1.0, 0.10, 3, False)
    pretty = (0.0, 0.99, 0, False)
    assert _winner([routable, pretty]) == routable
    assert _winner([pretty, routable]) == routable


def test_selection_is_order_independent_over_a_permuted_candidate_set():
    """The whole point: shuffle the candidate set, get the same answer."""
    import itertools
    cands = [
        (0.0, _TIED_SCORE, 0, None),
        (0.0, _TIED_SCORE, 1, None),
        (0.0, 0.5, 2, None),
        (0.0, 0.5, 3, None),
    ]
    winners = {_winner(list(p)) for p in itertools.permutations(cands)}
    assert winners == {cands[0]}, winners
