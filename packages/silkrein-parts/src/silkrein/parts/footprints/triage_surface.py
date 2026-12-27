"""Candidate ingestion, keyword derivation, default backends, and the MCP-facing ``triage_parts``.

Split out of :mod:`triage` (SR-1683); re-exported there.
"""
from __future__ import annotations

from collections.abc import Callable, Collection
from dataclasses import replace
from typing import Any, NamedTuple, Optional

from silkrein.parts.extraction.electrical_characteristics import (
    merge_same_part,
)
from silkrein.parts.footprints.triage_attributes import (
    CLASS_ATTRIBUTE_MAPS,
)
from silkrein.parts.footprints.triage_bias import bias_warnings
from silkrein.parts.footprints.triage_board import BoardSolver
from silkrein.parts.footprints.triage_checks import (
    _is_interval,
    describe_output,
)
from silkrein.parts.footprints.triage_datasheet import (
    evaluate_with_tables,
    load_tables,
    table_notes,
)
from silkrein.parts.footprints.triage_directions import COMPUTED_FIELDS, SIZE_FIELDS
from silkrein.parts.footprints.triage_fit import fit_warnings, hold_to_fit
from silkrein.parts.footprints.triage_heat import heat_warnings
from silkrein.parts.footprints.triage_linear import linear_warnings
from silkrein.parts.footprints.triage_model import (
    Build,
    PartRequirement,
    _to_canonical,
)
from silkrein.parts.footprints.triage_packages import (
    normalize_package,
    package_size,
)
from silkrein.parts.footprints.triage_purchase import (
    CHECK_QUANTITIES,
    annotate_checks,
    build_floor,
    currency_plan,
    purchase_view,
)
from silkrein.parts.footprints.triage_ranking import (
    _SPECIAL_PRIORITIES,
    _effective_priorities,
    _rank_key,
    _why_over_next,
    undirected_error,
)
from silkrein.parts.footprints.triage_scoring import (
    rank_survivors,
    validate_ranking,
)
from silkrein.parts.footprints.triage_search import (
    coverage_warnings,
    search_listings,
)
from silkrein.parts.footprints.triage_size import add_sizes
from silkrein.parts.footprints.triage_stability import gain_warnings
from silkrein.parts.footprints.triage_thermal import (
    ThermalCheck,
    group_ties,
    thermal_check,
    thermal_extras,
)
from silkrein.parts.footprints.triage_units import _same
from silkrein.parts.footprints.triage_vocabulary import (
    known_fields,
    misplaced_key_hint,
    unknown_constraint_error,
    unknown_ranking_error,
    vocabulary_extras,
)
from silkrein.parts.footprints.triage_warnings import (
    condition_warnings,
    no_point_warnings,
    set_aside_warnings,
    supply_warnings,
    unstated_warnings,
)

# =============================================================================
# Candidate ingestion + keyword derivation
# =============================================================================

def _candidate_to_dict(c: Any) -> dict:
    """Accept a PartListing-shaped dict or an object with .to_dict()."""
    if isinstance(c, dict):
        return c
    to_dict = getattr(c, "to_dict", None)
    if callable(to_dict):
        return to_dict()
    raise ValueError(f"candidate must be a dict or PartListing, "
                     f"got {type(c).__name__}")


def derive_search_keywords(req: PartRequirement) -> str:
    """A DigiKey keyword query from the class + pinned (==/enum) constraints."""
    cmap = CLASS_ATTRIBUTE_MAPS[req.part_class]
    words = [cmap["search_keywords"]]
    flags = cmap.get("flag_keywords", {})
    words += dict.fromkeys(flags[c.field] for c in req.constraints
                           if c.field in flags and c.op == "==" and c.value is True)
    for con in req.constraints:
        if con.op == "==" and isinstance(con.value, (int, float)) \
                and not isinstance(con.value, bool):
            words.append(f"{con.value:g}{con.unit or ''}")
        elif con.op == "enum" and len(con.value) == 1:
            words.append(str(con.value[0]))
    if req.package_ceiling:
        pkg = normalize_package(req.package_ceiling)
        if pkg:
            words.append(pkg)
    return " ".join(words)


#: Pull sources whose backends expose ``available()`` + ``search_parts()``.
VALID_SOURCES = ("digikey", "mouser")


