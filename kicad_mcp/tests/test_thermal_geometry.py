"""Issue SR-636 — where heat enters the board.

Two bugs are pinned here, both shipped in SR-616/SR-618:

1. **"largest pad" as the heat source.** Correct only when the part has an
   exposed thermal pad. A package without one delivers heat through its whole
   lead frame, and picking the biggest single pad understates the source area —
   by 16x on the WQFN-HR18 in this repo.
2. **numpy leaking into tool results.** ``scipy.sparse.linalg.spsolve`` returns
   ``np.float64``, which is not JSON-serialisable, and these values travel out
   through MCP tool results.

The footprint fixtures are real, tracked under ``solar_charger/ul_*/``, and
every asserted number was read out of the ``.kicad_mod`` by hand.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.analysis import thermal_geometry as TG

REPO = Path(__file__).resolve().parents[2]
SOLAR = REPO / "solar_charger"
PCB = SOLAR / "solar_charger.kicad_pcb"

FP_EXPOSED = SOLAR / "ul_TPS25810RVCR/KiCADv6/footprints.pretty/RVC0020A.kicad_mod"
FP_BAR = SOLAR / "ul_TPS61235PRWLR/KiCADv6/footprints.pretty/RWL0009A.kicad_mod"
FP_NO_EP = SOLAR / "ul_BQ25622RYKR/KiCADv6/footprints.pretty/WQFN-HR18__RYK_TEX.kicad_mod"


# --- the classifier -------------------------------------------------------

def test_exposed_pad_detected_by_ratio_not_absolute_size():
    v = TG.classify_thermal_source({"1": 0.2, "2": 0.2, "3": 0.2, "21": 4.0})
    assert v["source"] == "exposed_pad"
    assert v["exposed_pad_number"] == "21"
    assert v["source_area_mm2"] == 4.0
    assert v["area_ratio"] == 20.0


def test_uniform_pads_are_a_lead_frame():
    """No pad stands out, so heat leaves through all of them in parallel."""
    v = TG.classify_thermal_source({str(i): 0.25 for i in range(1, 21)})
    assert v["source"] == "lead_frame"
    assert v["source_area_mm2"] == pytest.approx(5.0)
    assert v["exposed_pad_number"] is None
    # The whole point: the source is the sum, not the biggest.
    assert v["source_area_mm2"] > v["largest_pad_area_mm2"]


def test_large_ratio_but_tiny_absolute_area_is_not_an_exposed_pad():
    """A fine-pitch part must not promote an ordinary pad by ratio alone."""
    v = TG.classify_thermal_source({"1": 0.01, "2": 0.01, "3": 0.5})
    assert v["area_ratio"] >= TG.EP_AREA_RATIO      # ratio passes...
    assert v["source"] == "lead_frame"             # ...absolute size does not


def test_single_pad_footprint_is_its_own_source():
    assert TG.classify_thermal_source({"1": 4.0})["source"] == "exposed_pad"
    assert TG.classify_thermal_source({"1": 0.1})["source"] == "lead_frame"


def test_classifier_rejects_empty():
    with pytest.raises(ValueError):
        TG.classify_thermal_source({})


# --- real footprints ------------------------------------------------------

@pytest.mark.skipif(not FP_EXPOSED.exists(), reason="RVC0020A not present")
def test_real_exposed_pad_footprint():
    """TPS25810 / RVC0020A: pad 21 on a 20-pin part is a genuine centre pad."""
    g = TG.thermal_geometry_from_footprint(FP_EXPOSED)
    assert g.has_exposed_pad
    assert g.exposed_pad["number"] == "21"
    assert g.source_area_mm2 == pytest.approx(4.16, rel=1e-3)
    assert g.exposed_pad["size_mm"] == [2.6, 1.6]
    assert g.exposed_pad["area_ratio_vs_median_lead"] > 10


@pytest.mark.skipif(not FP_BAR.exists(), reason="RWL0009A not present")
def test_a_bar_shaped_thermal_pad_still_counts():
    """RWL0009A's thermal pad is a 3.04 x 0.44 bar, not a centre square. Shape
    is not part of the test — at ~10x the median lead it is the die-attach
    path. It also declares pad "2" twice, which must sum, not double-count."""
    g = TG.thermal_geometry_from_footprint(FP_BAR)
    assert g.has_exposed_pad
    assert g.exposed_pad["number"] == "2"
    # 3.04*0.44 + 0.975*0.15 = 1.484
    assert g.source_area_mm2 == pytest.approx(1.484, rel=0.01)
    assert g.n_pads == 9          # 10 pad rects, 9 distinct numbers


def test_the_generated_rwl0009a_bar_counts_too():
    """The same check on the RWL0009A this repository generates from TI's land
    pattern (#445), which always runs: pin 2 is a 3.04 x 0.44 bar and a
    1.115 x 0.29 tab, summed (the overlap is counted twice, as above)."""
    g = TG.thermal_geometry_from_footprint(
        Path(__file__).parent / "datasets" / "phase17_tps61235" / "footprints.pretty"
        / "RWL0009A.kicad_mod")
    assert g.has_exposed_pad
    assert g.exposed_pad["number"] == "2"
    assert g.source_area_mm2 == pytest.approx(3.04 * 0.44 + 1.115 * 0.29, rel=0.01)
    assert g.n_pads == 9


@pytest.mark.skipif(not FP_NO_EP.exists(), reason="WQFN-HR18 not present")
def test_real_no_exposed_pad_footprint_uses_the_lead_frame():
    """Largest pad is 0.20 mm2; 3.30 mm2 is the summed metal, and the source is
    the 9.86 mm2 envelope that metal is distributed over (SR-669)."""
    g = TG.thermal_geometry_from_footprint(FP_NO_EP)
    assert not g.has_exposed_pad
    assert g.source == "lead_frame"
    assert g.total_pad_area_mm2 == pytest.approx(3.30, rel=0.02)
    assert g.source_area_mm2 == pytest.approx(9.86, rel=0.02)
    assert g.source_area_mm2 > 45 * 0.20
    assert any("lead frame" in w for w in g.warnings)


@pytest.mark.skipif(not FP_NO_EP.exists(), reason="footprint not present")
def test_lead_frame_source_size_is_an_equal_area_square():
    """The board model is axisymmetric and consumes only area, so a lead frame
    reports the square of equal area rather than a meaningless rectangle."""
    g = TG.thermal_geometry_from_footprint(FP_NO_EP)
    w, h = g.source_size_mm()
    assert w == h
    assert w * h == pytest.approx(g.source_area_mm2, rel=1e-3)


@pytest.mark.skipif(not FP_EXPOSED.exists(), reason="footprint not present")
def test_geometry_to_dict_is_json_shaped():
    d = TG.thermal_geometry_from_footprint(FP_EXPOSED).to_dict()
    json.dumps(d)
    assert set(d) >= {"source", "source_area_mm2", "has_exposed_pad",
                      "equivalent_radius_mm", "total_pad_area_mm2"}


def test_missing_footprint_raises():
    with pytest.raises(FileNotFoundError):
        TG.thermal_geometry_from_footprint("/nonexistent/nope.kicad_mod")


# --- the shipped bug, on a real board ------------------------------------

@pytest.mark.skipif(not PCB.exists(), reason="board not present")
def test_analyze_thermal_uses_the_lead_frame_when_there_is_no_exposed_pad():
    """Regression for SR-636: before the fix each of these parts was modelled as
    a sub-1 mm2 point source and got a badly pessimistic theta-JA."""
    from kicad_mcp.analysis.thermal import analyze_thermal
    r = analyze_thermal(PCB, {"U1": 0.8, "U2": 0.35}, ambient_c=25.0)
    for p in r["parts"]:
        assert p["heat_source"] in ("exposed_pad", "lead_frame")
        if p["heat_source"] == "lead_frame":
            assert p["n_source_pads"] > 1
            # The source must exceed any single pad on the part.
            assert p["pad_area_mm2"] > 1.0
    assert any("lead frame" in w for w in r["warnings"])


@pytest.mark.skipif(not PCB.exists(), reason="board not present")
def test_tool_results_are_json_serialisable():
    """Regression: spsolve returns np.float64, which MCP cannot serialise."""
    from kicad_mcp.analysis.thermal import analyze_thermal, rank_via_arrays
    json.dumps(analyze_thermal(PCB, {"U1": 0.8}))
    json.dumps(rank_via_arrays(pad_size_mm=(3.0, 3.0), power_w=1.0,
                               via_counts=[0, 9]))


# --- the cross-check now reads geometry instead of guessing --------------

DS = SOLAR / "Components" / "tps61235p.pdf"


@pytest.mark.skipif(not (DS.exists() and FP_BAR.exists()), reason="fixtures absent")
def test_cross_check_with_real_geometry_beats_the_guess():
    """Replacing the assumed 1.6 x 2.1 pad with the footprint's real 1.48 mm2
    moves TPS61235P from -7.2 % to under 2 %."""
    from kicad_mcp.analysis.thermal_jedec import jedec_cross_check
    from kicad_mcp.datasheets.thermal_table import extract_thermal_data
    d = extract_thermal_data(DS, part="TPS61235P")
    guessed = jedec_cross_check(d, pad_size_mm=(1.6, 2.1))
    real = jedec_cross_check(d, footprint_path=str(FP_BAR))
    assert real["geometry_source"] == "footprint"
    assert guessed["geometry_source"] == "caller_assumption"
    assert abs(real["error_pct"]) < abs(guessed["error_pct"])
    assert abs(real["error_pct"]) < 2.0


@pytest.mark.skipif(not (DS.exists() and FP_BAR.exists()), reason="fixtures absent")
def test_cross_check_reports_a_via_envelope_not_just_a_point():
    """The test board's via count is unpublished and genuinely per-package, so
    the honest output is the range our model spans across plausible counts."""
    from kicad_mcp.analysis.thermal_jedec import jedec_cross_check
    from kicad_mcp.datasheets.thermal_table import extract_thermal_data
    r = jedec_cross_check(extract_thermal_data(DS), footprint_path=str(FP_BAR))
    v = r["via_sensitivity"]
    lo, hi = v["theta_ja_range_k_w"]
    assert lo < hi
    assert v["published_is_bracketed"] is True
    assert lo <= r["published_theta_ja_k_w"] <= hi
    assert v["implied_n_vias"] in [s["n_vias"] for s in v["sweep"]]
    # More vias must never raise theta-JA.
    thetas = [s["theta_ja_k_w"] for s in v["sweep"]]
    assert thetas == sorted(thetas, reverse=True)
    json.dumps(r)


def test_cross_check_needs_geometry_from_somewhere():
    from kicad_mcp.analysis.thermal_jedec import jedec_cross_check
    from kicad_mcp.datasheets.thermal_table import ThermalData
    with pytest.raises(ValueError):
        jedec_cross_check(ThermalData(entries=[]))


# --- SR-669: a lead frame is a DISTRIBUTED source ---------------------------

def test_pad_bbox_is_the_envelope_not_the_metal():
    """Four 1x1 pads at the corners of a 5x5 grid: 4 mm2 of metal spread over a
    25 mm2 envelope. The envelope is what the source spreads from."""
    pads = [("1", 1.0, 1.0, -2.0, -2.0, []), ("2", 1.0, 1.0, 2.0, -2.0, []),
            ("3", 1.0, 1.0, -2.0, 2.0, []), ("4", 1.0, 1.0, 2.0, 2.0, [])]
    assert TG.pad_bbox_area_mm2(pads) == pytest.approx(25.0)
    assert TG.pad_bbox_area_mm2([]) == 0.0
    assert TG.pad_bbox_area_mm2([("1", 2.0, 3.0, 0.0, 0.0, [])]) == pytest.approx(6.0)


@pytest.mark.skipif(not FP_NO_EP.exists(), reason="footprint not present")
def test_lead_frame_source_exceeds_its_own_metal():
    """The correction SR-669 makes: concentrating the leads into a disc of summed
    metal over-states spreading resistance, because a distributed source
    spreads better than a concentrated one of equal area."""
    g = TG.thermal_geometry_from_footprint(FP_NO_EP)
    assert g.source_area_mm2 > g.total_pad_area_mm2
    assert "distributed over" in " ".join(g.warnings)


@pytest.mark.skipif(not FP_EXPOSED.exists(), reason="footprint not present")
def test_exposed_pad_source_is_untouched_by_669():
    """An exposed pad IS the source; the envelope rule must not touch it."""
    g = TG.thermal_geometry_from_footprint(FP_EXPOSED)
    assert g.has_exposed_pad
    assert g.source_area_mm2 == pytest.approx(4.16, rel=1e-3)
    # ...and it is smaller than the metal total, i.e. not an envelope.
    assert g.source_area_mm2 < g.total_pad_area_mm2


@pytest.mark.skipif(not PCB.exists(), reason="board not present")
def test_board_path_uses_the_same_envelope_rule():
    """`analyze_thermal` reads .kicad_pcb pads and has no courtyard, so the
    envelope is derived from pads alone — the identical rule — or a board
    result and a pre-layout estimate would disagree about the same part."""
    from kicad_mcp.analysis.thermal import analyze_thermal
    r = analyze_thermal(PCB, {"U1": 0.8}, ambient_c=25.0)
    p = r["parts"][0]
    if p["heat_source"] == "lead_frame":
        assert "distributed over" in " ".join(r["warnings"])
        assert p["pad_area_mm2"] > 1.0


# --- SR-669: the cross-check is not a gate without an exposed pad -----------

DS_NO_EP = SOLAR / "Components" / "bq25622.pdf"


@pytest.mark.skipif(not (DS.exists() and FP_BAR.exists()), reason="fixtures absent")
def test_cross_check_is_a_valid_gate_for_an_exposed_pad_part():
    from kicad_mcp.analysis.thermal_jedec import jedec_cross_check
    from kicad_mcp.datasheets.thermal_table import THETA_JC_BOTTOM, extract_thermal_data
    r = jedec_cross_check(extract_thermal_data(DS), footprint_path=str(FP_BAR))
    assert r["theta_jc_kind"] == THETA_JC_BOTTOM
    assert r["gate_valid"] is True
    assert "real path into the board" in r["gate_valid_reason"]


@pytest.mark.skipif(not (DS_NO_EP.exists() and FP_NO_EP.exists()), reason="fixtures absent")
def test_cross_check_declines_to_gate_without_an_exposed_pad():
    """Composing theta-JC(top) with a board model is structurally wrong for a
    no-exposed-pad part: the board path does not go through the case top, and
    the junction-to-lead resistance is unpublished. Observed 0.84x-4.46x on
    such parts, so the number must not read as a verdict."""
    from kicad_mcp.analysis.thermal_jedec import jedec_cross_check
    from kicad_mcp.datasheets.thermal_table import extract_thermal_data
    r = jedec_cross_check(extract_thermal_data(DS_NO_EP),
                          footprint_path=str(FP_NO_EP))
    assert r["ok"] is True                    # it still computes...
    assert r["gate_valid"] is False           # ...but it is not a gate
    assert "not the board path" in r["gate_valid_reason"]
    assert "informational only" in r["gate_valid_reason"]
    json.dumps(r)
