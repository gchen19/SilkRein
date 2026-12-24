"""SR-2553 — the fab profiles emit, list and validate against the fabs' PUBLISHED
stackups.

Before this the profile named "JLC04161H-7628" emitted one generic table
(prepreg 0.1 / core 1.24 / prepreg 0.1 mm, er 4.5, 1 oz everywhere): the outer
dielectric was half the published 0.2104 mm, so a 50 ohm microstrip computed
from the board was 0.141 mm wide where the fab's laminate needs 0.350.

The default is now the published entry that table was NEAREST to,
JLC04161H-3313 (0.0994 mm prepreg), and the -7628 is selected by name with
``board.fab_stackup``; the build result says which one a board got and, when
it is not what the fab builds unasked, that it has to be selected at order.

The numbers asserted here are the ones transcribed from the fabs' pages on
2026-11-09 (``analysis/data/fab_stackups.json`` cites each).
"""
from __future__ import annotations

import asyncio
import copy
import json
from pathlib import Path

import pytest

from kicad_mcp.analysis import impedance
from kicad_mcp.authoring import build_pcb
from kicad_mcp.authoring import fab_stackup_catalog as cat
from kicad_mcp.authoring.board_spec import (
    FAB_PROFILES,
    BoardSpec,
    list_fab_profiles,
    parse_board_spec,
    resolve_stackup,
    stackup_provenance,
    validate_against_fab,
)
from kicad_mcp.authoring.board_spec_stackup import (
    _stackup_2layer,
    _stackup_4layer,
    _stackup_6layer,
)
from kicad_mcp.authoring.board_spec_stackup_check import validate_pcb_against_fab
from kicad_mcp.authoring.pcb_writer import parse_spec


def _raw() -> dict:
    return json.loads(cat.CATALOG_PATH.read_text(encoding="utf-8"))


def _spec(layers: int, **board) -> dict:
    return {
        "parts": [
            {"ref": "U1", "value": "MCU", "footprint": "SOIC-8"},
            {"ref": "C1", "value": "100nF", "footprint": "0402"},
        ],
        "nets": [
            {"name": "+3V3", "nodes": [["U1", "8"], ["C1", "1"]]},
            {"name": "GND", "nodes": [["U1", "5"], ["C1", "2"]]},
        ],
        "board": {"layers": layers, "size_mm": [40.0, 30.0], **board},
    }


def _stack_dicts(layers) -> list[dict]:
    """A resolved stackup as the spec's explicit ``stackup`` list."""
    out = []
    for lay in layers:
        d = {"name": lay.name, "kind": lay.kind, "thickness_mm": lay.thickness_mm}
        if lay.kind == "dielectric":
            d.update(epsilon_r=lay.epsilon_r, loss_tangent=lay.loss_tangent,
                     material=lay.material, dielectric_type=lay.dielectric_type)
        out.append(d)
    return out


# --- the catalog file --------------------------------------------------------


def test_the_shipped_catalog_passes_its_schema():
    entries = cat.load_catalog()
    assert {"JLC-2L-1.6", "JLC04161H-7628", "JLC04161H-3313", "JLC06161H-3313",
            "JLC06161H-2116", "OSHPark-4L-FR408HR",
            "OSHPark-6L-FR408HR"} <= set(entries)


@pytest.mark.parametrize("name", sorted(cat.load_catalog()))
def test_every_entry_is_sourced_and_adds_up(name):
    e = cat.get_stackup(name)
    assert e.source_url.startswith("https://")
    # JLCPCB's tables were read again for #748 and are unchanged
    assert e.retrieved == ("2026-12-24" if e.fab == "jlcpcb" else "2026-11-09")
    layers = e.to_layers()
    copper = [lay for lay in layers if lay.kind == "copper"]
    assert len(copper) == e.layers
    assert [lay.kind for lay in layers] == [
        "copper" if i % 2 == 0 else "dielectric" for i in range(len(layers))]
    assert all(lay.epsilon_r for lay in layers if lay.kind == "dielectric")
    # the rows (plus the mask/silk the fab lists outside them) sum to the
    # stated finished thickness within the fab's own tolerance
    raw = next(s for s in _raw()["stackups"] if s["name"] == name)
    total = sum(lay.thickness_mm for lay in layers) + raw.get("other_layers_mm", 0.0)
    assert abs(total - e.finished_thickness_mm) <= e.thickness_tolerance_mm
    # symmetric about the centre, as every published table here is
    heights = [lay.thickness_mm for lay in layers]
    assert heights == heights[::-1]