def _default_digikey_backend():
    from silkrein.parts.footprints.digikey import DigiKeyBackend
    return DigiKeyBackend()


def _default_mouser_backend():
    from silkrein.parts.footprints.mouser import MouserBackend
    return MouserBackend()


def _default_backend_for(source: str):
    """Return the default distributor backend for ``source``.

    Raises ``ValueError`` for an unknown source so ``triage_parts`` can turn
    it into a structured error rather than an exception.
    """
    src = (source or "digikey").strip().lower()
    if src == "digikey":
        return _default_digikey_backend()
    if src == "mouser":
        return _default_mouser_backend()
    raise ValueError(
        f"unknown source {src!r} (known: {', '.join(VALID_SOURCES)})")


# =============================================================================
# The MCP-facing surface
# =============================================================================

class Judged(NamedTuple):
    """What a triage judged, for a caller that shows more of it than the result does."""

    req: PartRequirement
    entries: list[dict]         # every candidate, as :func:`_evaluate_candidates` made it
    survivors: list[dict]       # those that do not fail, best first
    winners: list[str]
    priorities: list[str]
    currency: str
    warnings: list[str]


def _order_survivors(survivors: list[dict], req: PartRequirement,
                     priorities: list[str], ranking: str,
                     weights: dict | None) -> tuple:
    """``(survivors, winners, whys, row extras, ranking meta)`` for one ``ranking``.

    ``winners`` is the best part's MPN, or several when a Pareto ranking has no
    single one. The lexicographic path adds no extras or meta.
    """
    group_ties(survivors)
    survivors = sorted(survivors, key=lambda e: _rank_key(e, priorities, req))
    if ranking == "lexicographic":
        whys = [_why_over_next(e, survivors[i + 1], priorities, req)
                if i + 1 < len(survivors) else "last ranked survivor"
                for i, e in enumerate(survivors)]
        return survivors, _mpns(survivors[:1]), whys, [{} for _ in survivors], None
    rows, meta = rank_survivors(survivors, req, priorities, ranking, weights)
    return ([r["entry"] for r in rows], _mpns([r["entry"] for r in rows if r["top"]]),
            [r["why"] for r in rows], [r["extra"] for r in rows], meta)


def _ranking_problem(req: PartRequirement, ranking: str, weights: dict | None,
                     with_datasheets: bool) -> dict | None:
    """What is wrong with the priorities, ``ranking`` or ``weights``, if anything."""
    unknown = unknown_ranking_error(req, None, with_datasheets, _SPECIAL_PRIORITIES)
    if unknown:
        return unknown
    known = known_fields(req.part_class, with_datasheets) | set(_SPECIAL_PRIORITIES)
    problem = validate_ranking(ranking, weights, known)
    if problem:
        # a mode that takes no weights is the first thing to say
        named = ranking in ("weighted", "pareto") and unknown_ranking_error(
            req, weights, with_datasheets, _SPECIAL_PRIORITIES)
        return named or {"ok": False, "error": problem}
    problem = undirected_error(
        req, [*req.priorities, *(k for k, w in (weights or {}).items() if w > 0)])
    return {"ok": False, "error": problem} if problem else None


def _default_order_warning(req: PartRequirement, ranking: str, priorities: list[str],
                           survivors: list[dict]) -> list[str]:
    """With no priorities the constraint fields rank first, though every part listed meets
    them. Say so where that puts a dearer part before a cheaper one (#598)."""
    if req.priorities or ranking != "lexicographic" or "price" not in priorities[1:]:
        return []
    # the price triage ranks on: at the build's quantity where there is a build
    priced = [(e["candidate"].get("unit_price"), e) for e in survivors
              if e["evaluation"].status == survivors[0]["evaluation"].status]
    if not priced or priced[0][0] is None:
        return []
    least, cheapest = min((x for x in priced if x[0] is not None), key=lambda x: x[0])
    if not least < priced[0][0]:
        return []
    return [(
        "no priorities were given, so the parts are ranked on the constraint fields before "
        f"price: {cheapest['listing'].get('mpn')} costs less than "
        f"{survivors[0]['listing'].get('mpn')} and has the same status. For the cheapest "
        'part that does the job give priorities ["price"]')]


def _price_asked(req: PartRequirement, weights: dict | None) -> bool:
    """Did the caller ask for price, rather than get it as the last tie-break?"""
    return ("price" in req.priorities or bool((weights or {}).get("price"))
            or req.build is not None
            or (req.availability is not None
                and req.availability.max_unit_price is not None))


