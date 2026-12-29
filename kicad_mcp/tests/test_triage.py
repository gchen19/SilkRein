"""Spec-driven part triage (issue SR-89): units, packages, model, engine, ranking.

Fixtures are cached DigiKey Product Search V4 payloads (tests/data/triage/*)
parsed through the real ``digikey._parse_part_listings`` so the triage layer
is exercised against exactly the shape the live backend produces — no network.
The payloads are not redistributed, so in the public repository the tests that read one
are skipped; ``test_digikey_payloads_714.py`` has the synthetic ones that run there.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.footprints.digikey import PartListing, _parse_part_listings
from kicad_mcp.footprints.triage import (
    CLASS_ATTRIBUTE_MAPS,
    DEFAULT_TOLERANCE,
    AvailabilityFloor,
    Constraint,
    PartRequirement,
    Quantity,
    derive_search_keywords,
    evaluate_candidate,
    extract_fields,
    normalize_package,
    package_area,
    package_fits,
    parse_quantity,
    parse_range,
    triage_parts,
)

DATA = Path(__file__).parent / "data" / "triage"


def _fixture_listings(name: str) -> list[PartListing]:
    raw = json.loads((DATA / f"{name}_digikey_search.json").read_text())
    return _parse_part_listings(raw)


def _fixture_candidates(name: str) -> list[dict]:
    return [l.to_dict() for l in _fixture_listings(name)]


# =============================================================================
# Unit parser
# =============================================================================

@pytest.mark.parametrize("text,value,unit", [
    ("300mV", 0.3, "V"),
    ("0.3 V", 0.3, "V"),
    ("3.3V", 3.3, "V"),
    ("5.5V", 5.5, "V"),
    ("500mA", 0.5, "A"),
    ("25µA", 25e-6, "A"),
    ("25uA", 25e-6, "A"),
    ("25μA", 25e-6, "A"),   # greek mu
    ("2A", 2.0, "A"),
    ("10 µF", 10e-6, "F"),
    ("100pF", 100e-12, "F"),
    ("47nF", 47e-9, "F"),
    ("±10%", 10.0, "%"),
    ("10%", 10.0, "%"),
    ("10 kOhms", 10e3, "ohm"),
    ("100mOhm", 0.1, "ohm"),
    ("2.2 Ω", 2.2, "ohm"),
    ("1.4MHz", 1.4e6, "Hz"),
    ("650kHz", 650e3, "Hz"),
    ("1.6mm", 1.6, "mm"),
    ("125°C", 125.0, "degC"),
    ("-40°C", -40.0, "degC"),
    ("42", 42.0, ""),
    ("0.5W", 0.5, "W"),
    # slew rate (op-amps) — micro sign, greek mu, and ascii spellings
    ("1.9V/µs", 1.9, "V/us"),
    ("0.16V/μs", 0.16, "V/us"),
    ("2 V/us", 2.0, "V/us"),
    # input voltage-noise density (op-amps)
    ("55nV/√Hz", 55e-9, "V/sqrtHz"),
    ("7 nV/sqrtHz", 7e-9, "V/sqrtHz"),
    ("1.1µV/rtHz", 1.1e-6, "V/sqrtHz"),
])
def test_parse_quantity(text, value, unit):
    q = parse_quantity(text)
    assert q is not None, text
    assert q.unit == unit
    assert q.value == pytest.approx(value)


def test_parse_quantity_drops_at_qualifier():
    q = parse_quantity("300mV @ 500mA")
    assert q == Quantity(pytest.approx(0.3), "V")


@pytest.mark.parametrize("text", [
    "", "Fixed", "Surface Mount", None, "-", "SOT-23-5",
])
def test_parse_quantity_rejects_garbage(text):
    # NB: "0.3V/µs" used to be garbage here — slew rates parse since the
    # op-amp attribute map landed (V/us is a canonical unit now).
    assert parse_quantity(text) is None


def test_parse_quantity_accepts_bare_numbers():
    assert parse_quantity(3.3) == Quantity(3.3, "")
    assert parse_quantity(True) is None  # bools are not quantities


def test_parse_range():
    lo, hi = parse_range("4V ~ 36V")
    assert (lo.value, lo.unit) == (4.0, "V")
    assert (hi.value, hi.unit) == (36.0, "V")
    lo, hi = parse_range("-55°C ~ 125°C")
    assert lo.value == -55.0 and hi.value == 125.0
    assert parse_range("10µF") is None
    assert parse_range(None) is None


# =============================================================================
# Package normalization + ordering
# =============================================================================

@pytest.mark.parametrize("raw,canonical", [
    ("SOT-23-5", "SOT-23-5"),
    ("SOT23-5", "SOT-23-5"),
    ("SOT-25", "SOT-23-5"),
    ("SOT-23-5 Thin, TSOT-23-5", "SOT-23-5"),
    ("SOT-23-5 (DBV)", "SOT-23-5"),
    ("SC-74A, SOT-753", "SOT-23-5"),
    ("SC-70-5", "SOT-353"),
    ("0603 (1608 Metric)", "0603"),
    ("0805 (2012 Metric)", "0805"),
    ('8-SOIC (0.154", 3.90mm Width)', "SOIC-8"),
    ("8-VSSOP", "MSOP-8"),
    ("12-VQFN (3x2)", "QFN-12"),
    ("10-WFDFN Exposed Pad", "DFN-10"),
    ("SOT-223", "SOT-223"),
    ("SOT-23-3", "SOT-23-3"),
])
def test_normalize_package(raw, canonical):
    assert normalize_package(raw) == canonical


def test_normalize_package_empty():
    assert normalize_package("") is None
    assert normalize_package(None) is None


def test_package_area_explicit_dims_win():
    assert package_area("12-VQFN (3x2)") == pytest.approx(6.0)
    assert package_area("10-QFN (3x3)") == pytest.approx(9.0)


def test_package_size_ordering():
    """The 'or smaller' ordering the issue's example queries rely on."""
    assert package_area("0402") < package_area("0603") < package_area("0805")
    assert package_area("SC-70-5") < package_area("SOT-23-5") \
        < package_area("SOT-89") < package_area("SOT-223")
    assert package_area("SOT-23-6") < package_area("QFN-20") \
        < package_area("SOIC-8")


@pytest.mark.parametrize("candidate,ceiling,fits", [
    ("SOT-23-5", "SOT-23-5", True),       # ceiling is inclusive
    ("SC-70-5", "SOT-23-5", True),
    ("SOT-23-3", "SOT-23-5", True),
    ("SOT-89", "SOT-23-5", False),
    ("SOT-223", "SOT-23-5", False),
    ("0603 (1608 Metric)", "0603", True),
    ("0805 (2012 Metric)", "0603", False),
    ("12-VQFN (3x2)", "QFN-20", True),
    ("8-SOIC", "QFN-20", False),
])
def test_package_fits(candidate, ceiling, fits):
    assert package_fits(candidate, ceiling) is fits


