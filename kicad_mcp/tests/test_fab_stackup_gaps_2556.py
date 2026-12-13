"""SR-2556 — fab stackup catalog gaps.

1. A fab-named profile with no published stackup for a layer count still emits
   the repo's generic table. Before this the listing named nothing,
   ``validate_against_fab`` reported ``status: "no_catalog"`` and warned about
   nothing, and the build said only ``source: "generic"``. Now the listing
   says so (``published_stackup: false``, ``unpublished_layer_counts``, the
   display name) and ``validate_against_fab`` warns.
2. ``target_thickness_mm`` / ``copper_weight_oz`` / ``inner_copper_weight_oz``
   on a catalog profile SELECT the offered entry published with those values
   instead of re-scaling / re-weighting the default; when the fab publishes
   no such table the build says so under ``catalog_selection``.
"""
from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_pcb
from kicad_mcp.authoring import fab_stackup_catalog as cat
from kicad_mcp.authoring import fab_stackup_select as sel_mod
from kicad_mcp.authoring.board_spec import (
    FAB_PROFILES,
    BoardSpec,
    list_fab_profiles,
    resolve_stackup,
    stackup_provenance,
    validate_against_fab,
)
from kicad_mcp.authoring.board_spec_stackup_check import validate_pcb_against_fab
from kicad_mcp.authoring.pcb_writer import parse_spec

_NO_CATALOG = ("jlcpcb_multilayer", "jlcpcb_hdi_6layer", "pcbway_hdi_multilayer")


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


def _stackup_warnings(r: dict) -> list[dict]:
    return [w for w in r["warnings"] if w["rule"] == "stackup"]


# --- 1. a profile with no published stackup says so --------------------------


def test_every_fab_named_profile_cites_or_disclaims_each_layer_count():
    """The acceptance: each supported count of each fab-named profile has a
    cited default entry, or the listing says the fab publishes none."""
    for row in list_fab_profiles(stackup_rows=False):
        if not row["names_a_fab"]:
            continue
        for n in row["supported_layers"]:
            d = row["default_stackups"][str(n)]
            if d["published_stackup"]:
                entry = cat.get_stackup(d["entry"])
                assert entry.source_url.startswith("https://"), row["key"]
                assert entry.layers == n
            else:
                assert n in row["unpublished_layer_counts"], row["key"]
                assert row["published_stackup"] is False
                assert "NO published" in row["display_name"], row["key"]


def test_the_listing_names_the_unpublished_counts():
    by_key = {r["key"]: r for r in list_fab_profiles(stackup_rows=False)}
    assert by_key["jlcpcb_4layer"]["published_stackup"] is True
    assert by_key["jlcpcb_4layer"]["unpublished_layer_counts"] == []
    assert by_key["jlcpcb_multilayer"]["unpublished_layer_counts"] == [
        8, 10, 12, 14, 16, 18, 20]
    assert by_key["pcbway_hdi_multilayer"]["unpublished_layer_counts"] == [
        4, 6, 8, 10, 12]
    for key in _NO_CATALOG:
        assert by_key[key]["published_stackup"] is False, key
    assert by_key["generic_2layer"]["names_a_fab"] is False


@pytest.mark.parametrize("key,n", [("jlcpcb_multilayer", 8),
                                   ("jlcpcb_hdi_6layer", 6),
                                   ("jlcpcb_hdi_6layer", 4),
                                   ("pcbway_hdi_multilayer", 10)])
def test_validate_warns_when_the_fab_publishes_no_stackup(key, n):
    r = validate_against_fab(BoardSpec(layers=n, fab_profile=key))
    spec = r["stackup_check"]["spec"]
    assert (spec["status"], spec["published_stackup"]) == ("no_catalog", False)
    [w] = _stackup_warnings(r)
    assert w["published_stackup"] is False
    assert f"no published {n}-layer stackup" in w["message"]
    assert "generic table" in w["message"]
    assert r["stackup_check"]["published_stackup"] is False


def test_the_generic_profile_and_an_explicit_stackup_stay_silent():
    r = validate_against_fab(BoardSpec(layers=4))
    assert r["stackup_check"]["spec"]["status"] == "no_catalog"
    assert _stackup_warnings(r) == []
    # an explicit stackup is the caller's claim, not the generic table
    stack = cat.get_stackup("JLC06161H-3313").to_layers()
    r = validate_against_fab(BoardSpec(layers=6, fab_profile="jlcpcb_hdi_6layer",
                                       stackup=stack))
    assert _stackup_warnings(r) == []
    assert r["stackup_check"]["published_stackup"] is None


