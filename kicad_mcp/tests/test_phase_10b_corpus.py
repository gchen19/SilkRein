"""Phase 10b corpus integrity + loader + UL-seed tests.

These tests don't need real datasheets or UL drops — they exercise the
scaffold as it ships. Once real data lands, additional tests can layer on.

Scope:
  1. Every meta.json / groundtruth.json validates against its JSON schema.
  2. corpus.json manifest agrees with the on-disk directory layout.
  3. Per-part internal consistency (pin_count matches pins.length).
  4. .kicad_mod parser round-trip via one of solar_charger's UL footprints.
  5. seed_pads_from_ultralibrarian end-to-end, using a temp part built from
     an existing solar_charger UL mod. Verifies pads are populated, the
     safeguard against overwriting hand-edits works, and the exposed-pad
     heuristic fires on a QFN-EP.
"""
from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path

import jsonschema
import pytest

from kicad_mcp.corpus import (
    Part, load_corpus, load_part, seed_pads_from_ultralibrarian,
)
from kicad_mcp.corpus.phase_10b import (
    corpus_root, validate_against_filesystem,
)
from kicad_mcp.footprints.parse import parse_kicad_mod, to_groundtruth_pads


# --- shared fixtures --------------------------------------------------------


@pytest.fixture(scope="module")
def root() -> Path:
    return corpus_root()


@pytest.fixture(scope="module")
def meta_schema(root: Path) -> dict:
    return json.loads((root / "schema" / "meta.schema.json").read_text())


@pytest.fixture(scope="module")
def groundtruth_schema(root: Path) -> dict:
    return json.loads((root / "schema" / "groundtruth.schema.json").read_text())


@pytest.fixture(scope="module")
def solar_charger_ul_mod() -> Path:
    """A known-good UL .kicad_mod that ships in the repo already.

    TPS25810 is a USB-C port controller in a 20-pin WQFN-EP package. Plenty
    of pads plus an exposed pad for the heuristic to pick up.
    """
    p = (Path(__file__).resolve().parents[2] / "solar_charger"
         / "ul_TPS25810RVCR/KiCADv6/footprints.pretty/RVC0020A.kicad_mod")
    if not p.is_file():
        pytest.skip(f"test fixture missing: {p}")
    return p


# --- 1. schema validation ---------------------------------------------------


def test_all_meta_files_validate(root: Path, meta_schema: dict):
    failures: list[str] = []
    for meta_path in sorted(root.rglob("meta.json")):
        obj = json.loads(meta_path.read_text())
        try:
            jsonschema.validate(obj, meta_schema)
        except jsonschema.ValidationError as e:
            failures.append(f"{meta_path.relative_to(root)}: {e.message}")
    assert not failures, "meta.json schema failures:\n  " + "\n  ".join(failures)


def test_all_groundtruth_files_validate(root: Path, groundtruth_schema: dict):
    """Skeletons can carry TODO strings in numeric slots; to still pass
    strict schema validation we swap TODOs for placeholder numbers."""
    failures: list[str] = []
    for gt_path in sorted(root.rglob("groundtruth.json")):
        obj = _replace_todos_with_zero(json.loads(gt_path.read_text()))
        try:
            jsonschema.validate(obj, groundtruth_schema)
        except jsonschema.ValidationError as e:
            failures.append(f"{gt_path.relative_to(root)}: {e.message}")
    assert not failures, "groundtruth.json schema failures:\n  " + "\n  ".join(failures)


# Strings the scaffold uses as numeric-dimension placeholders. Kept small +
# literal so string-typed fields (pins[].name="TODO_NAME", evidence="TODO: ...")
# don't get silently stomped by the replacer.
_NUMERIC_TODOS = {
    "TODO", "TODO_X", "TODO_Y", "TODO_W", "TODO_H", "TODO_DRILL",
}


