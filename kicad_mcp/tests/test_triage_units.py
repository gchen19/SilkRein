"""Direct unit tests for the helpers the SR-1683 ``footprints/triage.py`` split isolates.

Measured before writing these: 23 of the module's 38 definitions were never
named by any test — 8 of the 10 in the constraint engine and all 6 in the
ranker. They were reached only through ``triage_parts`` on a candidate list,
where a verdict flipping from "marginal" to "fails" surfaces as "a different
part won", not as a failure that names the rule.

Each case is checkable by hand against the rule's own docstring: a three-way
verdict (meets / within the tolerance band / fails) per operator, what an
operator MEANS against an operating span, and which direction is "better" on
each ranking axis. Helpers are imported from the ``triage_*`` module that OWNS
them, which is also what makes a diff there select this file in ``ci_affected``.
"""
from __future__ import annotations

import pytest

from kicad_mcp.footprints import triage
from kicad_mcp.footprints.triage_checks import (
    CandidateEvaluation,
    Check,
    _candidate_moq,
    _check_availability,
    _check_constraint,
    _interval_check,
    _interval_display,
    _is_interval,
    _numeric_check,
)
from kicad_mcp.footprints.triage_model import (
    AvailabilityFloor,
    Constraint,
    PartRequirement,
    _to_canonical,
)
from kicad_mcp.footprints.triage_packages import _clean_package_token
from kicad_mcp.footprints.triage_ranking import (
    _constraint_for,
    _effective_priorities,
    _priority_component,
    _rank_key,
)
from kicad_mcp.footprints.triage_units import Quantity, _resolve_unit


def V(x: float) -> Quantity:
    return Quantity(x, "V")


# --- triage_units / triage_model: units ---------------------------------------------------

@pytest.mark.parametrize("token,expected", [
    ("mV", ("V", 1e-3)), ("kOhms", ("ohm", 1e3)), ("µF", ("F", 1e-6)), ("", ("", 1.0)),
    ("mm", ("mm", 1.0)), ("m", ("mm", 1000.0)),          # lengths canonicalize to mm
    ("furlong", None),
])
def test_resolve_unit(token, expected):
    assert _resolve_unit(token) == expected


def test_the_si_prefix_is_case_sensitive_milli_is_not_mega():
    """``mHz`` and ``MHz`` differ by nine orders of magnitude; the unit itself is
    matched case-insensitively, the prefix must not be."""
    assert _resolve_unit("MHz") == ("Hz", 1e6)
    assert _resolve_unit("mHz") == ("Hz", 1e-3)
    assert _resolve_unit("MHZ") == ("Hz", 1e6)           # unit case folds…
    assert _resolve_unit("mhz") == ("Hz", 1e-3)          # …the prefix is kept as typed


def test_only_the_tabled_prefix_spellings_are_accepted():
    """``K`` is tabled beside ``k`` because parts really are labelled ``10K``. Nothing else
    gets a case-folded second chance: ``PF`` / ``UF`` / ``gHz`` are unknown, and unknown is
    ``None`` — never a guess. (A lower-casing fallback survived mutation until this test.)"""
    assert _resolve_unit("KV") == _resolve_unit("kV") == ("V", 1e3)
    for token in ("PF", "UF", "NF", "gHz"):
        assert _resolve_unit(token) is None, token
    assert _resolve_unit("pF") == ("F", 1e-12) and _resolve_unit("uF") == _resolve_unit("µF")


def test_to_canonical():
    assert _to_canonical(10, "mV") == V(0.01)
    assert _to_canonical(5, None) == Quantity(5.0, "")
    assert _to_canonical(5, "") == Quantity(5.0, "")
    assert _to_canonical(5, "furlong") is None           # never guess a unit
    assert _to_canonical("3", "V") is None               # spec values are numbers, not strings
    assert _to_canonical(True, "V") is None              # and a bool is not 1.0 V


