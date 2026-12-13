"""Issue SR-617 — chip thermal data from datasheets.

Two tiers:

* **Dialect fixtures** — short synthetic excerpts in each vendor's real layout,
  so the parser's behaviour is pinned without depending on any PDF.
* **Real datasheets** — the TI / ADI / ST PDFs tracked under
  ``solar_charger/Components/``. These are the actual regression surface: the
  parser was written against them and every value asserted here was read out of
  the PDF by hand.

The composability rules get the most attention, because a wrong *number* is a
bad estimate but a wrongly-*composed* number is a silent modelling error:
theta-JA already contains a JEDEC board, so adding it to our board model
double-counts the board.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.analysis import thermal_jedec as TJ
from kicad_mcp.datasheets import thermal_table as TT

REPO = Path(__file__).resolve().parents[2]
COMPONENTS = REPO / "solar_charger" / "Components"

TI = COMPONENTS / "tps61235p.pdf"          # full 6-metric table, has JC(bottom)
TI_TOP_ONLY = COMPONENTS / "bq25622.pdf"   # JC(top) but no JC(bottom)
MAXIM = COMPONENTS / "max38640-max38643.pdf"   # prose rows, 2 packages
ST = COMPONENTS / "stm32l431cc.pdf"        # theta-JA only, 8 packages

_needs = pytest.mark.skipif  # alias for readability


# --- dialect fixtures -----------------------------------------------------

TI_TEXT = """
7.4 Thermal Information
                                    THERMAL METRIC                RWL (VQFN)   UNIT
RθJA           Junction-to-ambient thermal resistance                 28.7     °C/W
RθJC(top)      Junction-to-case(top) thermal resistance                24.1    °C/W
RθJB           Junction-to-board thermal resistance                    10.9    °C/W
ψJT            Junction-to-top characterization parameter               0.1    °C/W
ψJB            Junction-to-board characterization parameter            10.8    °C/W
RθJC(bottom)   Junction-to-case(bottom) thermal resistance              1.6    °C/W
"""

MAXIM_TEXT = """
Package Information
6 µDFN
 Package Code                                     L622+1C
 Thermal Resistance, Four-Layer Board:
 Junction to Ambient (θJA)                        223.6°C/W
 Junction to Case (θJC)                           122°C/W

6 WLP
 Package Code                                     N60E1+2
 Thermal Resistance, Four-Layer Board:
 Junction to Ambient (θJA)                        95.15°C/W
"""

ST_TEXT = """
                     Table 104. Package thermal characteristics
     Symbol            Parameter                        Value      Unit
                 Thermal resistance junction-ambient
                                                          42
                 LQFP100 - 14 x 14 mm / 0.5 mm pitch
                 Thermal resistance junction-ambient
                                                          57
                 UFBGA100 - 7 x 7 mm / 0.5 mm pitch
       ΘJA                                                          °C/W
                 Thermal resistance junction-ambient
                                                          33
                 UFQFPN48 - 7 x 7 mm / 0.5 mm pitch