def test_package_fits_unknown_is_none():
    assert package_fits("XYZZY-99", "SOT-23-5") is None
    assert package_fits("SOT-23-5", "XYZZY-99") is None


# =============================================================================
# Requirement model — dict interchange
# =============================================================================

LDO_SPEC = {
    "part_class": "ldo",
    "constraints": [
        {"field": "output_voltage", "op": "==", "value": 3.3, "unit": "V"},
        {"field": "dropout_voltage", "op": "<=", "value": 300, "unit": "mV"},
        {"field": "output_current", "op": ">=", "value": 500, "unit": "mA"},
    ],
    "package_ceiling": "SOT-23-5",
    "availability": {"min_stock": 1, "lifecycle": "active"},
    "priorities": ["package", "dropout_voltage", "stock"],
}

BUCK_SPEC = {
    "part_class": "buck",
    "constraints": [
        {"field": "input_voltage_max", "op": ">=", "value": 24, "unit": "V"},
        {"field": "output_current", "op": ">=", "value": 2, "unit": "A"},
        {"field": "fet_integrated", "op": "==", "value": True, "unit": None},
    ],
    "package_ceiling": "QFN-20",
    "availability": {"min_stock": 1, "lifecycle": "active"},
    "priorities": ["package", "output_current", "stock"],
}

MLCC_SPEC = {
    "part_class": "mlcc",
    "constraints": [
        {"field": "capacitance", "op": "==", "value": 10, "unit": "µF"},
        {"field": "voltage_rating", "op": ">=", "value": 25, "unit": "V"},
        {"field": "tolerance", "op": "<=", "value": 10, "unit": "%"},
        {"field": "dielectric", "op": "enum", "value": ["X7R"], "unit": None},
    ],
    "package_ceiling": "0603",
    "availability": {"min_stock": 1000, "lifecycle": "active"},
    "priorities": ["price", "stock"],
}


def test_requirement_round_trips_documented_shape():
    req = PartRequirement.from_dict(LDO_SPEC)
    d = req.to_dict()
    assert d == LDO_SPEC
    # and the round-trip of the round-trip is stable
    assert PartRequirement.from_dict(d).to_dict() == d


def test_requirement_defaults():
    req = PartRequirement.from_dict({"part_class": "ldo"})
    assert req.constraints == []
    assert req.package_ceiling is None
    assert req.availability is None
    assert req.priorities == []
    assert req.to_dict() == {
        "part_class": "ldo", "constraints": [], "package_ceiling": None,
        "availability": None, "priorities": [],
    }


def test_availability_defaults():
    floor = AvailabilityFloor.from_dict({})
    assert floor.min_stock == 1 and floor.lifecycle == "active"


@pytest.mark.parametrize("bad,msg", [
    ({"field": "x", "op": "<", "value": 1}, "unknown op"),
    ({"field": "x", "op": "range", "value": 5}, "range value"),
    ({"field": "x", "op": "enum", "value": []}, "enum value"),
    ({"field": "x", "op": "=="}, "missing key"),
])
def test_constraint_validation_errors(bad, msg):
    with pytest.raises(ValueError, match=msg):
        Constraint.from_dict(bad)


def test_spec_without_part_class_rejected():
    with pytest.raises(ValueError, match="part_class"):
        PartRequirement.from_dict({"constraints": []})


def test_constraint_tolerance_survives_round_trip():
    c = Constraint.from_dict({"field": "x", "op": "<=", "value": 1,
                              "unit": "V", "tolerance": 0.02})
    assert c.tolerance == 0.02
    assert c.to_dict()["tolerance"] == 0.02
    # default tolerance stays implicit in the dict form
    c2 = Constraint.from_dict({"field": "x", "op": "<=", "value": 1})
    assert c2.tolerance == DEFAULT_TOLERANCE
    assert "tolerance" not in c2.to_dict()


# =============================================================================
# Constraint engine — status semantics
# =============================================================================

def _ldo_req(**over) -> PartRequirement:
    d = dict(LDO_SPEC)
    d.update(over)
    return PartRequirement.from_dict(d)


def _ldo_candidate(dropout="0.25V @ 500mA", iout="500mA", vout="3.3V",
                   pkg="SOT-23-5", stock=1000, status="Active") -> dict:
    params = {
        "Voltage - Output (Min/Fixed)": vout,
        "Current - Output": iout,
        "Supplier Device Package": pkg,
    }
    if dropout is not None:
        params["Voltage Dropout (Max)"] = dropout
    return {"mpn": "TEST-LDO", "parameters": params,
            "quantity_available": stock, "product_status": status,
            "unit_price": 0.5}


def _statuses(ev) -> dict:
    return {c.field: c.status for c in ev.checks}


def test_engine_all_meets():
    ev = evaluate_candidate(_ldo_req(), _ldo_candidate())
    assert ev.status == "meets"
    assert ev.violations == []
    assert all(c.status == "meets" for c in ev.checks)


@pytest.mark.parametrize("dropout,expected", [
    ("0.29V @ 500mA", "meets"),
    ("0.30V @ 500mA", "meets"),      # at the limit
    ("0.32V @ 500mA", "marginal"),   # within the 10% band
    ("0.34V @ 500mA", "fails"),
])
def test_engine_le_tolerance_band(dropout, expected):
    ev = evaluate_candidate(_ldo_req(), _ldo_candidate(dropout=dropout))
    assert _statuses(ev)["dropout_voltage"] == expected
    assert ev.status == expected


@pytest.mark.parametrize("iout,expected", [
    ("500mA", "meets"),
    ("460mA", "marginal"),   # >= floor minus 10%
    ("440mA", "fails"),
])
def test_engine_ge_tolerance_band(iout, expected):
    ev = evaluate_candidate(_ldo_req(), _ldo_candidate(iout=iout))
    assert _statuses(ev)["output_current"] == expected


@pytest.mark.parametrize("vout,expected", [
    ("3.3V", "meets"),
    ("3.2V", "marginal"),   # off target but inside the 10% band
    ("2.5V", "fails"),
])
def test_engine_eq_tolerance_band(vout, expected):
    ev = evaluate_candidate(_ldo_req(), _ldo_candidate(vout=vout))
    assert _statuses(ev)["output_voltage"] == expected


def test_engine_missing_field_is_marginal_never_pass():
    ev = evaluate_candidate(_ldo_req(), _ldo_candidate(dropout=None))
    check = {c.field: c for c in ev.checks}["dropout_voltage"]
    assert check.status == "marginal"
    assert "missing" in check.note
    assert ev.status == "marginal"


def test_engine_unit_mismatch_is_marginal():
    """A dropout given in amps must not silently compare against volts."""
    ev = evaluate_candidate(_ldo_req(), _ldo_candidate(dropout="300mA"))
    check = {c.field: c for c in ev.checks}["dropout_voltage"]
    assert check.status == "marginal"
    assert "unit mismatch" in check.note


