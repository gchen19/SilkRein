"""The time after which a drawing is given up.

The search ends at its deadline (:class:`.search.Stop`), and what it has is finished after that.
On a sheet of many parts the least effort and the finishing can take longer than the search was
given, so they have a limit of their own: :func:`check` raises once it has passed. It is asked in
the places every long pass comes through. Without :func:`limit` it does nothing.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

LEAST, MOST, SHARE = 5.0, 20.0, 0.25  # seconds, and the part of the search time, for the finishing

_END: ContextVar[float | None] = ContextVar("rule_layout_end", default=None)


class OutOfTimeError(RuntimeError):
    """The sheet could not be finished in the time it has after the search."""


@contextmanager
def limit(start: float, seconds: float | None) -> Iterator[None]:
    """Give the block ``seconds`` after ``start`` (:func:`time.monotonic`) for the search, and a
    while more to finish. ``None``: as long as it takes."""
    end = None if seconds is None else \
        start + seconds + min(MOST, max(LEAST, SHARE * seconds))  # fmt: skip
    token = _END.set(end)
    try:
        yield
    finally:
        _END.reset(token)


def share_of_rest(share: float) -> float:
    """The moment (:func:`time.monotonic`) at which that ``share`` of the time left has passed;
    never without a limit. For a pass that may end early."""
    end, now = _END.get(), time.monotonic()
    return float("inf") if end is None else now + share * max(0.0, end - now)


def check() -> None:
    """Raise :class:`OutOfTimeError` when the limit has passed."""
    end = _END.get()
    if end is not None and time.monotonic() > end:
        raise OutOfTimeError