def _replace_todos_with_zero(obj):
    """Recursively replace known dimension-slot TODO placeholders with 0.0.

    Only touches strings in ``_NUMERIC_TODOS`` — ``pins[].name="TODO_NAME"``
    and evidence prose stay strings. Used so skeletons pass strict schema
    validation without the schema needing a TODO escape hatch in every
    numeric slot.
    """
    if isinstance(obj, dict):
        return {k: _replace_todos_with_zero(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_replace_todos_with_zero(v) for v in obj]
    if isinstance(obj, str) and obj in _NUMERIC_TODOS:
        return 0.0
    return obj


# --- 2. manifest consistency -----------------------------------------------


def test_corpus_json_in_sync_with_filesystem():
    result = validate_against_filesystem()
    assert result["ok"], (
        f"corpus.json / filesystem drift: "
        f"missing_on_disk={result['in_manifest_not_on_disk']}, "
        f"missing_in_manifest={result['on_disk_not_in_manifest']}"
    )


def test_corpus_has_sixteen_parts():
    c = load_corpus()
    assert len(c) == 16


def test_every_tier_populated():
    c = load_corpus()
    for tier in ("through_hole", "smt_jellybean", "bga", "pathological"):
        assert c.by_tier(tier), f"tier {tier!r} has no parts"


# --- 3. per-part internal consistency ---------------------------------------


def test_pin_count_matches_pins_length():
    mismatches: list[str] = []
    for p in load_corpus():
        gt = p.load_groundtruth()
        expected = gt.get("pin_count")
        actual = len(gt.get("pins", []))
        if expected != actual:
            mismatches.append(
                f"{p.slug}: meta.pin_count={expected} but groundtruth.pins={actual}"
            )
    assert not mismatches, "\n  ".join(mismatches)


def test_meta_pin_count_matches_groundtruth_pin_count():
    mismatches: list[str] = []
    for p in load_corpus():
        gt = p.load_groundtruth()
        if p.pin_count is not None and gt.get("pin_count") != p.pin_count:
            mismatches.append(
                f"{p.slug}: meta.pin_count={p.pin_count} vs groundtruth.pin_count={gt.get('pin_count')}"
            )
    assert not mismatches, "\n  ".join(mismatches)


def test_pathological_parts_mostly_unclassified():
    """Pathological tier parts are picked because we expect the correct answer
    to include many 'unclassified' pins. DIN41612 should be 100%; the other
    pathological parts may have some classified pins (DRV8833's GND is known).
    """
    c = load_corpus()
    din = c.by_slug("DIN41612_96pin").load_groundtruth()
    functions = {pin["function"] for pin in din["pins"]}
    assert functions == {"unclassified"}, (
        f"DIN41612 should be fully unclassified (see scoring rubric); "
        f"got {functions}"
    )


# --- 4. .kicad_mod parser ---------------------------------------------------


def test_parse_kicad_mod_known_good(solar_charger_ul_mod: Path):
    fp = parse_kicad_mod(solar_charger_ul_mod)
    assert fp.name == "RVC0020A"
    assert fp.layer == "F.Cu"
    assert fp.attr == "smd"
    # TPS25810 WQFN-EP: 20 IO pads + 1 exposed-pad = 21.
    assert fp.pin_count == 21
    # All IO pads sit on F.Cu + F.Mask + F.Paste per UL convention.
    io_pads = [p for p in fp.pads if p.number != "21"]
    for p in io_pads:
        assert "F.Cu" in p.layers and "F.Mask" in p.layers


def test_parse_kicad_mod_detects_exposed_pad(solar_charger_ul_mod: Path):
    fp = parse_kicad_mod(solar_charger_ul_mod)
    ep_pads = [p for p in fp.pads if p.is_exposed_pad_like()]
    assert len(ep_pads) == 1, f"expected 1 EP-like pad, found {len(ep_pads)}"


def test_to_groundtruth_pads_round_trips(solar_charger_ul_mod: Path):
    fp = parse_kicad_mod(solar_charger_ul_mod)
    pads = to_groundtruth_pads(fp)
    assert len(pads) == len(fp.pads)
    for p in pads:
        assert isinstance(p["number"], str)
        assert isinstance(p["position_mm"], list) and len(p["position_mm"]) == 2
        assert isinstance(p["size_mm"], list) and len(p["size_mm"]) == 2
        assert p["shape"] in {"rect", "roundrect", "oval", "circle", "custom"}


# --- 5. seed_pads_from_ultralibrarian end-to-end ----------------------------


@pytest.fixture
def temp_part(tmp_path: Path, solar_charger_ul_mod: Path) -> Part:
    """Build a throwaway Part at tmp_path that mirrors the real scaffold shape.

    Keeps tests from touching the committed corpus dirs. Copies in a UL mod
    so the seeder has something to chew on.
    """
    part_dir = tmp_path / "TEST_QFN21"
    ul_dir = part_dir / "ultralibrarian"
    ul_dir.mkdir(parents=True)
    shutil.copy(solar_charger_ul_mod, ul_dir / solar_charger_ul_mod.name)

    meta = {
        "part_number": "TEST_QFN21",
        "manufacturer": "test fixture",
        "year": None,
        "package_family": "WQFN-20-EP",
        "pin_count": 21,
        "tier": "smt_jellybean",
        "edge_case_tags": ["exposed_pad"],
        "datasheet_url_hint": None,
        "source_citations": [],
        "ultralibrarian_available": True,
        "notes": "",
    }
    (part_dir / "meta.json").write_text(json.dumps(meta, indent=2))

    gt = {
        "part_number": "TEST_QFN21",
        "package_family": "WQFN-20-EP",
        "pin_count": 21,
        "body_mm": {"width": "TODO", "length": "TODO"},
        "pitch_mm": "TODO",
        "pads": [
            {"number": str(i), "position_mm": ["TODO_X", "TODO_Y"],
             "size_mm": ["TODO_W", "TODO_H"], "shape": "roundrect"}
            for i in range(1, 22)
        ],
        "exposed_pad": None,
        "pins": [
            {"number": str(i), "name": "TODO", "function": "unclassified",
             "evidence": "TODO", "confidence": "low"}
            for i in range(1, 22)
        ],
    }
    (part_dir / "groundtruth.json").write_text(json.dumps(gt, indent=2))

    return Part(
        slug="TEST_QFN21",
        path=part_dir,
        meta=meta,
        groundtruth_path=part_dir / "groundtruth.json",
        ultralibrarian_dir=ul_dir,
        datasheet_path=part_dir / "datasheet.pdf",
    )


def test_seed_populates_pads_from_ul(temp_part: Part):
    r = seed_pads_from_ultralibrarian(temp_part)
    assert r.ok, r.reason
    assert r.pad_count == 21
    assert r.exposed_pad_inferred is True

    gt = temp_part.load_groundtruth()
    # Every pad now has numeric position + size, not "TODO" strings.
    for pad in gt["pads"]:
        assert isinstance(pad["position_mm"][0], (int, float))
        assert isinstance(pad["size_mm"][0], (int, float))
    # Exposed pad got surfaced.
    ep = gt["exposed_pad"]
    assert ep is not None
    assert ep["thermal_via_recommended"] is True
    # Pin classifications are untouched — seed doesn't guess at pin function.
    assert all(pin["function"] == "unclassified" for pin in gt["pins"])


def test_seed_refuses_to_overwrite_hand_edits(temp_part: Part):
    # First seed populates pads with real numbers.
    seed_pads_from_ultralibrarian(temp_part)
    # Second seed without overwrite_existing should refuse.
    r = seed_pads_from_ultralibrarian(temp_part, overwrite_existing=False)
    assert not r.ok
    assert "overwrite_existing" in (r.reason or "")


def test_seed_forces_with_overwrite_flag(temp_part: Part):
    seed_pads_from_ultralibrarian(temp_part)
    r = seed_pads_from_ultralibrarian(temp_part, overwrite_existing=True)
    assert r.ok
    assert r.pad_count == 21


def test_seed_without_ul_returns_failure(tmp_path: Path):
    part_dir = tmp_path / "NO_UL"
    (part_dir / "ultralibrarian").mkdir(parents=True)
    (part_dir / "meta.json").write_text(json.dumps({
        "part_number": "NO_UL", "manufacturer": "t", "package_family": "X",
        "pin_count": 1, "tier": "smt_jellybean", "edge_case_tags": [],
    }))
    (part_dir / "groundtruth.json").write_text(json.dumps({
        "part_number": "NO_UL", "package_family": "X", "pin_count": 1,
        "pins": [{"number": "1", "name": "?", "function": "unclassified",
                  "evidence": "t", "confidence": "low"}],
    }))
    p = Part(
        slug="NO_UL", path=part_dir,
        meta=json.loads((part_dir / "meta.json").read_text()),
        groundtruth_path=part_dir / "groundtruth.json",
        ultralibrarian_dir=part_dir / "ultralibrarian",
        datasheet_path=part_dir / "datasheet.pdf",
    )
    r = seed_pads_from_ultralibrarian(p)
    assert not r.ok
    assert "no .kicad_mod" in (r.reason or "")


# --- sanity: load_part matches load_corpus().by_slug -----------------------


def test_load_part_equivalent_to_by_slug():
    assert load_part("LM358_SOIC8").part_number == "LM358"
    assert load_corpus().by_slug("LM358_SOIC8").part_number == "LM358"
