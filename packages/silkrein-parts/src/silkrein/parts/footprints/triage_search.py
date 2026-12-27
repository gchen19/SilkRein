"""``triage_parts``' own distributor search (#696): the spec's constraints pushed down,
sorted on the first priority where the distributor can, and read page by page.

Each page is one API call and distributors limit those (Mouser: 1,000 a day), so one
triage makes at most :data:`MAX_SEARCH_CALLS`. The result says how many were made and how
much of what matches was read.
"""
from __future__ import annotations

from typing import Any

from silkrein.parts.footprints.triage_model import PartRequirement

#: Search calls that one triage may make, the first one included.
MAX_SEARCH_CALLS = 4

#: What a source can sort by, for a ranking's first priority: its request, and in words.
#: Mouser's search takes no sort.
_SORTS: dict[str, dict[str, tuple[dict, str]]] = {"digikey": {
    "price": ({"Field": "Price", "SortOrder": "Ascending"}, "price, cheapest first"),
    "stock": ({"Field": "QuantityAvailable", "SortOrder": "Descending"},
              "stock, most first")}}


def _key(listing: Any) -> tuple:
    d = listing if isinstance(listing, dict) else vars(listing)
    return tuple(str(d.get(k) or "") for k in ("mpn", "manufacturer", "digikey_pn", "mouser_pn"))


def _unique(listings: list) -> list:
    return list({_key(li): li for li in reversed(listings)}.values())[::-1]


def search_listings(backend: Any, req: PartRequirement, keywords: str, *, source: str,
                    limit: int, first_priority: str | None) -> tuple[list, dict]:
    """``(listings, meta)`` of one search in up to :data:`MAX_SEARCH_CALLS` calls of
    ``limit`` listings each. ``meta["error"]`` is set when the first call failed; a later
    one that fails leaves what was read, and ``meta["problem"]``.

    The first call goes by relevance and its listings always count, also those that the
    filters leave out: they are read, and a triage says why they fail."""
    from silkrein.parts.footprints.digikey_parametric import FilteredSearch, filtered_search

    sort, sorted_by = _SORTS.get(source, {}).get(first_priority or "", (None, None))
    if source == "digikey" and req.constraints:
        found = filtered_search(backend, keywords, part_class=req.part_class,
                                constraints=req.constraints,
                                operating_point=req.operating_point, limit=limit, sort=sort)
    else:
        listings, meta = backend.search_parts(keywords, limit=limit)
        found = FilteredSearch(listings, meta, keyword_total=meta.get("total"))
    if found.meta.get("error"):
        return [], {"error": found.meta["error"]}

    if found.problem and found.pushed:      # that call had the sort: it may be what was refused
        sort = None
    total, calls, problem = found.meta.get("total"), found.calls, found.problem
    listings = [*found.listings, *found.refused]
    # an unfiltered first page is not in the order asked for: a sorted read starts anew
    restart = sort is not None and found.request is None
    read = 0 if restart else len(found.listings)
    ask = {**({"filter_request": found.request} if found.request else {}),
           **({"sort": sort} if sort else {})}
    is_sorted = sort is not None and not restart
    while calls < MAX_SEARCH_CALLS and len(found.listings) < (total or 0) and read < total:
        page, meta = backend.search_parts(keywords, limit=limit, offset=read, **ask)
        calls += 1
        if meta.get("error"):
            problem = str(meta["error"])
            if restart and sort is not None and read == 0:
                sort, read = None, len(found.listings)      # go on by relevance
                ask.pop("sort")
                continue
            break
        if not page:
            break
        is_sorted = sort is not None
        read += len(page)
        listings += page
    listings = _unique(listings)
    if not found.request:       # every listing is one that the keywords match
        read = len(listings)
    return listings, {
        **({"total": total} if total is not None else {}),
        "returned": read, "judged": len(listings),
        "calls": calls, "max_calls": MAX_SEARCH_CALLS,
        **({"keyword_total": found.keyword_total, "filtered": found.filtered}
           if found.request else {}),
        **({"category": found.category} if found.request and found.category else {}),
        **({"let_through": found.let_through} if found.let_through else {}),
        **({"parametric_pushdown": {
            "pushed": found.pushed if found.request else [],
            "residual": found.residual if found.request
            else list(dict.fromkeys(c.field for c in req.constraints))}}
           if source == "digikey" and req.constraints else {}),
        **({"sorted_by": sorted_by} if is_sorted else {}),
        **({"problem": problem} if problem else {})}


def _advice(meta: dict) -> str:
    """What brings up more of what matches. One more constraint does so only where the
    distributor filters: without that it judges the same listings (#886)."""
    unconstrained = meta.get("source") == "digikey" and "parametric_pushdown" not in meta
    if "filtered" in meta or unconstrained:
        return "Constrain more, or raise limit (50 at most)"
    judged_here = ", ".join((meta.get("parametric_pushdown") or {}).get("residual") or [])
    return ("No filter was in force at the distributor"
            + (f", so {judged_here} only judged the listings that were read" if judged_here else "")
            + ". Raise limit (50 at most), or pass candidates from a narrower search")


def coverage_warnings(meta: dict) -> list[str]:
    """Say that ``best`` is the best of a part of what matches, where it is."""
    out = []
    total, read = meta.get("total") or 0, meta.get("returned", 0)
    if total > read:
        what = "pass the pushed-down filters" if "filtered" in meta else "the keywords match"
        order = f"in order of {meta['sorted_by']}" if "sorted_by" in meta \
            else "in the distributor's order, not the ranking's"
        out.append(f"best is the best of {read} of {total} listings that {what}, read {order}, "
                   f"in {meta['calls']} of at most {meta['max_calls']} search calls: a better "
                   f"part may be among the rest. {_advice(meta)}")
    inside = meta.get("category") or {}
    before = inside.get("total") or meta.get("keyword_total")
    if "filtered" in meta and total and total >= (before or total + 1):
        out.append("the pushed-down filters left as many listings as the "
                   f"{'category' if inside.get('total') else 'keywords'} alone: the "
                   "distributor may have ignored them")
    if inside and inside["first_hits"] < inside["of"]:
        out.append(f"the filtered search looked in one category only, {inside['name']!r}, which "
                   f"had {inside['first_hits']} of the first {inside['of']} hits: of the other "
                   f"categories, only those first hits were judged")
    if let_through := meta.get("let_through"):
        said = ", ".join(f"{field} ({n})" for field, n in let_through["fields"].items())
        out.append(f"the distributor's filter let parts through that fail what it was asked to "
                   f"filter on, of the first {let_through['of']}: {said}. They were judged "
                   f"and do not pass, but took the place of parts that may")
    if "problem" in meta:
        out.append(f"a search call failed, and what the others read was judged: "
                   f"{meta['problem']}")
    return out


__all__ = ["MAX_SEARCH_CALLS", "coverage_warnings", "search_listings"]