# --- triage_packages ------------------------------------------------------------------------

@pytest.mark.parametrize("raw,clean", [
    ("SOT-23-5", "SOT-23-5"), ('8-SOIC (0.154", 3.90mm Width)', "SOIC-8"),
])
def test_clean_package_token(raw, clean):
    assert _clean_package_token(raw) == clean


# --- triage_checks: numeric verdicts ----------------------------------------------------------

def _num(op, value, actual, *, unit="V", tol=0.10):
    return _numeric_check(Constraint("f", op, value, unit, tol), V(actual))[0]


@pytest.mark.parametrize("op,limit,actual,verdict", [
    ("<=", 5.0, 4.9, "meets"), ("<=", 5.0, 5.0, "meets"), ("<=", 5.0, 5.5, "marginal"),
    ("<=", 5.0, 5.51, "fails"),
    (">=", 5.0, 5.1, "meets"), (">=", 5.0, 5.0, "meets"), (">=", 5.0, 4.5, "marginal"),
    (">=", 5.0, 4.49, "fails"),
    ("==", 5.0, 5.0, "meets"), ("==", 5.0, 5.4, "marginal"), ("==", 5.0, 4.6, "marginal"),
    ("==", 5.0, 5.6, "fails"),
])
def test_numeric_check_three_way_verdict_with_a_10_percent_band(op, limit, actual, verdict):
    assert _num(op, limit, actual) == verdict


def test_numeric_range_band_scales_with_the_larger_bound():
    assert _num("range", [3.0, 5.0], 4.0) == "meets"
    assert _num("range", [3.0, 5.0], 3.0) == "meets" and _num("range", [3.0, 5.0], 5.0) == "meets"
    assert _num("range", [3.0, 5.0], 2.6) == "marginal"       # band = 10 % of 5 V = 0.5
    assert _num("range", [3.0, 5.0], 2.49) == "fails"
    assert _num("range", [3.0, 5.0], 5.5) == "marginal"
    assert _num("range", [3.0, 5.0], 5.51) == "fails"


def test_numeric_check_converts_the_spec_unit_and_ignores_the_tolerance_sign():
    assert _num("<=", 300, 0.29, unit="mV") == "meets"         # 300 mV spec vs 0.29 V actual
    assert _num("<=", 300, 0.31, unit="mV") == "marginal"
    assert _num("<=", 5.0, 5.4, tol=-0.10) == "marginal"       # abs(tolerance)
    assert _num("<=", 5.0, 5.4, tol=0.0) == "fails"            # no band, no mercy


def test_a_non_numeric_spec_is_marginal_not_a_crash():
    assert _numeric_check(Constraint("f", "<=", "lots", "V"), V(1.0)) == \
        ("marginal", "constraint value is not numeric")
    assert _numeric_check(Constraint("f", "range", ["a", "b"], "V"), V(1.0))[0] == "marginal"


# --- triage_checks: operating-span (interval) verdicts ----------------------------------------

SPAN = (V(1.8), V(5.5))                                       # "runs from 1.8 V to 5.5 V"


def _span(op, value, span=SPAN, tol=0.10):
    return _interval_check(Constraint("supply", op, value, "V", tol), span)[0]


def test_is_interval_and_its_display():
    assert _is_interval(SPAN) and not _is_interval((1.8, 5.5)) and not _is_interval([V(1), V(2)])
    assert not _is_interval((V(1), V(2), V(3)))
    assert _interval_display(SPAN) == "1.8 V ~ 5.5 V"
    assert _interval_display((V(3.3), V(3.3))) == "3.3 V"      # a degenerate span reads as a point


