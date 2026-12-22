"""DigiKey Product Search V4 parametric push-down (issue SR-368).

DigiKey's keyword search can filter server-side, but **not** by free-text
parameter name/value — its filter API keys on numeric ``ParameterId`` +
``ValueId``. So a faithful push-down needs a resolution layer that turns our
triage ``Constraint``s into DigiKey ``ParameterFilterRequests``.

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
(same convention as SR-331's UNVERIFIED parametric classes).
"""
from __future__ import annotations

from typing import Any, Optional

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

    Returns ``[{"parameter_id", "name", "values": [{"id", "text"}, ...]}, …]``.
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
            out.append({"parameter_id": pid, "name": str(name), "values": values})
    return out


# --- constraint → ParameterFilterRequests ------------------------------------

def _norm(s: str) -> str:
    return str(s).strip().casefold()


def build_parameter_filter_requests(
    part_class: str, constraints: list, filter_options: list[dict],
) -> tuple[list[dict], list[str], list[str]]:
    """Translate triage ``Constraint``s → DigiKey ``ParameterFilterRequests``.

    ``filter_options`` is the output of :func:`parse_filter_options` for the
    same keyword query. Returns ``(requests, pushed, residual)``:

    - ``requests`` — DigiKey ``ParameterFilterRequests`` entries
      (``{"ParameterId", "FilterValues": [{"Id"}, …]}``), one per pushed field.
    - ``pushed`` — canonical field names filtered server-side.
    - ``residual`` — canonical field names left to the client-side pass (no
      matching DigiKey parameter, or the filter wouldn't strictly narrow).

    A bucket is kept when triage does not mark it ``fails`` (the same rule the
    client pass uses), and a field is pushed only when its filter strictly
    narrows the offered buckets — so a push never over-drops.
    """
    from silkroute.parts.footprints import triage
    from silkroute.parts.footprints.triage_directions import SETTABLE_FIELDS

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


__all__ = ["parse_filter_options", "build_parameter_filter_requests"]