def _best_for_builds(req: PartRequirement, candidates: list[dict], ec_tables: list,
                     thermal: ThermalCheck | None, order: Callable[..., tuple],
                     asked: list[str]) -> tuple[dict[int, list[str]], str | None]:
    """``({quantity: best part(s)}, problem)`` if ``req`` were for a build of each
    of :data:`CHECK_QUANTITIES`, judged as such a build is: minimum orders, stock
    and price at that quantity. ``[]`` where no part survives; ``problem`` says
    why nothing could be judged (a vendor offer in a currency without a rate)."""
    at: dict[int, list[str]] = {}
    for qty in CHECK_QUANTITIES:
        ask = replace(req, build=Build(qty))
        currency, usable, problem = currency_plan(ask, candidates, price_asked=True)
        if not usable:
            return {}, problem
        ask = build_floor(ask)
        entries = _evaluate_candidates(ask, candidates, ec_tables, currency, thermal, asked)
        _, at[qty], *_ = order(
            [e for e in entries if e["evaluation"].status != "fails"], ask)
    return at, None


_BUYING = ("unit_price", "price_breaks", "quantity_available", "minimum_order_quantity",
           "vendor_offers", "packagings")


def _nothing_to_buy(candidates: list[dict]) -> bool:
    """Is no price, stock or minimum order known of any candidate? Then a quantity decides
    nothing. A build would still ask for stock, and find it unknown for every part (#928)."""
    return all(c.get(k) in (None, "", [], {}) for c in candidates for k in _BUYING)


def _one_off_price(currency: str, best: list[str], at: dict[int, list[str]],
                   problem: str | None) -> dict:
    """The ``price_basis`` / ``warnings`` of a ranking with no ``build`` (#579),
    from what :func:`_best_for_builds` found."""
    basis: dict = {"basis": "one_off", "currency": currency,
                   "note": "unit_price is the price of one piece; give the spec a "
                           "build {boards, qty_per_board, attrition_pct} to rank "
                           "on the price at quantity"}
    if problem:
        return {"price_basis": basis, "warnings": [
            (f"ranked on the price of one piece; whether another part is best for a "
             f"build was not checked: {problem}")]}
    changed = {str(qty): winner for qty, winner in at.items()
               if winner and winner != best}
    if not changed:
        return {"price_basis": basis}
    basis["best_at_quantity"] = changed
    # each new winner once, at the first quantity it wins
    first = {" or ".join(winner): qty for qty, winner in reversed(changed.items())}
    (name, qty), *more = sorted(first.items(), key=lambda x: int(x[1]))
    return {"price_basis": basis, "warnings": [
        f"ranked on the price of one piece; at {qty} pieces the best part is "
        f"{name} instead of {' or '.join(best) or 'none'}"
        + "".join(f"; at {q} pieces it is {n}" for n, q in more)]}


def _rail_warnings(req: PartRequirement, survivors: list[dict]) -> list[str]:
    """Name the fixed parts a one-sided ``output_voltage`` lets through at another
    voltage: ``<= 1.8`` accepts a fixed 1.2 V part (#582). A field bounded on both
    sides, or by a target, says what it wants."""
    out = []
    ops: dict[str, set[str]] = {}
    for con in req.constraints:
        ops.setdefault(con.field, set()).add(con.op)
    for con in req.constraints:
        if len(ops[con.field]) > 1:
            continue
        want = _to_canonical(con.value, con.unit) if con.op in ("<=", ">=") else None
        if con.field != "output_voltage" or want is None:
            continue
        other = [f"{e['candidate'].get('mpn') or '?'} ({v.display()})" for e in survivors
                 if (v := e["fields"].get(con.field)) is not None
                 and not _is_interval(v) and not _same(v.value, want.value)]
        if other:
            out.append(
                f"{con.field} {con.required_display()} also accepts parts fixed at another "
                f"voltage: {', '.join(other)}; use '==' for parts that can produce one")
    return out


def _asked_fields(req: PartRequirement, weights: dict | None) -> list[str]:
    """The fields the caller constrains or ranks on, each once."""
    return list(dict.fromkeys([*(c.field for c in req.constraints), *req.priorities,
                               *(k for k, w in (weights or {}).items() if w > 0)]))