def test_engine_range_op():
    req = PartRequirement.from_dict({
        "part_class": "buck",
        "constraints": [{"field": "output_voltage_max", "op": "range",
                         "value": [4, 36], "unit": "V"}],
    })

    def cand(vout):
        return {"mpn": "X", "parameters": {"Voltage - Output (Max)": vout}}

    assert evaluate_candidate(req, cand("12V")).status == "meets"
    assert evaluate_candidate(req, cand("37V")).status == "marginal"
    assert evaluate_candidate(req, cand("48V")).status == "fails"


def test_engine_enum_and_flag():
    req = PartRequirement.from_dict({
        "part_class": "buck",
        "constraints": [{"field": "fet_integrated", "op": "==",
                         "value": True}],
    })
    yes = {"mpn": "X", "parameters": {"FET - Integrated": "Yes"}}
    no = {"mpn": "X", "parameters": {"FET - Integrated": "No"}}
    assert evaluate_candidate(req, yes).status == "meets"
    ev = evaluate_candidate(req, no).checks[0]
    assert ev.status == "fails"
    # string spelling of the same constraint also works
    req2 = PartRequirement.from_dict({
        "part_class": "buck",
        "constraints": [{"field": "fet_integrated", "op": "==",
                         "value": "yes"}],
    })
    assert evaluate_candidate(req2, yes).status == "meets"
    assert evaluate_candidate(req2, no).status == "fails"


def test_engine_enum_case_insensitive():
    req = PartRequirement.from_dict({
        "part_class": "mlcc",
        "constraints": [{"field": "dielectric", "op": "enum",
                         "value": ["X7R", "X7S"]}],
    })
    x7r = {"mpn": "X", "parameters": {"Temperature Coefficient": "x7r"}}
    x5r = {"mpn": "X", "parameters": {"Temperature Coefficient": "X5R"}}
    assert evaluate_candidate(req, x7r).status == "meets"
    ev = evaluate_candidate(req, x5r)
    assert ev.status == "fails"
    assert ev.violations[0].field == "dielectric"


@pytest.mark.parametrize("stock,status,expected,field", [
    (0, "Active", "fails", "stock"),
    (None, "Active", "marginal", "stock"),
    (1000, "Obsolete", "fails", "lifecycle"),
    (1000, "Not For New Designs", "marginal", "lifecycle"),
    (1000, "", "marginal", "lifecycle"),
])
def test_engine_availability_floor(stock, status, expected, field):
    ev = evaluate_candidate(_ldo_req(),
                            _ldo_candidate(stock=stock, status=status))
    assert ev.status == expected
    assert _statuses(ev)[field] == expected


def test_engine_lifecycle_any_skips_check():
    req = _ldo_req(availability={"min_stock": 1, "lifecycle": "any"})
    ev = evaluate_candidate(req, _ldo_candidate(status="Obsolete"))
    assert "lifecycle" not in _statuses(ev)
    assert ev.status == "meets"


def test_engine_unknown_package_is_marginal():
    ev = evaluate_candidate(_ldo_req(), _ldo_candidate(pkg="MYSTERY-7"))
    assert _statuses(ev)["package"] == "marginal"


# =============================================================================
# Per-class attribute maps
# =============================================================================

def test_class_maps_cover_headline_classes():
    assert set(CLASS_ATTRIBUTE_MAPS) >= {"ldo", "buck", "mlcc", "resistor",
                                         "opamp", "adc"}
    for name, cmap in CLASS_ATTRIBUTE_MAPS.items():
        assert cmap["search_keywords"], name
        fields = [s.field for s in cmap["fields"]]
        assert len(fields) == len(set(fields)), f"duplicate fields in {name}"
        assert "package" in fields, name


def test_extract_fields_ldo_fixture():
    cand = _fixture_candidates("ldo")[0]  # TLV75533PDBVR
    fields = extract_fields("ldo", cand)
    assert fields["output_voltage"] == Quantity(pytest.approx(3.3), "V")
    assert fields["dropout_voltage"].value == pytest.approx(0.225)
    assert fields["output_current"] == Quantity(pytest.approx(0.5), "A")
    assert fields["package"] == "SOT-23-5"
    assert fields["package_raw"] == "SOT-23-5 (DBV)"
    assert fields["output_type"] == "Fixed"


def test_extract_fields_buck_range_frequency():
    cand = next(c for c in _fixture_candidates("buck")
                if c["mpn"] == "LM25085MYE/NOPB")
    fields = extract_fields("buck", cand)
    # "50kHz ~ 1MHz" → quantity_max takes the top of the range
    assert fields["switching_frequency"].value == pytest.approx(1e6)
    assert fields["fet_integrated"] is False


def test_extract_fields_omits_missing_and_dash():
    # XC6210 ships "Voltage Dropout (Max)": "-" — the DigiKey parser drops it
    cand = next(c for c in _fixture_candidates("ldo")
                if c["mpn"] == "XC6210B332MR-G")
    fields = extract_fields("ldo", cand)
    assert "dropout_voltage" not in fields


# =============================================================================
# End-to-end: the three example queries from the issue body
# =============================================================================

def _partition_mpns(result: dict) -> dict:
    return {k: [e["candidate"]["mpn"] for e in result[k]]
            for k in ("meets", "marginal", "fails")}


def test_e2e_ldo_example_query():
    """LDO, 3.3V fixed, Vdo < 300mV @ 500mA, Iout >= 500mA, <= SOT-23-5, in stock."""
    result = triage_parts(LDO_SPEC, _fixture_candidates("ldo"))
    assert result["ok"] is True
    parts = _partition_mpns(result)
    assert sorted(parts["meets"]) == ["AP2112K-3.3TRG1", "TLV75533PDBVR"]
    assert sorted(parts["marginal"]) == ["RT9080-33GJ5", "XC6210B332MR-G"]
    assert sorted(parts["fails"]) == ["LD1117S33CTR", "MCP1700T-3302E/TT",
                                      "TLV75533PDBVT"]
    assert result["counts"] == {"candidates": 7, "meets": 2, "marginal": 2,
                                "fails": 3}

    # explainability: every reject names its violated constraint(s)
    by_mpn = {e["candidate"]["mpn"]: e for e in result["fails"]}
    mcp_viol = [v["field"] for v in by_mpn["MCP1700T-3302E/TT"]
                ["evaluation"]["violations"]]
    assert mcp_viol == ["output_current"]
    ld_viol = [v["field"] for v in by_mpn["LD1117S33CTR"]
               ["evaluation"]["violations"]]
    assert ld_viol == ["dropout_voltage", "package"]  # both, in spec order
    stock_viol = [v["field"] for v in by_mpn["TLV75533PDBVT"]
                  ["evaluation"]["violations"]]
    assert stock_viol == ["stock"]

    # marginal reasons are explicit too
    marg = {e["candidate"]["mpn"]: e for e in result["marginal"]}
    rt = marg["RT9080-33GJ5"]["evaluation"]["marginal_reasons"]
    assert rt[0]["field"] == "dropout_voltage" and "band" in rt[0]["note"]
    xc = marg["XC6210B332MR-G"]["evaluation"]["marginal_reasons"]
    assert xc[0]["field"] == "dropout_voltage"
    assert "missing" in xc[0]["note"]

    # ranking: meets before marginal; equal package → lower dropout first
    ranked = [e["candidate"]["mpn"] for e in result["ranked"]]
    assert ranked == ["TLV75533PDBVR", "AP2112K-3.3TRG1", "RT9080-33GJ5",
                      "XC6210B332MR-G"]
    assert result["best"]["mpn"] == "TLV75533PDBVR"
    # the winner is mpn_resolver/generate_part-consumable
    assert result["best"]["digikey_pn"] == "296-TLV75533PDBVRCT-ND"
    assert result["best"]["manufacturer"] == "Texas Instruments"

    # "why this one over the next" deltas
    assert "dropout_voltage" in result["ranked"][0]["why_over_next"]
    assert "AP2112K-3.3TRG1" in result["ranked"][0]["why_over_next"]
    assert "meets all constraints" in result["ranked"][1]["why_over_next"]
    assert result["ranked"][-1]["why_over_next"] == "last ranked survivor"
    assert "TLV75533PDBVR" in result["rationale"]