def test_an_unpublished_value_is_reported_as_assumed_not_passed_off():
    jlc = cat.get_stackup("JLC04161H-7628")
    assert {a["field"] for a in jlc.assumed_fields()} == {"loss_tangent"}
    assert all("publishes no loss tangent" in a["basis"]
               for a in jlc.assumed_fields())
    osh = cat.get_stackup("OSHPark-4L-FR408HR")
    core = [a for a in osh.assumed_fields() if a["layer"] == "dielectric 2"]
    assert {a["field"] for a in core} == {"epsilon_r", "loss_tangent"}
    # OSH Park's 6-layer page DOES publish df on its prepreg: nothing assumed
    six = cat.get_stackup("OSHPark-6L-FR408HR")
    assert not [a for a in six.assumed_fields() if a["layer"] == "dielectric 1"]
    assert six.to_layers()[1].loss_tangent == 0.011
    # the JLC 2-layer core height is derived, and says so
    assert any(a["field"] == "thickness_mm" and "derived" in a["basis"]
               for a in cat.get_stackup("JLC-2L-1.6").assumed_fields())


def test_two_plies_in_one_gap_merge_in_series():
    e = cat.get_stackup("JLC06161H-2116")
    outer = e.to_layers()[1]
    assert outer.thickness_mm == pytest.approx(0.127 + 0.0964)
    assert outer.epsilon_r == pytest.approx(
        0.2234 / (0.127 / 4.16 + 0.0964 / 4.1), abs=1e-4)
    assert outer.material == "2116+2313"
    row = e.layer_rows()[1]
    assert [p["material"] for p in row["plies"]] == ["2116", "2313"]


@pytest.mark.parametrize("mutate, needle", [
    (lambda d: d["stackups"][1].update(source="nowhere"), "unknown source"),
    (lambda d: d["sources"]["jlcpcb_impedance"].pop("retrieved"), "retrieved"),
    (lambda d: d["stackups"][1]["rows"].pop(), "alternate copper/dielectric"),
    (lambda d: d["stackups"][1].update(layers=6), "alternate copper/dielectric"),
    (lambda d: d["stackups"][1]["rows"][3]["plies"][0].update(thickness_mm=0.5),
     "outside"),
    (lambda d: d["stackups"][-2]["rows"][3]["plies"][0].pop("assumed"),
     "needs an assumed one"),
    (lambda d: d["stackups"][1]["rows"][1]["plies"][0].pop("loss_tangent"),
     "must state loss_tangent"),
    (lambda d: d["stackups"].append(copy.deepcopy(d["stackups"][1])),
     "duplicate name"),
    (lambda d: d.update(schema_version=99), "schema_version"),
])
def test_the_schema_check_bites(mutate, needle):
    doc = _raw()
    cat.check_catalog(doc)                 # the control: the file itself passes
    mutate(doc)
    with pytest.raises(cat.CatalogError, match=needle):
        cat.parse_catalog(doc)


# --- profiles build the published stackups -----------------------------------


_JLC4_3313 = [
    ("F.Cu", 0.035, None), ("dielectric 1", 0.0994, 4.1),
    ("In1.Cu", 0.0152, None), ("dielectric 2", 1.265, 4.6),
    ("In2.Cu", 0.0152, None), ("dielectric 3", 0.0994, 4.1),
    ("B.Cu", 0.035, None)]