def test_range_means_the_span_must_cover_the_whole_window():
    assert _span("range", [3.0, 5.0]) == "meets"
    assert _span("range", [1.8, 5.5]) == "meets"
    assert _span("range", [1.7, 5.0]) == "marginal"            # 0.1 V short at the bottom, band 0.5
    assert _span("range", [3.0, 6.0]) == "marginal"            # 0.5 V short at the top, band 0.6
    assert _span("range", [3.0, 12.0]) == "fails"
    # covering is not overlapping: a span INSIDE the window does not cover it
    assert _span("range", [1.0, 9.0], span=(V(3.0), V(4.0))) == "fails"


def test_ge_reads_the_span_top_le_the_span_bottom_eq_membership():
    assert _span(">=", 5.0) == "meets" and _span(">=", 5.5) == "meets"
    assert _span(">=", 6.0) == "marginal" and _span(">=", 6.2) == "fails"
    assert _span("<=", 2.0) == "meets" and _span("<=", 1.8) == "meets"
    assert _span("<=", 1.7) == "marginal" and _span("<=", 1.5) == "fails"
    assert _span("==", 3.3) == "meets" and _span("==", 1.8) == "meets"
    assert _span("==", 5.9) == "marginal" and _span("==", 9.0) == "fails"


# --- triage_checks: dispatch ------------------------------------------------------------------

def _chk(con: Constraint, **fields) -> Check:
    return _check_constraint(con, fields)


def test_a_missing_field_is_marginal_never_a_pass_or_a_fail():
    c = _chk(Constraint("gbw", ">=", 1e6, "Hz"))
    assert (c.status, c.actual, c.note) == ("marginal", None, "candidate is missing this field")


def test_enum_matches_case_insensitively_and_any_listed_value():
    con = Constraint("interface", "enum", ["SPI", "I2C"])
    assert _chk(con, interface="spi").status == "meets"
    assert _chk(con, interface="SPI, DSP").status == "meets"   # multi-valued distributor text
    bad = _chk(con, interface="UART")
    assert bad.status == "fails" and "'UART' not in [SPI, I2C]" in bad.note


def test_flag_fields_accept_every_yes_no_spelling():
    yes = Constraint("rail_to_rail", "==", "yes")
    assert _chk(yes, rail_to_rail=True).status == "meets"
    assert _chk(yes, rail_to_rail="Yes").status == "meets"
    assert _chk(yes, rail_to_rail="true").status == "meets"
    assert _chk(yes, rail_to_rail=False).status == "fails"
    assert _chk(Constraint("rail_to_rail", "==", "no"), rail_to_rail=False).status == "meets"


def test_boolean_constraint():
    con = Constraint("rro", "==", True)
    assert _chk(con, rro=True).status == "meets"
    assert _chk(con, rro=False).status == "fails"
    assert _chk(con, rro="maybe").status == "marginal"         # not a yes/no field


def test_a_unit_mismatch_is_marginal_not_a_silent_comparison():
    c = _chk(Constraint("i_q", "<=", 1, "mA"), i_q=V(0.0005))
    assert c.status == "marginal" and "unit mismatch (spec A, candidate V)" in c.note
    c = _chk(Constraint("supply", "range", [3.0, 5.0], "A"), supply=SPAN)
    assert c.status == "marginal" and "unit mismatch" in c.note


def test_dispatch_routes_spans_and_scalars_and_flags_non_numeric_fields():
    assert _chk(Constraint("supply", "range", [3.0, 5.0], "V"), supply=SPAN).status == "meets"
    got = _chk(Constraint("v", "<=", 5.0, "V"), v=V(9.0))
    assert got.status == "fails" and got.actual == "9 V"
    c = _chk(Constraint("v", "<=", 5.0, "V"), v="about five")
    assert (c.status, c.note) == ("marginal", "field is not numeric on this candidate")


# --- triage_checks: availability --------------------------------------------------------------

