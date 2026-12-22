"""SR-3277 — ``lever_budget_seconds`` as a budget in seconds.

Before this module the budget was converted once, up front, into a number of
candidate builds, from a cost model on the part count
(``selection.candidate_budget``). On the paid panel's ``usb_hs_si`` sheet (21
parts, 106 connected pins) that model priced a pass at 12.3 s against about 27 s
measured, bought 9 candidates for a 120 s budget, and the build took 342-492 s.

:class:`SearchBudget` prices a candidate from the sheet itself and reads the
clock while the search runs:

* before any pass has run, a pass is priced by :func:`prior_pass_seconds`, a
  model on the sheet's connected pins;
* the search's first build is always the plain ``{}`` build (the baseline);
  from then on a pass is priced at the slowest plain pass measured in this
  search;
* a candidate is built only if the time already spent plus its price stays
  inside the budget, so a wrong estimate overruns by about one pass, not by
  the whole search;
* when the budget cannot cover the baseline and one candidate more, the search
  is skipped and :meth:`SearchBudget.report` says so.

The cost of this is stated plainly: a budgeted selection depends on how fast
the box is. Two budgeted builds of one spec may stop at different candidates
and emit different sheets. An unbudgeted build never constructs a
:class:`SearchBudget` and reads no clock; ``max_candidates`` (the count cap the
tests and gates use) is unchanged and reads no clock either.
"""
from __future__ import annotations

import math
import time

#: The clock the budget reads. Tests replace it; nothing else in lever selection
#: reads one.
_clock = time.monotonic

# --- the prior: seconds per pass from connected pins --------------------------
#
# One baseline candidate pass (build + serialize + score of ``{}``), timed on the
# replayed panel sheets (experiments/lever_budget_3277, 2026-12-06, the 24-thread
# box at load 7-19):
#
#      27 pins   1.0 s        45 pins   4.5 s, 6.4 s     49 pins    5.5 s
#      42 pins   6.6 s        46 pins   3.7 s           106 pins   53.1 s
#      43 pins   4.3 s        48 pins   7.4 s
#
# A power law through the two ends has exponent 2.9; 2.5 anchored at 45 s for 100
# pins sits at or above most of the middle (0.8 to 1.8 times the measurement), and
# an over-estimate is the cheaper error: it can only refuse a search the budget
# would barely have covered, where an under-estimate builds a baseline that then
# selects nothing. It is the price only until the baseline has run. Seconds are
# box-specific and stretch under load; RESULTS.md beside the replay has the table.
_PRIOR_ANCHOR_PINS = 100
_PRIOR_ANCHOR_SECONDS = 45.0
_PRIOR_EXPONENT = 2.5
_PRIOR_FLOOR_SECONDS = 0.2


def prior_pass_seconds(pins: int) -> float:
    """Estimated seconds of one candidate pass on a sheet with ``pins`` connected
    pins, before any pass of it has been timed. Never below
    :data:`_PRIOR_FLOOR_SECONDS`."""
    try:
        n = max(0, int(pins))
    except (TypeError, ValueError):
        n = 0
    return max(_PRIOR_FLOOR_SECONDS,
               _PRIOR_ANCHOR_SECONDS * (n / _PRIOR_ANCHOR_PINS) ** _PRIOR_EXPONENT)


def _combo_name(combo: dict) -> str:
    return "+".join(sorted(combo)) or "{}"