_JLC4_7628 = [
    ("F.Cu", 0.035, None), ("dielectric 1", 0.2104, 4.4),
    ("In1.Cu", 0.0152, None), ("dielectric 2", 1.065, 4.6),
    ("In2.Cu", 0.0152, None), ("dielectric 3", 0.2104, 4.4),
    ("B.Cu", 0.035, None)]


def test_jlc_4layer_default_is_the_published_3313():
    """The entry the old generic table was nearest to: outer prepreg 0.0994
    against the 0.1 it emitted, so existing designs keep their numbers."""
    stack = resolve_stackup(BoardSpec(layers=4, fab_profile="jlcpcb_4layer"))
    assert [(x.name, x.thickness_mm, x.epsilon_r) for x in stack] == _JLC4_3313
    assert [x.dielectric_type for x in stack if x.kind == "dielectric"] == [
        "prepreg", "core", "prepreg"]


def test_fab_stackup_selects_the_published_7628():
    board = parse_board_spec({"layers": 4, "fab_profile": "jlcpcb_4layer",
                              "fab_stackup": "JLC04161H-7628"})
    stack = resolve_stackup(board)
    assert [(x.name, x.thickness_mm, x.epsilon_r) for x in stack] == _JLC4_7628
    prov = stackup_provenance(board)
    assert (prov["source"], prov["entry"]) == ("fab_catalog", "JLC04161H-7628")
    assert "order_note" not in prov        # it IS what JLCPCB builds unasked
    # a name the profile does not offer is refused at parse, not built
    with pytest.raises(ValueError, match="is not a 4-layer stackup jlcpcb_4layer"):
        parse_board_spec({"layers": 4, "fab_profile": "jlcpcb_4layer",
                          "fab_stackup": "JLC06161H-3313"})
    with pytest.raises(ValueError, match=r"generic_2layer offers \(offered: \[\]\)"):
        parse_board_spec({"layers": 4, "fab_stackup": "JLC04161H-7628"})
    # an explicit stackup list still wins over the name
    explicit = BoardSpec(layers=4, fab_profile="jlcpcb_4layer",
                         fab_stackup="JLC04161H-7628", stackup=_stackup_4layer())
    assert resolve_stackup(explicit) == _stackup_4layer()
    assert stackup_provenance(explicit)["source"] == "explicit"


def test_a_default_that_is_not_the_fabs_default_says_so():
    """JLCPCB builds the -7628 for an order that names no stackup, so a board
    on the -3313 default has to be ordered as one."""
    note = stackup_provenance(
        BoardSpec(layers=4, fab_profile="jlcpcb_4layer"))["order_note"]
    assert "select JLC04161H-3313 when ordering" in note
    assert "builds JLC04161H-7628" in note
    six = stackup_provenance(BoardSpec(layers=6, fab_profile="jlcpcb_6layer"))
    assert "JLC-6L-1.6-no-requirement" in six["order_note"]
    for key, n in (("jlcpcb_2layer", 2), ("oshpark_4layer", 4)):
        assert "order_note" not in stackup_provenance(
            BoardSpec(layers=n, fab_profile=key))
    # every profile with a catalog has exactly one fab-default per layer count
    for p in FAB_PROFILES.values():
        for names in p.offered_stackups.values():
            assert sum(cat.get_stackup(x).fab_default for x in names) == 1


def test_jlc_6layer_default_is_the_published_3313():
    stack = resolve_stackup(BoardSpec(layers=6, fab_profile="jlcpcb_6layer"))
    assert [(lay.thickness_mm, lay.epsilon_r) for lay in stack
            if lay.kind == "dielectric"] == [
        (0.0994, 4.1), (0.55, 4.6), (0.1088, 4.16), (0.55, 4.6), (0.0994, 4.1)]
    assert {lay.thickness_mm for lay in stack if lay.name.startswith("In")} == {0.0152}


