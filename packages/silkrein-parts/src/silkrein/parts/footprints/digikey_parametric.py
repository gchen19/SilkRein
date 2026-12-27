"""DigiKey Product Search V4 parametric push-down (issue SR-368).

DigiKey's keyword search can filter server-side, but **not** by free-text
parameter name/value — its filter API keys on numeric ``ParameterId`` +
``ValueId``. So a faithful push-down needs a resolution layer that turns our
triage ``Constraint``s into a DigiKey ``ParameterFilterRequest``.

The insight that avoids a fabricated id table: DigiKey returns a
``FilterOptions`` block, listing each parameter (with its
``ParameterId`` + display name) and the value *buckets* available for the
result set (each with a ``ValueId`` + display text) — but only for a search inside
one category (#886, seen live: a plain keyword search lists the makers alone). Our triage
``CLASS_ATTRIBUTE_MAPS`` already records, per canonical field, the DigiKey
parameter *display names* (``flash_kb`` → ``"Program Memory Size"``) and a
parser. So the flow is:

    keyword call → the category that most hits are in → the same call inside that
    category → read FilterOptions → for each Constraint, match its field's
    DigiKey parameter name against the returned parameters, then pick the
    value buckets that SATISFY the constraint (reusing triage's own evaluator,
    so the server-side selection is identical to the client-side pass) →
    submit another keyword call with those ParameterId/ValueId selections.

No ``ParameterId``/``ValueId`` is hardcoded — every id is read live from the
FilterOptions of the same query, so nothing goes stale. The only "curated
data" is the field→parameter-name map, which already exists in triage.

**Safety (no silent drop).** A value bucket is selected when triage does NOT
mark it ``fails`` (i.e. ``meets`` or ``marginal``) — exactly the set the
client-side pass in ``find_parts_all`` keeps — so a server push drops no part of
the category asked inside that the client would have kept, with one exception: an
unread value of a parameter that DigiKey matches by quantity (``0.1 µF/m``) is
judged by the quantity it starts with, as asking for it brings every part of that
quantity (#886). A part listed so is lost where that fails. Of the other categories
only the first keyword hits are judged: a part further down that would fit is not
seen, and the result names the category. A constraint is pushed only when its filter
*strictly narrows* (some buckets fail, ≥1 passes); otherwise it is left to the
client-side pass and reported as residual. ``find_parts_all`` always re-applies
every constraint client-side over the merged candidates, so residuals are
enforced regardless.

The FilterOptions response schema is parsed defensively (several key spellings
tolerated); no live round-trip runs in CI. The request's shape is
the one of DigiKey's published OpenAPI document (Product Search v4): one
``ParameterFilterRequest`` object with the category the parameters belong to and
their ``ParameterFilters``. Live searches (#886) confirmed both for LDOs, op-amps, bucks
and MLCCs: of the first 50 filtered parts of each none failed a limit, and of the first
keyword hits every one that the filter left out of its category did. No other class was
looked at.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Optional

from silkrein.core.pin_limits import normalize_mpn

# --- FilterOptions parsing ---------------------------------------------------

# Tolerated key spellings for the DigiKey V4 keyword-response FilterOptions
# block. The first of each is the one a live response had (#886).
_FILTEROPTS_KEYS = ("FilterOptions", "filterOptions")
_PARAMFILTER_KEYS = ("ParametricFilters", "ParameterFilters", "Parameters")
_PARAM_ID_KEYS = ("ParameterId", "Id", "ParameterID")
_PARAM_NAME_KEYS = ("ParameterName", "Parameter", "Name")
_VALUES_KEYS = ("FilterValues", "Buckets", "Values")
_VALUE_ID_KEYS = ("ValueId", "Id", "ValueID")
_VALUE_TEXT_KEYS = ("ValueName", "ParameterValue", "Value", "ValueText")
_CATEGORY_ID_KEYS = ("CategoryId", "Id")
#: A parameter of this type is filtered on by its number and unit, and not by the value
#: asked for: "0.1 µF/m" brings every "0.1 µF" (seen live, #886).
_BY_QUANTITY = "UnitOfMeasure"
_LEADING_QUANTITY = re.compile(r"\s*[+-]?\d+(?:\.\d+)?\s*[^\W\d_]+")


def _first(d: dict, keys: tuple[str, ...]) -> Any:
    for k in keys:
        if k in d and d[k] not in (None, ""):
            return d[k]
    return None


def parse_filter_options(raw: dict) -> list[dict]:
    """Extract normalized parametric filters from a keyword-search response.

    Returns ``[{"parameter_id", "name", "values": [{"id", "text"}, ...]}, …]``, each
    with its ``category_id`` where the response names one, and ``by_quantity`` where
    DigiKey matches the parameter's values as quantities.
    Tolerant of missing/renamed keys — an unrecognized shape yields ``[]`` so
    the caller cleanly falls back to keyword-only (no push-down).
    """
    if not isinstance(raw, dict):
        return []
    fo = _first(raw, _FILTEROPTS_KEYS)
    # FilterOptions may be the parametric list itself or an object wrapping it.
    if isinstance(fo, dict):
        pfilters = _first(fo, _PARAMFILTER_KEYS)
    elif isinstance(fo, list):
        pfilters = fo
    else:
        pfilters = None
    if not isinstance(pfilters, list):
        return []

    out: list[dict] = []
    for pf in pfilters:
        if not isinstance(pf, dict):
            continue
        pid = _first(pf, _PARAM_ID_KEYS)
        name = _first(pf, _PARAM_NAME_KEYS)
        if pid is None or not name:
            continue
        raw_values = _first(pf, _VALUES_KEYS) or []
        values: list[dict] = []
        for v in raw_values:
            if not isinstance(v, dict):
                continue
            vid = _first(v, _VALUE_ID_KEYS)
            vtext = _first(v, _VALUE_TEXT_KEYS)
            if vid is None or vtext in (None, ""):
                continue
            values.append({"id": str(vid), "text": str(vtext)})
        if values:
            category = pf.get("Category")
            cid = _first(category, ("Id", "CategoryId")) if isinstance(category, dict) else None
            out.append({"parameter_id": pid, "name": str(name), "values": values,
                        **({"category_id": str(cid)} if cid is not None else {}),
                        **({"by_quantity": True} if pf.get("ParameterType") == _BY_QUANTITY
                           else {})})
    return out


def last_category(product: Any) -> tuple[str, str]:
    """``(id, name)`` of the last category of a product, ``("", "")`` where it has none. It
    names its top category, which holds the one below it."""
    node = product.get("Category") if isinstance(product, dict) else None
    last = "", ""
    while isinstance(node, dict):
        if _first(node, _CATEGORY_ID_KEYS) is not None:
            last = str(_first(node, _CATEGORY_ID_KEYS)), str(node.get("Name") or "")
        node = next(iter(node.get("ChildCategories") or []), None)
    return last


def hit_categories(raw: dict) -> list[dict]:
    """``[{"id", "name", "hits"}, ...]``: the last category of each product of a response,
    commonest first."""
    products = (raw.get("Products") or []) if isinstance(raw, dict) else []
    counts = Counter(last for p in products if (last := last_category(p))[0])
    return [{"id": cid, "name": name, "hits": n} for (cid, name), n in counts.most_common()]


# --- constraint → ParameterFilterRequest -------------------------------------

def _norm(s: str) -> str:
    return str(s).strip().casefold()


#: What a bucket is judged with, beside its own text: nothing, and an adjustable output. A
#: bucket shows one parameter, and "0.6V" may be an adjustable part's reference, or a
#: dropout one that an adjustable part gives at an output voltage it does not name.
_UNSEEN: tuple[dict[str, str], ...] = ({}, {
    "Voltage - Output (Min/Fixed)": "0.1V", "Voltage - Output (Max)": "1000V",
    "Output Type": "Adjustable"})
#: The same for a negative rail, whose "-1.2V" is the end nearest to zero.
_UNSEEN_NEGATIVE = {"Voltage - Output (Min/Fixed)": "-0.1V", "Voltage - Output (Max)": "-1000V",
                    "Output Type": "Adjustable"}


def _attributes(part_class: str, constraints: list) -> dict[str, tuple[str, ...]]:
    """The DigiKey parameter names that triage reads for each constrained field."""
    from silkrein.parts.footprints import triage

    asked = {str(getattr(c, "field", "?")) for c in constraints}
    fields = (triage.CLASS_ATTRIBUTE_MAPS.get(part_class) or {"fields": ()})["fields"]
    return {spec.field: tuple(spec.attributes) for spec in fields if spec.field in asked}


def _kept_values(req: Any, field: str, param: dict) -> list[str]:
    """The ids of ``param``'s values that do not rule a part out on ``field``.

    ``req`` is the whole requirement, as the triage of a part reads it: a dropout given at
    1 A does not fail a part for a project that takes 0.5 A (#886). A value that is not
    read rules nothing out and is kept; of a ``by_quantity`` parameter the quantity it
    starts with is judged instead, as DigiKey returns every part that has that one."""
    from silkrein.parts.footprints import triage

    def fails(seen: dict[str, str]) -> bool:
        checks = [c for c in triage.evaluate_candidate(
            req, {"mpn": "?", "parameters": seen}).checks if c.field == field]
        if param.get("by_quantity") and all(c.actual is None for c in checks):
            start = _LEADING_QUANTITY.match(seen[param["name"]])
            if start and start[0] != seen[param["name"]]:
                return fails({**seen, param["name"]: start[0]})
        return any(c.status == "fails" for c in checks)

    def beside(text: str) -> tuple[dict[str, str], ...]:
        return (*_UNSEEN, _UNSEEN_NEGATIVE) if text.lstrip().startswith(("-", "\N{MINUS SIGN}")) \
            else _UNSEEN

    return [v["id"] for v in param["values"]
            if not all(fails({**b, param["name"]: v["text"]}) for b in beside(v["text"]))]


def build_parameter_filter_requests(
    part_class: str, constraints: list, filter_options: list[dict], operating_point: Any = None,
) -> tuple[list[dict], list[str], list[str]]:
    """Translate triage ``Constraint``s → DigiKey ``ParameterFilters``.

    ``filter_options`` is the output of :func:`parse_filter_options` for the
    same keyword query, ``operating_point`` the requirement's. Returns
    ``(requests, pushed, residual)``:

    - ``requests`` — DigiKey ``ParameterFilters`` entries
      (``{"ParameterId", "FilterValues": [{"Id"}, …]}``), one per parameter: the
      values that every field read from it keeps.
    - ``pushed`` — canonical field names filtered server-side.
    - ``residual`` — canonical field names left to the client-side pass (no
      matching DigiKey parameter, or the filter wouldn't strictly narrow).

    A bucket is kept when triage does not mark it ``fails`` (the same rule the
    client pass uses), and a field is pushed only when its filter strictly
    narrows the offered buckets. So a push over-drops nothing but a part listed with an
    unread ``by_quantity`` value, which :func:`_kept_values` judges by its quantity.
    """
    from silkrein.parts.footprints import triage

    field_attrs = _attributes(part_class, constraints)
    req = triage.PartRequirement(part_class=part_class, constraints=list(constraints),
                                 operating_point=operating_point) if field_attrs else None
    # normalized DigiKey parameter name -> the FilterOptions entry.
    by_name: dict[str, dict] = {_norm(p["name"]): p for p in filter_options}

    kept: dict[Any, list[str]] = {}         # parameter id -> its values to ask for
    pushed: list[str] = []
    residual: list[str] = []
    for name in dict.fromkeys(str(getattr(c, "field", "?")) for c in constraints):
        param = next((by_name[_norm(a)] for a in field_attrs.get(name, ())
                      if _norm(a) in by_name), None)
        if param is None:
            residual.append(name)
            continue
        ids = _kept_values(req, name, param)
        both = [i for i in kept.get(param["parameter_id"], ids) if i in set(ids)]
        # Push only when the filter strictly narrows (some fail, ≥1 passes).
        if both and len(ids) < len(param["values"]):
            kept[param["parameter_id"]] = both
            pushed.append(name)
        else:
            residual.append(name)
    return [{"ParameterId": pid, "FilterValues": [{"Id": i} for i in ids]}
            for pid, ids in kept.items()], pushed, residual


def _one_category(part_class: str, constraints: list, filter_options: list[dict]) -> list[dict]:
    """The parameters of the one category that has most of the constrained fields. A
    request names a single category, and two may each have a ``Voltage - Supply`` with
    ids of its own."""
    wanted = {_norm(a) for names in _attributes(part_class, constraints).values()
              for a in names}
    groups: dict[str | None, list[dict]] = {}
    for p in filter_options:
        groups.setdefault(p.get("category_id"), []).append(p)
    return max(groups.values(), default=[],
               key=lambda ps: len(wanted & {_norm(p["name"]) for p in ps}))


def build_filter_request(
    part_class: str, constraints: list, filter_options: list[dict], operating_point: Any = None,
) -> tuple[dict | None, list[str], list[str]]:
    """``(FilterOptionsRequest or None, pushed, residual)`` for the constraints: what
    :func:`build_parameter_filter_requests` finds, in the shape DigiKey takes."""
    options = _one_category(part_class, constraints, filter_options)
    filters, pushed, residual = build_parameter_filter_requests(
        part_class, constraints, options, operating_point)
    if not filters:
        return None, pushed, residual
    category = options[0].get("category_id")
    return {"ParameterFilterRequest": {
        **({"CategoryFilter": {"Id": category}} if category is not None else {}),
        "ParameterFilters": filters}}, pushed, residual


def _let_through(req: Any, filter_options: list[dict], out: FilteredSearch) -> dict:
    """``{"fields": {field: count}, "of": listings}``, or ``{}``: how many of the filtered
    listings fail each pushed field on a value that was not asked for. There DigiKey did
    not filter as it was understood to (#886)."""
    from silkrein.parts.footprints import triage

    wanted = {f["ParameterId"]: {v["Id"] for v in f["FilterValues"]}
              for f in out.request["ParameterFilterRequest"]["ParameterFilters"]}
    texts: dict[str, set[str]] = {}         # parameter name -> the values asked for
    for p in filter_options:
        if p["parameter_id"] in wanted:
            texts.setdefault(_norm(p["name"]), set()).update(
                v["text"] for v in p["values"] if v["id"] in wanted[p["parameter_id"]])
    attributes = _attributes(req.part_class, req.constraints)
    counts: Counter[str] = Counter()
    for li in out.listings:
        unasked = {_norm(name) for name, text in li.parameters.items()
                   if _norm(name) in texts and text not in texts[_norm(name)]}
        if not unasked:
            continue
        failed = {c.field for c in triage.evaluate_candidate(req, li.to_dict()).checks
                  if c.status == "fails"}
        counts.update(f for f in out.pushed
                      if f in failed and unasked & {_norm(a) for a in attributes[f]})
    return {"fields": dict(counts), "of": len(out.listings)} if counts else {}


@dataclass
class FilteredSearch:
    """What :func:`filtered_search` read and asked."""

    listings: list                  # of the filtered call, or of the first one without it
    meta: dict                      # that call's
    refused: list = field(default_factory=list)     # the first call's that are not in listings
    elsewhere: list = field(default_factory=list)   # of those, the ones of another category
    filtered: str = "client"        # "server" | "partial" | "client"
    pushed: list[str] = field(default_factory=list)
    residual: list[str] = field(default_factory=list)
    request: dict | None = None     # the FilterOptionsRequest that is in force
    keyword_total: int | None = None
    category: dict | None = None    # the one asked inside: name, total, first_hits, of
    calls: int = 1
    problem: str | None = None      # why the filtered call was not used
    let_through: dict = field(default_factory=dict)     # what :func:`_let_through` finds


def _inside_category(backend: Any, keywords: str, out: FilteredSearch, ask: dict) -> list[dict]:
    """The parameters DigiKey lists for the search inside the category that most of the
    first hits are in. A plain keyword search lists none (#886)."""
    categories = out.meta.get("categories") or []
    if not categories:
        return []
    top = categories[0]
    out.calls += 1
    _, meta = backend.search_parts(
        keywords, **{**ask, "limit": 1},
        filter_request={"CategoryFilter": [{"Id": top["id"]}]})
    if meta.get("error"):
        out.problem = str(meta["error"])
        return []
    out.category = {"name": top["name"], "total": meta.get("total"), "first_hits": top["hits"],
                    "of": sum(c["hits"] for c in categories)}
    return meta.get("filter_options") or []


def filtered_search(backend: Any, keywords: str, *, part_class: str, constraints: list,
                    operating_point: Any = None, **ask: Any) -> FilteredSearch:
    """Search DigiKey by keyword, then again with every constraint it can filter on. In
    between, where the first reply lists no parameters, ask for those of one category.

    ``operating_point`` is the requirement's: a value given at another point rules no part out.
    The one push-down of ``find_parts_all`` and of ``triage_parts``' own search. ``ask``
    goes to both calls (``limit``, ``manufacturer``), but ``sort`` only to the filtered
    one. When a later call fails the first one's listings stand; when the first fails
    its ``meta`` has the ``error``."""
    from silkrein.parts.footprints.triage import PartRequirement

    sort = ask.pop("sort", None)
    listings, meta = backend.search_parts(keywords, **ask)
    out = FilteredSearch(listings, meta, keyword_total=meta.get("total"))
    if meta.get("error"):
        return out
    options = meta.get("filter_options") or []
    if not options and _attributes(part_class, constraints):
        options = _inside_category(backend, keywords, out, ask)
    request, out.pushed, out.residual = build_filter_request(
        part_class, constraints, options, operating_point)
    if request is None:
        return out
    out.calls += 1
    found, found_meta = backend.search_parts(
        keywords, **ask, filter_request=request, **({"sort": sort} if sort else {}))
    if found_meta.get("error"):
        out.problem = str(found_meta["error"])
        return out
    kept = {normalize_mpn(_mpn(li)) for li in found}
    out.refused = [li for li in listings if normalize_mpn(_mpn(li)) not in kept]
    if out.category:
        [asked, *_] = meta["categories"]
        out.elsewhere = [li for li in out.refused if li.category_id != asked["id"]]
    out.listings, out.meta, out.request = found, found_meta, request
    out.let_through = _let_through(PartRequirement(
        part_class=part_class, constraints=list(constraints),
        operating_point=operating_point), options, out)
    out.filtered = "partial" if out.residual else "server"
    return out


def _mpn(listing: Any) -> str:
    return str((listing.get("mpn") if isinstance(listing, dict) else listing.mpn) or "")


__all__ = ["FilteredSearch", "build_filter_request", "build_parameter_filter_requests",
           "filtered_search", "hit_categories", "last_category",
           "parse_filter_options"]
