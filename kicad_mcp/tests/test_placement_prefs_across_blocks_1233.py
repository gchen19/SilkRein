"""#1233: ``placement_prefs`` and ``isolation`` may name parts or domains of several blocks or
sheets. The slice of the spec that one of them is drawn from kept them whole, and its parse
refused the names that are elsewhere in the circuit."""
from __future__ import annotations

import copy

import pytest
from silkrein.authoring.sheets import check_sheets, compose_sheets
from silkrein.core.cli import KiCadCli
from silkrein.parts.authoring.pcb.spec_parse import parse_spec
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.sch.hierarchy import _subset_spec_dict_for_sheet

from tests._circuits_366 import written
from tests._two_sheets_719 import saved, two_sheets

_AT = {"U1": "a", "C1": "a", "U2": "b", "C2": "b"}
_PREFS = {"density": "compact", "edge_connectors": ["J1", "J3"],
          "keep_together": [["U1", "U2"], ["U1", "C1", "C3"]]}


def _spec(**top):
    return {"parts": [{"ref": r, "value": "1", "symbol": "Device:C", "footprint": "0603",
                       "isolation_domain": "PRI" if at == "a" else "SEC"}
                      for r, at in _AT.items()],
            "nets": [{"name": "A", "nodes": [["U1", "1"], ["C1", "1"]]},
                     {"name": "B", "nodes": [["U2", "1"], ["C2", "1"]]}], **top}


def _between(a, b):
    return {"domain_a": a, "domain_b": b, "insulation": "2xMOPP", "working_voltage_v": 250}


def _cut(spec, key):
    """``{sheet: its slice of the key}``, each slice read as the writer reads it."""
    out = {}
    for sheet in ("a", "b"):
        sub = _subset_spec_dict_for_sheet(spec, sheet, _AT)
        parse_spec(sub, strict=False)
        out[sheet] = sub[key]
    return out


def test_a_preference_keeps_the_parts_of_the_sheet():
    spec = _spec(placement_prefs={
        "density": "compact", "group_by": "role", "edge_connectors": ["U1", "C2"],
        "keep_together": [["U1", "U2"], ["C1", "U2", "U1"], ["U2", "C2"]]})
    before = copy.deepcopy(spec)
    rest = {"density": "compact", "group_by": "role"}
    assert _cut(spec, "placement_prefs") == {
        "a": {**rest, "edge_connectors": ["U1"], "keep_together": [["C1", "U1"]]},
        "b": {**rest, "edge_connectors": ["C2"], "keep_together": [["U2", "C2"]]}}
    assert spec == before, "the board is laid out from the whole spec"


def test_a_domain_pair_goes_where_one_of_its_domains_is_elsewhere():
    spec = _spec(isolation={"pairs": [_between("PRI", "SEC")]})
    assert _cut(spec, "isolation") == {"a": {"pairs": []}, "b": {"pairs": []}}
    spec["nets"][0]["isolation_domain"] = "SEC"         # a net says it on sheet a too
    assert _cut(spec, "isolation") == {"a": spec["isolation"], "b": {"pairs": []}}


@pytest.mark.parametrize(("top", "said"), [
    ({"placement_prefs": {"edge_connectors": ["U9"]}}, "U9"),
    ({"placement_prefs": {"keep_together": [["U1", "C1", "U9"]]}}, "U9"),
    ({"placement_prefs": {"keep_together": [["U2", "U9"]]}}, "unknown part"),
    ({"placement_prefs": {"keep_together": [["U1"]]}}, "≥2 refs"),
    ({"placement_prefs": {"keep_together": "U1"}}, "must be a list"),
    ({"placement_prefs": {"edge_connectors": [["U2"]]}}, "must be a ref string"),
    ({"isolation": {"pairs": [_between("SEC", "TERTIARY")]}}, "unknown|no part or net"),
])
def test_what_the_whole_spec_refuses_every_slice_refuses(top, said):
    with pytest.raises(ValueError, match=said):
        parse_spec(_spec(**top), strict=False)
    with pytest.raises(ValueError, match=said):
        _cut(_spec(**top), next(iter(top)))


