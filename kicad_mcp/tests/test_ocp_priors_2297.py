"""SR-2297 — invariants of the mined OCP production-board priors (offline).

``tests/datasets/ocp_production_priors/`` holds numbers derived from three OCP
repos by ``scripts/mine_ocp_priors.py``; no upstream file is committed (the
OWF CLA is a copyright grant with an attribution condition, not a code
licence). These tests pin that contract and the internal consistency of the
numbers, so a hand edit or a half-rerun of the miner shows up here.
"""
from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

import pytest

DS = Path(__file__).parent / "datasets" / "ocp_production_priors"
SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "mine_ocp_priors.py"
SHA40 = re.compile(r"^[0-9a-f]{40}$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")


@pytest.fixture(scope="module")
def priors() -> dict:
    return json.loads((DS / "priors.json").read_text())


@pytest.fixture(scope="module")
def revdiff() -> dict:
    return json.loads((DS / "revision_diff_lv_card.json").read_text())


@pytest.fixture(scope="module")
def miner():
    spec = importlib.util.spec_from_file_location("mine_ocp_priors", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _unique(priors):
    return [b for b in priors["boards"] if "duplicate_of" not in b]


def test_no_raw_upstream_file_is_vendored(priors):
    assert priors["provenance"]["raw_files_vendored"] is False
    assert sorted(p.name for p in DS.iterdir()) == [
        "README.md", "priors.json", "revision_diff_lv_card.json"]
    assert "OWF CLA" in priors["provenance"]["attribution"]


def test_pins_are_full_shas_and_match_the_miner(priors, revdiff, miner):
    for repo, rec in priors["provenance"]["repos"].items():
        assert SHA40.match(rec["sha"]), repo
        assert miner.PINS[repo] == rec["sha"]
        assert rec["license"] == miner.LICENSE[repo]
    assert miner.PINS[revdiff["repo"]] == revdiff["sha"]
    for b in priors["boards"]:
        assert b["sha"] == miner.PINS[b["repo"]]


def test_every_source_file_is_hashed(priors):
    for b in priors["boards"]:
        assert "component_report" in b["sources"], b["id"]
        for key, src in b["sources"].items():
            assert SHA256.match(src["sha256"]), (b["id"], key)
            assert src["path"].startswith(b["board_dir"] + "/"), (b["id"], key)


def test_duplicate_boards_point_at_a_counted_board(priors):
    uniq = {b["id"] for b in _unique(priors)}
    dups = [b for b in priors["boards"] if "duplicate_of" in b]
    # RMC re-ships Catalina's DC-SCM family byte for byte: DC-SCM, sensor, BSM, TPM.
    assert len(dups) == priors["pooled"]["n_duplicates_dropped"] == 4
    by_id = {b["id"]: b for b in priors["boards"]}
    for d in dups:
        assert d["duplicate_of"] in uniq
        assert (d["sources"]["component_report"]["sha256"]
                == by_id[d["duplicate_of"]]["sources"]["component_report"]["sha256"])
        assert "stats" not in d


def test_per_board_stats_are_self_consistent(priors):
    for b in _unique(priors):
        s = b["stats"]
        n = s["components"]
        assert n > 0 and b["area_mm2"] > 0, b["id"]
        assert sum(s["components_by_class"].values()) == n
        assert sum(s["components_by_prefix"].values()) == n
        assert sum(s["components_by_side"].values()) == n
        assert s["density_per_cm2"] == pytest.approx(n / (b["area_mm2"] / 100), abs=1e-3)
        dc = s["decap_to_ic"]
        dist = dc["nearest_ic_any_side_mm"]
        if dc["n_ics"]:
            assert dist["n"] == dc["n_decap_candidates"]
            assert sum(dist["hist_mm_lower_edge"].values()) == dist["n"]
            q = [dist[k] for k in ("p10", "p25", "p50", "p75", "p90", "max")]
            assert q == sorted(q), b["id"]
            assert 0 <= dc["nearest_ic_on_opposite_side"] <= dist["n"]
        tp = s["test_points"]
        assert tp["n"] == tp["declared_total"], b["id"]  # every TESTPIN row parsed


def test_outline_area_and_unit_inference(priors):
    for b in _unique(priors):
        o = b["outline"]
        assert o["outer_loop_spans_bbox"], b["id"]
        assert 0 < o["outline_area_mm2"] <= o["bbox_area_mm2"], b["id"]
        assert b["area_mm2"] == o["outline_area_mm2"]
        inside, total = b["placements_inside_outline_bbox"]
        if "outline_alignment" not in b:
            # mils were inferred: they must put nearly every part on the board
            assert inside / total >= 0.85, b["id"]
            assert b["stats"]["components"] == inside
            assert len(b["off_board_excluded"]) == total - inside


def test_stackup_filename_agrees_with_sheet(priors):
    for b in _unique(priors):
        st = b["stackup"]
        assert st["sheet"] == "parsed", b["id"]
        assert st["name_layers"] == st["sheet_layers"], b["id"]
        assert st["sheet_total_mm"] == pytest.approx(st["name_thickness_mm"], abs=0.01), b["id"]


def test_pooled_totals_are_sums_of_the_boards(priors):
    uniq = _unique(priors)
    p = priors["pooled"]
    assert p["n_boards"] == len(uniq) == 12
    assert p["total_components"] == sum(b["stats"]["components"] for b in uniq)
    assert p["total_area_cm2"] == pytest.approx(sum(b["area_mm2"] for b in uniq) / 100, abs=0.1)
    assert p["test_points_total"] == sum(b["stats"]["test_points"]["n"] for b in uniq)
    assert p["decap_candidates_total"] == sum(
        b["stats"]["decap_to_ic"]["n_decap_candidates"] for b in uniq)
    assert len(p["layer_count_vs_thickness"]) == len(uniq)


def test_lv_card_revision_diff_is_internally_consistent(revdiff):
    for spin in ("EVT", "DVT"):
        assert SHA256.match(revdiff["spins"][spin]["source"]["sha256"])
    d = revdiff["diff_EVT_to_DVT"]
    c = d["components"]
    assert c["dvt"] == c["evt"] + len(c["added"]) - len(c["removed"])
    # The one added part is mounting hole H7, and the drill table gains exactly
    # one 3.3 mm NPTH: two independent sources agreeing on the same change.
    assert c["added"] == ["H7"]
    evt, dvt = d["drill_tools"]["evt"], d["drill_tools"]["dvt"]
    assert dvt["3.300mm_npth"] == evt["3.300mm_npth"] + 1
    assert d["nets"]["evt"] == d["nets"]["dvt"] and not d["nets"]["added"]
    assert set(revdiff["spins"]["EVT"]["films"]) == set(revdiff["spins"]["DVT"]["films"])


def test_inspect_gerbers_blind_spot_on_art_films_is_recorded(revdiff):
    # Allegro films are *.art; inspect_gerbers' file gather does not take them,
    # so it sees an empty folder. Recorded as a finding — if this starts passing
    # layers through, update the README's gap list.
    for spin in revdiff["spins"].values():
        ig = spin["inspect_gerbers"]
        assert ig["copper_layer_count"] == 0 and ig["layers"] == []
        assert any("no gerber/drill files" in e for e in ig["errors"])
        assert "/home/" not in json.dumps(ig)
