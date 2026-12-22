"""Phase 19 D2 + D3 — derive-layout-from-datasheet: VLM reference extraction
(:mod:`datasheet_extract`) + the MCP tool surface (server.py
``extract_datasheet_layout`` / ``grade_datasheet_placement`` /
``place_to_match_datasheet``). Hermetic: the VLM is driven via the ``payload``
(agent-as-VLM) path, never a live API call.
"""
from __future__ import annotations

import dataclasses
import sys
import tempfile
from pathlib import Path

import pytest

from kicad_mcp.authoring.recipes.datasheet_extract import (
    FigureExtraction, build_extraction_prompt, extract_datasheet_ref,
    ref_from_payload, verify_extraction, _image_block)
from kicad_mcp.authoring.recipes.datasheet_placement import (
    DatasheetRef, get_ref, register_ref)
from tests.conftest import seeded_footprints

sys.path.insert(0, str(Path(__file__).parent))
import test_tps61235_2layer as t2   # noqa: E402

_PAYLOAD = {
    "name": "fig_x", "source": "Fig X",
    "slots": [
        {"net_role": "SW", "role": "inductor", "angle_deg": 180, "radius_norm": 2.2},
        {"net_role": "VOUT", "role": "output", "angle_deg": 90, "radius_norm": 1.6},
        {"net_role": "VIN", "role": "decouple", "angle_deg": 225},
    ],
}


# --- D2: extraction parser + verifier (pure) -------------------------------


@pytest.fixture(scope="module", autouse=True)
def _catalog_teardown():
    with seeded_footprints("RWL0009A"):
        yield


def test_ref_from_payload_builds_slots():
    ref = ref_from_payload(_PAYLOAD)
    assert isinstance(ref, DatasheetRef) and ref.name == "fig_x"
    assert ref.slot("SW", "inductor").angle_deg == 180
    assert ref.slot("VOUT", "output").radius_norm == 1.6
    assert ref.slot("VIN", "decouple").radius_norm == 1.5   # default


def test_ref_from_payload_name_override_and_pydantic():
    fe = FigureExtraction(**_PAYLOAD)
    ref = ref_from_payload(fe, name="renamed", source="src2")
    assert ref.name == "renamed" and ref.source == "src2"
    assert len(ref.slots) == 3


def test_extraction_prompt_mentions_convention():
    p = build_extraction_prompt("TPS61235", ["L1", "C2"])
    assert "TPS61235" in p and "L1" in p
    assert "East" in p and "North" in p          # angle convention spelled out


def test_verify_identical_is_zero():
    ref = ref_from_payload(_PAYLOAD)
    v = verify_extraction(ref, ref)
    assert v["matched"] == 3 and v["mean_residual_deg"] == 0.0


def test_verify_recovers_global_rotation():
    ref = ref_from_payload(_PAYLOAD)
    rot = dataclasses.replace(ref, name="rot", slots=[
        dataclasses.replace(s, angle_deg=(s.angle_deg + 37) % 360)
        for s in ref.slots])
    v = verify_extraction(rot, ref)
    # the grid search recovers the 37° offset (within the 1° step) → ~0 residual
    assert abs(v["best_rotation_deg"] - (360 - 37)) <= 1.5 or \
        abs(v["best_rotation_deg"] - 323) <= 1.5
    assert v["mean_residual_deg"] <= 1.0


def test_verify_no_overlap():
    ref = ref_from_payload(_PAYLOAD)
    other = ref_from_payload({"name": "o", "slots": [
        {"net_role": "ZZ", "role": "none", "angle_deg": 0}]})
    v = verify_extraction(other, ref)
    assert v["matched"] == 0 and v["mean_residual_deg"] is None


def test_image_block_media_types(tmp_path):
    png = tmp_path / "f.png"
    png.write_bytes(b"\x89PNG\r\n")
    assert _image_block(png)["source"]["media_type"] == "image/png"
    pdf = tmp_path / "f.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    assert _image_block(pdf)["type"] == "document"
    with pytest.raises(ValueError):
        _image_block(tmp_path / "f.txt")


def test_extract_payload_mode_no_api():
    """payload mode never touches the network — the agent IS the VLM."""
    ref = extract_datasheet_ref("nonexistent.png", "TPS61235", [],
                                payload=_PAYLOAD, name="agent_read")
    assert ref.name == "agent_read" and len(ref.slots) == 3


