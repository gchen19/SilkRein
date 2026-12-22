"""Candidate ingestion, keyword derivation, default backends, and the MCP-facing ``triage_parts``.

Split out of :mod:`triage` (SR-1683); re-exported there.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any, Optional

from silkroute.parts.footprints.triage_attributes import (
    CLASS_ATTRIBUTE_MAPS,
    extract_fields,
)
from silkroute.parts.footprints.triage_checks import (
    evaluate_candidate,
)
from silkroute.parts.footprints.triage_datasheet import (
    apply_datasheet_checks,
    datasheet_fields,
    load_tables,
)
from silkroute.parts.footprints.triage_model import (
    PartRequirement,
)
from silkroute.parts.footprints.triage_packages import (
    normalize_package,
)
from silkroute.parts.footprints.triage_ranking import (
    _SPECIAL_PRIORITIES,
    _effective_priorities,
    _rank_key,
    _why_over_next,
)
from silkroute.parts.footprints.triage_scoring import (
    rank_survivors,
    validate_ranking,
)
from silkroute.parts.footprints.triage_vocabulary import (
    unknown_constraint_error,
    vocabulary_extras,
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
    from silkroute.parts.footprints.digikey import DigiKeyBackend
    return DigiKeyBackend()


def _default_mouser_backend():
    from silkroute.parts.footprints.mouser import MouserBackend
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

def _order_survivors(survivors: list[dict], req: PartRequirement,
                     priorities: list[str], ranking: str,
                     weights: dict | None) -> tuple:
    """``(survivors, whys, row extras, ranking meta)`` for one ``ranking``.

    The lexicographic path is the pre-#460 code, unchanged: ``survivors``
    arrive sorted by ``_rank_key`` and no extras or meta are added.
    """
    if ranking == "lexicographic":
        whys = [_why_over_next(e, survivors[i + 1], priorities, req)
                if i + 1 < len(survivors) else "last ranked survivor"
                for i, e in enumerate(survivors)]
        return survivors, whys, [{} for _ in survivors], None
    rows, meta = rank_survivors(survivors, req, priorities, ranking, weights)
    return ([r["entry"] for r in rows], [r["why"] for r in rows],
            [r["extra"] for r in rows], meta)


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
) -> dict:
    """Triage candidates against a requirement spec → explainable partition.

    ``spec`` is a :class:`PartRequirement` or its dict interchange form.
    ``candidates`` are PartListing-shaped dicts (or PartListings); when
    omitted, a distributor keyword search derived from the spec supplies them
    (guarded: missing creds return a structured error, never raise).

    ``source`` selects the pull backend when ``candidates`` is omitted:
    ``"digikey"`` (default) or ``"mouser"``. Both expose the same
    ``available()`` + ``search_parts()`` surface, so the partitioned result
    shape is identical. ``backend_factory`` overrides source selection (used
    for testing); when given, ``source`` is only recorded in the result meta.

    Returns ``{"ok", "part_class", "spec", "counts", "meets", "marginal",
    "fails", "ranked", "best", "rationale", ...}``. Partition entries carry
    the candidate plus its full ``evaluation`` (every check, every violated
    constraint); ranked entries add ``rank`` and ``why_over_next``. ``best``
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
    :func:`~silkroute.parts.footprints.alternates.find_alternates`, with the
    spec's constraints as the parameter requirement (#461).

    ``electrical_characteristics`` (#462) is a directory or file of
    ``kicad_mcp.electrical_characteristics/1`` tables, a parsed table, or a
    list of those: a candidate with a table has its fields read from it
    (:mod:`.triage_datasheet`), every entry carries ``field_sources``, and the
    result a ``datasheet`` summary.
    """
    try:
        req = spec if isinstance(spec, PartRequirement) \
            else PartRequirement.from_dict(spec)
    except ValueError as exc:
        return {"ok": False, "error": f"invalid spec: {exc}"}
    if req.part_class not in CLASS_ATTRIBUTE_MAPS:
        known = ", ".join(sorted(CLASS_ATTRIBUTE_MAPS))
        return {"ok": False,
                "error": f"unknown part_class {req.part_class!r} "
                         f"(known: {known})"}
    field_error = unknown_constraint_error(
        req, with_datasheets=electrical_characteristics is not None)
    if field_error:
        return field_error
    class_fields = {s.field for s in
                    CLASS_ATTRIBUTE_MAPS[req.part_class]["fields"]}
    unknown_pri = [p for p in req.priorities
                   if p not in _SPECIAL_PRIORITIES
                   and p not in class_fields
                   and not any(c.field == p for c in req.constraints)]
    if unknown_pri:
        return {"ok": False,
                "error": "priorities name unknown fields: "
                         + ", ".join(unknown_pri)}
    ranking_error = validate_ranking(
        ranking, weights, class_fields | set(_SPECIAL_PRIORITIES)
        | {c.field for c in req.constraints})
    if ranking_error:
        return {"ok": False, "error": ranking_error}

    src = (source or "digikey").strip().lower()
    if src not in VALID_SOURCES:
        return {"ok": False,
                "error": f"unknown source {src!r} "
                         f"(known: {', '.join(VALID_SOURCES)})"}

    source_meta: dict = {}
    if candidates is None:
        keywords = derive_search_keywords(req)
        source_meta["query"] = keywords
        source_meta["source"] = src
        try:
            backend = (backend_factory() if backend_factory is not None
                       else _default_backend_for(src))
        except Exception as exc:  # noqa: BLE001 — init failure is a diagnostic
            return {"ok": False,
                    "error": f"{src} backend init failed: {exc}",
                    "query": keywords}
        avail, reason = backend.available()
        if not avail:
            return {"ok": False,
                    "error": f"no candidates given and {src} is "
                             f"unavailable: {reason}",
                    "query": keywords,
                    "hint": "pass candidates=[...] (PartListing dicts) to "
                            "triage offline"}
        listings, meta = backend.search_parts(keywords, limit=limit)
        if meta.get("error"):
            return {"ok": False,
                    "error": f"{src} search failed: {meta['error']}",
                    "query": keywords}
        source_meta.update({k: meta[k] for k in ("total", "returned")
                            if k in meta})
        candidates = listings

    ec_tables, ec_problems = (load_tables(electrical_characteristics)
                              if electrical_characteristics is not None else ([], []))
    entries = _evaluate_candidates(req, candidates, ec_tables)

    partition: dict[str, list[dict]] = {"meets": [], "marginal": [], "fails": []}
    for e in entries:
        partition[e["evaluation"].status].append(e)

    priorities = _effective_priorities(req)
    survivors = sorted(partition["meets"] + partition["marginal"],
                       key=lambda e: _rank_key(e, priorities, req))

    def _entry_dict(e: dict) -> dict:
        return {"candidate": e["candidate"],
                "evaluation": e["evaluation"].to_dict(),
                "field_sources": e["field_sources"]}

    survivors, whys, extras, ranking_meta = _order_survivors(
        survivors, req, priorities, ranking, weights)

    ranked_out: list[dict] = []
    for i, e in enumerate(survivors):
        row = _entry_dict(e)
        row["rank"] = i + 1
        row["why_over_next"] = whys[i]
        row.update(extras[i])
        ranked_out.append(row)

    best = survivors[0] if survivors else None
    if best is None:
        rationale = "no candidate meets or comes close to the spec"
    else:
        mpn = best["candidate"].get("mpn") or "?"
        head = f"{mpn}: {best['evaluation'].status}"
        rationale = head if len(survivors) < 2 else f"{head}; {whys[0]}"

    return {
        "ok": True,
        "part_class": req.part_class,
        "spec": req.to_dict(),
        "priorities": priorities,
        "counts": {"candidates": len(entries),
                   "meets": len(partition["meets"]),
                   "marginal": len(partition["marginal"]),
                   "fails": len(partition["fails"])},
        "meets": [_entry_dict(e) for e in partition["meets"]],
        "marginal": [_entry_dict(e) for e in partition["marginal"]],
        "fails": [_entry_dict(e) for e in partition["fails"]],
        "ranked": ranked_out,
        "best": best["candidate"] if best else None,
        "rationale": rationale,
        **vocabulary_extras(req.part_class, entries),
        **({"ranking": ranking_meta} if ranking_meta else {}),
        **({"source": source_meta} if source_meta else {}),
        **({"alternates": _alternates(alternates_for, entries, req)}
           if alternates_for is not None else {}),
        **({"datasheet": _datasheet_summary(entries, ec_tables, ec_problems)}
           if electrical_characteristics is not None else {}),
    }


def _evaluate_candidates(req: PartRequirement, candidates: list,
                         ec_tables: list) -> list[dict]:
    """One entry per candidate: its fields (a datasheet table's over the
    distributor's, #462), where each came from, and its evaluation."""
    entries: list[dict] = []
    for c in candidates:
        cand = _candidate_to_dict(c)
        fields = extract_fields(req.part_class, cand)
        fields, field_sources = datasheet_fields(req, cand, fields, ec_tables)
        evaluation = apply_datasheet_checks(
            req, evaluate_candidate(req, cand, fields), fields, field_sources)
        entries.append({"candidate": cand, "fields": fields,
                        "field_sources": field_sources, "evaluation": evaluation})
    return entries


def _alternates(original: dict, entries: list[dict],
                req: PartRequirement) -> dict:
    from silkroute.parts.footprints.alternates import find_alternates

    return find_alternates(original, [e["candidate"] for e in entries],
                           part_class=req.part_class, requirement=req)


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