@pytest.mark.parametrize("candidate,moq", [
    ({"minimum_order_quantity": 10, "price_breaks": [{"qty": 1}]}, 10),     # explicit wins
    ({"price_breaks": [{"qty": 100}, {"qty": 25}]}, 25),                    # smallest break
    ({"price_breaks": [(3000, 0.01), [500, 0.02]]}, 500),                   # tuple spelling
    # a bool is not a quantity
    ({"minimum_order_quantity": True, "price_breaks": [{"qty": 7}]}, 7),
    ({"price_breaks": [{"qty": None}, "junk", ()]}, None), ({}, None),
])
def test_candidate_moq(candidate, moq):
    assert _candidate_moq(candidate) == moq


def _avail(floor, **candidate):
    return {c.field: c.status for c in _check_availability(floor, candidate)}


def test_stock_floor():
    floor = AvailabilityFloor(min_stock=100, lifecycle="any")
    assert _avail(floor, quantity_available=100) == {"stock": "meets"}
    assert _avail(floor, quantity_available=99) == {"stock": "fails"}
    assert _avail(floor) == {"stock": "marginal"}                           # unknown is not zero


@pytest.mark.parametrize("status,active,active_or_nrnd", [
    ("Active", "meets", "meets"), ("Obsolete", "fails", "fails"),
    ("Last Time Buy", "fails", "fails"), ("Not For New Designs", "marginal", "meets"),
    ("NRND", "marginal", "meets"), ("Preliminary", "marginal", "marginal"),
    ("", "marginal", "marginal"),
])
def test_lifecycle_matrix(status, active, active_or_nrnd):
    for mode, want in (("active", active), ("active_or_nrnd", active_or_nrnd)):
        got = _avail(AvailabilityFloor(min_stock=0, lifecycle=mode), quantity_available=1,
                     product_status=status)
        assert got["lifecycle"] == want, (status, mode)
    assert "lifecycle" not in _avail(AvailabilityFloor(min_stock=0, lifecycle="any"),
                                     quantity_available=1, product_status=status)


def test_price_and_moq_caps():
    floor = AvailabilityFloor(min_stock=0, lifecycle="any", max_unit_price=1.0, max_moq=10)
    ok = _avail(floor, quantity_available=5, unit_price=1.0, minimum_order_quantity=10)
    assert ok == {"stock": "meets", "price": "meets", "moq": "meets"}
    bad = _avail(floor, quantity_available=5, unit_price=1.01, minimum_order_quantity=11)
    assert (bad["price"], bad["moq"]) == ("fails", "fails")
    unknown = _avail(floor, quantity_available=5, unit_price=True)          # a bool is not a price
    assert (unknown["price"], unknown["moq"]) == ("marginal", "marginal")


def test_candidate_evaluation_partitions_its_checks():
    ev = CandidateEvaluation("fails", [Check("a", "<=", "r", "1", "meets"),
                                       Check("b", "<=", "r", "2", "fails", "too big"),
                                       Check("c", "<=", "r", None, "marginal", "unknown")])
    assert [c.field for c in ev.violations] == ["b"]
    assert [c.field for c in ev.marginal_reasons] == ["c"]
    d = ev.to_dict()
    assert d["status"] == "fails" and len(d["checks"]) == 3
    assert d["violations"] == [{"field": "b", "op": "<=", "required": "r", "actual": "2",
                                "status": "fails", "note": "too big"}]


# --- triage_ranking ---------------------------------------------------------------------------

def _req(**kw) -> PartRequirement:
    return PartRequirement(part_class="ldo", **kw)


def test_effective_priorities_default_to_the_constraints_with_the_availability_tail():
    cons = [Constraint("dropout", "<=", 0.3, "V"), Constraint("i_out", ">=", 1, "A")]
    assert _effective_priorities(_req(constraints=cons)) == \
        ["dropout", "i_out", "stock", "price", "lifecycle"]
    assert _effective_priorities(_req(constraints=cons, package_ceiling="SOT-223"))[0] == "package"


def test_explicit_priorities_are_kept_deduped_and_the_tail_is_not_doubled():
    got = _effective_priorities(_req(priorities=["price", "dropout", "price", "stock"]))
    assert got == ["price", "dropout", "stock", "lifecycle"]