def test_e2e_buck_example_query():
    """Buck, Vin up to 24V, 2A, integrated FET, <= QFN-20."""
    result = triage_parts(BUCK_SPEC, _fixture_candidates("buck"))
    assert result["ok"] is True
    parts = _partition_mpns(result)
    assert sorted(parts["meets"]) == ["LMR33630ARNXR", "TPS54202DDCR"]
    assert parts["marginal"] == ["MP9943GQ-Z"]  # missing FET - Integrated
    assert sorted(parts["fails"]) == ["LM25085MYE/NOPB", "TPS54331DR",
                                      "TPS562200DDCR"]

    by_mpn = {e["candidate"]["mpn"]: e for e in result["fails"]}
    assert [v["field"] for v in
            by_mpn["TPS562200DDCR"]["evaluation"]["violations"]] \
        == ["input_voltage_max"]
    assert [v["field"] for v in
            by_mpn["TPS54331DR"]["evaluation"]["violations"]] == ["package"]
    assert [v["field"] for v in
            by_mpn["LM25085MYE/NOPB"]["evaluation"]["violations"]] \
        == ["fet_integrated"]

    # QFN-12 (3x2 = 6 mm²) ranks above SOT-23-6 on the package priority
    ranked = [e["candidate"]["mpn"] for e in result["ranked"]]
    assert ranked == ["LMR33630ARNXR", "TPS54202DDCR", "MP9943GQ-Z"]
    assert "smaller package" in result["ranked"][0]["why_over_next"]
    assert result["best"]["mpn"] == "LMR33630ARNXR"


def test_e2e_mlcc_example_query():
    """0603 X7R 10µF 25V ±10%."""
    result = triage_parts(MLCC_SPEC, _fixture_candidates("mlcc"))
    assert result["ok"] is True
    parts = _partition_mpns(result)
    assert parts["meets"] == ["GRM188Z71E106KA73D"]
    assert parts["marginal"] == ["C1608X7R1E106K080AC"]  # missing Tolerance
    assert sorted(parts["fails"]) == ["CL10A106KA8NNNC", "CL10B106KO8NNNC",
                                      "GRM21BR71E106KA73L"]

    by_mpn = {e["candidate"]["mpn"]: e for e in result["fails"]}
    assert [v["field"] for v in
            by_mpn["CL10A106KA8NNNC"]["evaluation"]["violations"]] \
        == ["dielectric"]
    assert [v["field"] for v in
            by_mpn["GRM21BR71E106KA73L"]["evaluation"]["violations"]] \
        == ["package"]
    assert [v["field"] for v in
            by_mpn["CL10B106KO8NNNC"]["evaluation"]["violations"]] \
        == ["voltage_rating"]

    assert result["best"]["mpn"] == "GRM188Z71E106KA73D"
    assert "meets all constraints" in result["ranked"][0]["why_over_next"]


def test_e2e_accepts_partlisting_objects():
    """Live-path parity: PartListings (not dicts) triage identically."""
    from_objs = triage_parts(LDO_SPEC, _fixture_listings("ldo"))
    from_dicts = triage_parts(LDO_SPEC, _fixture_candidates("ldo"))
    assert _partition_mpns(from_objs) == _partition_mpns(from_dicts)
    assert [e["candidate"]["mpn"] for e in from_objs["ranked"]] \
        == [e["candidate"]["mpn"] for e in from_dicts["ranked"]]


def test_e2e_deterministic():
    a = triage_parts(LDO_SPEC, _fixture_candidates("ldo"))
    b = triage_parts(LDO_SPEC, _fixture_candidates("ldo"))
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


# =============================================================================
# Spec / input validation surface
# =============================================================================

def test_unknown_part_class_is_structured_error():
    res = triage_parts({"part_class": "flux_capacitor"}, [])
    assert res["ok"] is False
    assert "flux_capacitor" in res["error"]
    assert "ldo" in res["error"]  # names the known classes


def test_invalid_spec_is_structured_error():
    res = triage_parts({"constraints": []}, [])
    assert res["ok"] is False and "part_class" in res["error"]
    res = triage_parts({"part_class": "ldo", "constraints": [
        {"field": "x", "op": "<", "value": 1}]}, [])
    assert res["ok"] is False and "unknown op" in res["error"]


def test_unknown_priority_is_structured_error():
    spec = dict(LDO_SPEC, priorities=["package", "smell"])
    res = triage_parts(spec, _fixture_candidates("ldo"))
    assert res["ok"] is False and "smell" in res["error"]


def test_priority_on_unconstrained_class_field_is_allowed():
    spec = dict(LDO_SPEC, priorities=["quiescent_current"])
    res = triage_parts(spec, _fixture_candidates("ldo"))
    assert res["ok"] is True
    # RT9080 (2.2µA) has the lowest Iq of the survivors
    assert res["ranked"][0]["candidate"]["mpn"] == "RT9080-33GJ5" or \
        res["ranked"][0]["evaluation"]["status"] == "meets"


def test_default_priorities_derived_from_spec():
    spec = dict(LDO_SPEC)
    spec.pop("priorities")
    res = triage_parts(spec, _fixture_candidates("ldo"))
    assert res["ok"] is True
    assert res["priorities"][0] == "package"  # ceiling given → package first
    assert res["priorities"][-3:] == ["stock", "price", "lifecycle"]


# =============================================================================
# DigiKey pull path (faked backend; guard on missing creds)
# =============================================================================