def test_jlc_2layer_and_the_generic_tables_are_unchanged():
    """The published JLC 2-layer data (1.6 mm, er 4.5, 1 oz) IS the generic
    2-layer table, so those boards keep their bytes; and the generic profile —
    which names no fab — still emits the generic 4/6-layer tables."""
    assert FAB_PROFILES["jlcpcb_2layer"].default_stackups[2] == _stackup_2layer()
    assert resolve_stackup(BoardSpec(layers=4)) == _stackup_4layer()
    assert resolve_stackup(BoardSpec(layers=6)) == _stackup_6layer()
    for key in ("jlcpcb_hdi_6layer", "pcbway_hdi_multilayer"):
        assert resolve_stackup(BoardSpec(layers=4, fab_profile=key)) \
            == _stackup_4layer()
        assert stackup_provenance(
            BoardSpec(layers=4, fab_profile=key))["source"] == "generic"


def test_every_default_is_one_of_the_offered_entries():
    for p in FAB_PROFILES.values():
        for n, name in p.default_stackup_names.items():
            assert name in p.offered_stackups[n]
            assert p.default_stackups[n] == cat.get_stackup(name).to_layers()
            assert cat.get_stackup(name).layers == n
            assert n in p.supported_layers


@pytest.mark.parametrize(("board", "entry", "rows", "total", "w50_mm"), [
    # SR-3037: 0.149 / 0.350 by IPC-2141A, which a 2-D solver reads 53.9 / 51.5 ohm
    ({}, "JLC04161H-3313", _JLC4_3313, 1.5642, 0.175),
    ({"fab_stackup": "JLC04161H-7628"}, "JLC04161H-7628", _JLC4_7628,
     1.5862, 0.372),
])
def test_a_jlc_4layer_build_emits_the_cited_values(
        tmp_path: Path, board, entry, rows, total, w50_mm):
    out = tmp_path / "jlc4.kicad_pcb"
    res = build_pcb(
        parse_spec(_spec(4, fab_profile="jlcpcb_4layer", **board)), out)
    assert res["board_thickness_mm"] == pytest.approx(total)
    st = res["stackup"]
    assert (st["source"], st["entry"]) == ("fab_catalog", entry)
    assert st["source_url"] == "https://jlcpcb.com/impedance"
    assert st["retrieved"] == "2026-12-24"
    assert st["modified_by"] == [] and st["catalog_match"]["status"] == "exact"
    assert [a["field"] for a in st["assumed"]] == ["loss_tangent"]
    # ... and the FILE says the same thing
    written = impedance.parse_stackup(out)
    assert [(x.name, x.thickness_mm, x.eps_r) for x in written] == rows
    assert f"(thickness {total:g})" in out.read_text()
    geo = impedance.layer_geometry(written, "F.Cu")
    w50 = impedance.solve_width_for_z0(
        50.0, geo["height_mm"], geo["copper_thickness_mm"], geo["eps_r"])
    # the generic table gave 0.141: 5 % off the -3313, 2.5x off the -7628
    assert w50 == pytest.approx(w50_mm, abs=0.002)


def test_the_build_result_names_the_source_for_each_kind(tmp_path: Path):
    def src(board):
        r = build_pcb(parse_spec(_spec(4, **board)), tmp_path / "b.kicad_pcb")
        return r["stackup"]

    generic = src({})
    assert (generic["source"], generic["entry"]) == ("generic", None)
    assert generic["catalog_match"] is None
    explicit = src({"fab_profile": "jlcpcb_4layer",
                    "stackup": _stack_dicts(_stackup_4layer())})
    assert (explicit["source"], explicit["entry"]) == ("explicit", None)
    assert explicit["catalog_match"]["status"] == "nearest"
    heavy = src({"fab_profile": "jlcpcb_4layer", "inner_copper_weight_oz": 1.0})
    assert heavy["source"] == "fab_catalog"
    assert heavy["modified_by"] == ["copper_weight_oz"]
    assert heavy["catalog_match"]["status"] == "nearest"
    assert {d["layer"] for d in heavy["catalog_match"]["deltas"]} == {
        "In1.Cu", "In2.Cu"}