def test_constraint_for_returns_the_first_match_or_none():
    a, b = Constraint("v", "<=", 5, "V"), Constraint("v", ">=", 1, "V")
    assert _constraint_for(_req(constraints=[a, b]), "v") is a
    assert _constraint_for(_req(constraints=[a]), "nope") is None


def test_priority_component_direction_per_axis():
    """Lower is better. Each axis must point the right way, or the WORST part wins."""
    req = _req(constraints=[Constraint("i_out", ">=", 1, "A"),
                            Constraint("dropout", "<=", 0.3, "V"),
                            Constraint("v_out", "==", 3.3, "V"),
                            Constraint("v_in", "range", [4.0, 6.0], "V")])
    comp = lambda pri, cand=None, **f: _priority_component(pri, req, cand or {}, f)   # noqa: E731
    assert comp("stock", {"quantity_available": 900}) < comp("stock", {"quantity_available": 10})
    assert comp("price", {"unit_price": 0.5}) < comp("price", {"unit_price": 2.0})
    assert comp("price", {}) == float("inf")                               # missing data = worst
    active, nrnd = {"product_status": " Active "}, {"product_status": "NRND"}
    assert comp("lifecycle", active) < comp("lifecycle", nrnd)
    # >= : more
    assert comp("i_out", i_out=Quantity(3, "A")) < comp("i_out", i_out=Quantity(1, "A"))
    # <= : less
    assert comp("dropout", dropout=V(0.1)) < comp("dropout", dropout=V(0.3))
    # == : nearest
    assert comp("v_out", v_out=V(3.3)) < comp("v_out", v_out=V(3.4))
    # range: nearest the MIDDLE
    assert comp("v_in", v_in=V(5.0)) == 0.0
    assert comp("v_in", v_in=V(4.0)) == comp("v_in", v_in=V(6.0)) == 1.0
    assert comp("dropout") == float("inf")


def test_package_axis_prefers_the_smaller_part_and_an_unknown_package_is_worst():
    req = _req()
    small = _priority_component("package", req, {}, {"package": "SOT-23-5"})
    big = _priority_component("package", req, {}, {"package": "SOT-223"})
    assert small < big < float("inf")
    assert _priority_component("package", req, {}, {"package": "WeirdPak-99"}) == float("inf")
    # the distributor's raw string wins over the normalized one when both are present
    assert _priority_component("package", req, {}, {"package_raw": "SOT-223",
                                                    "package": "SOT-23-5"}) == big


def test_rank_key_orders_by_status_then_priorities_then_mpn():
    req = _req()
    def entry(status, price, mpn):
        return {"evaluation": CandidateEvaluation(status), "fields": {},
                "candidate": {"unit_price": price, "mpn": mpn}}
    entries = [entry("fails", 0.01, "A"), entry("meets", 9.0, "B"), entry("marginal", 0.5, "C"),
               entry("meets", 1.0, "D"), entry("meets", 1.0, "AA")]
    ranked = sorted(entries, key=lambda e: _rank_key(e, ["price"], req))
    assert [e["candidate"]["mpn"] for e in ranked] == ["AA", "D", "B", "C", "A"]
    # a cheap part that FAILS never outranks one that meets; ties break on MPN for determinism


# --- the façade contract ----------------------------------------------------------------------

def test_facade_reexports_the_same_objects_and_keeps_its_public_api():
    assert triage._check_constraint is _check_constraint
    assert triage._rank_key is _rank_key
    assert triage.Quantity is Quantity and triage.Constraint is Constraint
    assert [n for n in triage.__all__ if not hasattr(triage, n)] == []
    # rebound in place inside triage_units: longest alias first, so "OHMS" wins over "OHM"
    lens = [len(alias) for _c, alias, _s in triage._UNIT_ALIASES]
    assert lens == sorted(lens, reverse=True)