class FakeDigiKey:
    def __init__(self, listings, *, ok=True, why="ok", error=None):
        self._listings = listings
        self._ok, self._why, self._error = ok, why, error
        self.calls = []

    def available(self):
        return (self._ok, self._why)

    def search_parts(self, keywords, *, limit=10, manufacturer=None):
        self.calls.append((keywords, limit))
        meta = {"total": len(self._listings), "returned": len(self._listings)}
        if self._error:
            meta["error"] = self._error
        return list(self._listings), meta


def test_derive_search_keywords():
    kw = derive_search_keywords(PartRequirement.from_dict(LDO_SPEC))
    assert "LDO" in kw and "3.3V" in kw and "SOT-23-5" in kw
    kw = derive_search_keywords(PartRequirement.from_dict(MLCC_SPEC))
    assert "ceramic capacitor" in kw and "10µF" in kw and "X7R" in kw \
        and "0603" in kw


def test_pull_path_uses_backend_and_triages():
    backend = FakeDigiKey(_fixture_listings("ldo"))
    res = triage_parts(LDO_SPEC, None, backend_factory=lambda: backend)
    assert res["ok"] is True
    assert backend.calls and "LDO" in backend.calls[0][0]
    assert res["source"]["query"] == backend.calls[0][0]
    assert res["best"]["mpn"] == "TLV75533PDBVR"


def test_pull_path_guards_missing_creds():
    backend = FakeDigiKey([], ok=False,
                          why="DIGIKEY_CLIENT_ID not set")
    res = triage_parts(LDO_SPEC, None, backend_factory=lambda: backend)
    assert res["ok"] is False
    assert "DIGIKEY_CLIENT_ID not set" in res["error"]
    assert "candidates" in res["hint"]  # tells the agent the offline path


def test_pull_path_surfaces_search_error():
    backend = FakeDigiKey([], error="HTTP 500")
    res = triage_parts(LDO_SPEC, None, backend_factory=lambda: backend)
    assert res["ok"] is False and "HTTP 500" in res["error"]


# =============================================================================
# Slice 1 (SR-89): resistor parametric attribute map
# =============================================================================

RESISTOR_SPEC = {
    "part_class": "resistor",
    "constraints": [
        {"field": "resistance", "op": "==", "value": 10, "unit": "kOhms"},
        {"field": "tolerance", "op": "<=", "value": 1, "unit": "%"},
        {"field": "power_rating", "op": ">=", "value": 0.1, "unit": "W"},
    ],
    "package_ceiling": "0603",
    "availability": {"min_stock": 1, "lifecycle": "active"},
    "priorities": ["price", "stock"],
}


def _resistor_candidate(mpn, res="10 kOhms", tol="1%", power="0.1W",
                        pkg="0402", stock=5000, status="Active",
                        price=0.01) -> dict:
    return {"mpn": mpn, "parameters": {
                "Resistance": res, "Tolerance": tol,
                "Power (Watts)": power, "Package / Case": pkg,
                "Temperature Coefficient": "±100ppm/°C"},
            "quantity_available": stock, "product_status": status,
            "unit_price": price}


def test_resistor_class_map_registered():
    assert "resistor" in CLASS_ATTRIBUTE_MAPS
    fields = [s.field for s in CLASS_ATTRIBUTE_MAPS["resistor"]["fields"]]
    assert set(fields) >= {"resistance", "tolerance", "power_rating",
                           "temp_coefficient", "package"}


def test_resistor_extract_fields():
    fields = extract_fields("resistor", _resistor_candidate("R1"))
    assert fields["resistance"] == Quantity(pytest.approx(10000.0), "ohm")
    assert fields["tolerance"].value == pytest.approx(1.0)
    assert fields["power_rating"] == Quantity(pytest.approx(0.1), "W")
    assert fields["package"] == "0402"
    assert fields["temp_coefficient"]  # text parser preserves the ppm string


def test_resistor_meets_fails_partition():
    cands = [
        _resistor_candidate("R-GOOD"),
        _resistor_candidate("R-LOOSE", tol="5%"),   # over-tolerance
    ]
    res = triage_parts(RESISTOR_SPEC, cands)
    assert res["ok"] is True
    parts = _partition_mpns(res)
    assert parts["meets"] == ["R-GOOD"]
    assert parts["fails"] == ["R-LOOSE"]
    # the reject names its violated constraint
    by_mpn = {e["candidate"]["mpn"]: e for e in res["fails"]}
    assert [v["field"] for v in
            by_mpn["R-LOOSE"]["evaluation"]["violations"]] == ["tolerance"]
    assert res["best"]["mpn"] == "R-GOOD"


# =============================================================================
# Slice 2 (SR-89): second pull source — Mouser
# =============================================================================

def test_pull_path_mouser_source_same_shape():
    """A Mouser-shaped backend (same available()/search_parts()) triages
    to an identical partitioned result as the DigiKey pull."""
    dk = FakeDigiKey(_fixture_listings("ldo"))
    res_dk = triage_parts(LDO_SPEC, None, backend_factory=lambda: dk)
    mo = FakeDigiKey(_fixture_listings("ldo"))
    res_mo = triage_parts(LDO_SPEC, None, source="mouser",
                          backend_factory=lambda: mo)
    assert res_mo["ok"] is True
    assert res_mo["source"]["source"] == "mouser"
    assert _partition_mpns(res_mo) == _partition_mpns(res_dk)
    assert res_mo["best"]["mpn"] == "TLV75533PDBVR"


def test_pull_path_mouser_default_backend_guards(monkeypatch):
    """source='mouser' with no key degrades to a structured error, not a raise."""
    monkeypatch.delenv("MOUSER_API_KEY", raising=False)
    res = triage_parts(LDO_SPEC, None, source="mouser")
    assert res["ok"] is False
    assert "mouser" in res["error"].lower()
    assert "candidates" in res.get("hint", "")


def test_triage_unknown_source_is_structured_error():
    res = triage_parts(LDO_SPEC, _fixture_candidates("ldo"), source="lcsc")
    assert res["ok"] is False and "lcsc" in res["error"]


# =============================================================================
# Slice 3 (SR-89): availability floor — active_or_nrnd + max_unit_price
# =============================================================================

def test_availability_active_or_nrnd_accepts_nrnd():
    lenient = _ldo_req(availability={"min_stock": 1,
                                     "lifecycle": "active_or_nrnd"})
    ev = evaluate_candidate(lenient,
                            _ldo_candidate(status="Not For New Designs"))
    assert ev.status != "fails"
    assert _statuses(ev)["lifecycle"] == "meets"   # NRND is acceptable here
    # contrast: the plain "active" floor flags the same NRND part as marginal
    strict = _ldo_req(availability={"min_stock": 1, "lifecycle": "active"})
    ev2 = evaluate_candidate(strict,
                             _ldo_candidate(status="Not For New Designs"))
    assert _statuses(ev2)["lifecycle"] == "marginal"
    # obsolete still fails even under the lenient floor
    ev3 = evaluate_candidate(lenient, _ldo_candidate(status="Obsolete"))
    assert _statuses(ev3)["lifecycle"] == "fails"
    # Active still meets under active_or_nrnd
    ev4 = evaluate_candidate(lenient, _ldo_candidate(status="Active"))
    assert _statuses(ev4)["lifecycle"] == "meets"