class SearchBudget:
    """The seconds budget of one lever selection. Stands in for
    ``registry_frames._Budget`` (same ``take`` / ``settle`` / ``exhausted`` /
    ``truncated`` contract), so the fold stops exactly where it stops for a
    count cap."""

    __slots__ = ("_end", "_start", "_t0", "baseline", "budget_seconds", "combos",
                 "exhausted", "measured", "n_parts", "pins", "prior", "skipped",
                 "spent", "tried", "truncated")

    def __init__(self, spec, budget_seconds):
        from .selection import _connected_pins, auto_lever_gate_report
        try:
            self.budget_seconds = max(0.0, float(budget_seconds))
        except (TypeError, ValueError):
            self.budget_seconds = 0.0
        self.n_parts = auto_lever_gate_report(spec)[2]
        self.pins = _connected_pins(spec)
        self.prior = prior_pass_seconds(self.pins)
        self.measured: float | None = None      # slowest plain pass timed so far
        self.baseline: float | None = None      # the {} pass, when it was timed
        self.tried = 0                          # candidate passes started
        self.spent = 0                          # the same, in plain-pass units
        self.skipped = 0                        # candidates refused on price
        self.exhausted = False                  # not even a plain pass fits
        self.truncated = False                  # something was refused
        self.combos: list[dict] = []            # every candidate run, in order
        self._start = _clock()
        self._t0 = self._start
        self._end: float | None = None          # set when the search returns

    # -- the meter -----------------------------------------------------------
    @property
    def est_pass(self) -> float:
        """What one plain candidate pass is priced at now."""
        return self.prior if self.measured is None else self.measured

    def elapsed(self) -> float:
        """Seconds the search has run (its final length after :meth:`close`)."""
        return (_clock() if self._end is None else self._end) - self._start

    def close(self) -> None:
        """The search has returned: what follows (the emitted build, the rescue,
        the ship guard) is not search time."""
        if self._end is None:
            self._end = _clock()

    @property
    def key(self) -> tuple:
        """What a search under this budget is filed under (the sweep report)."""
        return ("seconds", self.budget_seconds)

    def take(self, cost: int = 1) -> bool:
        """May a candidate of ``cost`` plain-pass units start? The baseline (the
        first one) starts only if one more pass fits after it: a baseline alone
        selects nothing."""
        need = self.est_pass * (cost + 1 if self.tried == 0 else cost)
        if self.elapsed() + need > self.budget_seconds:
            self.truncated = True
            self.skipped += 1
            if cost <= 1:
                self.exhausted = True
            return False
        self.tried += 1
        self.spent += cost
        self._t0 = _clock()
        return True

    def settle(self, cost: int, combo: dict, served: bool = False) -> None:
        """The candidate ``take`` admitted has finished. A plain pass that was
        really built re-prices the next one; a pass served from the build memo
        (``served``) took no time and says nothing about the cost."""
        took = _clock() - self._t0
        self.combos.append(dict(combo))
        if served or cost > 1:
            return
        if not combo:
            self.baseline = took
        self.measured = took if self.measured is None else max(self.measured, took)

    # -- what is left, and what happened ---------------------------------------
    @property
    def skipped_search(self) -> bool:
        """The budget could not cover the baseline and one candidate more."""
        return self.exhausted and self.tried <= 1

    def passes_left(self) -> int:
        """Plain passes the rest of the budget buys (what the rescue may spend);
        0 once the search stopped on the budget."""
        if self.exhausted or self.est_pass <= 0:
            return 0
        return max(0, int((self.budget_seconds - self.elapsed()) // self.est_pass))

    def _stop(self, orient_s: float) -> tuple[str, str]:
        """``(stop_reason, a sentence for the caller)``."""
        est, used, budget = self.est_pass, self.elapsed(), self.budget_seconds
        if self.skipped_search and self.tried == 0:
            reason = "budget_too_small"
            detail = (
                f"Search not run. One pass of this sheet is estimated at {est:.0f} s "
                f"(from its {self.pins} connected pins) and a search needs at least "
                f"two, the plain build and one candidate: about {2 * est:.0f} s, "
                f"against a budget of {budget:.0f} s. The plain build was emitted.")
        elif self.skipped_search:
            reason = "budget_too_small"
            detail = (
                f"Search not run. The plain build took {used:.0f} s, and one "
                f"candidate more is estimated at {est:.0f} s, which does not fit "
                f"the {budget:.0f} s budget. The plain build was emitted; a budget "
                f"of about {math.ceil(used + est)} s buys the first candidate.")
        elif self.exhausted:
            reason = "budget_spent"
            detail = (
                f"Search stopped after {self.tried} candidates, {used:.0f} s into "
                f"the {budget:.0f} s budget: one more is estimated at {est:.0f} s. "
                f"The pick is the best of those {self.tried}.")
        elif self.truncated:
            reason = "costly_candidates_skipped"
            detail = (
                f"Search ran {self.tried} candidates in {used:.0f} s. "
                f"{self.skipped} more were not run: each is estimated at up to "
                f"{orient_s:.0f} s, more than the budget of {budget:.0f} s had left.")
        else:
            reason = "search_complete"
            detail = (
                f"Search finished: all {self.tried} candidates ran in {used:.0f} s "
                f"of the {budget:.0f} s budget.")
        return reason, detail

    def report(self, stats: dict | None = None, reason: str = "selected") -> dict:
        """The budget's part of ``lever_selection``. ``stats`` is the selector's
        and the rescue's out-dict; ``reason`` is the report's reason so far, kept
        unless the budget has something to say."""
        from .selection import candidate_cost_units
        stats = stats or {}
        est = self.est_pass
        orient_s = est * candidate_cost_units(
            self.n_parts, {"connection_aware_orient": True})
        stop, detail = self._stop(orient_s)
        # what ran, plus what the seconds left would still buy at the current price
        afforded = self.tried + (
            max(0, int((self.budget_seconds - self.elapsed()) // est)) if est > 0 else 0)
        if self.exhausted or self.truncated:
            reason = "budget_exhausted"
        elif reason in ("size_gate", "pin_gate"):
            reason = "selected"                 # over the gate, and searched in full
        out = {
            "reason": reason,
            "budget_seconds": self.budget_seconds,
            "search_seconds": round(self.elapsed(), 1),
            "est_pass_seconds": round(est, 1),
            "est_pass_source": ("pin_model" if self.measured is None
                                else "measured"),
            "pin_model_pass_seconds": round(self.prior, 1),
            "baseline_pass_seconds": (None if self.baseline is None
                                      else round(self.baseline, 1)),
            "candidates_afforded": afforded,
            "candidates_run": self.tried,
            "candidates_run_combos": [_combo_name(c) for c in self.combos],
            "stop_reason": stop,
            "stop_detail": detail,
            "budget_exhausted": bool(self.exhausted or self.truncated),
            # the SR-708 / SR-816 / SR-817 keys, kept under their names
            "candidates_tried": self.tried,
            "candidates_available": afforded,
            "budget_units_spent": self.spent,
            "candidates_skipped_cost": self.skipped,
            "est_orient_pass_seconds": round(orient_s, 1),
            "rescue_builds_used": stats.get("rescue_builds_used", 0),
            "rescue_truncated": bool(stats.get("rescue_truncated")),
        }
        if self.skipped_search:
            out.update(ran=False, reason="budget_too_small")
        return out


def budget_warnings(lever_selection: dict | None) -> list[str]:
    """The build warning when a budget was too small to search (``[]``
    otherwise): the caller asked for a search and did not get one."""
    sel = lever_selection or {}
    if sel.get("reason") != "budget_too_small":
        return []
    return [f"lever_budget_seconds={sel.get('budget_seconds'):g}: {sel.get('stop_detail')}"]
