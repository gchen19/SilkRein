"""#470 — DigiKey's part number goes from the resolver to the symbol and the BOM.

The number belongs to one exact MPN and packaging, so it never outlives a change
of MPN. Mouser's API terms forbid storing what the API returns, so a Mouser
number is never written to any file and the ``mouser`` BOM keeps saying so.
"""
from __future__ import annotations

import copy
import csv
import json
import re
import warnings

import pytest
from silkrein.authoring.authoring import build_project
from silkrein.fab import fab_bom_vendor as bv
from silkrein.parts.authoring import distributor_pn as dp
from silkrein.parts.authoring.mpn_resolver import resolve_circuit_mpns
from silkrein.parts.authoring.pcb.spec_parse import parse_spec
from silkrein.parts.footprints.digikey import PartListing, _parse_part_listings
from silkrein.parts.footprints.mouser import MouserPartListing
from silkrein.schematic.authoring.sch import sheet_reuse

DK = {"10k resistor": ("RC0603FR-0710KL", "311-10.0KHRCT-ND"),
      "100nF capacitor": ("GRM155R71H104KE14D", "490-10698-1-ND"),
      "NE555": ("NE555DR", "")}                    # a listing with no DigiKey number


def _listing(mpn, pn):
    return PartListing(mpn=mpn, digikey_pn=pn, manufacturer="ACME", description="d",
                       unit_price=0.1, quantity_available=100, product_status="Active",
                       minimum_order_quantity=1, packaging="Cut Tape (CT)")


def _search(keywords=None, *, limit=10, manufacturer=None):
    return [_listing(*DK[keywords])], {}


def _spec():
    return {
        "parts": [
            {"ref": "R1", "value": "10k", "footprint": "0603", "type": "resistor"},
            {"ref": "C1", "value": "100nF", "footprint": "0805", "type": "capacitor"},
            {"ref": "U1", "value": "NE555", "footprint": "SOIC-8", "type": "NE555"},
        ],
        "nets": [
            {"name": "VIN", "nodes": [["R1", "1"], ["U1", "8"]]},
            {"name": "MID", "nodes": [["R1", "2"], ["C1", "1"], ["U1", "2"]]},
            {"name": "GND", "nodes": [["C1", "2"], ["U1", "1"]]},
        ],
    }


def _props(spec: dict) -> dict[str, dict]:
    return {p.ref: p.properties for p in parse_spec(spec).parts}


# --- the number and the packaging it is for -----------------------------------

def test_listing_names_the_packaging_of_its_own_number():
    raw = {"Products": [{"ManufacturerProductNumber": "LM358DR", "ProductVariations": [
        {"DigiKeyProductNumber": "296-1014-2-ND", "MinimumOrderQuantity": 2500,
         "PackageType": {"Id": 1, "Name": "Tape & Reel (TR)"}},
        {"DigiKeyProductNumber": "296-1014-1-ND", "MinimumOrderQuantity": 1,
         "PackageType": {"Id": 2, "Name": "Cut Tape (CT)"}}]}]}
    (hit,) = _parse_part_listings(raw)
    assert (hit.digikey_pn, hit.packaging) == ("296-1014-2-ND", "Tape & Reel (TR)")
    assert dp.quoted_number(hit, "LM358DR") == {
        "pn": "296-1014-2-ND", "mpn": "LM358DR", "packaging": "Tape & Reel (TR)", "moq": 2500}
    # a top-level number that is no variation's has no known packaging
    raw["Products"][0]["DigiKeyProductNumber"] = "OTHER-ND"
    (hit,) = _parse_part_listings(raw)
    assert (hit.digikey_pn, hit.packaging) == ("OTHER-ND", "")


def test_resolver_records_the_number_for_exactly_its_pick():
    annotated, rep = resolve_circuit_mpns(_spec(), search_fn=_search)
    r1, c1, u1 = annotated["parts"]
    assert r1["distributor_pns"] == {"digikey": {
        "pn": "311-10.0KHRCT-ND", "mpn": "RC0603FR-0710KL",
        "packaging": "Cut Tape (CT)", "moq": 1}}
    assert c1["distributor_pns"]["digikey"]["pn"] == "490-10698-1-ND"
    assert u1["mpn"] == "NE555DR" and "distributor_pns" not in u1
    picks = {c["ref"]: c for c in rep.to_dict()["resolved"]}
    assert picks["R1"]["digikey_packaging"] == "Cut Tape (CT)"
    assert picks["U1"]["digikey_pn"] is None


def test_a_new_pick_without_a_number_drops_the_old_number():
    spec = _spec()
    u1 = spec["parts"][2]
    u1.update(mpn="NE555P", distributor_pns={"digikey": {"pn": "296-1411-5-ND",
                                                         "mpn": "NE555P"}})
    before = copy.deepcopy(spec)
    annotated, _ = resolve_circuit_mpns(spec, search_fn=_search)
    assert annotated["parts"][2]["mpn"] == "NE555DR"
    assert "distributor_pns" not in annotated["parts"][2]
    assert spec == before                               # the input is not mutated