def test_build_project_carries_the_stackup_to_its_own_result(tmp_path: Path):
    """The MCP ``build_project`` tool returns this dict; the provenance used to
    stop at ``build_pcb``."""
    from kicad_mcp.authoring import build_project

    r = build_project(_spec(4, fab_profile="jlcpcb_4layer"), tmp_path,
                      project_name="jlc4", schematic=False)
    assert r["board_thickness_mm"] == pytest.approx(1.5642)
    assert (r["stackup"]["source"], r["stackup"]["entry"]) == (
        "fab_catalog", "JLC04161H-3313")
    assert "select JLC04161H-3313 when ordering" in r["stackup"]["order_note"]
    bare = _spec(2)
    del bare["board"]
    r = build_project(bare, tmp_path / "bare", project_name="bare",
                      schematic=False)
    assert "stackup" not in r and "board_thickness_mm" not in r


# --- validation --------------------------------------------------------------


def test_validate_reports_the_old_generic_table_per_layer():
    board = BoardSpec(layers=4, fab_profile="jlcpcb_4layer",
                      stackup=_stackup_4layer())
    r = validate_against_fab(board)
    assert r["ok"] is True                      # advisory, not a refusal
    chk = r["stackup_check"]
    assert chk["source"] == "explicit"
    assert chk["spec"]["status"] == "nearest"
    # the table that carried the "-7628" name is nearest to the -3313
    assert chk["spec"]["entry"] == "JLC04161H-3313"
    deltas = {(d["layer"], d["field"]): d for d in chk["spec"]["deltas"]}
    assert deltas[("In1.Cu", "thickness_mm")]["delta"] == pytest.approx(0.0198)
    assert deltas[("dielectric 1", "epsilon_r")]["delta"] == pytest.approx(0.4)
    assert deltas[("dielectric 2", "thickness_mm")]["delta"] == pytest.approx(-0.025)
    assert set(deltas) == {
        ("In1.Cu", "thickness_mm"), ("In2.Cu", "thickness_mm"),
        ("dielectric 1", "thickness_mm"), ("dielectric 1", "epsilon_r"),
        ("dielectric 2", "thickness_mm"), ("dielectric 2", "epsilon_r"),
        ("dielectric 3", "thickness_mm"), ("dielectric 3", "epsilon_r")}
    [w] = [w for w in r["warnings"] if w["rule"] == "stackup"]
    assert "nearest is JLC04161H-3313" in w["message"]
    assert "dielectric 1 epsilon_r 4.5 vs 4.1" in w["message"]


def test_validate_against_the_entry_the_name_claimed():
    """Held against JLC04161H-7628 alone, the old table's outer prepreg is
    0.1104 mm short — more than half — which is ``no_match``."""
    seven = [cat.get_stackup("JLC04161H-7628")]
    r = cat.compare_with_catalog(_stackup_4layer(), seven)
    assert r["status"] == "no_match" and r["entry"] == "JLC04161H-7628"
    d = {(x["layer"], x["field"]): x["delta"] for x in r["deltas"]}
    assert d[("dielectric 1", "thickness_mm")] == pytest.approx(-0.1104)
    assert d[("dielectric 2", "thickness_mm")] == pytest.approx(0.175)


def test_validate_is_exact_and_silent_on_the_defaults():
    for key, n in (("jlcpcb_2layer", 2), ("jlcpcb_4layer", 4),
                   ("jlcpcb_6layer", 6), ("oshpark_4layer", 4)):
        r = validate_against_fab(BoardSpec(layers=n, fab_profile=key))
        assert r["stackup_check"]["spec"]["status"] == "exact", key
        assert not [w for w in r["warnings"] if w["rule"] == "stackup"], key
    r = validate_against_fab(BoardSpec(layers=4))          # generic: no catalog
    assert r["stackup_check"]["spec"]["status"] == "no_catalog"
    assert r["warnings"] == []