def _mpns(entries: list[dict]) -> list[str]:
    return [str(e["candidate"].get("mpn") or "?") for e in entries]


def _selection_ok(survivors: list[dict], req: PartRequirement) -> bool | None:
    """Does the best part meet every constraint? A ``marginal`` one is near a limit
    or lacks a value: not shown. The first one answers for several best parts,
    which share its status (:func:`_order_survivors`). ``None`` when the spec has no
    constraint, so nothing was checked, unless the part does not cover the operating
    point."""
    if survivors and not req.constraints and not any(
            c.fit for c in survivors[0]["evaluation"].checks):
        return None
    return bool(survivors) and survivors[0]["evaluation"].status == "meets"


def _rationale(survivors: list[dict], winners: list[str], why: str | None) -> str:
    if not survivors:
        return "no candidate meets or comes close to the spec"
    if len(winners) > 1:
        return (f"no single best: none of {', '.join(winners)} beats another on every "
                f"attribute; choose from them, or rank with weights")
    head = f"{winners[0]}: {survivors[0]['evaluation'].status}"
    return head if len(survivors) < 2 else f"{head}; {why}"


def _pull_candidates(req: PartRequirement, src: str,
                     backend_factory: Callable[[], Any] | None,
                     limit: int, ranking: str) -> tuple[list | None, dict]:
    """``(listings, source meta)`` of a distributor search derived from the spec
    (:func:`~.triage_search.search_listings`), or ``(None, structured error)``."""
    keywords = derive_search_keywords(req)
    try:
        backend = (backend_factory() if backend_factory is not None
                   else _default_backend_for(src))
    except Exception as exc:  # noqa: BLE001 — init failure is a diagnostic
        return None, {"ok": False, "error": f"{src} backend init failed: {exc}",
                      "query": keywords}
    avail, reason = backend.available()
    if not avail:
        return None, {"ok": False,
                      "error": f"no candidates given and {src} is unavailable: {reason}",
                      "query": keywords,
                      "hint": "pass candidates=[...] (PartListing dicts) to triage offline"}
    listings, meta = search_listings(
        backend, req, keywords, source=src, limit=limit,
        first_priority=_effective_priorities(req)[0] if ranking == "lexicographic" else None)
    if meta.get("error"):
        return None, {"ok": False, "error": f"{src} search failed: {meta['error']}",
                      "query": keywords}
    return listings, {"query": keywords, "source": src, **meta}


def _shown(survivors: list[dict], fails: list[dict], source_meta: dict,
           limit: int) -> tuple[list[dict], list[dict]]:
    """The entries that the result lists. Of its own search, which reads several pages,
    those are the ``limit`` best and as many that fail; ``counts`` has them all."""
    if not source_meta or len(survivors) <= limit >= len(fails):
        return survivors, fails
    source_meta["listed"] = {"ranked": min(limit, len(survivors)),
                             "fails": min(limit, len(fails)),
                             "note": "the result lists the best parts only; counts has them all"}
    return survivors[:limit], fails[:limit]