@pytest.mark.parametrize("top", [
    {}, {"placement_prefs": None}, {"placement_prefs": {"density": "spaced"}},
    {"placement_prefs": {"keep_together": [["U1", "C1"]], "edge_connectors": None}}])
def test_a_block_that_names_nothing_elsewhere_is_handed_on_as_it_is(top):
    sub = _subset_spec_dict_for_sheet(_spec(**top), "a", _AT)
    assert {k: v for k, v in sub.items() if k not in ("parts", "nets")} == top


@pytest.fixture
def _kicad():
    try:
        KiCadCli()
    except FileNotFoundError:
        pytest.skip("kicad-cli is not installed")
    if "Regulator_Linear:AP2112K-3.3" not in stock_index():
        pytest.skip("KiCad's symbol libraries are not installed")


def _preferring():
    return two_sheets() | {"placement_prefs": copy.deepcopy(_PREFS)}


def _isolated():
    """An optocoupler between two domains, each on a block of its own."""
    spec = written("""
J1 | Drive | x2
R1 | 330
U1 | PC817 | Isolator:PC817 | Package_DIP:DIP-4_W7.62mm
R2 | 10k
J2 | Sense | x3
""", """
DRIVE: J1.1 R1.1
LED_A: R1.2 U1.1
RETURN: J1.2 U1.2
SENSE: U1.4 R2.2 J2.2
+3V3: R2.1 J2.1
GND: U1.3 J2.3
""")
    parts = {p["ref"]: p for p in spec["parts"]}
    for refs, domain in ((("J1", "R1"), "PRI"), (("R2", "J2"), "SEC")):
        for r in refs:
            parts[r]["isolation_domain"] = domain
    parts["U1"]["isolation_rating"] = {
        "type": "optocoupler", "insulation": "2xMOPP", "working_voltage_v": 250,
        "sides": [["1", "2"], ["3", "4"]]}
    return spec | {
        "isolation": {"pairs": [_between("PRI", "SEC")]},
        "clusters": [{"name": "drive", "title": "Drive", "parts": ["J1", "R1", "U1"]},
                     {"name": "sense", "title": "Sense", "parts": ["R2", "J2"]}]}


@pytest.mark.usefixtures("_kicad")
@pytest.mark.parametrize("spec", [_preferring(), _isolated()], ids=["preferences", "isolation"])
def test_every_block_is_drawn(tmp_path, spec):
    path = saved(tmp_path, spec)
    assert check_sheets(path)["ok"]
    got = compose_sheets(path, tmp_path / "out", "x", effort="preview", render=False)
    assert got["ok"] and got["parts_not_drawn"] == [], got


@pytest.mark.usefixtures("_kicad")
def test_a_part_that_no_block_has_is_refused(tmp_path):
    spec = _preferring()
    spec["placement_prefs"]["keep_together"][0].append("U9")
    path = saved(tmp_path, spec)
    for got in (check_sheets(path), compose_sheets(path, tmp_path / "out", "x", render=False)):
        assert not got["ok"] and "unknown part 'U9'" in str(got["errors"])
    assert not (tmp_path / "out").exists()


@pytest.mark.usefixtures("_kicad")
@pytest.mark.parametrize("name", ["preferences", "isolation"])
def test_build_project_draws_the_circuit_on_two_sheets(tmp_path, name):
    from silkrein.authoring.authoring.project_builder import build_project
    if name == "preferences":
        spec = {k: v for k, v in _preferring().items() if k != "clusters"}
    else:
        spec = _isolated()
        at = {r: c["name"] for c in spec.pop("clusters") for r in c["parts"]}
        spec["parts"] = [{**p, "sheet": at[p["ref"]]} for p in spec["parts"]]
    got = build_project(spec, tmp_path, project_name="x", build_budget_seconds=15)
    assert got["netlist_partition"]["ok"], got["netlist_partition"]
    assert {f.stem for f in tmp_path.glob("*.kicad_sch")} == {
        "x", *(p["sheet"] for p in spec["parts"])}