def test_hand_set_numbers_follow_the_mpn_they_were_for():
    def resolve(part_extra):
        spec = _spec()
        spec["parts"][0].update(part_extra)
        annotated, rep = resolve_circuit_mpns(spec, search_fn=_search)
        return annotated["parts"][0], rep.to_dict()["dropped_distributor_numbers"]

    hand = {"DigiKey_PN": "OLD-ND", "Mouser": "71-OLD", "Role": "pullup"}
    # another MPN: both go, the rest stays, and the report names them
    part, dropped = resolve({"mpn": "CRCW060310K0", "properties": dict(hand)})
    assert part["properties"] == {"Role": "pullup"}
    assert {(d["property"], d["value"], d["was_for"], d["mpn"]) for d in dropped} == {
        ("DigiKey_PN", "OLD-ND", "CRCW060310K0", "RC0603FR-0710KL"),
        ("Mouser", "71-OLD", "CRCW060310K0", "RC0603FR-0710KL")}
    # the same MPN again: kept
    part, dropped = resolve({"mpn": "RC0603FR-0710KL", "properties": dict(hand)})
    assert part["properties"] == hand and dropped == []
    # a hand-set MPN property wins over the pick, so its numbers stay with it ...
    own = {**hand, "MPN": "CRCW060310K0"}
    part, dropped = resolve({"properties": own})
    assert part["properties"] == own and dropped == []
    # ... and the pick's number is for another part, so it is not written
    del own["DigiKey_PN"]
    with pytest.warns(UserWarning, match="is for MPN RC0603FR-0710KL"):
        assert "DigiKey" not in dp.promote({**part, "properties": own}, own)


# --- onto the symbol ----------------------------------------------------------

def test_parse_spec_writes_the_number_as_a_symbol_property():
    annotated, _ = resolve_circuit_mpns(_spec(), search_fn=_search)
    props = _props(annotated)
    assert props["R1"]["DigiKey"] == "311-10.0KHRCT-ND"
    assert props["C1"]["DigiKey"] == "490-10698-1-ND"
    assert "DigiKey" not in props["U1"]


@pytest.mark.parametrize("mpn", ["RC0603FR-0711KL", "rc0603fr-0710kl", None])
def test_a_number_never_outlives_its_mpn(mpn):
    annotated, _ = resolve_circuit_mpns(_spec(), search_fn=_search)
    if mpn is None:
        del annotated["parts"][0]["mpn"]
    else:
        annotated["parts"][0]["mpn"] = mpn
    with pytest.warns(UserWarning, match=r"R1: DigiKey number 311-10\.0KHRCT-ND is for MPN"):
        props = _props(annotated)
    assert "DigiKey" not in props["R1"]
    assert props["C1"]["DigiKey"] == "490-10698-1-ND"


def test_a_hand_typed_spelling_wins_and_a_malformed_block_is_refused():
    part = {"ref": "R1", "distributor_pns": {"digikey": {"pn": "A-ND", "mpn": "M"}}}
    hand = {"MPN": "M", "Digi-Key Part Number": "B-ND"}
    assert dp.promote(part, hand) == hand
    for bad in ("A-ND", {"digikey": "A-ND"}, {"digikey": {"mpn": "M"}}):
        with pytest.raises(ValueError, match="R1: distributor_pns must map"):
            dp.promote({"ref": "R1", "distributor_pns": bad}, {"MPN": "M"})


def test_no_numbers_means_nothing_is_added():
    props = {"MPN": "M"}
    assert dp.promote({"ref": "R1", "mpn": "M"}, props) is props


def test_circuit_to_spec_keeps_what_was_sourced():
    from silkrein.authoring.authoring.circuit_to_spec import circuit_to_spec

    circuit = {"primary_part": None, "parts": [
        {"ref": "R1", "type": "resistor", "value": "10k"},
        {"ref": "C1", "type": "capacitor", "value": "100nF"}],
        "nets": [{"name": "A", "nodes": [["R1", "1"], ["C1", "1"]]},
                 {"name": "B", "nodes": [["R1", "2"], ["C1", "2"]]}]}
    plain, _ = circuit_to_spec(circuit, {})
    assert not {"mpn", "distributor_pns", "properties"} & set(plain["parts"][0])
    annotated, _ = resolve_circuit_mpns(circuit, search_fn=_search)
    annotated["parts"][0]["properties"] = {"LCSC": "C98220"}
    sourced, _ = circuit_to_spec(annotated, {})
    assert _props(sourced)["R1"] == {"MPN": "RC0603FR-0710KL", "Manufacturer": "ACME",
                                     "DigiKey": "311-10.0KHRCT-ND", "LCSC": "C98220"}