def triage_parts(
    spec: Any,
    candidates: Optional[list] = None,
    *,
    limit: int = 20,
    source: str = "digikey",
    backend_factory: Optional[Callable[[], Any]] = None,
    ranking: str = "lexicographic",
    weights: dict | None = None,
    alternates_for: dict | None = None,
    electrical_characteristics: Any = None,
    part_thermal: dict | None = None,
    board_solver: BoardSolver | None = None,
    curves: Any = None,
    inspect: Callable[[Judged], None] | None = None,
) -> dict:
    """Triage candidates against a requirement spec → explainable partition.

    ``spec`` is a :class:`PartRequirement` or its dict interchange form.
    ``candidates`` are PartListing-shaped dicts (or PartListings); when
    omitted, a distributor keyword search derived from the spec supplies them
    (guarded: missing creds return a structured error, never raise). That search pushes the
    constraints down and sorts on the first priority where the source can, and reads up to
    ``MAX_SEARCH_CALLS`` pages of ``limit`` listings (one API call each, 50 at most). The
    result lists the ``limit`` best; ``source`` says what was read, and a warning says so
    when more listings match than were (:mod:`.triage_search`).

    ``source`` selects the pull backend when ``candidates`` is omitted:
    ``"digikey"`` (default) or ``"mouser"``. Both expose the same
    ``available()`` + ``search_parts()`` surface, so the partitioned result
    shape is identical. ``backend_factory`` overrides source selection (used
    for testing); when given, ``source`` is only recorded in the result meta.

    Returns ``{"ok", "selection_ok", "part_class", "spec", "counts", "meets",
    "marginal", "fails", "ranked", "best", "rationale", ...}``. ``ok`` says the
    triage ran; ``selection_ok`` is the verdict: the best part meets every
    constraint, ``None`` when the spec has none (#589). Partition entries carry
    the candidate plus its full ``evaluation`` (every check, every violated
    constraint) and, for a regulator, ``output`` (fixed or adjustable, and what it
    can produce); ranked entries add ``rank`` and ``why_over_next``. ``best``
    is the top-ranked survivor — directly consumable by
    ``mpn_resolver``/``generate_part`` (it is the listing dict itself).

    ``ranking`` (#460) orders the survivors: ``"lexicographic"`` (default —
    the priorities in turn; the output is unchanged), ``"weighted"`` or
    ``"pareto"`` (:mod:`triage_scoring`). The latter two add a ``ranking``
    block stating each attribute's direction, scale and missing-value policy,
    and per-row ``attributes`` (value, margin, score). ``weights`` maps
    attributes to weights (weighted) or picks the axes (pareto).

    ``alternates_for`` (a part record — the out-of-stock or single-source
    part) adds ``alternates``: every candidate classified drop_in /
    footprint_compatible / functional / no against it by
    :func:`~silkrein.parts.footprints.alternates.find_alternates`, with the
    spec's constraints as the parameter requirement (#461).

    ``electrical_characteristics`` (#462) is a directory or file of
    ``kicad_mcp.electrical_characteristics/1`` tables, a parsed table, or a
    list of those: a candidate with a table has its fields read from it
    (:mod:`.triage_datasheet`), every entry carries ``field_sources``, and the
    result a ``datasheet`` summary.

    A ``board`` in the spec, or a constraint, priority or weight on ``power_loss``,
    ``junction_temperature`` or ``junction_margin`` (#594), adds each entry's loss at the
    operating point and its junction temperature on that board (:mod:`.triage_thermal`).
    ``part_thermal`` gives, by MPN, what no listing does: the exposed pad, θJC(bottom), the
    junction limit, efficiency curves (:mod:`.triage_board`). ``board_solver`` is the board
    model; this package cannot import one, so without it the temperature stays unknown.
    Where heat matters and no junction temperature is asked for, one warning says so and
    names what to give (:mod:`.triage_heat`). A candidate of a switching class whose listing
    says that it is a linear regulator is named in ``warnings`` and has a linear part's loss
    (:mod:`.triage_linear`).
    ``curves`` is a directory or file of digitised plots (``kicad_mcp.curves/1``, #593): a
    converter's loss is read off its efficiency curve at the operating point.

    ``inspect`` is called with what was judged (:class:`Judged`): the result leaves out the
    values of the fields that no constraint names, and ``compare_parts`` (#597) shows them.

    A ``build`` in the spec (#579) prices every candidate for that many boards:
    each ranked row gains ``purchase`` (need, orders, cost per board, leftover,
    stock across vendors) and price and stock are judged at that quantity
    (:mod:`.triage_purchase`). Without one the result carries ``price_basis``,
    whose ``best_at_quantity`` lists the best part of a build of 10, 100, 1,000
    or 10,000 pieces wherever it is another one, and a warning that names each
    such part once, at the first quantity it wins, or says why that was not
    checked. Prices in several currencies without rates are left out of the
    ranking with a warning, or refused (``reason``:
    ``"currencies_not_comparable"``) when the spec asks for price.
    """
    try:
        req = spec if isinstance(spec, PartRequirement) \
            else PartRequirement.from_dict(spec)
    except ValueError as exc:
        return {"ok": False, "error": f"invalid spec: {exc}{misplaced_key_hint(spec)}"}
    if req.part_class not in CLASS_ATTRIBUTE_MAPS:
        known = ", ".join(sorted(CLASS_ATTRIBUTE_MAPS))
        return {"ok": False,
                "error": f"unknown part_class {req.part_class!r} "
                         f"(known: {known})",
                "part_classes": {name: cmap["display"]
                                 for name, cmap in sorted(CLASS_ATTRIBUTE_MAPS.items())}}
    field_error = unknown_constraint_error(
        req, with_datasheets=electrical_characteristics is not None)
    if field_error:
        return field_error
    ranking_error = _ranking_problem(req, ranking, weights,
                                     electrical_characteristics is not None)
    if ranking_error:
        return ranking_error

    src = (source or "digikey").strip().lower()
    if src not in VALID_SOURCES:
        return {"ok": False,
                "error": f"unknown source {src!r} "
                         f"(known: {', '.join(VALID_SOURCES)})"}

    source_meta: dict = {}
    if candidates is None:
        limit = max(1, int(limit))
        candidates, source_meta = _pull_candidates(req, src, backend_factory, limit, ranking)
        if candidates is None:
            return source_meta

    ec_tables, ec_problems = (load_tables(electrical_characteristics)
                              if electrical_characteristics is not None else ([], []))
    ec_tables, ec_merged = merge_same_part(ec_tables)
    candidates = [_candidate_to_dict(c) for c in candidates]
    currency, price_usable, problem = currency_plan(
        req, candidates, _price_asked(req, weights))
    if problem and _price_asked(req, weights):
        return {"ok": False, "error": problem, "reason": "currencies_not_comparable"}
    ask, req = req, build_floor(req)
    asked = _asked_fields(req, weights)
    try:
        thermal, curve_problems = thermal_check(req, ec_tables, asked, part_thermal,
                                                board_solver, curves, candidates)
    except ValueError as exc:
        return {"ok": False, "error": f"invalid part_thermal: {exc}"}
    entries = _evaluate_candidates(req, candidates, ec_tables, currency, thermal, asked)

    partition: dict[str, list[dict]] = {
        status: [e for e in entries if e["evaluation"].status == status]
        for status in ("meets", "marginal", "fails")}

    priorities = [p for p in _effective_priorities(req)
                  if price_usable or p != "price"]

    def _entry_dict(e: dict) -> dict:
        return {"candidate": e["listing"],
                "evaluation": e["evaluation"].to_dict(),
                "field_sources": e["field_sources"],
                **({"output": e["output"]} if e["output"] else {}),
                **({"thermal": e["thermal"]} if "thermal" in e else {}),
                **({"purchase": e["purchase"]} if e["purchase"] else {})}

    def _order(some: list[dict], by: PartRequirement) -> tuple:
        return _order_survivors(some, by, priorities, ranking, weights)

    survivors, winners, whys, extras, ranking_meta = _order(
        partition["meets"] + partition["marginal"], req)
    listed, fails_listed = _shown(survivors, partition["fails"], source_meta, limit)
    shown = {id(e) for e in listed}

    ranked_out = [{**_entry_dict(e), "rank": i, "why_over_next": why, **extra}
                  for i, (e, why, extra) in enumerate(
                      zip(survivors, whys, extras, strict=True), start=1)
                  if id(e) in shown]

    price_extras: dict = {}
    if not price_usable:
        price_extras = {"warnings": [problem]}
    elif _nothing_to_buy(candidates):
        price_extras = {} if req.build is not None or not entries else {"price_basis": {
            "basis": "none", "note": "no candidate has a price, a stock figure or a minimum "
                                     "order, so nothing was ranked on them"}}
    elif req.build is None and entries:
        price_extras = _one_off_price(currency, winners, *_best_for_builds(
            ask, candidates, ec_tables, thermal, _order, asked))
    thermal_out, thermal_warnings = thermal_extras(
        thermal, req, survivors, asked, candidates)
    warnings = [*coverage_warnings(source_meta), *supply_warnings(ask, survivors, winners),
                *price_extras.pop("warnings", []), *_rail_warnings(req, listed),
                *linear_warnings(req, entries),
                *no_point_warnings(req, listed, asked), *unstated_warnings(req, listed),
                *fit_warnings(req, listed),
                *gain_warnings(req, listed), *bias_warnings(req, listed),
                *condition_warnings(req, listed, asked),
                *set_aside_warnings(
                    req, survivors, winners, list(dict.fromkeys([*priorities, *(weights or {})])),
                    # on copies: an order notes in each part how it ties
                    lambda some: _order([{**e} for e in some], req)[1]), *ec_merged,
                *table_notes(candidates, ec_tables), *thermal_warnings,
                *heat_warnings(req, thermal, ec_tables, survivors, asked), *curve_problems,
                *_default_order_warning(req, ranking, priorities, survivors)]
    if inspect is not None:
        inspect(Judged(req, entries, survivors, winners, priorities, currency, warnings))

    return {
        "ok": True,
        "selection_ok": _selection_ok(survivors, req),
        "part_class": req.part_class,
        "spec": ask.to_dict(),
        "priorities": priorities,
        "counts": {"candidates": len(entries),
                   "meets": len(partition["meets"]),
                   "marginal": len(partition["marginal"]),
                   "fails": len(partition["fails"])},
        "meets": [_entry_dict(e) for e in partition["meets"] if id(e) in shown],
        "marginal": [_entry_dict(e) for e in partition["marginal"] if id(e) in shown],
        "fails": [_entry_dict(e) for e in fails_listed],
        "ranked": ranked_out,
        "best": survivors[0]["listing"] if len(winners) == 1 else None,
        "rationale": _rationale(survivors, winners, whys[0] if whys else None),
        **price_extras,
        **({"warnings": warnings} if warnings else {}),
        **thermal_out,
        **vocabulary_extras(req.part_class, entries),
        **({"ranking": ranking_meta} if ranking_meta else {}),
        **({"source": source_meta} if source_meta else {}),
        **({"alternates": _alternates(alternates_for, entries, req)}
           if alternates_for is not None else {}),
        **({"datasheet": _datasheet_summary(entries, ec_tables, ec_problems)}
           if electrical_characteristics is not None else {}),
    }


