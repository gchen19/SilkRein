"""DigiKey Product Search V4 parametric push-down (issue SR-368).

DigiKey's keyword search can filter server-side, but **not** by free-text
parameter name/value — its filter API keys on numeric ``ParameterId`` +
``ValueId``. So a faithful push-down needs a resolution layer that turns our
triage ``Constraint``s into a DigiKey ``ParameterFilterRequest``.

The insight that avoids a fabricated id table: DigiKey returns a
``FilterOptions`` block on any keyword call, listing each parameter (with its
``ParameterId`` + display name) and the value *buckets* available for the
result set (each with a ``ValueId`` + display text). Our triage
``CLASS_ATTRIBUTE_MAPS`` already records, per canonical field, the DigiKey
parameter *display names* (``flash_kb`` → ``"Program Memory Size"``) and a
parser. So the flow is:

    keyword call → read FilterOptions → for each Constraint, match its field's
    DigiKey parameter name against the returned parameters, then pick the
    value buckets that SATISFY the constraint (reusing triage's own evaluator,
    so the server-side selection is identical to the client-side pass) →
    submit a second keyword call with those ParameterId/ValueId selections.

No ``ParameterId``/``ValueId`` is hardcoded — every id is read live from the
FilterOptions of the same query, so nothing goes stale. The only "curated
data" is the field→parameter-name map, which already exists in triage.

**Safety (no silent drop).** A value bucket is selected when triage does NOT
mark it ``fails`` (i.e. ``meets`` or ``marginal``) — exactly the set the
client-side pass in ``find_parts_all`` keeps — so a server push never drops a
part the client would have kept. A constraint is pushed only when its filter
*strictly narrows* (some buckets fail, ≥1 passes); otherwise it is left to the
client-side pass and reported as residual. ``find_parts_all`` always re-applies
every constraint client-side over the merged candidates, so residuals are
enforced regardless.

The FilterOptions response schema is parsed defensively (several key spellings
tolerated) because it is captured from DigiKey docs, not a live round-trip in
CI — the live path carries a deselected marker like ``freerouting``/``openems``
(same convention as SR-331's UNVERIFIED parametric classes). The request's shape is
the one of DigiKey's published OpenAPI document (Product Search v4): one
``ParameterFilterRequest`` object with the category the parameters belong to and
their ``ParameterFilters``. It has not been sent to the live service from here.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from silkrein.core.pin_limits import normalize_mpn

# --- FilterOptions parsing ---------------------------------------------------

# Tolerated key spellings for the DigiKey V4 keyword-response FilterOptions
# block (UNVERIFIED against live — pinned fixtures drive the tests).
_FILTEROPTS_KEYS = ("FilterOptions", "filterOptions")
_PARAMFILTER_KEYS = ("ParametricFilters", "ParameterFilters", "Parameters")
_PARAM_ID_KEYS = ("ParameterId", "Id", "ParameterID")
_PARAM_NAME_KEYS = ("ParameterName", "Parameter", "Name")
_VALUES_KEYS = ("FilterValues", "Buckets", "Values")
_VALUE_ID_KEYS = ("ValueId", "Id", "ValueID")
_VALUE_TEXT_KEYS = ("ValueName", "ParameterValue", "Value", "ValueText")


def _first(d: dict, keys: tuple[str, ...]) -> Any:
    for k in keys:
        if k in d and d[k] not in (None, ""):
            return d[k]
    return None


def parse_filter_options(raw: dict) -> list[dict]:
    """Extract normalized parametric filters from a keyword-search response.

    Returns ``[{"parameter_id", "name", "values": [{"id", "text"}, ...]}, …]``, each
    with its ``category_id`` where the response names one.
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
                        **({"category_id": str(cid)} if cid is not None else {})})
    return out


# --- constraint → ParameterFilterRequest -------------------------------------

def _norm(s: str) -> str:
    return str(s).strip().casefold()