"""


def _by_kind(entries):
    return {e.kind: e for e in entries}


def test_ti_dialect_all_six_metrics():
    got = _by_kind(TT.parse_thermal_text(TI_TEXT))
    assert got[TT.THETA_JA].value_k_w == 28.7
    assert got[TT.THETA_JC_TOP].value_k_w == 24.1
    assert got[TT.THETA_JC_BOTTOM].value_k_w == 1.6
    assert got[TT.THETA_JB].value_k_w == 10.9
    assert got[TT.PSI_JT].value_k_w == 0.1
    assert got[TT.PSI_JB].value_k_w == 10.8
    assert got[TT.THETA_JA].package == "VQFN"


def test_psi_is_not_confused_with_theta():
    """psi-JT and theta-JB both say 'junction-to-board'/'junction-to-top'; the
    characterization parameters must not be classified as resistances."""
    got = _by_kind(TT.parse_thermal_text(TI_TEXT))
    assert got[TT.PSI_JT].value_k_w == 0.1     # not theta_jc_top's 24.1
    assert got[TT.PSI_JB].value_k_w == 10.8    # not theta_jb's 10.9
    assert not got[TT.PSI_JT].is_composable
    assert not got[TT.PSI_JB].is_composable


def test_maxim_dialect_board_condition_and_package_blocks():
    entries = TT.parse_thermal_text(MAXIM_TEXT)
    assert [e.value_k_w for e in entries] == [223.6, 122.0, 95.15]
    # The board condition comes from a heading above the block.
    assert all(e.jedec_board == "4-layer" for e in entries)
    # The first two belong to uDFN, the third to WLP — a blank line separates
    # the blocks, and a mu prefix must not defeat package matching.
    assert entries[0].package.upper().endswith("DFN")
    assert entries[1].package.upper().endswith("DFN")
    assert entries[2].package == "WLP"


def test_st_dialect_package_follows_the_value():
    """ST prints description / value / package on three lines, so a
    backward-only package search mis-attributes every variant to the first."""
    entries = TT.parse_thermal_text(ST_TEXT)
    pairs = {(e.package, e.value_k_w) for e in entries}
    assert ("LQFP100", 42.0) in pairs
    assert ("UFBGA100", 57.0) in pairs
    assert ("UFQFPN48", 33.0) in pairs
    assert all(e.kind == TT.THETA_JA for e in entries)


def test_bare_symbol_column_header_is_not_a_row():
    """ST's spanning 'ΘJA  °C/W' cell names a metric but carries no data; if
    treated as a row it steals the next variant's value."""
    entries = TT.parse_thermal_text(ST_TEXT)
    assert len(entries) == 3


# --- composability: the rules that prevent silent modelling errors --------

def test_theta_ja_is_never_composable():
    data = TT.ThermalData(entries=TT.parse_thermal_text(ST_TEXT))
    comp = data.composable_theta_jc()
    assert comp["value_k_w"] is None
    assert "not composable" in comp["reason"].lower()
    # It must explain itself rather than silently returning nothing.
    assert "theta-ja" in comp["reason"].lower()


def test_exposed_pad_prefers_jc_bottom_over_jc_top():
    data = TT.ThermalData(entries=TT.parse_thermal_text(TI_TEXT))
    comp = data.composable_theta_jc(has_exposed_pad=True)
    assert comp["kind"] == TT.THETA_JC_BOTTOM
    assert comp["value_k_w"] == 1.6
    assert comp["confident"] is True


def test_no_exposed_pad_uses_jc_top():
    data = TT.ThermalData(entries=TT.parse_thermal_text(TI_TEXT))
    comp = data.composable_theta_jc(has_exposed_pad=False)
    assert comp["kind"] == TT.THETA_JC_TOP
    assert comp["value_k_w"] == 24.1


def test_jc_top_fallback_for_exposed_pad_is_flagged_low_confidence():
    """Only theta-JC(top) published, but the part has an exposed pad — usable,
    but it is not the board path and the caller must be told."""
    text = TI_TEXT.replace(
        "RθJC(bottom)   Junction-to-case(bottom) thermal resistance              1.6    °C/W", "")
    data = TT.ThermalData(entries=TT.parse_thermal_text(text))
    comp = data.composable_theta_jc(has_exposed_pad=True)
    assert comp["kind"] == TT.THETA_JC_TOP
    assert comp["confident"] is False
    assert "not the board path" in comp["reason"]


def test_theta_jb_fallback_is_flagged_as_over_counting():
    entries = [e for e in TT.parse_thermal_text(TI_TEXT) if e.kind == TT.THETA_JB]
    comp = TT.ThermalData(entries=entries).composable_theta_jc()
    assert comp["kind"] == TT.THETA_JB
    assert comp["confident"] is False
    assert "over-counts" in comp["reason"]


def test_characterization_parameters_are_never_selected():
    """A datasheet with only psi values has nothing composable."""
    entries = [e for e in TT.parse_thermal_text(TI_TEXT)
               if e.kind in TT.CHARACTERIZATION_KINDS]
    assert entries
    assert TT.ThermalData(entries=entries).composable_theta_jc()["value_k_w"] is None


# --- JEDEC board spec -----------------------------------------------------