def test_an_offered_non_default_entry_validates_exact():
    stack = cat.get_stackup("JLC04161H-7628").to_layers()
    r = validate_against_fab(
        BoardSpec(layers=4, fab_profile="jlcpcb_4layer", stackup=stack))
    assert r["stackup_check"]["spec"] | {"offered": None} == {
        "status": "exact", "entry": "JLC04161H-7628", "copper_layers": 4,
        "deltas": [], "offered": None,
        "source_url": "https://jlcpcb.com/impedance", "retrieved": "2026-12-24"}


def test_an_explicit_stackup_must_have_layers_copper_entries():
    board = BoardSpec(layers=4, fab_profile="jlcpcb_4layer",
                      stackup=_stackup_2layer())
    r = validate_against_fab(board)
    [v] = [v for v in r["violations"] if v["rule"] == "stackup copper layers"]
    assert (v["requested"], v["minimum"]) == (2, 4)
    assert r["ok"] is False
    assert r["stackup_check"]["spec"]["status"] == "no_match"
    # ... and the spec parser refuses it, on any profile
    with pytest.raises(ValueError, match=r"2 copper layers but board\.layers is 4"):
        parse_board_spec({"layers": 4,
                          "stackup": _stack_dicts(_stackup_2layer())})


def test_a_board_file_is_validated_without_its_spec(tmp_path: Path):
    old = tmp_path / "generic4.kicad_pcb"
    build_pcb(parse_spec(_spec(4)), old)                 # the generic table
    r = validate_pcb_against_fab(old, "jlcpcb_4layer")
    assert r["ok"] is True and r["profile"] == "jlcpcb_4layer"
    bf = r["stackup_check"]["board_file"]
    assert (bf["status"], bf["entry"]) == ("nearest", "JLC04161H-3313")
    assert bf["board_thickness_mm"] == pytest.approx(1.58)
    assert {(d["layer"], d["field"]) for d in bf["deltas"]} >= {
        ("In1.Cu", "thickness_mm"), ("dielectric 1", "epsilon_r")}
    assert [w["rule"] for w in r["warnings"]] == ["stackup"]

    new = tmp_path / "jlc4.kicad_pcb"
    build_pcb(parse_spec(_spec(4, fab_profile="jlcpcb_4layer")), new)
    r = validate_pcb_against_fab(new, "jlcpcb_4layer")
    assert r["stackup_check"]["board_file"]["status"] == "exact"
    assert r["warnings"] == [] and r["violations"] == []
    # a 4-layer file against a 6-layer-only profile
    r = validate_pcb_against_fab(new, "jlcpcb_6layer")
    assert [v["rule"] for v in r["violations"]] == ["layers"]
    assert r["stackup_check"]["board_file"]["status"] == "no_match"

    # the spec path reads the file too, and sees the spec and the file disagree
    r = validate_against_fab(BoardSpec(layers=4, fab_profile="jlcpcb_4layer"),
                             routed_pcb=old)
    assert r["stackup_check"]["spec"]["status"] == "exact"
    assert r["stackup_check"]["board_file"]["status"] == "nearest"


def test_a_board_with_no_stackup_says_so(tmp_path: Path):
    bare = tmp_path / "bare.kicad_pcb"
    spec = _spec(2)
    del spec["board"]
    build_pcb(parse_spec(spec), bare)
    r = validate_pcb_against_fab(bare, "jlcpcb_2layer")
    assert r["stackup_check"]["board_file"]["status"] == "no_stackup"
    [w] = r["warnings"]
    assert "declares no (stackup)" in w["message"]


# --- listing, at the library and at the MCP seam -----------------------------


