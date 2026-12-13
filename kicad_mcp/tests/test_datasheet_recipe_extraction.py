"""Phase 19 — datasheet PDF → draft LayoutRecipe extractor (hermetic).

These tests exercise the pure, API-free surface of
``recipes.recipe_extractor``: the payload → recipe parser (with the
``figure_type`` side-gate) and the field-by-field grader vs the hand recipe.
The live VLM path (``extract_recipe`` with no ``payload``) is gated behind
``ANTHROPIC_API_KEY`` and is not exercised in CI — the agent-in-the-loop /
``payload=`` mode IS the tested contract (the agent acts as the VLM).

The canned lt3045 payload mirrors what the blind text+figure reads actually
returned (design/datasheet_intent_sensitivity_program_2026-06-17.md, VLM
section): mechanical fields from text, an UNLABELLED ('artwork') figure that
cannot give sides, and a guard ring recovered from the figure structure.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from kicad_mcp.authoring.recipes import library_recipe
from kicad_mcp.authoring.recipes.recipe_extractor import (
    RecipeExtraction, evaluate_recipe, extract_recipe, find_recipe_pages,
    grade_recipe, recipe_from_payload,
)
from tests.conftest import seeded_footprints

_DATASETS = Path(__file__).parent / "datasets"


@pytest.fixture(scope="module", autouse=True)
def _catalog_teardown():
    """SR-960: test_roundtrip_extracted_recipe_builds_sane_board below calls
    ``lt3045_build._register()`` directly, which seeds FOOTPRINT_CATALOG with
    no teardown of its own — this module is the mutation site for that key."""
    with seeded_footprints("LT3045_DFN10"):
        yield

# Mirrors the blind reads: text → mechanical, ARTWORK figure → no sides, guard seen.
_LT3045_ARTWORK = {
    "part_value_regex": "LT3045",
    "pin_map": {"VIN": "1", "VOUT": "10", "OUTS": "9", "GND": "8", "SET": "7",
                "PGFB": "6", "ILIM": "5", "PG": "4", "EN": "3"},
    "companions": [
        {"net_role": "VIN", "role": "decouple", "side_hint": "W",
         "max_dist_mm": 1.5, "gnd_stitch": True},
        {"net_role": "VOUT", "role": "output", "side_hint": "E",
         "max_dist_mm": 1.5, "gnd_stitch": True},
        {"net_role": "SET", "role": "resistor", "side_hint": "S", "max_dist_mm": 1.5},
        {"net_role": "SET", "role": "decouple", "side_hint": "S", "gnd_stitch": True},
        {"net_role": "ILIM", "role": "resistor", "side_hint": "SW", "gnd_stitch": True},
    ],
    "keepout": {"aggressor": "VOUT", "victims": ["SET"]},
    "guard_ring": {"net": "VOUT", "encircle": "SET", "both_sides": True},
    "pours": [{"net_role": "GND", "shape": "plane"}],
    "currents": {},
    "figure_type": "artwork",
    "notes": "unlabelled copper artwork; sides not readable; guard ring visible",
}


def test_figure_type_gate_strips_sides_on_artwork():
    """An 'artwork' figure cannot give trustworthy sides → all side_hints are
    stripped; flipping the SAME payload to 'labelled' lets them through."""
    art = recipe_from_payload(_LT3045_ARTWORK)
    assert all(c.side_hint is None for c in art.companions)
    labelled = dict(_LT3045_ARTWORK, figure_type="labelled")
    lab = recipe_from_payload(labelled)
    assert [c.side_hint for c in lab.companions] == ["W", "E", "S", "S", "SW"]


def test_payload_validates_as_schema():
    """The canned payload is a valid RecipeExtraction (the live model's output
    shape), so payload-mode and live-mode share one contract."""
    ext = RecipeExtraction(**_LT3045_ARTWORK)
    assert ext.figure_type == "artwork" and ext.guard_ring.net == "VOUT"
    r = recipe_from_payload(ext)              # accepts a pydantic model too
    assert r.guard_ring is not None and r.guard_ring.encircle == "SET"


def test_extract_recipe_payload_mode_is_api_free():
    """extract_recipe with payload= never touches the API and returns a recipe."""
    res = extract_recipe("tests/datasets/lt3045.pdf", "LT3045",
                         ["CIN", "COUT", "RSET", "CSET", "RILIM"],
                         payload=_LT3045_ARTWORK)
    assert res.ok and res.recipe is not None
    assert res.figure_type == "artwork"
    assert res.recipe.guard_ring is not None


def test_grade_vs_hand_lt3045_reproduces_prototype():
    """The scorecard reproduces the prototype split: mechanical fields perfect,
    figure-gated sides at 0 (honest, not faked), guard-ring structure recovered,
    keepout shows the known judgment divergence (VOUT-vs-VIN aggressor)."""
    draft = recipe_from_payload(_LT3045_ARTWORK)
    sc = grade_recipe(draft, library_recipe("lt3045"))
    # mechanical: text extraction nails these
    assert sc["pin_map"]["hit"] == sc["pin_map"]["total"] == 9
    assert sc["companions"]["hit"] == sc["companions"]["total"] == 5
    assert sc["pours"]["hit"] == sc["pours"]["total"] == 1
    # figure/judgment: sides honestly gated out on artwork
    assert sc["side_hint"]["draft_emitted"] == 0
    assert sc["side_hint"]["hit"] == 0 and sc["side_hint"]["total"] == 5
    # guard ring: the figure structure WAS recovered
    assert sc["guard_ring"]["present"] and sc["guard_ring"]["net_ok"] \
        and sc["guard_ring"]["encircle_ok"]
    # keepout: the known divergence (blind read aggressor=VOUT vs hand VIN)
    assert sc["keepout"]["aggressor_ok"] is False
    assert sc["keepout"]["victim_hit"] == 1 and sc["keepout"]["victim_total"] == 3


# --- held-out part: TPS546C23 (blind read, no c23 gold) ----------------------
# The P1 success bar (design/datasheet_intent_next_session_kickoff_2026-06-18.md):
# an auto-extracted recipe that BINDS 0-UNRESOLVED and scores within ε of the
# hand recipe on a *held-out* part. TPS546C23 is the held-out part — its sibling
# TPS546C25 has a hand recipe (the near-transfer reference) but no c23 gold
# existed before this. See design/datasheet_recipe_extraction_heldout_2026-06-19.md.

def test_heldout_c23_corpus_spec_matches_fixture():
    """The first-class corpus spec (``datasets/hand_authored_references/tps546c23/
    spec.json``, loaded by the gallery/corpus tooling via ``module=None``) must
    stay equal to this fixture's :func:`tps546c23_build.spec` — the published JSON
    and the authoring construction can't silently drift."""
    import json
    sys.path.insert(0, str(Path(__file__).parent))
    import tps546c23_build as c23
    corpus = (Path(__file__).parent
              / "datasets/hand_authored_references/tps546c23/spec.json")
    doc = json.loads(corpus.read_text())
    assert {k: doc[k] for k in ("board", "parts", "nets")} == c23.spec()