def test_jedec_board_specs():
    hi = TJ.jedec_board_spec("JESD51-7")
    lo = TJ.jedec_board_spec("JESD51-3")
    assert hi["copper_layers"] == 4 and lo["copper_layers"] == 2
    assert hi["plane_coverage"] > lo["plane_coverage"]
    # 114.3 x 76.2 mm outline for both.
    assert hi["board_area_mm2"] == pytest.approx(8710.0, rel=0.01)
    for alias in ("2s2p", "high-K", "JESD517"):
        assert TJ.jedec_board_spec(alias)["standard"] == "JESD51-7"
    with pytest.raises(ValueError):
        TJ.jedec_board_spec("JESD51-99")


# --- real datasheets ------------------------------------------------------

@pytest.mark.skipif(not TI.exists(), reason="TPS61235P datasheet not present")
def test_real_ti_datasheet():
    """Values read by hand out of TPS61235P section 7.4."""
    d = TT.extract_thermal_data(TI, part="TPS61235P")
    got = _by_kind(d.entries)
    assert got[TT.THETA_JA].value_k_w == 28.7
    assert got[TT.THETA_JC_TOP].value_k_w == 24.1
    assert got[TT.THETA_JC_BOTTOM].value_k_w == 1.6
    assert got[TT.PSI_JT].value_k_w == 0.1
    comp = d.composable_theta_jc()
    assert comp["value_k_w"] == 1.6 and comp["confident"]


@pytest.mark.skipif(not ST.exists(), reason="STM32L431 datasheet not present")
def test_real_st_datasheet_has_nothing_composable():
    """The important negative case: ST publishes theta-JA per package and no
    theta-JC at all, so the honest answer is 'no usable figure'."""
    d = TT.extract_thermal_data(ST, part="STM32L431CC")
    assert d.entries and all(e.kind == TT.THETA_JA for e in d.entries)
    pkgs = {e.package: e.value_k_w for e in d.entries}
    assert pkgs["LQFP100"] == 42.0
    assert pkgs["UFQFPN48"] == 33.0
    assert pkgs["UFBGA64"] == 65.0
    assert d.composable_theta_jc()["value_k_w"] is None


@pytest.mark.skipif(not MAXIM.exists(), reason="MAX38640 datasheet not present")
def test_real_maxim_datasheet_board_condition():
    d = TT.extract_thermal_data(MAXIM, part="MAX38640")
    assert {e.value_k_w for e in d.entries} == {223.6, 122.0, 95.15}
    assert all(e.jedec_board == "4-layer" for e in d.entries)


@pytest.mark.skipif(not TI_TOP_ONLY.exists(), reason="BQ25622 datasheet not present")
def test_real_datasheet_without_jc_bottom_is_low_confidence():
    d = TT.extract_thermal_data(TI_TOP_ONLY, part="BQ25622")
    comp = d.composable_theta_jc(has_exposed_pad=True)
    assert comp["kind"] == TT.THETA_JC_TOP
    assert comp["value_k_w"] == 42.1
    assert comp["confident"] is False


@pytest.mark.skipif(not TI.exists(), reason="datasheet not present")
def test_to_dict_is_json_shaped():
    d = TT.extract_thermal_data(TI, part="TPS61235P").to_dict()
    assert d["part"] == "TPS61235P"
    assert isinstance(d["entries"], list) and d["entries"]
    assert set(d["entries"][0]) >= {"kind", "label", "value_k_w", "is_composable"}
    assert d["composable"]["value_k_w"] == 1.6


def test_missing_pdf_raises():
    with pytest.raises(FileNotFoundError):
        TT.extract_thermal_data("/nonexistent/nope.pdf")


# --- the JEDEC cross-check: our board model vs the vendor's measurement ---

@pytest.mark.skipif(not TI.exists(), reason="datasheet not present")
def test_jedec_cross_check_lands_near_published_theta_ja():
    """Model the JESD51-7 board, add the published theta-JC, and the total
    should approximate the published theta-JA.

    This is the only gate in the thermal work that scores against a
    *measurement*. The tolerance is loose on purpose: the exposed-pad size and
    the test board's via count are assumptions, and they dominate the residual.
    """
    d = TT.extract_thermal_data(TI, part="TPS61235P")
    r = TJ.jedec_cross_check(d, pad_size_mm=(1.6, 2.1))
    assert r["ok"]
    assert r["theta_jc_kind"] == TT.THETA_JC_BOTTOM
    assert r["published_theta_ja_k_w"] == 28.7
    assert r["within_tolerance"], f"error {r['error_pct']}%"
    assert abs(r["error_pct"]) < 15.0