def _evaluate_candidates(req: PartRequirement, candidates: list,
                         ec_tables: list, currency: str,
                         thermal: ThermalCheck | None = None,
                         asked: Collection[str] = ()) -> list[dict]:
    """One entry per candidate: its fields (a datasheet table's over the
    distributor's, #462), where each came from, and its evaluation.

    ``listing`` is the record as given; ``candidate`` is what is judged and
    ranked, with the build's price and stock in it (``purchase``, #579)."""
    entries: list[dict] = []
    for index, listing in enumerate(candidates):
        cand, purchase = purchase_view(req, listing, currency)
        fields, field_sources, evaluation = evaluate_with_tables(req, cand, ec_tables)
        if "package" in field_sources:
            size = package_size(fields.get("package_raw") or fields.get("package"))
            field_sources["package"].update(area_mm2=size.area, area_from=size.source)
        annotate_checks(evaluation, purchase)
        entries.append({"candidate": cand, "listing": listing,
                        "purchase": purchase, "fields": fields,
                        "field_sources": field_sources, "evaluation": evaluation,
                        "output": describe_output(fields)})
        add_sizes(req, entries[-1], asked)
        hold_to_fit(req, entries[-1])
        if thermal is not None:
            thermal.judge(index, entries[-1])
    return entries