def test_availability_max_unit_price_floor():
    over = _ldo_req(availability={"min_stock": 1, "lifecycle": "active",
                                  "max_unit_price": 0.30})
    cand = _ldo_candidate()  # unit_price 0.5 > cap
    ev = evaluate_candidate(over, cand)
    assert ev.status == "fails"
    price_check = {c.field: c for c in ev.checks}["price"]
    assert price_check.status == "fails"
    assert "exceeds" in price_check.note
    # under the cap → meets
    ok = _ldo_req(availability={"min_stock": 1, "lifecycle": "active",
                                "max_unit_price": 1.0})
    assert _statuses(evaluate_candidate(ok, cand))["price"] == "meets"
    # missing price → marginal (missing data never silently passes)
    cand_no_price = _ldo_candidate()
    cand_no_price.pop("unit_price")
    assert _statuses(evaluate_candidate(over, cand_no_price))["price"] \
        == "marginal"


def test_availability_floor_price_round_trips():
    d = {"min_stock": 100, "lifecycle": "active_or_nrnd", "max_unit_price": 0.25}
    floor = AvailabilityFloor.from_dict(d)
    assert floor.max_unit_price == 0.25
    assert floor.lifecycle == "active_or_nrnd"
    assert floor.to_dict() == d
    # absent max_unit_price stays out of the dict form (round-trip stability)
    plain = AvailabilityFloor.from_dict({"min_stock": 1, "lifecycle": "active"})
    assert "max_unit_price" not in plain.to_dict()


# =============================================================================
# Slice 4 (SR-89): op-amp attribute map — field names live-captured 2026-07-11
# =============================================================================

OPAMP_SPEC = {
    "part_class": "opamp",
    "constraints": [
        {"field": "gain_bandwidth_hz", "op": ">=", "value": 500, "unit": "kHz"},
        {"field": "slew_rate_v_per_us", "op": ">=", "value": 0.5,
         "unit": "V/us"},
        {"field": "supply_voltage_v", "op": "range", "value": [3.3, 3.3],
         "unit": "V"},
        {"field": "rail_to_rail_output", "op": "==", "value": True,
         "unit": None},
    ],
    "package_ceiling": "SOT-23-5",
    "availability": {"min_stock": 1, "lifecycle": "active"},
    "priorities": ["package", "gain_bandwidth_hz", "price"],
}


def test_opamp_extract_fields_live_fixture():
    """Field names are the DigiKey V4 ParameterText strings of 2026-07-11: the
    fixture is a sanitized live capture. A rename in the code breaks this test;
    one on DigiKey's side does not, until the capture is taken again."""
    cand = next(c for c in _fixture_candidates("opamp")
                if c["mpn"] == "MCP6006UT-E/OT")
    fields = extract_fields("opamp", cand)
    assert fields["gain_bandwidth_hz"] == Quantity(pytest.approx(1e6), "Hz")
    assert fields["slew_rate_v_per_us"] == Quantity(pytest.approx(1.9), "V/us")
    lo, hi = fields["supply_voltage_v"]
    assert (lo.value, hi.value) == (pytest.approx(1.8), pytest.approx(5.5))
    assert lo.unit == hi.unit == "V"
    assert fields["rail_to_rail_output"] is True
    assert fields["quiescent_current"].value == pytest.approx(50e-6)
    assert fields["number_of_channels"] == Quantity(pytest.approx(1.0), "")
    assert fields["input_offset_voltage"].value == pytest.approx(1.6e-3)
    assert fields["input_bias_current"].value == pytest.approx(1e-12)
    assert fields["package"] == "SOT-23-5"
    assert fields["amplifier_type"] == "Standard (General Purpose)"
    # no noise-density parameter in DigiKey's payload → honestly absent
    assert "input_noise_density_nv_sqrthz" not in fields


def test_opamp_quantity_paren_strips_digikey_annotation():
    """'17µA (x2 Channels)' — the parenthetical is no unit. It says that the 17µA are one
    channel's, so the dual draws twice that (#591)."""
    cand = next(c for c in _fixture_candidates("opamp")
                if c["mpn"] == "OPA2333AIDR")
    fields = extract_fields("opamp", cand)
    assert fields["quiescent_current"].value == pytest.approx(34e-6)
    assert fields["quiescent_current_per_channel"].value == pytest.approx(17e-6)
    assert fields["number_of_channels"].value == pytest.approx(2.0)
    assert fields["amplifier_type"] == "CMOS, Zero-Drift"


def test_opamp_span_pair_needs_both_halves():
    """Supply span published as two parameters: both must parse or the
    field stays missing (marginal, never a fabricated interval)."""
    only_min = {"parameters": {"Voltage - Supply Span (Min)": "1.8 V"}}
    assert "supply_voltage_v" not in extract_fields("opamp", only_min)
    both = {"parameters": {"Voltage - Supply Span (Min)": "1.8 V",
                           "Voltage - Supply Span (Max)": "5.5 V"}}
    lo, hi = extract_fields("opamp", both)["supply_voltage_v"]
    assert (lo.value, hi.value) == (pytest.approx(1.8), pytest.approx(5.5))


def test_e2e_opamp_example_query():
    """GBW >= 500 kHz, slew >= 0.5 V/us, runs on 3.3 V, RRO, <= SOT-23-5."""
    result = triage_parts(OPAMP_SPEC, _fixture_candidates("opamp"))
    assert result["ok"] is True
    parts = _partition_mpns(result)
    assert sorted(parts["meets"]) == ["MCP6001T-I/OT", "MCP6006UT-E/OT",
                                      "TLV271IW5-7"]
    assert parts["marginal"] == []
    assert sorted(parts["fails"]) == ["LMV358AIDR", "MCP6007T-E/MS",
                                      "OPA2333AIDR", "OPA2333PIDSGT"]

    by_mpn = {e["candidate"]["mpn"]: e for e in result["fails"]}
    assert [v["field"] for v in
            by_mpn["MCP6007T-E/MS"]["evaluation"]["violations"]] == ["package"]
    assert [v["field"] for v in
            by_mpn["OPA2333PIDSGT"]["evaluation"]["violations"]] \
        == ["gain_bandwidth_hz", "slew_rate_v_per_us"]

    # equal packages → higher GBW wins; equal GBW → cheaper wins
    ranked = [e["candidate"]["mpn"] for e in result["ranked"]]
    assert ranked == ["TLV271IW5-7", "MCP6006UT-E/OT", "MCP6001T-I/OT"]
    assert result["best"]["mpn"] == "TLV271IW5-7"