def test_a_board_file_on_a_no_catalog_profile_warns(tmp_path: Path):
    pcb = tmp_path / "eight.kicad_pcb"
    build_pcb(parse_spec(_spec(8, fab_profile="jlcpcb_multilayer")), pcb)
    r = validate_pcb_against_fab(pcb, "jlcpcb_multilayer")
    bf = r["stackup_check"]["board_file"]
    assert (bf["status"], bf["published_stackup"]) == ("no_catalog", False)
    [w] = _stackup_warnings(r)
    assert "eight.kicad_pcb" in w["message"]
    assert validate_pcb_against_fab(pcb, "generic_2layer")["warnings"] == []


def test_the_build_result_says_the_stackup_is_unpublished(tmp_path: Path):
    r = build_pcb(parse_spec(_spec(6, fab_profile="jlcpcb_hdi_6layer")),
                  tmp_path / "h.kicad_pcb")
    assert r["stackup"]["source"] == "generic"
    assert r["stackup"]["published_stackup"] is False
    r = build_pcb(parse_spec(_spec(4, fab_profile="jlcpcb_4layer")),
                  tmp_path / "j.kicad_pcb")
    assert r["stackup"]["published_stackup"] is True


# --- 2. the knobs select a published entry -----------------------------------


def test_knobs_matching_a_published_table_select_it_unmodified():
    """1.6 mm / 1 oz / 0.5 oz IS JLC04161H-3313: it used to be re-scaled to a
    1.6 mm LAMINATED total (catalog_match "nearest", modified_by
    target_thickness_mm); it is now emitted as published."""
    b = BoardSpec(layers=4, fab_profile="jlcpcb_4layer", target_thickness_mm=1.6,
                  copper_weight_oz=1.0, inner_copper_weight_oz=0.5)
    entry = cat.get_stackup("JLC04161H-3313")
    assert resolve_stackup(b) == entry.to_layers()
    p = stackup_provenance(b)
    assert (p["entry"], p["modified_by"], p["published_stackup"]) == (
        "JLC04161H-3313", [], True)
    assert p["catalog_match"]["status"] == "exact"
    s = p["catalog_selection"]
    assert s["entry"] == "JLC04161H-3313"
    assert s["requested"] == {"finished_thickness_mm": 1.6,
                              "outer_copper_oz": 1.0, "inner_copper_oz": 0.5}
    assert s["selected_by"] == ["target_thickness_mm", "copper_weight_oz",
                                "inner_copper_weight_oz"]
    r = validate_against_fab(b)
    assert r["stackup_check"]["spec"]["status"] == "exact"
    assert _stackup_warnings(r) == []


def test_a_2layer_copper_weight_selects_the_published_2layer():
    p = stackup_provenance(BoardSpec(layers=2, fab_profile="jlcpcb_2layer",
                                     copper_weight_oz=1.0))
    assert p["catalog_selection"]["entry"] == "JLC-2L-1.6"
    assert "inner_copper_oz" not in p["catalog_selection"]["requested"]
    assert p["catalog_match"]["status"] == "exact"


def test_no_published_1oz_inner_table_is_reported_not_hidden():
    """JLC's 1 oz-inner tables are not in the catalog (the page renders them
    by script). The build re-weights the default AND says why."""
    b = BoardSpec(layers=4, fab_profile="jlcpcb_4layer",
                  inner_copper_weight_oz=1.0)
    p = stackup_provenance(b)
    s = p["catalog_selection"]
    assert (s["entry"], s["candidates"]) == (None, [])
    assert "publishes no 4-layer stackup with 1 oz inner" in s["reason"]
    assert p["modified_by"] == ["copper_weight_oz"]
    assert p["published_stackup"] is False
    assert p["catalog_match"]["status"] == "nearest"
    [w] = _stackup_warnings(validate_against_fab(b))
    assert "publishes no 4-layer stackup with 1 oz inner" in w["message"]


def test_a_named_entry_wins_over_the_knobs():
    b = BoardSpec(layers=4, fab_profile="jlcpcb_4layer",
                  fab_stackup="JLC04161H-7628", target_thickness_mm=1.6)
    p = stackup_provenance(b)
    assert "catalog_selection" not in p
    assert p["modified_by"] == ["target_thickness_mm"]


def test_selection_prefers_the_default_then_the_fabs_own_build(monkeypatch):
    base = FAB_PROFILES["jlcpcb_4layer"]
    offered = {4: ("JLC04161H-3313", "JLC04161H-7628")}
    b = BoardSpec(layers=4, fab_profile="jlcpcb_4layer", target_thickness_mm=1.6)
    for defaults, want in (({4: "JLC04161H-3313"}, "JLC04161H-3313"),
                           ({}, "JLC04161H-7628")):
        prof = dataclasses.replace(base, offered_stackups=offered,
                                   default_stackup_names=defaults)
        monkeypatch.setattr(sel_mod, "get_fab_profile", lambda _k, p=prof: p)
        s = sel_mod.select_catalog_entry(b)
        assert s["entry"] == want
        assert s["candidates"] == sorted(offered[4], key=lambda n: n != want)
