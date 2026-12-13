"""Issue SR-753 — isolation ratings for barrier parts.

Three legs, in the order the issue lists them:

1. **Extraction** goldens against four real datasheets. Every asserted value
   was hand-read out of the vendor's own safety table before the parser
   existed; ``tests/datasets/isolation/PROVENANCE.md`` records the document,
   revision, page, URL and PDF sha256 for each, and which table each number
   came from. The fixtures are cached ``pdftotext -layout`` output, so these
   run offline.
2. **Selection** — filter/rank with the no-silent-fallback contract: a part
   with an unstated rating is *unverified*, never *qualified*, and an empty
   shortlist is an explicit structured refusal.
3. **BOM round-trip** — a spec part's ``isolation_rating`` survives
   ``parse_spec`` → ``check_isolation_topology`` → the BOM extras.

The negative cases carry most of the weight. A parser that finds creepage on
a well-formed TI table is easy; one that does not mistake a partial-discharge
test stimulus for a working-voltage rating is the thing worth pinning.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.datasheets import isolation_table as IT
from kicad_mcp.footprints import isolation_parts as IP

DATA = Path(__file__).resolve().parent / "datasets" / "isolation"


def _load(name: str) -> IT.IsolationData:
    path = DATA / name
    return IT.extract_isolation_data(path.read_text(encoding="utf-8"),
                                     part=path.stem, source=str(path))


@pytest.fixture(scope="module")
def iso7741() -> IT.IsolationData:
    return _load("ti_iso7741.txt")


@pytest.fixture(scope="module")
def iso1541() -> IT.IsolationData:
    return _load("ti_iso1541.txt")


@pytest.fixture(scope="module")
def vom617a() -> IT.IsolationData:
    return _load("vishay_vom617a.txt")


@pytest.fixture(scope="module")
def fourn25() -> IT.IsolationData:
    return _load("vishay_4n25.txt")


# --- 1. extraction goldens ------------------------------------------------
#
# ISO7741, SLLSEP4J §5.6 "Insulation Specifications", page 9 (+ VISO on p10).

def test_iso7741_finds_both_package_columns(iso7741):
    assert iso7741.packages == ["DW-16", "DBQ-16"]


def test_iso7741_dw16_distances(iso7741):
    # CLR/CPG rows: ">8 mm" for DW-16.
    assert iso7741.rating(IT.CREEPAGE_MM, "DW-16") == 8.0
    assert iso7741.rating(IT.CLEARANCE_MM, "DW-16") == 8.0


def test_iso7741_dbq16_distances_are_not_the_dw16_ones(iso7741):
    # The whole point of column attribution: DBQ-16 is >3.7 mm, less than
    # half DW-16. Crediting the small package with the big package's
    # creepage is the failure this pins.
    assert iso7741.rating(IT.CREEPAGE_MM, "DBQ-16") == 3.7
    assert iso7741.rating(IT.CLEARANCE_MM, "DBQ-16") == 3.7


def test_iso7741_dti_micrometres_are_converted_to_mm(iso7741):
    # Printed ">17 μm". A raw 17 would read as 17 mm — a 1000x error in the
    # unsafe direction on the one dimension nobody can inspect.
    assert iso7741.rating(IT.DTI_MM, "DW-16") == pytest.approx(0.017)
    assert iso7741.rating(IT.DTI_MM, "DBQ-16") == pytest.approx(0.017)


def test_iso7741_device_variant_rows_report_the_lowest(iso7741):
    # VIORM DW-16 is 2121 VPK for ISO774x and 1414 VPK for ISO7741B.
    assert iso7741.rating(IT.WORKING_VOLTAGE_VPK, "DW-16") == 1414.0
    assert any("working_voltage_vpk" in w and "DW-16" in w
               for w in iso7741.warnings)


def test_iso7741_voltage_family(iso7741):
    assert iso7741.rating(IT.TRANSIENT_VOLTAGE_VPK, "DW-16") == 8000.0
    assert iso7741.rating(IT.TRANSIENT_VOLTAGE_VPK, "DBQ-16") == 4242.0
    assert iso7741.rating(IT.IMPULSE_VOLTAGE_VPK, "DBQ-16") == 5000.0
    assert iso7741.rating(IT.WITHSTAND_VOLTAGE_VRMS, "DW-16") == 5000.0
    assert iso7741.rating(IT.WITHSTAND_VOLTAGE_VRMS, "DBQ-16") == 3000.0


def test_iso7741_context_rows(iso7741):
    assert iso7741.rating(IT.CTI_V, "DW-16") == 600.0
    assert iso7741.rating(IT.MATERIAL_GROUP, "DW-16") == "I"
    assert iso7741.rating(IT.POLLUTION_DEGREE, "DW-16") == 2.0


def test_iso7741_barrier_type_survives_a_line_break(iso7741):
    # The cover title wraps: "... Quad-Channel Digital\n     Isolators".
    assert iso7741.barrier_type == "digital_isolator"


# ISO1541, SLLSEB6F §6.6, page 8 — single column, DTI in mm.

def test_iso1541_single_column_ratings(iso1541):
    assert iso1541.packages == []
    assert iso1541.rating(IT.CREEPAGE_MM) == 4.0
    assert iso1541.rating(IT.CLEARANCE_MM) == 4.0
    assert iso1541.rating(IT.WORKING_VOLTAGE_VPK) == 566.0
    assert iso1541.rating(IT.TRANSIENT_VOLTAGE_VPK) == 4242.0
    assert iso1541.rating(IT.WITHSTAND_VOLTAGE_VRMS) == 2500.0
    assert iso1541.rating(IT.CTI_V) == 400.0
    assert iso1541.rating(IT.MATERIAL_GROUP) == "II"


def test_iso1541_dti_stated_in_mm(iso1541):
    # Same physical parameter as ISO7741's ">17 μm", printed in mm here.
    assert iso1541.rating(IT.DTI_MM) == pytest.approx(0.014)


def test_iso1541_partial_discharge_stimuli_are_not_ratings(iso1541):
    # The qpd rows state "Vpd(m) = 1.2 x VIORM = 680 VPK" and
    # "1.875 x VIORM = 1062 VPK". Both are conditioning voltages derived
    # FROM the rating; harvesting either would overwrite the part's real
    # working voltage (566) or transient voltage (4242) with a test stimulus.
    values = {float(e.value) for e in iso1541.entries
              if e.kind in (IT.WORKING_VOLTAGE_VPK, IT.TRANSIENT_VOLTAGE_VPK)}
    assert 680.0 not in values
    assert 1062.0 not in values
    assert values == {566.0, 4242.0}


def test_iso1541_overvoltage_category_row_is_not_a_working_voltage(iso1541):
    # "Rated mains voltage <= 300 VRMS   I-III" sits directly above the
    # VIORM row. Absorbing it as a continuation line hands the working
    # voltage a mains-category number.
    assert 300.0 not in {float(e.value) for e in iso1541.entries
                         if e.kind == IT.WORKING_VOLTAGE_VPK}


# VOM617A, Vishay doc 83446 "Safety and Insulation Ratings", page 4.

def test_vom617a_prose_dialect(vom617a):
    assert vom617a.barrier_type == "optocoupler"
    assert vom617a.rating(IT.CREEPAGE_MM) == 5.0
    assert vom617a.rating(IT.CLEARANCE_MM) == 5.0
    assert vom617a.rating(IT.DTI_MM) == pytest.approx(0.4)
    assert vom617a.rating(IT.WORKING_VOLTAGE_VPK) == 565.0
    assert vom617a.rating(IT.TRANSIENT_VOLTAGE_VPK) == 6000.0
    assert vom617a.rating(IT.WITHSTAND_VOLTAGE_VRMS) == 3750.0
    assert vom617a.rating(IT.CTI_V) == 175.0
    assert vom617a.rating(IT.POLLUTION_DEGREE) == 2.0


def test_vom617a_material_group_is_declared_unknown(vom617a):
    # Vishay does not print a material group on this datasheet.
    assert vom617a.rating(IT.MATERIAL_GROUP) is None
    assert IT.MATERIAL_GROUP in vom617a.unknown


# 4N25, Vishay doc 83725, "Absolute Maximum Ratings / COUPLER", page 2.

def test_4n25_sparse_dialect(fourn25):
    assert fourn25.barrier_type == "optocoupler"
    assert fourn25.rating(IT.CREEPAGE_MM) == 7.0
    assert fourn25.rating(IT.CLEARANCE_MM) == 7.0
    assert fourn25.rating(IT.WITHSTAND_VOLTAGE_VRMS) == 5000.0
    assert fourn25.rating(IT.CTI_V) == 175.0


def test_4n25_dti_from_a_wrapped_label(fourn25):
    # The label wraps ("Isolation thickness between emitter and" / "detector")
    # and the value sits on the line between them.
    assert fourn25.rating(IT.DTI_MM) == pytest.approx(0.4)


def test_4n25_working_voltage_is_declared_unknown_not_zero(fourn25):
    # This datasheet has no VIORM row at all. The distinction between "not
    # stated" and "zero" is the whole contract.
    assert fourn25.rating(IT.WORKING_VOLTAGE_VPK) is None
    assert IT.WORKING_VOLTAGE_VPK in fourn25.unknown
    assert IT.TRANSIENT_VOLTAGE_VPK in fourn25.unknown
    assert any("declared-unknown" in w for w in fourn25.warnings)


def test_cti_isolation_resistance_row_is_not_the_cti(fourn25):
    # "VIO = 500 V, Tamb = 25 °C   RIO   1012 Ω" follows the CTI row. 500 is
    # a bias condition for the insulation-resistance measurement.
    assert 500.0 not in {float(e.value) for e in fourn25.entries
                         if e.kind == IT.CTI_V}


# --- extraction: the no-fabrication contract ------------------------------

def test_insulation_level_is_never_extracted(vom617a):
    draft = vom617a.to_barrier_rating()
    assert "insulation" not in draft["rating"]
    assert "insulation" in draft["unsourced"]
    assert any("means-of-protection" in n for n in draft["notes"])


def test_barrier_rating_draft_carries_only_schema_fields(iso7741):
    # BarrierRating (SR-748) has no field for DTI, transient voltage, CTI,
    # material group or pollution degree. They are REPORTED rather than
    # dropped — dropping cross-stage intent is the SR-544 defect class.
    from kicad_mcp.authoring.isolation import BarrierRating

    draft = iso7741.to_barrier_rating(package="DW-16")
    schema = set(BarrierRating.__dataclass_fields__)
    assert set(draft["rating"]) <= schema
    assert draft["not_in_schema"]["dti_mm"] == pytest.approx(0.017)
    assert draft["not_in_schema"][IT.TRANSIENT_VOLTAGE_VPK] == 8000.0
    assert draft["not_in_schema"][IT.MATERIAL_GROUP] == "I"


def test_empty_text_yields_no_ratings_and_says_so():
    data = IT.extract_isolation_data("nothing to see here\n", part="x")
    assert data.entries == []
    assert set(IT.KINDS) <= set(data.unknown)
    assert any("no isolation ratings found" in w for w in data.warnings)


def test_barrier_type_unknown_is_not_guessed():
    kind, evidence = IT.classify_barrier_type("A voltage regulator.")
    assert kind is None and evidence is None


def test_missing_pdf_raises():
    with pytest.raises(FileNotFoundError):
        IT.extract_isolation_ratings("/nonexistent/nope.pdf")


# --- 2. selection ---------------------------------------------------------

def _candidates(*datas):
    out = []
    for d in datas:
        for pkg in (d.packages or [None]):
            c = d.to_candidate(package=pkg, mpn=f"{d.part}:{pkg or 'part'}")
            out.append(c)
    return out


def test_requirement_rejects_unknown_fields():
    with pytest.raises(ValueError, match="unknown isolation-requirement"):
        IP.IsolationRequirement.from_dict({"creepage": 8})


def test_requirement_rejects_a_bogus_insulation_level():
    with pytest.raises(ValueError, match="INSULATION_ENUM"):
        IP.IsolationRequirement(insulation="3xMOPP")


def test_creepage_filter_splits_the_two_iso7741_packages(iso7741):
    req = IP.IsolationRequirement(min_creepage_mm=8.0)
    res = IP.select_barrier_parts(req, _candidates(iso7741))
    assert res["ok"] is True
    assert res["counts"] == {"qualified": 1, "failed": 1,
                             "unverified": 0, "unrated": 0}
    assert res["best"]["package"] == "DW-16"
    assert res["failed"][0]["candidate"]["package"] == "DBQ-16"
    assert res["failed"][0]["failed_fields"] == ["min_creepage_mm"]


def test_unstated_rating_is_unverified_never_qualified(fourn25):
    # The 4N25 is a real, orderable, safety-rated optocoupler with 7 mm
    # creepage — but it publishes no working voltage. A working-voltage
    # filter must not pass it just because the creepage is generous.
    req = IP.IsolationRequirement(min_creepage_mm=5.0,
                                  working_voltage_v=400.0)
    res = IP.select_barrier_parts(req, _candidates(fourn25))
    assert res["ok"] is False
    assert res["counts"]["qualified"] == 0
    assert res["counts"]["unverified"] == 1
    assert res["ranked"] == [] and res["best"] is None
    ev = res["unverified"][0]
    assert ev["unknown_fields"] == ["working_voltage_v"]
    assert "declared-unknown" in " ".join(c["detail"] for c in ev["checks"])


def test_no_qualifying_part_says_so_explicitly(iso7741, fourn25):
    req = IP.IsolationRequirement(min_creepage_mm=20.0)
    res = IP.select_barrier_parts(req, _candidates(iso7741, fourn25))
    assert res["ok"] is False
    assert res["ranked"] == []
    assert "NO candidate qualifies" in res["reason"]
    assert "is NOT a fallback" in res["reason"]


def test_unrated_candidate_is_bucketed_separately_and_never_ranked(iso7741):
    plain = {"mpn": "GENERIC-RESISTOR"}
    req = IP.IsolationRequirement(min_creepage_mm=8.0)
    res = IP.select_barrier_parts(req, [*_candidates(iso7741), plain])
    assert res["counts"]["unrated"] == 1
    assert res["unrated"][0]["candidate"]["mpn"] == "GENERIC-RESISTOR"
    assert all(e["candidate"]["mpn"] != "GENERIC-RESISTOR"
               for e in res["ranked"])


def test_only_unrated_candidates_is_a_loud_refusal():
    req = IP.IsolationRequirement(min_creepage_mm=8.0)
    res = IP.select_barrier_parts(req, [{"mpn": "A"}, {"mpn": "B"}])
    assert res["ok"] is False
    assert res["counts"]["unrated"] == 2
    assert res["best"] is None
    assert "unrated" in res["reason"]


def test_vrms_requirement_against_a_vpk_rating_is_unverified(vom617a):
    # VOM617A's VIORM is 565 Vpeak. A naive compare against a 400 Vrms
    # requirement passes; the correct compare (565 Vpk vs 566 Vpk) is a
    # near-miss. Refuse rather than assume the waveform.
    req = IP.IsolationRequirement(working_voltage_v=400.0,
                                  working_voltage_basis="vrms")
    res = IP.select_barrier_parts(req, _candidates(vom617a))
    assert res["ok"] is False
    assert res["counts"]["unverified"] == 1
    detail = res["unverified"][0]["checks"][0]["detail"]
    assert "crest factor" in detail


def test_assume_sinusoidal_converts_and_records_the_assumption(vom617a):
    req = IP.IsolationRequirement(working_voltage_v=400.0,
                                  working_voltage_basis="vrms")
    res = IP.select_barrier_parts(req, _candidates(vom617a),
                                  assume_sinusoidal=True)
    # 400 Vrms -> 565.7 Vpk, just above the part's 565 Vpk.
    assert res["ok"] is False
    assert res["counts"]["failed"] == 1
    assert "ASSUMING a sinusoid" in res["failed"][0]["checks"][0]["detail"]


def test_insulation_level_must_be_declared_to_be_checked(iso7741):
    # Extraction never fills it in, so an insulation filter over pure
    # datasheet candidates is unverified by construction.
    req = IP.IsolationRequirement(insulation="2xMOPP")
    res = IP.select_barrier_parts(req, _candidates(iso7741))
    assert res["counts"]["unverified"] == 2
    assert res["counts"]["qualified"] == 0


def test_declared_insulation_uses_the_moop_mopp_family_rule():
    req = IP.IsolationRequirement(insulation="1xMOPP")
    moop = {"mpn": "M", "type": "optocoupler", "insulation": "2xMOOP",
            "creepage_mm": 8.0}
    mopp = {"mpn": "P", "type": "optocoupler", "insulation": "2xMOPP",
            "creepage_mm": 8.0}
    res = IP.select_barrier_parts(req, [moop, mopp])
    assert res["counts"]["qualified"] == 1
    assert res["best"]["mpn"] == "P"
    assert res["failed"][0]["candidate"]["mpn"] == "M"


def test_type_filter_rejects_the_wrong_family(iso7741, vom617a):
    req = IP.IsolationRequirement(allowed_types=["optocoupler"],
                                  min_creepage_mm=5.0)
    res = IP.select_barrier_parts(req, _candidates(iso7741, vom617a))
    assert res["counts"]["qualified"] == 1
    assert res["best"]["type"] == "optocoupler"


def test_ranking_prefers_the_larger_margin(iso7741, vom617a):
    req = IP.IsolationRequirement(min_creepage_mm=3.0)
    res = IP.select_barrier_parts(req, _candidates(iso7741, vom617a))
    creepages = [e["candidate"]["creepage_mm"] for e in res["ranked"]]
    assert creepages == sorted(creepages, reverse=True)


def test_the_issues_worked_example(iso7741, vom617a, fourn25):
    """"2xMOPP at 250 Vrms working, >= 8 mm creepage" — the query from SR-753.

    Nothing qualifies from pure datasheet candidates, because no datasheet
    states a MOOP/MOPP count. That is the correct answer, and the shape of
    the refusal is what the acceptance criterion is about.
    """
    req = IP.IsolationRequirement(
        insulation="2xMOPP", working_voltage_v=250.0,
        working_voltage_basis="vrms", min_creepage_mm=8.0)
    res = IP.select_barrier_parts(req, _candidates(iso7741, vom617a, fourn25))
    assert res["ok"] is False
    assert res["counts"]["qualified"] == 0
    assert set(res["constrained_fields"]) == {
        "insulation", "working_voltage_v", "min_creepage_mm"}

    # Declaring the level a compliance assessment produced is what makes the
    # same part selectable — and only then.
    declared = iso7741.to_candidate(package="DW-16", mpn="ISO7741FDWR")
    declared["insulation"] = "2xMOPP"
    res2 = IP.select_barrier_parts(req, [declared], assume_sinusoidal=True)
    assert res2["ok"] is True
    assert res2["best"]["mpn"] == "ISO7741FDWR"


# --- 3. BOM round-trip ----------------------------------------------------

# A spec that actually exercises the whole chain: two isolation domains, a
# declared pair table, and two barrier parts straddling them. U1 declares its
# certified distances; U2 deliberately does not, so the "declared-unknown
# reaches the BOM" case is covered by the same fixture.
SPEC = {
    "name": "iso_roundtrip",
    "isolation": {"pairs": [{
        "domain_a": "MAINS", "domain_b": "PATIENT",
        "working_voltage_v": 250, "insulation": "1xMOPP",
    }]},
    "parts": [
        {"ref": "U1", "value": "ISO7741", "lib_id": "Isolator:ISO7741",
         "footprint": "Package_SO:SOIC-16W_7.5x10.3mm_P1.27mm",
         "mpn": "ISO7741FDWR",
         "isolation_rating": {
             "type": "digital_isolator", "working_voltage_v": 1414,
             "insulation": "2xMOPP", "creepage_mm": 8.0,
             "clearance_mm": 8.0,
             "sides": [["1", "2"], ["3", "4"]]}},
        {"ref": "U2", "value": "VOM617A", "lib_id": "Isolator:VOM617A",
         "footprint": "Package_DIP:DIP-4_W7.62mm",
         "mpn": "VOM617A",
         "isolation_rating": {
             "type": "optocoupler", "working_voltage_v": 565,
             "insulation": "1xMOPP",
             "sides": [["1", "2"], ["3", "4"]]}},
        {"ref": "R1", "value": "10k", "lib_id": "Device:R",
         "footprint": "Resistor_SMD:R_0402_1005Metric",
         "isolation_domain": "MAINS"},
        {"ref": "R2", "value": "10k", "lib_id": "Device:R",
         "footprint": "Resistor_SMD:R_0402_1005Metric",
         "isolation_domain": "PATIENT"},
    ],
    "nets": [
        {"name": "MAINS_A", "nodes": [["R1", "1"], ["U1", "1"], ["U2", "1"]]},
        {"name": "MAINS_B", "nodes": [["R1", "2"], ["U1", "2"], ["U2", "2"]]},
        {"name": "PAT_A", "nodes": [["R2", "1"], ["U1", "3"], ["U2", "3"]]},
        {"name": "PAT_B", "nodes": [["R2", "2"], ["U1", "4"], ["U2", "4"]]},
    ],
}


def test_isolation_rating_survives_parse_then_layer2_then_bom():
    from kicad_mcp.authoring.isolation import check_isolation_topology
    from kicad_mcp.authoring.pcb_writer import parse_spec

    circuit = parse_spec(SPEC, strict=False)

    # Layer 2 (SR-749) sees the barriers and clears the MAINS/PATIENT pair.
    verdict = check_isolation_topology(circuit)
    assert verdict["checked"] is True
    assert set(verdict["barrier_parts"]) == {"U1", "U2"}
    assert verdict["domains"] == ["MAINS", "PATIENT"]
    assert verdict["ok"] is True, verdict["violations"]

    # ...and the ratings reach the BOM extras, off the PARSED circuit.
    extras = IP.isolation_bom_extras(circuit)
    assert extras["counts"]["barrier_parts"] == 2
    by_ref = {r["ref"]: r for r in extras["rows"]}
    assert by_ref["U1"]["insulation"] == "2xMOPP"
    assert by_ref["U1"]["creepage_mm"] == 8.0
    assert by_ref["U1"]["mpn"] == "ISO7741FDWR"
    assert "R1" not in by_ref


def test_bom_extras_work_off_the_raw_spec_dict_too():
    extras = IP.isolation_bom_extras(SPEC)
    assert [r["ref"] for r in extras["rows"]] == ["U1", "U2"]
    assert extras["rows"][0]["isolation_type"] == "digital_isolator"


def test_bom_extras_flag_unsourced_fields_rather_than_blanking_them():
    # U2 declares no creepage/clearance. A blank BOM cell reads as "not
    # applicable"; declared_unknown reads as "nobody sourced this yet".
    extras = IP.isolation_bom_extras(SPEC)
    u2 = {r["ref"]: r for r in extras["rows"]}["U2"]
    assert u2["declared_unknown"] == ["clearance_mm", "creepage_mm"]
    assert "UNSOURCED:clearance_mm,creepage_mm" in u2["bom_field"]
    assert extras["counts"]["with_declared_unknowns"] == 1


def test_bom_field_is_a_single_reviewable_cell():
    extras = IP.isolation_bom_extras(SPEC)
    u1 = {r["ref"]: r for r in extras["rows"]}["U1"]
    assert u1["bom_field"] == (
        "2xMOPP digital_isolator 1414V creepage>=8mm clearance>=8mm")


def test_pcba_bom_lines_carry_the_rating():
    from kicad_mcp.quoting.pcba import bom_lines_from_circuit

    lines, _dnp = bom_lines_from_circuit(SPEC)
    by_mpn = {ln.get("mpn"): ln for ln in lines}
    assert by_mpn["ISO7741FDWR"]["isolation"]["insulation"] == "2xMOPP"
    assert by_mpn["ISO7741FDWR"]["isolation"]["creepage_mm"] == 8.0
    # A non-barrier line is untouched: no isolation key at all.
    assert "isolation" not in by_mpn[None]


def test_pcba_bom_lines_unchanged_without_isolation_intent():
    from kicad_mcp.quoting.pcba import bom_lines_from_circuit

    plain = {"parts": [{"ref": "R1", "value": "10k", "mpn": "RC0402"}]}
    lines, _ = bom_lines_from_circuit(plain)
    assert lines == [{"key": "RC0402", "lcsc": None, "mpn": "RC0402",
                      "value": "10k", "footprint": None, "refs": ["R1"],
                      "qty_per_board": 1}]


def test_bom_line_conflicting_ratings_are_reported_not_swallowed():
    from kicad_mcp.quoting.pcba import bom_lines_from_circuit

    spec = {"parts": [
        {"ref": "U1", "mpn": "SAME", "isolation_rating":
            {"type": "optocoupler", "insulation": "1xMOPP",
             "working_voltage_v": 565}},
        {"ref": "U2", "mpn": "SAME", "isolation_rating":
            {"type": "optocoupler", "insulation": "2xMOPP",
             "working_voltage_v": 565}},
    ]}
    lines, _ = bom_lines_from_circuit(spec)
    assert lines[0]["isolation"]["insulation"] == "1xMOPP"
    assert lines[0]["isolation_conflict"][0]["insulation"] == "2xMOPP"


def test_bom_extras_empty_for_a_spec_with_no_barriers():
    extras = IP.isolation_bom_extras({"parts": [{"ref": "R1"}]})
    assert extras["rows"] == []
    assert extras["counts"]["barrier_parts"] == 0