def build_parameter_filter_requests(
    part_class: str, constraints: list, filter_options: list[dict],
) -> tuple[list[dict], list[str], list[str]]:
    """Translate triage ``Constraint``s → DigiKey ``ParameterFilters``.

    ``filter_options`` is the output of :func:`parse_filter_options` for the
    same keyword query. Returns ``(requests, pushed, residual)``:

    - ``requests`` — DigiKey ``ParameterFilters`` entries
      (``{"ParameterId", "FilterValues": [{"Id"}, …]}``), one per pushed field.
    - ``pushed`` — canonical field names filtered server-side.
    - ``residual`` — canonical field names left to the client-side pass (no
      matching DigiKey parameter, or the filter wouldn't strictly narrow).

    A bucket is kept when triage does not mark it ``fails`` (the same rule the
    client pass uses), and a field is pushed only when its filter strictly
    narrows the offered buckets — so a push never over-drops.
    """
    from silkrein.parts.footprints import triage
    from silkrein.parts.footprints.triage_directions import SETTABLE_FIELDS

    cmap = triage.CLASS_ATTRIBUTE_MAPS.get(part_class)
    if not cmap:
        # Unknown class: nothing to map — everything is client-side.
        return [], [], [str(getattr(c, "field", "?")) for c in constraints]

    # canonical field -> the DigiKey parameter display names triage expects.
    field_attrs: dict[str, tuple[str, ...]] = {
        spec.field: tuple(spec.attributes) for spec in cmap["fields"]
    }
    # normalized DigiKey parameter name -> the FilterOptions entry.
    by_name: dict[str, dict] = {_norm(p["name"]): p for p in filter_options}

    requests: list[dict] = []
    pushed: list[str] = []
    residual: list[str] = []

    for con in constraints:
        field = getattr(con, "field", None)
        attrs = field_attrs.get(field)
        param = None
        if attrs:
            for a in attrs:
                param = by_name.get(_norm(a))
                if param is not None:
                    break
        if param is None:
            residual.append(str(field))
            continue

        # Pick the value buckets that satisfy THIS constraint, reusing triage's
        # own evaluator so server selection == client selection. A bucket is
        # kept unless triage says it fails (meets|marginal both survive).
        req = triage.PartRequirement(part_class=part_class, constraints=[con])
        keep_ids: list[str] = []
        for v in param["values"]:
            # A bucket shows one parameter, so "0.6V" may be an adjustable
            # part's reference: only a voltage above the rail rules a part out.
            fake = {"mpn": "?", "parameters": {
                param["name"]: v["text"],
                **({"Output Type": "Adjustable"} if field in SETTABLE_FIELDS else {})}}
            if triage.evaluate_candidate(req, fake).status != "fails":
                keep_ids.append(v["id"])

        # Push only when the filter strictly narrows (some fail, ≥1 passes).
        if keep_ids and len(keep_ids) < len(param["values"]):
            requests.append({
                "ParameterId": param["parameter_id"],
                "FilterValues": [{"Id": vid} for vid in keep_ids],
            })
            pushed.append(str(field))
        else:
            residual.append(str(field))

    return requests, pushed, residual


def _one_category(part_class: str, constraints: list, filter_options: list[dict]) -> list[dict]:
    """The parameters of the one category that has most of the constrained fields. A
    request names a single category, and two may each have a ``Voltage - Supply`` with
    ids of its own."""
    from silkrein.parts.footprints import triage

    wanted = {_norm(a) for spec in triage.CLASS_ATTRIBUTE_MAPS[part_class]["fields"]
              if spec.field in {c.field for c in constraints} for a in spec.attributes}
    groups: dict[str | None, list[dict]] = {}
    for p in filter_options:
        groups.setdefault(p.get("category_id"), []).append(p)
    return max(groups.values(), default=[],
               key=lambda ps: len(wanted & {_norm(p["name"]) for p in ps}))


def build_filter_request(
    part_class: str, constraints: list, filter_options: list[dict],
) -> tuple[dict | None, list[str], list[str]]:
    """``(FilterOptionsRequest or None, pushed, residual)`` for the constraints: what
    :func:`build_parameter_filter_requests` finds, in the shape DigiKey takes."""
    options = _one_category(part_class, constraints, filter_options)
    filters, pushed, residual = build_parameter_filter_requests(
        part_class, constraints, options)
    if not filters:
        return None, pushed, residual
    category = options[0].get("category_id")
    return {"ParameterFilterRequest": {
        **({"CategoryFilter": {"Id": category}} if category is not None else {}),
        "ParameterFilters": filters}}, pushed, residual


@dataclass
class FilteredSearch:
    """What :func:`filtered_search` read and asked."""

    listings: list                  # of the filtered call, or of the first one without it
    meta: dict                      # that call's
    refused: list = field(default_factory=list)     # the first call's that the filter removed
    filtered: str = "client"        # "server" | "partial" | "client"
    pushed: list[str] = field(default_factory=list)
    residual: list[str] = field(default_factory=list)
    request: dict | None = None     # the FilterOptionsRequest that is in force
    keyword_total: int | None = None
    calls: int = 1
    problem: str | None = None      # why the filtered call was not used


def filtered_search(backend: Any, keywords: str, *, part_class: str, constraints: list,
                    **ask: Any) -> FilteredSearch:
    """Search DigiKey by keyword, then again with every constraint it can filter on.

    The one push-down of ``find_parts_all`` and of ``triage_parts``' own search. ``ask``
    goes to both calls (``limit``, ``manufacturer``), but ``sort`` only to the filtered
    one. When the second call fails the first one's listings stand; when the first fails
    its ``meta`` has the ``error``."""
    sort = ask.pop("sort", None)
    listings, meta = backend.search_parts(keywords, **ask)
    out = FilteredSearch(listings, meta, keyword_total=meta.get("total"))
    if meta.get("error"):
        return out
    request, out.pushed, out.residual = build_filter_request(
        part_class, constraints, meta.get("filter_options") or [])
    if request is None:
        return out
    out.calls = 2
    found, found_meta = backend.search_parts(
        keywords, **ask, filter_request=request, **({"sort": sort} if sort else {}))
    if found_meta.get("error"):
        out.problem = str(found_meta["error"])
        return out
    kept = {normalize_mpn(_mpn(li)) for li in found}
    out.refused = [li for li in listings if normalize_mpn(_mpn(li)) not in kept]
    out.listings, out.meta, out.request = found, found_meta, request
    out.filtered = "partial" if out.residual else "server"
    return out


def _mpn(listing: Any) -> str:
    return str((listing.get("mpn") if isinstance(listing, dict) else listing.mpn) or "")


__all__ = ["FilteredSearch", "build_filter_request", "build_parameter_filter_requests",
           "filtered_search", "parse_filter_options"]
