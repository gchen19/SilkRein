"""Spec-driven part triage: requirements → meets/marginal/fails → ranked shortlist.

Issue SR-89: take a technical specification (part class + typed parametric
constraints + package ceiling + availability floor) and triage a candidate
list into an explainable partition plus a ranked shortlist. This is the
selection step *before* ``authoring.mpn_resolver`` — triage derives the
shortlist from the spec; ``mpn_resolver``/``resolve_supply`` (SR-85) then
resolve stock/price/CAD for the winner.

Three layers, all offline-testable:

1. **Requirement model** (:class:`PartRequirement`, :class:`Constraint`) —
   serializes to/from a plain dict with this documented interchange shape
   (sibling issues SR-98/SR-99/SR-100 emit it)::

       {
         "part_class": "ldo",
         "constraints": [
           {"field": "output_voltage",  "op": "==", "value": 3.3, "unit": "V"},
           {"field": "dropout_voltage", "op": "<=", "value": 300, "unit": "mV"},
           {"field": "output_current",  "op": ">=", "value": 500, "unit": "mA"}
         ],
         "package_ceiling": "SOT-23-5",
         "availability": {"min_stock": 1, "lifecycle": "active"},
         "priorities": ["package", "dropout_voltage", "stock"],
         "build": {"boards": 500, "qty_per_board": 2, "attrition_pct": 3},
         "currency": {"base": "USD", "rates": {"EUR": 1.08}},
         "operating_point": {
           "input_voltage":  {"value": 5, "tolerance_pct": 10, "unit": "V"},
           "output_voltage": {"value": 3.3, "unit": "V"},
           "load_current":   {"min": 1, "max": 300, "unit": "mA"},
           "ambient":        {"min": -20, "max": 60, "unit": "C"}},
         "board": {
           "area": {"value": 2500, "unit": "mm2"}, "layers": 4,
           "outer_copper": {"value": 1, "unit": "oz"},
           "inner_copper": {"value": 0.5, "unit": "oz"},
           "vias": {"count": 9, "drill": {"value": 0.3, "unit": "mm"}}}
       }

   A key that is not in this shape is an error at every level (#590).

   ``build`` (optional, #579) judges price and stock at the pieces the run
   needs; ``currency`` (optional) gives rates for a list priced in several.

   ``operating_point`` (optional, #590) is where the project runs the part. Its
   keys are ``supply`` (rail to rail) or ``input_voltage`` (a regulator's),
   ``output_voltage``, ``load_current``, ``frequency``, ``input_common_mode``
   (from the negative rail), ``gate_voltage`` (a MOSFET's, #591) and ``ambient``,
   each one value with an optional ``tolerance_pct``, or a ``min`` and ``max`` that
   must both be covered. Values given there are read before others; one given only
   elsewhere is ``marginal`` (:mod:`.triage_conditions` has the rules). An
   ``output_current >= 300 mA`` without a stated load still means that a dropout
   ``@ 10mA`` is not enough.

   An amplifier's ``closed_loop_gain`` (V/V, no unit; -1 for an inverting stage) is held to
   its ``min_stable_gain``, which only a datasheet gives (:mod:`.triage_stability`). For an
   ``mlcc`` the supply, the input or the output voltage is the one across it, and a class-II
   part's ``capacitance`` is ``marginal`` until its record says what is left there
   (:mod:`.triage_bias`, #713).

   A supply range that is given at 25 °C alone holds where the part operates (#723).

   A constraint on ``switch_current_limit`` may say ``"senses": "peak"`` or ``"valley"``, as
   ``current_limit`` of ``compare_solutions`` does: a limit on the other current, or on one
   that is not said, is then ``marginal`` (#727).

   ``board`` (optional, #594) is what cools the part, for the three fields that are
   computed and not looked up: ``power_loss``, ``junction_temperature`` and
   ``junction_margin`` (:mod:`.triage_thermal`; :mod:`.triage_board` has the shape, and
   that of the ``part_thermal`` argument with what only a part's datasheet says).

   ``height_mm`` and ``area_mm2`` (#595) are fields of every class, in the unit their names
   say, for a ``<=`` limit and for ranking (:mod:`.triage_size`). A limit has no marginal
   band, and an unknown size is marginal and ranks last.

   Ops: ``==`` / ``<=`` / ``>=`` / ``range`` (value ``[lo, hi]``) / ``enum``
   (value ``[allowed, ...]``). ``unit`` normalizes the value (mV → V) so specs
   can be written in whatever unit is natural. ``priorities`` name canonical
   fields and/or the specials ``package`` / ``stock`` / ``price`` /
   ``lifecycle``; a field where neither more nor less is better
   (``output_voltage``) needs a constraint to be ranked on (#577). An operating
   span (``supply_voltage_v``) takes only ``==`` / ``range``, and operating
   limits have no marginal band unless ``tolerance`` is given (#578).
   ``output_voltage == 1.8`` asks whether a regulator can produce 1.8 V: a part
   fixed there and an adjustable part whose range covers it both meet it, and
   each entry's ``output`` says which kind it is (#582).

2. **Constraint engine** — evaluates a candidate's extracted fields against
   every constraint and records a per-constraint check. A candidate *fails*
   iff at least one check fails; it is *marginal* when no check fails but at
   least one is marginal (within the tolerance band, or the candidate is
   **missing the field** — a missing field never silently passes). Every
   reject carries the violated constraint(s): explainability is the contract.

3. **Per-class attribute maps** — data-driven tables (distributor attribute
   name → canonical field + parser), not code per class. The attribute names
   mirror DigiKey Product Search V4 ``ParameterText`` strings as parsed by
   ``digikey._parse_part_listings`` (the ``opamp``/``adc`` names were captured
   from live V4 payloads on 2026-07-11, which are not in this repository). Adding a
   class is a data addition to
   ``CLASS_ATTRIBUTE_MAPS`` (:mod:`.triage_classes`, which says which names are
   unverified), and each field gets its better direction in
   :mod:`.triage_directions`. With datasheet tables, every quantity a table states
   can be constrained and ranked on too (#591).

Ranking orders survivors (meets before marginal; among the marginal, those whose
values all pass but are not all given at the operating point first) by the spec's
priority list, a value given at the operating point before one that is not,
then always by stock desc → price asc → lifecycle → MPN for a deterministic
total order, and emits a "why this one over the next" delta per ranked item.
Without a ``build`` the price is that of ONE piece, and the result says so.

``triage_parts(spec, candidates=None)`` is the MCP-facing entry point:
candidates may be supplied directly (``PartListing``-shaped dicts — fully
offline) or pulled via ``DigiKeyBackend.search_parts`` with a keyword query
derived from the class + ``==``/``enum`` constraints. Missing DigiKey creds
degrade to a structured error, never an exception.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from dataclasses import field as dc_field
from typing import Any, Callable, Optional

__all__ = [
    "Quantity",
    "parse_quantity",
    "parse_range",
    "normalize_package",
    "package_area",
    "package_fits",
    "package_size",
    "Constraint",
    "AvailabilityFloor",
    "PartRequirement",
    "CandidateEvaluation",
    "Check",
    "extract_fields",
    "evaluate_candidate",
    "triage_parts",
    "CLASS_ATTRIBUTE_MAPS",
    "VALID_OPS",
    "DEFAULT_TOLERANCE",
]

# SR-1683: the implementation moved VERBATIM into sibling modules, cut along this
# file's dependency seams (units -> packages -> model -> attributes -> checks
# -> ranking -> surface). Every name it used to define is re-exported so
# ``triage.X`` keeps resolving for every import site. Rebinding a name HERE
# changes nothing the code calls: each sibling binds what it uses at import, so
# a monkeypatch must target the module whose code makes the call (e.g.
# ``triage_surface._default_backend_for``).
# ruff: noqa: F401
from silkrein.parts.footprints.triage_attributes import (
    _FLAG_FALSE,
    _FLAG_TRUE,
    _MEM_KB_PER,
    _MEM_ORG_KMULT,
    _MEM_ORG_RE,
    _MEM_SIZE_RE,
    _SAMPLE_RATE_RE,
    _SI_MULT,
    CLASS_ATTRIBUTE_MAPS,
    AttributeSpec,
    Reading,
    _parse_attribute,
    extract_fields,
    field_readings,
    least_favourable,
    parse_memory_kb,
    stated_quantities,
)
from silkrein.parts.footprints.triage_checks import (
    _LIFECYCLE_FAIL,
    _LIFECYCLE_MARGINAL,
    _STATUS_ORDER,
    CandidateEvaluation,
    Check,
    _candidate_moq,
    _check_availability,
    _check_constraint,
    _interval_check,
    _interval_display,
    _is_interval,
    _numeric_check,
    describe_output,
    evaluate_candidate,
    set_point,
    settle_fields,
)
from silkrein.parts.footprints.triage_model import (
    VALID_OPS,
    AvailabilityFloor,
    Constraint,
    PartRequirement,
    _to_canonical,
)
from silkrein.parts.footprints.triage_packages import (
    _CHIP_RE,
    _DIMS_RE,
    _DROP_WORDS,
    _PACKAGE_ALIASES,
    _PACKAGE_AREA,
    _PACKAGE_FAMILIES,
    _PACKAGE_OUTLINE,
    _PIN_PREFIX_RE,
    PackageSize,
    _clean_package_token,
    normalize_package,
    package_area,
    package_fits,
    package_size,
    packages_agree,
)
from silkrein.parts.footprints.triage_ranking import (
    _AXIS_VERB,
    _SPECIAL_PRIORITIES,
    _WORST,
    _constraint_for,
    _effective_priorities,
    _fmt_axis,
    _priority_component,
    _rank_key,
    _why_over_next,
)
from silkrein.parts.footprints.triage_surface import (
    VALID_SOURCES,
    _candidate_to_dict,
    _default_backend_for,
    _default_digikey_backend,
    _default_mouser_backend,
    derive_search_keywords,
    triage_parts,
)
from silkrein.parts.footprints.triage_units import (
    _QTY_RE,
    _SI_PREFIXES,
    _UNIT_ALIASES,
    DEFAULT_TOLERANCE,
    Quantity,
    _resolve_unit,
    parse_quantity,
    parse_range,
)