def _alternates(original: dict, entries: list[dict],
                req: PartRequirement) -> dict:
    from silkrein.parts.footprints.alternates import find_alternates

    # a replacement is judged against the original part's own fields, not on the board's
    # temperature or on a size limit, which the triage itself has judged
    computed = [c for c in req.constraints if c.field in {**COMPUTED_FIELDS, **SIZE_FIELDS}]
    out = find_alternates(original, [e["listing"] for e in entries], part_class=req.part_class,
                          requirement=replace(req, constraints=[
                              c for c in req.constraints if c not in computed]))
    if computed:
        out["not_compared"] = [f"{c.field} {c.required_display()}" for c in computed]
    return out


def _datasheet_summary(entries: list[dict], tables: list, problems: list[str]) -> dict:
    """Which candidates read datasheet values, and from which tables."""
    used: dict[str, list[str]] = {}
    for e in entries:
        fields = sorted(f for f, s in e["field_sources"].items()
                        if s.get("source") == "datasheet")
        if fields:
            used[str(e["candidate"].get("mpn") or "?")] = fields
    unreviewed = sorted({s["mpn"] for e in entries for s in e["field_sources"].values()
                         if s.get("source") == "datasheet" and not s.get("reviewed")})
    return {"tables": len(tables), "problems": problems, "fields_by_candidate": used,
            **({"warning": "values from an unreviewed datasheet extraction (LLM) are "
                           "in use for " + ", ".join(unreviewed) + "; read the table "
                           "and set \"reviewed\": true once checked"}
               if unreviewed else {})}