@pytest.mark.skipif(not ST.exists(), reason="datasheet not present")
def test_jedec_cross_check_declines_without_theta_jc():
    r = TJ.jedec_cross_check(TT.extract_thermal_data(ST), pad_size_mm=(5.0, 5.0))
    assert r["ok"] is False
    assert "theta-JC" in r["reason"]


# --- wire-through into analyze_thermal ------------------------------------

SOLAR = REPO / "solar_charger" / "solar_charger.kicad_pcb"


@pytest.mark.skipif(not (SOLAR.exists() and TI.exists()), reason="fixtures absent")
def test_analyze_thermal_resolves_theta_jc_from_datasheet():
    from kicad_mcp.analysis.thermal import analyze_thermal
    r = analyze_thermal(SOLAR, {"U1": {"power_w": 0.8, "datasheet_pdf": str(TI)}},
                        thermal_extractor=TT.extract_thermal_data)
    p = r["parts"][0]
    assert p["theta_jc_k_w"] == 1.6
    src = p["theta_jc_source"]
    assert src["used"] is True and src["kind"] == TT.THETA_JC_BOTTOM
    assert "note" not in p          # it *is* a junction temperature now


@pytest.mark.skipif(not (SOLAR.exists() and TI.exists()), reason="fixtures absent")
def test_explicit_theta_jc_beats_the_datasheet():
    """The datasheet is a fallback, never an override."""
    from kicad_mcp.analysis.thermal import analyze_thermal
    r = analyze_thermal(SOLAR, {"U1": {"power_w": 0.8, "theta_jc_k_w": 9.9,
                                       "datasheet_pdf": str(TI)}},
                        thermal_extractor=TT.extract_thermal_data)
    p = r["parts"][0]
    assert p["theta_jc_k_w"] == 9.9
    assert p["theta_jc_source"]["used"] is False


@pytest.mark.skipif(not (SOLAR.exists() and ST.exists()), reason="fixtures absent")
def test_uncomposable_datasheet_falls_back_to_pad_temperature():
    from kicad_mcp.analysis.thermal import analyze_thermal
    r = analyze_thermal(SOLAR, {"U1": {"power_w": 0.8, "datasheet_pdf": str(ST)}},
                        thermal_extractor=TT.extract_thermal_data)
    p = r["parts"][0]
    assert p["theta_jc_k_w"] == 0.0
    assert p["theta_jc_source"]["used"] is False
    assert "not the junction" in p["note"]
    assert any("not composable" in w.lower() for w in r["warnings"])


@pytest.mark.skipif(not SOLAR.exists(), reason="board not present")
def test_bad_datasheet_path_warns_rather_than_raising():
    from kicad_mcp.analysis.thermal import analyze_thermal
    r = analyze_thermal(SOLAR, {"U1": {"power_w": 0.8,
                                       "datasheet_pdf": "/nope/missing.pdf"}},
                        thermal_extractor=TT.extract_thermal_data)
    assert r["parts"][0]["theta_jc_k_w"] == 0.0
    assert any("extraction failed" in w for w in r["warnings"])


@pytest.mark.skipif(not SOLAR.exists(), reason="board not present")
def test_datasheet_without_an_extractor_is_reported_not_skipped():
    """SR-3092: analysis cannot import the datasheet parser, so it is passed in.
    A direct caller that names a datasheet but passes no extractor must be told
    the datasheet went unread, not handed a pad temperature silently."""
    from kicad_mcp.analysis.thermal import analyze_thermal
    r = analyze_thermal(SOLAR, {"U1": {"power_w": 0.8,
                                       "datasheet_pdf": "/nope/missing.pdf"}})
    p = r["parts"][0]
    assert p["theta_jc_k_w"] == 0.0
    assert p["theta_jc_source"]["used"] is False
    assert any("no thermal_extractor" in w for w in r["warnings"])