def test_heldout_c23_binds_zero_unresolved():
    """The blind-read c23 recipe binds with ZERO unresolved roles on a real
    typical-application c23 circuit — the auto-extracted recipe is usable."""
    sys.path.insert(0, str(Path(__file__).parent))
    import tps546c23_build as c23
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.recipes import bind_recipe

    draft = recipe_from_payload(RecipeExtraction(**c23.PAYLOAD), name="tps546c23")
    bound = bind_recipe(parse_spec(c23.spec(), strict=True), draft)
    assert bound, "TPS546C23 did not match part_match"
    assert bound[0].unresolved == [], bound[0].unresolved


def test_heldout_c23_labelled_keeps_sides():
    """c23's Figure 52 is a LABELLED placement diagram → every side_hint passes
    the figure-gate (unlike the artwork lt3045 case, where all are stripped)."""
    sys.path.insert(0, str(Path(__file__).parent))
    import tps546c23_build as c23
    draft = recipe_from_payload(RecipeExtraction(**c23.PAYLOAD), name="tps546c23")
    assert all(c.side_hint for c in draft.companions)


def test_heldout_c23_library_entry_equals_extraction():
    """library/tps546c23.json is the extractor's output verbatim (the first
    auto-extracted corpus recipe), not a hand-divergent transcription."""
    sys.path.insert(0, str(Path(__file__).parent))
    import tps546c23_build as c23
    draft = recipe_from_payload(RecipeExtraction(**c23.PAYLOAD), name="tps546c23")
    sc = grade_recipe(library_recipe("tps546c23"), draft)
    assert sc["pin_map"]["hit"] == sc["pin_map"]["total"]
    assert sc["companions"]["hit"] == sc["companions"]["total"]
    assert sc["companions"]["extra"] == [] and sc["companions"]["missed"] == []
    assert sc["side_hint"]["hit"] == sc["side_hint"]["total"]
    assert sc["keepout"]["aggressor_ok"] and sc["pours"]["hit"] == sc["pours"]["total"]


