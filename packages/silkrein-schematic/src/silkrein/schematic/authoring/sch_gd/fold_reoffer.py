"""SR-3365 — a lever the fold declined is offered again once a later lever has
changed the sheet it was judged against.

The registry fold is one pass in rank order. A lever is judged against the
pick as it stands at its rank, and a decline was final: when a later lever was
accepted and re-placed the sheet, the verdict stood although the frame it was
reached on no longer existed.

lt8640, with the honest crossing count (SR-3165): ``port_labels`` (rank 7) is
declined against ``{decap_anchor, pin_anchor}`` because the candidate frame
carries one counted ``inter_net_wire_crossing``, lex (1, 1, 4, 15).
``lane_arbiter`` (rank 10) is then accepted and re-places the groups. On that
sheet ``port_labels`` reads (0, 0, 1, 6) and nothing offered it: the sheet
shipped without the names BIAS, INTVCC and RT.

So the fold keeps the levers it declined (:class:`Declined`), and after the
walk :func:`reoffer` judges again each one that a later acceptance made stale.
The verdict is the lever's own ``trigger`` and ``accept``, against the pick as
it now stands; nothing is relaxed.

The bound: one more pass, in rank order, over stale levers only, and only
candidates that ADD flags to the pick (:func:`extends`). A lever that replaces
the combo (``connection_aware_orient``, ``comb_planner``) would throw away the
lever that made it stale, so it is not re-offered. A lever accepted in the
re-offer pass does not start another pass. That is at most one candidate build
per declined merge lever, paid only by a fold in which a lever was accepted
after a decline.
"""
from __future__ import annotations

from . import lead_clear

#: Module switch so a census can run both arms in one process. Production is ON.
REOFFER_DECLINED = True


class Declined:
    """The levers a fold declined, and which of them a later acceptance made stale."""

    def __init__(self) -> None:
        self._waiting: list = []     # declined against the pick as it stands now
        self.stale: list = []        # declined against a pick that has since changed

    def declined(self, lever) -> None:
        self._waiting.append(lever)

    def accepted(self) -> None:
        """A lever was accepted: every decline so far was judged on a frame that is gone."""
        self.stale += self._waiting
        self._waiting = []


def extends(combo: dict, base: dict) -> bool:
    """``combo`` is ``base`` with flags added: every flag of ``base`` kept, and
    at least one more."""
    return combo != base and all(combo.get(k) == v for k, v in base.items())


def reoffer(ctx, chosen, ledger: Declined, *, build, stop, seen=None):
    """Judge each stale lever of ``ledger`` once more, against ``chosen``.

    ``build(combo)`` returns the candidate (or ``None``); ``stop()`` is the
    fold's own budget test; ``seen`` collects what was built, as in the fold.
    Returns the pick, changed only by a candidate its lever accepts."""
    if not REOFFER_DECLINED:
        return chosen
    for lever in sorted(ledger.stale, key=lambda lv: lv.rank):
        if stop():
            break
        if not lever.trigger(ctx, chosen):
            continue
        for cand_combo in lever.candidates(ctx, chosen):
            if not extends(cand_combo, chosen[0]):
                continue
            try:
                cand = build(cand_combo)
            except Exception:
                continue
            if (cand is not None and seen is not None
                    and lead_clear.weighable(cand, chosen)):         # SR-3496
                seen.append(cand)
            if cand is not None and lever.accept(ctx, cand, chosen):
                chosen = cand
    return chosen
