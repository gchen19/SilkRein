"""When a distributor's figures were retrieved (#597).

A price and a stock are true on one day. A backend stamps the listings of a live
response; a replayed one (:mod:`.supply_cassette`) keeps the date it was recorded with, or
none. A figure without a date is shown as one, never dated today.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, TypeVar

UNDATED = "retrieval date unknown"
_L = TypeVar("_L")


def now_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def stamp_retrieved(listings: list[_L]) -> list[_L]:
    """Set ``retrieved_at`` of listings parsed from a response that just came in."""
    at = now_utc()
    for listing in listings:
        listing.retrieved_at = at
    return listings


def date_of(offer: dict) -> str | None:
    """The day an offer's figures were retrieved, ``YYYY-MM-DD`` in UTC, or ``None`` when
    it does not say or the text is no date."""
    raw: Any = offer.get("retrieved_at")
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        at = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return (at if at.tzinfo is None else at.astimezone(timezone.utc)).date().isoformat()


__all__ = ["UNDATED", "date_of", "now_utc", "stamp_retrieved"]