# --- D2 full loop: extract → register → drive placement → grade vs gold -----


def test_extracted_ref_drives_placement_matching_gold():
    """The headline claim: a reference *extracted from the figure* drives a
    placement that still matches the datasheet. Grade an extraction-driven board
    against the independent GOLD reference — it must beat the pre-D1 ~22° floor."""
    from kicad_mcp.authoring import build_project
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.recipes import bind_recipe, library_recipe
    from kicad_mcp.authoring.recipes.datasheet_placement import (
        grade_datasheet_placement)

    t2._register()
    gold = get_ref("tps61235_fig39")
    # a faithful-but-noisy extraction (≈ the agent's Fig-39 reading)
    noisy = DatasheetRef(name="fig39_extracted", source="VLM", slots=[
        dataclasses.replace(s, angle_deg=(s.angle_deg + (5 if i % 2 else -5)))
        for i, s in enumerate(gold.slots)])
    register_ref(noisy)
    import json
    rec = json.loads((Path(__file__).parents[1] / ("../packages/silkroute-layout/src/"
                                                   "silkroute/layout/authoring/recipes")
                      / "library/tps61235_2layer.json").read_text())
    rec = {k: v for k, v in rec.items() if not k.startswith("_")}
    rec["datasheet_ref"] = "fig39_extracted"
    for k in ("intent_ref", "gold_ref", "intent_gap_mm"):
        rec.pop(k, None)   # this test exercises the D1 datasheet_ref path; the shipped
                           # intent placement would otherwise override it

    circ = parse_spec(t2._spec(), strict=True)
    bound = bind_recipe(circ, library_recipe("tps61235_2layer"))[0]
    res = build_project(t2._spec(), Path(tempfile.mkdtemp()) / "p",
                        project_name="t", place_board=True, layout_recipes=[rec],
                        place_intent=False, extra_lib_symbols=t2.LIB_SYMBOLS)
    g = grade_datasheet_placement(Path(res["files"]["pcb"]), bound, circ, gold)
    assert g.mean_angle_err_deg <= 12.0, g.summary()      # << pre-D1 22°


# --- D3: the MCP tool surface ----------------------------------------------


def test_mcp_extract_and_grade_and_place():
    from kicad_mcp.server import (extract_datasheet_layout,
                                  grade_datasheet_placement,
                                  place_to_match_datasheet)
    t2._register()
    # extract (payload mode) + verify against the gold
    r = extract_datasheet_layout("Fig39.png", "TPS61235", payload={
        "name": "fig39_mcp", "slots": [dict(net_role=s.net_role, role=s.role,
            angle_deg=s.angle_deg, radius_norm=s.radius_norm)
            for s in get_ref("tps61235_fig39").slots]},
        verify_against="tps61235_fig39")
    assert r["ok"] and r["registered_as"] == "fig39_mcp"
    assert r["verification"]["mean_residual_deg"] == 0.0

    # place + grade in one call. The recipe ships intent_ref + intent_gap_mm (which
    # override placement); this asserts the D1 datasheet_ref grade, so pass the
    # intent-stripped recipe dict to exercise the precise-angle datasheet path.
    import json as _json
    td = Path(tempfile.mkdtemp())
    drec = _json.loads((Path(__file__).parents[1] / ("../packages/silkroute-layout/src/"
                                                     "silkroute/layout/authoring/recipes")
                        / "library/tps61235_2layer.json").read_text())
    for k in ("intent_ref", "gold_ref", "intent_gap_mm"):
        drec.pop(k, None)
    res = place_to_match_datasheet(t2._spec(), str(td / "p"), "t", drec,
                                   extra_lib_symbols=t2.LIB_SYMBOLS)
    assert res.get("datasheet_ref") == "tps61235_fig39"
    assert res["datasheet_grade"]["mean_angle_err_deg"] <= 3.0

    # grade a built board standalone (named ref + inline ref)
    pcb = res["files"]["pcb"]
    g = grade_datasheet_placement(pcb, t2._spec(), "tps61235_2layer",
                                  ref="tps61235_fig39")
    assert g["ok"] and g["grades"][0]["mean_angle_err_deg"] <= 3.0
    inline = grade_datasheet_placement(pcb, t2._spec(), "tps61235_2layer",
        ref={"name": "i", "slots": [{"net_role": "SW", "role": "inductor",
             "angle_deg": 180}]})
    assert inline["ok"] and inline["ref"] == "i"