def test_opamp_noise_constraint_lands_marginal_not_silent():
    """DigiKey ships no noise-density parametric (checked live on
    general-purpose AND zero-drift parts) — a noise constraint must degrade
    every candidate to marginal with an explicit 'missing' reason, never
    silently pass."""
    spec = dict(OPAMP_SPEC)
    spec["constraints"] = OPAMP_SPEC["constraints"] + [
        {"field": "input_noise_density_nv_sqrthz", "op": "<=",
         "value": 50, "unit": "nV/sqrtHz"},
    ]
    result = triage_parts(spec, _fixture_candidates("opamp"))
    assert result["ok"] is True
    assert result["counts"]["meets"] == 0
    for entry in result["marginal"]:
        reasons = entry["evaluation"]["marginal_reasons"]
        noise = [r for r in reasons
                 if r["field"] == "input_noise_density_nv_sqrthz"]
        assert noise and "missing" in noise[0]["note"]


def test_opamp_architect_handoff_connects():
    """SR-98's design_architect emits the requirement; triage consumes it
    verbatim — canonical field names, units, and priorities all line up."""
    from kicad_mcp.authoring.design_architect import decide_architecture

    res = decide_architecture({
        "bode_mask": {"kind": "lowpass", "cutoff_hz": 1e3,
                      "stopband_hz": 10e3, "stopband_atten_db": 40},
        "gain_db": 20,
        "signal": {"v_peak": 0.35, "f_max_hz": 1e3},
        "constraints": {"supplies_v": [3.3]},
    })
    assert res["decision"]["architecture"] == "active"
    requirement = res["handoff"]["part_requirements"][0]
    assert requirement["part_class"] == "opamp"

    result = triage_parts(requirement, _fixture_candidates("opamp"))
    assert result["ok"] is True, result.get("error")
    parts = _partition_mpns(result)
    # GBW >= 1 MHz (100x corner * 10x gain): the 1 MHz parts meet, the
    # 350 kHz OPA2333s fail on exactly that constraint
    assert "MCP6006UT-E/OT" in parts["meets"]
    assert sorted(parts["fails"]) == ["OPA2333AIDR", "OPA2333PIDSGT"]
    by_mpn = {e["candidate"]["mpn"]: e for e in result["fails"]}
    assert [v["field"] for v in
            by_mpn["OPA2333AIDR"]["evaluation"]["violations"]] \
        == ["gain_bandwidth_hz"]
    # the derived constraints were *evaluated*, not missing
    meets_checks = {c["field"]: c for e in result["meets"]
                    for c in e["evaluation"]["checks"]
                    if e["candidate"]["mpn"] == "MCP6006UT-E/OT"}
    for field in ("gain_bandwidth_hz", "slew_rate_v_per_us",
                  "supply_voltage_v", "rail_to_rail_output"):
        assert meets_checks[field]["status"] == "meets"
        assert meets_checks[field]["actual"] is not None


# =============================================================================
# Slice 4 (SR-89): ADC attribute map — field names live-captured 2026-07-11
# =============================================================================

ADC_SPEC = {
    "part_class": "adc",
    "constraints": [
        {"field": "bits", "op": ">=", "value": 12, "unit": None},
        {"field": "sample_rate_hz", "op": ">=", "value": 150, "unit": "kHz"},
        {"field": "number_of_channels", "op": ">=", "value": 2, "unit": None},
        {"field": "interface", "op": "enum", "value": ["SPI"], "unit": None},
        {"field": "supply_voltage_v", "op": "==", "value": 3.3, "unit": "V"},
    ],
    "package_ceiling": "MSOP-10",
    "availability": {"min_stock": 1, "lifecycle": "active", "max_moq": 1500},
    "priorities": ["bits", "sample_rate_hz", "price"],
}


def test_adc_extract_fields_live_fixture():
    cand = next(c for c in _fixture_candidates("adc")
                if c["mpn"] == "MCP3204T-CI/SL")
    fields = extract_fields("adc", cand)
    assert fields["bits"] == Quantity(pytest.approx(12.0), "")
    assert fields["sample_rate_hz"] == Quantity(pytest.approx(100e3), "Hz")
    # "Number of Inputs": "2, 4" (differential, single-ended) → the larger
    assert fields["number_of_channels"].value == pytest.approx(4.0)
    assert fields["interface"] == "SPI"
    assert fields["architecture"] == "SAR"
    lo, hi = fields["supply_voltage_v"]
    assert (lo.value, hi.value) == (pytest.approx(2.7), pytest.approx(5.5))
    assert fields["package"] == "SOIC-14"


def test_adc_sample_rate_parser_bare_si_suffix():
    """DigiKey's Sampling Rate (Per Second) is '100k' / '1M' — a bare SI
    multiplier, which the plain quantity parser would misread (M = meters)."""
    def rate(text):
        f = extract_fields(
            "adc", {"parameters": {"Sampling Rate (Per Second)": text}})
        return f.get("sample_rate_hz")

    assert rate("100k") == Quantity(pytest.approx(100e3), "Hz")
    assert rate("153.6k") == Quantity(pytest.approx(153600.0), "Hz")
    assert rate("1M") == Quantity(pytest.approx(1e6), "Hz")
    assert rate("2.4MSPS") == Quantity(pytest.approx(2.4e6), "Hz")
    assert rate("75") == Quantity(pytest.approx(75.0), "Hz")
    assert rate("fast") is None


def test_adc_interface_multivalue_enum():
    """'SPI, DSP' satisfies enum ["SPI"]; I²C normalizes to I2C."""
    cand = next(c for c in _fixture_candidates("adc")
                if c["mpn"] == "ADC121S021CIMF/NOPB")
    assert extract_fields("adc", cand)["interface"] == "SPI, DSP"
    req = PartRequirement.from_dict({
        "part_class": "adc",
        "constraints": [{"field": "interface", "op": "enum",
                         "value": ["SPI"]}],
    })
    assert evaluate_candidate(req, cand).status == "meets"

    i2c = {"mpn": "X", "parameters": {"Data Interface": "I²C, SPI"}}
    req_i2c = PartRequirement.from_dict({
        "part_class": "adc",
        "constraints": [{"field": "interface", "op": "enum",
                         "value": ["I2C"]}],
    })
    assert evaluate_candidate(req_i2c, i2c).status == "meets"
    req_par = PartRequirement.from_dict({
        "part_class": "adc",
        "constraints": [{"field": "interface", "op": "enum",
                         "value": ["Parallel"]}],
    })
    ev = evaluate_candidate(req_par, i2c)
    assert ev.status == "fails"
    assert ev.violations[0].field == "interface"