def _check_listing(profiles: list[dict]) -> None:
    by_key = {p["key"]: p for p in profiles}
    assert {"oshpark_2layer", "oshpark_4layer", "oshpark_6layer"} <= set(by_key)
    jlc4 = by_key["jlcpcb_4layer"]
    assert jlc4["default_stackups"] == {
        "4": {"source": "fab_catalog", "entry": "JLC04161H-3313",
              "published_stackup": True}}
    names = [e["name"] for e in jlc4["offered_stackups"]["4"]]
    assert names == ["JLC04161H-3313", "JLC04161H-7628", "JLC04161H-2116",
                     "JLC04161H-1080"]
    assert [e["fab_default"] for e in jlc4["offered_stackups"]["4"]] == [
        False, True, False, False]
    e = jlc4["offered_stackups"]["4"][1]
    assert {"name", "fab", "fab_code", "layers", "finished_thickness_mm",
            "thickness_tolerance_mm", "laminated_thickness_mm",
            "outer_copper_oz", "inner_copper_oz", "fab_default", "source_url",
            "retrieved", "published_as", "layer_rows", "assumed"} <= set(e)
    assert (e["finished_thickness_mm"], e["laminated_thickness_mm"],
            e["inner_copper_oz"]) == (1.6, 1.5862, 0.5)
    rows = e["layer_rows"]
    assert [r["kind"] for r in rows] == ["copper", "dielectric"] * 3 + ["copper"]
    assert rows[1] == {
        "name": "dielectric 1", "kind": "dielectric", "type": "prepreg",
        "material": "7628", "thickness_mm": 0.2104, "epsilon_r": 4.4,
        "epsilon_r_at_hz": None, "loss_tangent": 0.02,
        "assumed": ["loss_tangent"]}
    assert rows[2] == {"name": "In1.Cu", "kind": "copper",
                       "thickness_mm": 0.0152, "weight_oz": 0.5}
    osh = by_key["oshpark_4layer"]["offered_stackups"]["4"][0]
    assert osh["layer_rows"][1]["epsilon_r_at_hz"] == 1.0e9
    # a profile with no published entry says so instead of naming one
    hdi = by_key["jlcpcb_hdi_6layer"]
    assert hdi["offered_stackups"] == {}
    assert hdi["default_stackups"]["6"] == {"source": "generic", "entry": None,
                                            "published_stackup": False}
    json.dumps(profiles)                                   # JSON-clean


def test_list_fab_profiles_shape():
    _check_listing(list_fab_profiles())
    [one] = list_fab_profiles("jlcpcb_6layer", stackup_rows=False)
    assert one["key"] == "jlcpcb_6layer"
    assert all("layer_rows" not in e for e in one["offered_stackups"]["6"])
    assert one["offered_stackups"]["6"][0]["name"] == "JLC06161H-3313"
    with pytest.raises(ValueError, match="not known"):
        list_fab_profiles("nope")


def _call(name: str, args: dict) -> dict:
    from kicad_mcp import server

    out = asyncio.run(server.mcp._tool_manager.call_tool(name, args))
    return out if isinstance(out, dict) else json.loads(out)


def test_the_mcp_seam_lists_and_validates(tmp_path: Path):
    from kicad_mcp import server

    listing = _call("list_fab_profiles", {})
    _check_listing(listing["profiles"])
    narrow = _call("list_fab_profiles",
                   {"profile": "jlcpcb_4layer", "stackup_rows": False})
    assert [p["key"] for p in narrow["profiles"]] == ["jlcpcb_4layer"]

    spec = _spec(4, fab_profile="jlcpcb_4layer",
                 stackup=_stack_dicts(_stackup_4layer()))
    r = _call("validate_against_fab", {"spec": spec})
    assert r["stackup_check"]["spec"]["entry"] == "JLC04161H-3313"
    assert r["stackup_check"]["spec"]["status"] == "nearest"

    pcb = tmp_path / "generic4.kicad_pcb"
    build_pcb(parse_spec(_spec(4)), pcb)
    r = _call("validate_against_fab",
              {"routed_pcb": str(pcb), "fab_profile": "jlcpcb_4layer"})
    assert r["stackup_check"]["board_file"]["status"] == "nearest"
    assert _call("validate_against_fab", {})["error"] == "missing_argument"
    assert _call("validate_against_fab", {
        "routed_pcb": str(tmp_path / "gone.kicad_pcb"),
        "fab_profile": "jlcpcb_4layer"})["error"] == "pcb_not_found"
    assert _call("validate_against_fab", {
        "routed_pcb": str(pcb), "fab_profile": "nope"})["error"] == "bad_fab_profile"
    # the client cuts a description at 2048 characters: what this change says
    # must sit above the cut (.github/docstring_ratchet.py holds the length —
    # the registered text's indentation differs by FastMCP version)
    tools = {t.name: t for t in server.mcp._tool_manager.list_tools()}
    for name in ("list_fab_profiles", "validate_against_fab"):
        head = tools[name].description[:2000]
        assert "SR-2553" in head and "PUBLISHES" in head, name
    assert "routed_pcb`` + ``fab_profile" in \
        tools["validate_against_fab"].description[:2000]


