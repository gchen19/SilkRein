"""Work counters for one ``build_project`` call (SR-1865).

A build's wall time is mostly decided by how many times the sch_gd pipeline ran
and how many full scores its descents paid for — a declined ``place`` re-runs the
pipeline, the pin-tip declash re-enters it, the refine guard runs it twice, and
``refine_for_legibility`` scores every candidate. None of that reached the caller,
so a slow build looked the same as a fast one from outside.

The pipeline calls :func:`bump` at each of those points. Outside a
:func:`collecting` block (every test, the selector, the census) ``bump`` is a no-op
that reads one ``ContextVar``; inside one, it counts into that block's dict. A
``ContextVar`` rather than a module dict so two builds running on different threads
of one server never count into each other. Counting never changes what is emitted.
"""
from __future__ import annotations

import contextlib
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

#: Selection measurements that returned "nothing found" because they did not run:
#: kicad-cli gave no netlist to count shorts and opens in, or a candidate sheet could
#: not be scored for visual shorts. The picks treat both as clean (SR-770's posture);
#: these counters are how a build says it (``result["selection_unmeasured"]``).
UNMEASURED = {"partition": "selection_partition_unmeasured",
              "visual_short": "selection_visual_short_unmeasured"}

_STATS: ContextVar[dict | None] = ContextVar("sch_gd_run_stats", default=None)


def bump(key: str, n: int = 1) -> None:
    """Add ``n`` to counter ``key`` of the enclosing :func:`collecting` block, if any."""
    stats = _STATS.get()
    if stats is not None:
        stats[key] = stats.get(key, 0) + n


@contextmanager
def collecting() -> Iterator[dict]:
    """Count every :func:`bump` made inside the block into the dict it yields."""
    stats: dict = {}
    token = _STATS.set(stats)
    try:
        yield stats
    finally:
        _STATS.reset(token)


@contextmanager
def unmeasured() -> Iterator[dict]:
    """The :data:`UNMEASURED` counts of the block, by short name, filled when it ends;
    empty when every measurement ran. Counts into an enclosing :func:`collecting`
    block as well, never instead of it."""
    out: dict = {}
    outer = _STATS.get()
    before = dict(outer or {})
    with contextlib.nullcontext(outer) if outer is not None else collecting() as stats:
        try:
            yield out
        finally:
            out.update({name: n for name, key in UNMEASURED.items()
                        if (n := stats.get(key, 0) - before.get(key, 0))})