def test_heldout_c23_transfer_split_vs_c25_sibling():
    """Grading c23 vs the c25 SIBLING gold shows the honest near-transfer split:
    the shared ARCHITECTURE transfers (every shared companion role hits; keepout
    aggressor + pour match), but PIN NUMBERS (different package) and FIGURE SIDES
    (different figure orientation) do NOT — which is exactly why each part needs
    its own datasheet read, not a sibling copy."""
    sys.path.insert(0, str(Path(__file__).parent))
    import tps546c23_build as c23
    draft = recipe_from_payload(RecipeExtraction(**c23.PAYLOAD), name="tps546c23")
    sc = grade_recipe(draft, library_recipe("tps546c25"))

    # ARCHITECTURE transfers: all 10 truly-shared companion roles hit; the 4
    # "missed" are genuine part differences (c25 has VDRV/MSEL1/MSEL2/PMB_ADDR;
    # c23 uses BP3/BP6 + ADDR0/ADDR1 instead) — NOT extraction errors.
    assert sc["companions"]["hit"] == 10
    assert set(sc["companions"]["missed"]) == {
        "('MSEL1', 'resistor')", "('MSEL2', 'resistor')",
        "('PMB_ADDR', 'resistor')", "('VDRV', 'decouple')"}
    assert sc["keepout"]["aggressor_ok"] is True          # SW aggressor shared
    assert sc["pours"]["hit"] == sc["pours"]["total"] == 1  # PGND plane shared

    # PIN NUMBERS do NOT transfer (40-pin LQFN vs 33-pin WQFN).
    assert sc["pin_map"]["hit"] == 0
    # FIGURE SIDES barely transfer (the two datasheets' figures are oriented
    # differently); the recipe still emitted a side for every companion.
    assert sc["side_hint"]["draft_emitted"] == len(draft.companions)
    assert sc["side_hint"]["hit"] < sc["side_hint"]["total"]


# --- live-path PDF slicing (no API: page-finding is deterministic) -----------

def test_find_recipe_pages_catches_the_layout_figure():
    """The live path slices to recipe-relevant pages — and must include the
    LAYOUT figure page (lt3045 Figure 8 is on PDF page 21) plus a strict
    subset of the whole datasheet (cost control)."""
    pdf = _DATASETS / "lt3045.pdf"
    if not pdf.exists():
        pytest.skip("lt3045.pdf absent")
    pytest.importorskip("pypdf")  # optional dep — skip pdf-backed test if absent
    from pypdf import PdfReader
    total = len(PdfReader(str(pdf)).pages)
    pages = find_recipe_pages(pdf)
    assert pages is not None
    assert 20 in pages           # 0-indexed page 20 == Figure 8 "Recommended DFN Layout"
    assert 0 < len(pages) < total  # a real slice, not the whole PDF


# --- round-trip: extracted recipe → board → score ---------------------------

def test_roundtrip_extracted_recipe_builds_sane_board(tmp_path):
    """An AUTO-EXTRACTED recipe (artwork-gated, so NO side_hints) must still
    build a DRC-clean, reasonably-scored board — the full datasheet→recipe→
    build→score loop closes. The placement score sits a little below the hand
    recipe (the missing figure sides), not catastrophically."""
    sys.path.insert(0, str(Path(__file__).parent))
    import lt3045_build as lt3045
    lt3045._register()
    extracted = recipe_from_payload(_LT3045_ARTWORK, name="lt3045_extracted")
    assert all(c.side_hint is None for c in extracted.companions)  # artwork-gated

    ev = evaluate_recipe(lt3045._spec(), extracted, tmp_path / "x",
                         project_name="lt3045_extracted")
    assert ev["ok"], ev
    assert ev["drc_errors"] in (0, None)        # builds DRC-clean
    assert ev["placement_score"] >= 0.6, ev     # sane, not degenerate
    assert ev["guard_ring"] is not None          # the extracted guard ring is scored