# --- quoting -----------------------------------------------------------------


def _fee(board: BoardSpec) -> bool:
    from kicad_mcp.quoting import quote_spec_from_board_spec, quote_with_backend

    q = quote_with_backend(quote_spec_from_board_spec(board, 10), "analytical")
    assert q["ok"], q
    return "nonstandard_thickness_setup" in json.dumps(q)


def test_a_published_1p6_stackup_draws_no_nonstandard_thickness_fee():
    """The generic 6-layer table laminates to 1.51 mm and JLC06161H-3313 to
    1.538: both are 1.6 mm boards inside JLCPCB's +/-10 %, and both used to be
    billed the non-standard-thickness fee by a flat +/-0.05 mm test."""
    size = (50.0, 40.0)
    assert not _fee(BoardSpec(layers=6, size_mm=size))
    assert not _fee(BoardSpec(layers=6, size_mm=size, fab_profile="jlcpcb_6layer"))
    assert not _fee(BoardSpec(layers=4, size_mm=size, fab_profile="jlcpcb_4layer"))
    # the control: a thickness nobody sells still draws it
    assert _fee(BoardSpec(layers=4, size_mm=size, target_thickness_mm=1.4))
    from kicad_mcp.quoting import is_standard_thickness
    assert is_standard_thickness(1.44, 1.6) and not is_standard_thickness(1.43, 1.6)
    assert is_standard_thickness(0.7, 0.8) and not is_standard_thickness(0.69, 0.8)


def test_quotes_read_the_published_inner_copper():
    from kicad_mcp.quoting import quote_spec_from_board_spec, quote_with_backend

    def spec(**kw):
        return quote_spec_from_board_spec(
            BoardSpec(size_mm=(50.0, 40.0), surface_finish="ENIG", **kw), 3)

    assert spec(layers=4, fab_profile="jlcpcb_4layer").inner_copper_oz == 0.5
    named = spec(layers=4, fab_profile="jlcpcb_4layer",
                 fab_stackup="JLC04161H-7628")
    assert (named.inner_copper_oz, named.thickness_mm) == (0.5, 1.5862)
    assert spec(layers=4).inner_copper_oz == 1.0            # generic: unchanged
    osh = spec(layers=4, fab_profile="oshpark_4layer")
    assert (osh.inner_copper_oz, osh.has_microvia) == (0.5, False)
    q = quote_with_backend(osh, "oshpark")
    assert q["ok"] and not [w for w in q["quote"]["warnings"]
                            if "inner copper" in w or "fixed at" in w]
    # a 1 oz-inner board quoted at OSH Park is told about the 0.5 oz
    q = quote_with_backend(spec(layers=4), "oshpark")
    assert [w for w in q["quote"]["warnings"] if "0.5 oz inner copper" in w]


def test_a_published_foil_thickness_reads_back_as_its_nominal_weight(tmp_path):
    from kicad_mcp.quoting import quote_spec_from_pcb

    assert cat.published_copper_weight(0.0152) == 0.5
    assert cat.published_copper_weight(0.0432) == 1.0
    assert cat.published_copper_weight(0.07) is None
    pcb = tmp_path / "osh4.kicad_pcb"
    build_pcb(parse_spec(_spec(4, fab_profile="oshpark_4layer")), pcb)
    qs = quote_spec_from_pcb(pcb, 3)
    assert (qs.outer_copper_oz, qs.inner_copper_oz) == (1.0, 0.5)