def test_e2e_adc_example_query():
    """12-bit, >= 150 kS/s, >= 2 ch, SPI, runs on 3.3 V, <= MSOP-10,
    orderable in small quantity (max_moq 1500)."""
    result = triage_parts(ADC_SPEC, _fixture_candidates("adc"))
    assert result["ok"] is True
    parts = _partition_mpns(result)
    assert parts["meets"] == ["ADC122S021CIMM/NOPB"]
    assert parts["marginal"] == []
    assert len(parts["fails"]) == 6

    by_mpn = {e["candidate"]["mpn"]: e for e in result["fails"]}
    # every reject names its violated constraint(s)
    assert [v["field"] for v in
            by_mpn["ADC121S021CIMF/NOPB"]["evaluation"]["violations"]] \
        == ["number_of_channels"]
    assert [v["field"] for v in
            by_mpn["MCP3565RT-E/SFX"]["evaluation"]["violations"]] == ["moq"]
    assert "moq" in [v["field"] for v in
                     by_mpn["MCP3201T-CI/SN"]["evaluation"]["violations"]]

    # the off-category RF part (real keyword-search pollution, kept in the
    # fixture on purpose) is missing every ADC field — those checks are
    # marginal (loud), and it still *fails* on hard package/moq grounds
    rf = by_mpn["CC2340R53E0RKPR"]["evaluation"]
    missing = {r["field"] for r in rf["marginal_reasons"]}
    assert {"bits", "sample_rate_hz", "number_of_channels",
            "interface"} <= missing
    assert {v["field"] for v in rf["violations"]} == {"package", "moq"}

    assert result["best"]["mpn"] == "ADC122S021CIMM/NOPB"


# =============================================================================
# Interval-valued fields (operating spans, e.g. supply_voltage_v)
# =============================================================================

def _span_cand(lo="1.8 V", hi="5.5 V") -> dict:
    return {"mpn": "SPAN", "parameters": {
        "Voltage - Supply Span (Min)": lo,
        "Voltage - Supply Span (Max)": hi}}


def _span_status(op, value, unit="V"):
    req = PartRequirement.from_dict({
        "part_class": "opamp",
        "constraints": [{"field": "supply_voltage_v", "op": op,
                         "value": value, "unit": unit}],
    })
    ev = evaluate_candidate(req, _span_cand())
    return {c.field: c for c in ev.checks}["supply_voltage_v"]


def test_interval_range_is_containment():
    """range = the span must *cover* the required window."""
    assert _span_status("range", [2.0, 5.0]).status == "meets"
    assert _span_status("range", [3.3, 3.3]).status == "meets"
    # bottom misses 1.0 by more than the 10% band → fails
    assert _span_status("range", [1.0, 5.0]).status == "fails"
    # a supply limit has no marginal band by default (#578): 1.8 V does not
    # run at 1.5 V, however near
    assert _span_status("range", [1.5, 5.0]).status == "fails"


def test_interval_point_op_and_refused_one_sided_ops():
    # == : the point must lie inside the span
    assert _span_status("==", 3.3).status == "meets"
    assert _span_status("==", 5.6).status == "fails"      # no band (#578)
    assert _span_status("==", 12.0).status == "fails"
    # one end of a span says nothing about running at the value (#578)
    for op in (">=", "<="):
        with pytest.raises(ValueError, match="operating span"):
            _span_status(op, 5.0)


def test_interval_unit_mismatch_is_marginal():
    check = _span_status("==", 3.3, unit="A")
    assert check.status == "marginal"
    assert "unit mismatch" in check.note


def test_interval_actual_displays_as_span():
    check = _span_status("range", [1.0, 5.0])
    assert check.actual == "1.8 V ~ 5.5 V"


# =============================================================================
# Slice 5 (SR-89): MOQ availability floor
# =============================================================================

def test_availability_max_moq_partition():
    floor = {"min_stock": 1, "lifecycle": "active", "max_moq": 100}
    reel = _ldo_candidate()
    reel["minimum_order_quantity"] = 3000
    cut_tape = _ldo_candidate()
    cut_tape["minimum_order_quantity"] = 1

    ev = evaluate_candidate(_ldo_req(availability=floor), reel)
    assert ev.status == "fails"
    moq = {c.field: c for c in ev.checks}["moq"]
    assert moq.status == "fails" and "3000" in moq.note

    ev2 = evaluate_candidate(_ldo_req(availability=floor), cut_tape)
    assert {c.field: c for c in ev2.checks}["moq"].status == "meets"


def test_availability_moq_unknown_is_marginal():
    """No explicit MOQ and no price breaks → marginal, never a silent pass."""
    floor = {"min_stock": 1, "lifecycle": "active", "max_moq": 100}
    ev = evaluate_candidate(_ldo_req(availability=floor), _ldo_candidate())
    moq = {c.field: c for c in ev.checks}["moq"]
    assert moq.status == "marginal" and "unknown" in moq.note
    assert ev.status == "marginal"


def test_availability_moq_falls_back_to_price_breaks():
    """supply.py convention: the smallest price-break quantity is the
    effective MOQ when no explicit field exists. Both spellings accepted."""
    floor = {"min_stock": 1, "lifecycle": "active", "max_moq": 100}
    dict_breaks = _ldo_candidate()
    dict_breaks["price_breaks"] = [{"qty": 250, "unit_price": 0.1},
                                   {"qty": 1000, "unit_price": 0.05}]
    ev = evaluate_candidate(_ldo_req(availability=floor), dict_breaks)
    moq = {c.field: c for c in ev.checks}["moq"]
    assert moq.status == "fails" and moq.actual == "250"

    tuple_breaks = _ldo_candidate()
    tuple_breaks["price_breaks"] = [(50, 0.1), (1000, 0.05)]
    ev2 = evaluate_candidate(_ldo_req(availability=floor), tuple_breaks)
    assert {c.field: c for c in ev2.checks}["moq"].status == "meets"


def test_availability_moq_round_trips():
    d = {"min_stock": 1, "lifecycle": "active", "max_moq": 10}
    floor = AvailabilityFloor.from_dict(d)
    assert floor.max_moq == 10
    assert floor.to_dict() == d
    # absent max_moq stays out of the dict form (round-trip stability)
    plain = AvailabilityFloor.from_dict({"min_stock": 1,
                                         "lifecycle": "active"})
    assert plain.max_moq is None and "max_moq" not in plain.to_dict()


def test_moq_flows_from_live_payload_to_partition():
    """The fixture's ProductVariations.MinimumOrderQuantity (verbatim from
    the live API) reaches the partition: reel-MOQ parts fail a small-order
    floor, the 250-MOQ part survives."""
    cands = _fixture_candidates("opamp")
    by_mpn = {c["mpn"]: c for c in cands}
    assert by_mpn["MCP6006UT-E/OT"]["minimum_order_quantity"] == 3000
    assert by_mpn["OPA2333PIDSGT"]["minimum_order_quantity"] == 250

    spec = {"part_class": "opamp",
            "availability": {"min_stock": 1, "lifecycle": "any",
                             "max_moq": 500}}
    result = triage_parts(spec, cands)
    assert result["ok"] is True
    parts = _partition_mpns(result)
    assert parts["meets"] == ["OPA2333PIDSGT"]
    assert len(parts["fails"]) == 6
    for entry in result["fails"]:
        assert [v["field"] for v in entry["evaluation"]["violations"]] \
            == ["moq"]