def test_the_design_orchestrators_pick_carries_its_number():
    from silkrein.authoring.authoring import design_orchestrator as do

    listing = _listing("TLV271IW5-7", "TLV271IW5-7DICT-ND").to_dict()
    part = {"ref": "U1", "value": "OPAMP", "footprint": "SOIC-8", "spice": {"model": "x"},
            "distributor_pns": {"digikey": {"pn": "OLD-ND", "mpn": "OLD"}}}
    for best, want in ((listing, "TLV271IW5-7DICT-ND"), ({**listing, "digikey_pn": ""}, None)):
        spec = {"parts": [copy.deepcopy(part)], "nets": []}
        do._apply_selection_to_spec(spec, {
            "mpn": best["mpn"], "distributor_number": dp.quoted_number(best, best["mpn"])}, [], [])
        assert _props(spec)["U1"].get("DigiKey") == want


# --- Mouser: never stored -----------------------------------------------------

def _mouser_listing():
    return MouserPartListing(mpn="RC0603FR-0710KL", mouser_pn="603-RC0603FR-0710KL",
                             manufacturer="Yageo", description="d")


def test_a_mouser_number_is_never_taken_from_the_api():
    """Even through a plain function that hides the display-only backend."""
    assert "mouser" not in dp.STORABLE
    assert dp.quoted_number(_mouser_listing(), "RC0603FR-0710KL") is None
    assert dp.quoted_number({"mpn": "M", "digikey_pn": "X", "display_only": True}, "M") is None
    annotated, _ = resolve_circuit_mpns(
        {"parts": [_spec()["parts"][0]]},
        search_fn=lambda *a, **k: ([_mouser_listing()], {}))
    assert annotated["parts"][0]["mpn"] == "RC0603FR-0710KL"
    assert "603-RC0603FR" not in json.dumps(annotated)


def test_a_mouser_entry_in_a_spec_is_refused_with_the_reason():
    spec = _spec()
    spec["parts"][0].update(mpn="M", distributor_pns={"mouser": {"pn": "603-M", "mpn": "M"}})
    with pytest.warns(UserWarning, match="R1: the mouser part number was not written.*forbid"):
        props = _props(spec)
    assert "603-M" not in json.dumps(props)


# --- a real build -------------------------------------------------------------

@pytest.fixture(scope="module")
def sourced(tmp_path_factory):
    annotated, _ = resolve_circuit_mpns(_spec(), search_fn=_search)
    out = tmp_path_factory.mktemp("sourced_470") / "p"
    with warnings.catch_warnings():
        warnings.filterwarnings("error", message=".*part number was not written.*")
        build_project(annotated, out, project_name="p")
    return annotated, out


def test_the_number_adds_one_hidden_property_and_changes_nothing_else(sourced, tmp_path):
    annotated, out = sourced
    plain = copy.deepcopy(annotated)
    for part in plain["parts"]:
        part.pop("distributor_pns", None)
    build_project(plain, tmp_path / "p", project_name="p")
    with_numbers = (out / "p.kicad_sch").read_text()
    prop = re.compile(r'\t\t\(property "DigiKey" "[^"]*"\n\t\t\t\(at [^)]*\)\n'
                      r"\t\t\t\(effects \(font \(size 1\.27 1\.27\)\) \(hide yes\)\)\n\t\t\)\n")
    assert len(prop.findall(with_numbers)) == 2          # R1 and C1; U1 has no number
    without = (tmp_path / "p" / "p.kicad_sch").read_text()
    assert "DigiKey" not in without
    assert prop.sub("", with_numbers) == without


def test_the_sheet_reuse_key_sees_the_number(sourced):
    """An unchanged number keeps the sheet; the second build is ``pinned`` for
    any spec, because the first one's lock changes its inputs (SR-3275)."""
    annotated, out = sourced
    hows = [build_project(annotated, out, project_name="p")["schematic_reuse"]["how"]
            for _ in range(2)]
    assert hows[-1] == "kept"
    changed = copy.deepcopy(annotated)
    changed["parts"][0]["distributor_pns"]["digikey"]["pn"] = "311-10.0KHRTR-ND"
    assert sheet_reuse.run_key(changed, {}, {}) != sheet_reuse.run_key(annotated, {}, {})


def test_a_sourced_build_fills_the_digikey_bom_and_the_mouser_one_says_why_not(
        sourced, tmp_path):
    from silkrein.core.cli import KiCadCli
    try:
        cli = KiCadCli()
    except Exception as exc:
        pytest.skip(f"kicad-cli unavailable: {exc}")
    _, out = sourced
    res = bv.export_variants(cli, out / "p.kicad_sch", tmp_path, ["digikey", "mouser"])
    assert not res["errors"], res["errors"]
    with (tmp_path / "bom.digikey.csv").open(newline="") as fh:
        cells = {r["Reference Designator"]: r["Digi-Key Part Number"]
                 for r in csv.DictReader(fh)}
    assert cells == {"R1": "311-10.0KHRCT-ND", "C1": "490-10698-1-ND", "U1": ""}
    digikey, mouser = res["reports"]["digikey"], res["reports"]["mouser"]
    assert [(u["refs"], u["missing"]) for u in digikey["unfilled"]] == [
        (["U1"], ["Digi-Key Part Number"])]
    assert {u["refs"][0] for u in mouser["unfilled"]} == {"R1", "C1", "U1"}
    assert mouser["empty_columns"] == ["Mouser Part Number"]
    assert "forbid storing" in mouser["number_source"]
