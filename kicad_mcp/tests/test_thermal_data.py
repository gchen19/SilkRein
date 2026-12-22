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


# --- #585: "N/A", footnotes, and one value per package column ---------------
#
# Synthetic text in the layout of the TI tables the faults were found on.

FOOTNOTE = "(1)    For more information about thermal metrics, see the application report.\n"

#: One package, bottom side N/A (the TPS62743 layout).
ONE_PACKAGE = """
7.4 Thermal Information
                                                              TPS62743
                                   (1)
                  THERMAL METRIC                                YFP           UNIT
                                                               8 PINS
 RθJA         Junction-to-ambient thermal resistance            103           °C/W
 RθJCtop      Junction-to-case (top) thermal resistance          1.0          °C/W
 RθJB         Junction-to-board thermal resistance               20           °C/W
 RθJCbot      Junction-to-case (bottom) thermal resistance      N/A           °C/W

""" + FOOTNOTE

#: Two devices, wrapped descriptions, the same family in both (TLV9062).
TWO_DEVICES = """
6.4 Thermal Information: TLV9061
                                                                   TLV9061
                     THERMAL METRIC(1)                   DBV (SOT-23)      DPW (X2SON)     UNIT
                                                            5 PINS            5 PINS
 RθJA          Junction-to-ambient thermal resistance        221.7             467         °C/W
 RθJC(top)     Junction-to-case (top) thermal resistance     144.7            211.6        °C/W
 RθJC(bot)     Junction-to-case (bottom) thermal resistance   N/A              125         °C/W

""" + FOOTNOTE + """
6.6 Thermal Information: TLV9062
                                                            TLV9062
             THERMAL METRIC(1)              DGK (VSSOP)    DSG (WSON)    DDF (SOT-23)     UNIT
                                              8 PINS         8 PINS         8 PINS
             Junction-to-ambient thermal
 RθJA                                         201.2           94.4          184.4         °C/W
             resistance
             Junction-to-case (top) thermal
 RθJC(top)                                     85.7          116.5          112.8         °C/W
             resistance
             Junction-to-board
 ψJB                                          121.4           61.7           99.3         °C/W
             characterization parameter
             Junction-to-case (bottom)
 RθJC(bot)                                     N/A            34.4           N/A          °C/W
             thermal resistance

""" + FOOTNOTE

#: Dashes for "not given" (OPA333).
DASHES = """
6.4 Thermal Information: OPA333
                                                                         OPA333
                  THERMAL METRIC (1)                       D (SOIC)     DBV (SOT)     UNIT
                                                            8 PINS       5 PINS
RθJA       Junction-to-ambient thermal resistance           140.1        220.8        °C/W
RθJC(top) Junction-to-case (top) thermal resistance          89.8         97.5        °C/W
RθJC(bot) Junction-to-case (bottom) thermal resistance        —            —          °C/W

""" + FOOTNOTE

#: Bare codes, a spanning board condition, an evaluation-board column (TPS62840).
CODES_AND_EVM = """
7.4 Thermal Information
                                   8 Pins DLC   6 Pins YBG    8 Pins DGR
                                                                                 DGR EVM
          THERMAL METRIC (1)        Package      Package       Package                       UNIT
                                       JEDEC PCB 51-7        JEDEC PCB 51-5   TPS62841-2EVM123
RθJA       Junction-to-ambient       105.6        133.4          54.4               46.9     °C/W
RθJC(top) Junction-to-case (top)      75.7         0.4           58.1               N/A      °C/W
RθJC(bot) Junction-to-case (bottom)   n/a          n/a           11.7               N/A      °C/W

""" + FOOTNOTE


def _data(text, part=None, package=None):
    entries, not_given = TT.parse_thermal_rows(text)
    return TT.ThermalData(entries=entries, not_given=not_given, order_code=part,
                          package_hint=package)


def _values(text, kind):
    return {(e.device, e.package_code, e.package): e.value_k_w
            for e in TT.parse_thermal_text(text) if e.kind == kind}


def test_na_is_not_read_as_the_footnote_number():
    """The issue's snippet: the footnote's "(1)" came back as 1.0 K/W."""
    assert TT.parse_thermal_text(
        "THERMAL METRIC   YFP  UNIT\n"
        " RθJCbot  Junction-to-case (bottom) thermal resistance   N/A   °C/W\n"
        "(1) For more information about thermal metrics, see the report.\n") == []


@pytest.mark.parametrize("word", ["N/A", "n/a", "NA", "TBD", "—", "\N{EN DASH}", "-", "--"])
def test_every_way_of_saying_not_given(word):
    entries, not_given = TT.parse_thermal_rows(
        "        THERMAL METRIC(1)                                  D (SOIC)    UNIT\n"
        f"RθJC(bot)  Junction-to-case (bottom) thermal resistance     {word}       °C/W\n"
        + FOOTNOTE)
    assert entries == []
    assert [(e.kind, e.package, e.value_k_w) for e in not_given] == [
        (TT.THETA_JC_BOTTOM, "SOIC", None)]


def test_one_package_with_no_bottom_value():
    d = _data(ONE_PACKAGE, package="YFP")
    assert d.of_kind(TT.THETA_JC_BOTTOM) == []
    assert [e.value_k_w for e in d.of_kind(TT.THETA_JA)] == [103.0]
    comp = d.composable_theta_jc()
    # 1.0 K/W is this table's real junction-to-case (top) figure: usable only
    # as the flagged fallback, never as a confident bottom value.
    assert (comp["kind"], comp["value_k_w"], comp["confident"]) == (TT.THETA_JC_TOP, 1.0, False)


def test_every_package_column_keeps_its_own_value():
    assert _values(TWO_DEVICES, TT.THETA_JA) == {
        ("TLV9061", "DBV", "SOT-23"): 221.7, ("TLV9061", "DPW", "X2SON"): 467.0,
        ("TLV9062", "DGK", "VSSOP"): 201.2, ("TLV9062", "DSG", "WSON"): 94.4,
        ("TLV9062", "DDF", "SOT-23"): 184.4}
    assert _values(TWO_DEVICES, TT.THETA_JC_BOTTOM) == {
        ("TLV9061", "DPW", "X2SON"): 125.0, ("TLV9062", "DSG", "WSON"): 34.4}
    # "Junction-to-board" / "characterization parameter" is wrapped over two
    # lines: psi-JB, and not a theta-JB resistance as well.
    assert _values(TWO_DEVICES, TT.THETA_JB) == {}
    assert set(_values(TWO_DEVICES, TT.PSI_JB).values()) == {121.4, 61.7, 99.3}


@pytest.mark.parametrize(("package", "value", "kind"), [
    ("SOT-23", 112.8, TT.THETA_JC_TOP), ("DDF", 112.8, TT.THETA_JC_TOP),
    ("VSSOP", 85.7, TT.THETA_JC_TOP), ("WSON-8", 34.4, TT.THETA_JC_BOTTOM),
    ("8-WSON", 34.4, TT.THETA_JC_BOTTOM), ("DSG (WSON)", 34.4, TT.THETA_JC_BOTTOM)])
def test_the_part_and_package_choose_the_column(package, value, kind):
    comp = _data(TWO_DEVICES, "TLV9062IDDFR", package).composable_theta_jc()
    assert (comp["value_k_w"], comp["kind"]) == (value, kind)
    assert comp["confident"] is (kind == TT.THETA_JC_BOTTOM)


@pytest.mark.parametrize("package", ["SOIC", "QFN", "WSON-6", "DGK (WSON)"])
def test_a_package_the_table_lacks_gets_nothing(package):
    d = _data(TWO_DEVICES, "TLV9062", package)
    comp = d.composable_theta_jc()
    assert comp["value_k_w"] is None
    assert package in comp["reason"] and "DSG (WSON)" in comp["reason"]
    assert d.of_kind(TT.THETA_JA) == []


def test_one_family_in_two_devices_is_not_guessed():
    """SOT-23 is 144.7 K/W on the TLV9061 and 112.8 K/W on the TLV9062."""
    comp = _data(TWO_DEVICES, package="SOT-23").composable_theta_jc()
    assert comp["value_k_w"] is None
    assert "144.7" in comp["reason"] and "112.8" in comp["reason"]


def test_packages_that_differ_are_not_guessed_without_a_hint():
    comp = _data(CODES_AND_EVM).composable_theta_jc()
    assert comp["value_k_w"] is None
    assert "DGR, 8 pins: junction-to-case, bottom (exposed pad) 11.7" in comp["reason"]


def test_dashes_give_the_top_value_flagged():
    d = _data(DASHES, "OPA333", "SOIC")
    assert d.of_kind(TT.THETA_JC_BOTTOM) == []
    comp = d.composable_theta_jc()
    assert (comp["kind"], comp["value_k_w"], comp["confident"]) == (TT.THETA_JC_TOP, 89.8, False)


def test_bare_codes_and_the_evaluation_board_column():
    got = {e.package: e for e in TT.parse_thermal_text(CODES_AND_EVM)
           if e.kind == TT.THETA_JA}
    assert {k: e.value_k_w for k, e in got.items()} == {
        "DLC": 105.6, "YBG": 133.4, "DGR": 54.4, "DGR evaluation board": 46.9}
    assert {k: e.jedec_board for k, e in got.items()} == {
        "DLC": "JESD51-7", "YBG": "JESD51-7", "DGR": "JESD51-5",
        "DGR evaluation board": None}
    d = _data(CODES_AND_EVM, package="DGR")
    assert [e.value_k_w for e in d.of_kind(TT.THETA_JA)] == [54.4]
    assert d.composable_theta_jc()["value_k_w"] == 11.7
    # The table prints "YBG", never "DSBGA": 11.7 belongs to the DGR package.
    assert _data(CODES_AND_EVM, package="DSBGA").composable_theta_jc()["value_k_w"] is None
    ybg = _data(CODES_AND_EVM, package="YBG").composable_theta_jc()
    assert (ybg["value_k_w"], ybg["confident"]) == (0.4, False)


def test_columns_nobody_can_name_are_refused():
    """Two values under no package heading, or under one heading, or one value
    under two headings: none of them can be given as a package's figure."""
    row = "RθJC(bot)  Junction-to-case (bottom) thermal resistance   {}   °C/W\n"
    head = "        THERMAL METRIC                                    {}   UNIT\n"
    for text in (row.format("1.0      2.0"),
                 head.format("  D (SOIC)  ") + row.format("1.0      2.0"),
                 head.format("  D (SOIC)  ") + row.format("N/A      2.0"),
                 head.format("D (SOIC)  DRB (VSON)") + row.format("      2.0")):
        for package in ("SOIC", "VSON"):
            assert _data(text, package=package).composable_theta_jc()["value_k_w"] is None
    assert _data(row.format("1.0      2.0")).composable_theta_jc()["value_k_w"] is None


def test_footnote_digits_and_revision_notes_are_not_values():
    # ST style: the marker after the description, the note under the table.
    assert TT.parse_thermal_text(
        "   Symbol   Parameter                                  Value   Unit\n"
        "   ΘJA      Thermal resistance junction-ambient (1)            °C/W\n"
        "1. Measured on a 2s2p board.\n") == []
    # A superscript marker must not become a decimal of the value.
    assert [e.value_k_w for e in TT.parse_thermal_text(
        "RθJA   Junction-to-ambient thermal resistance   28.7¹   °C/W\n")] == [28.7]
    assert TT.parse_thermal_text(
        "• Changed D (SOIC) junction-to-ambient thermal resistance from 147.4°C/W "
        "to 207.9°C/W... 15\n") == []


def test_adi_one_row_per_package_table_is_not_misread():
    """Not a layout this parser reads: nothing, and never θJC as θJA."""
    assert TT.parse_thermal_text(
        "Package Type       θJA       θJC     Unit\n"
        "8-Lead SOIC        120       36      °C/W\n") == []


def test_typ_max_columns_give_the_worst_case():
    text = ("          THERMAL METRIC                             MIN   TYP   MAX   UNIT\n"
            "RθJC   Junction-to-Case Thermal Resistance (1)       0.6   0.7   0.8   °C/W\n"
            "RθJA   Junction-to-Ambient Thermal Resistance (1)                 50   °C/W\n")
    assert [(e.kind, e.value_k_w) for e in TT.parse_thermal_text(text)] == [
        (TT.THETA_JC, 0.8), (TT.THETA_JA, 50.0)]


@pytest.mark.parametrize(("head", "sub", "row"), [
    ("Parameter                             Symbol         Values        Unit    Note",
     "                                               Min.   Typ.   Max.",
     "Thermal resistance, junction - case   RthJC     -      1.0    1.7   K/W     -"),
    ("PARAMETER                                 SYMBOL   TYPICAL   MAXIMUM   UNIT", "",
     "Maximum Junction-to-Case (Drain) Steady State   RthJC    1.0      1.7     °C/W"),
    ("PARAMETER       SYMBOL    CONDITIONS     MIN.   TYP.   MAX.   UNITS", "",
     "Junction-to-Case   θJC      -   -     1.7   °C/W"),
])
def test_dotted_and_long_spellings_of_max(head, sub, row):
    """Infineon and Vishay head these columns "Max." and "MAXIMUM"."""
    comp = _data("\n".join(x for x in (head, sub, row) if x)).composable_theta_jc()
    assert (comp["value_k_w"], comp["kind"]) == (1.7, TT.THETA_JC)


def test_typ_and_max_under_package_headings():
    text = ("     THERMAL METRIC                             {}    UNIT\n"
            "                                             TYP   MAX   TYP   MAX\n"
            "RθJC(bot) Junction-to-case (bottom)          1.0   2.0   3.0   4.0   °C/W\n")
    one = text.replace("   TYP   MAX\n", "\n").replace("   3.0   4.0", "").format("  DGN (VSSOP)  ")
    assert _data(one, package="VSSOP").composable_theta_jc()["value_k_w"] == 2.0
    # Headings that miss a column: nothing, not SOIC's 2.0 for the VSON.
    two = _data(text.format("  D (SOIC) DRB (VSON)"))
    assert two.composable_theta_jc("SOIC")["value_k_w"] is None
    assert two.composable_theta_jc("VSON")["value_k_w"] is None


#: One package code in two tables, 8 pins and 14 pins (TLV9102 / TLV9104).
SAME_CODE_TWO_SIZES = """
6.5 Thermal Information for Dual Channel
                                                              TLV9102, TLV9102S
                  THERMAL METRIC(1)                               D                UNIT
                                                                (SOIC)
                                                                8 PINS
RθJA       Junction-to-ambient thermal resistance               138.7              °C/W
RθJC(top)  Junction-to-case (top) thermal resistance             78.7              °C/W

""" + FOOTNOTE + """
6.6 Thermal Information for Quad Channel
                                                              TLV9104, TLV9104S
                  THERMAL METRIC(1)                               D                UNIT
                                                                (SOIC)
                                                                14 PINS
RθJA       Junction-to-ambient thermal resistance               105.2              °C/W
RθJC(top)  Junction-to-case (top) thermal resistance             61.2              °C/W

""" + FOOTNOTE


def test_one_code_with_two_pin_counts_is_two_packages():
    for hint in ("SOIC", "D"):
        comp = _data(SAME_CODE_TWO_SIZES, package=hint).composable_theta_jc()
        assert comp["value_k_w"] is None
        assert "8 pins: junction-to-case, top 78.7" in comp["reason"]
        assert "14 pins: junction-to-case, top 61.2" in comp["reason"]
    for hint, value in (("SOIC-8", 78.7), ("14-SOIC", 61.2)):
        assert _data(SAME_CODE_TWO_SIZES, package=hint).composable_theta_jc()["value_k_w"] == value
    # The heading lists the parts the table is for.
    for part, value in (("TLV9102IDR", 78.7), ("TLV9104SID", 61.2)):
        assert _data(SAME_CODE_TWO_SIZES, part, "SOIC").composable_theta_jc()["value_k_w"] == value


def test_cross_check_does_not_mix_two_pin_counts():
    d = _data(SAME_CODE_TWO_SIZES)
    assert TJ.jedec_cross_check(d, pad_size_mm=(2, 2), package="SOIC")["ok"] is False
    r = TJ.jedec_cross_check(d, pad_size_mm=(2, 2), package="SOIC-14")
    assert (r["theta_jc_k_w"], r["published_theta_ja_k_w"]) == (61.2, 105.2)


#: The same heading over a JEDEC and an evaluation-board column (TPS61023), and
#: over two parts named in one title (OPA320).
STANDARD_AND_EVM = """
6.4 Thermal Information
                                                       TPS61023                 TPS61023
             THERMAL METRIC(1)                 DRL (SOT563) - 6 PINS    DRL (SOT563) - 6 PINS   UNIT
                                                     Standard                  EVM(2)
RθJA   Junction-to-ambient thermal resistance         142.7                     91.4            °C/W
RθJC   Junction-to-case thermal resistance             55.7                     N/A             °C/W

""" + FOOTNOTE
TITLE_WITH_TWO_PARTS = """
6.4 Thermal Information: OPA320 and OPA320S
                                                     OPA320            OPA320S
               THERMAL METRIC                     DBV (SOT-23)      DBV (SOT-23)      UNIT
                                                     5 PINS            6 PINS
RθJA       Junction-to-ambient thermal resistance    219.3             177.5          °C/W
RθJC(top)  Junction-to-case (top) resistance         107.5             108.9          °C/W

""" + FOOTNOTE


def test_a_heading_shared_with_the_evaluation_board_keeps_its_package():
    for hint in ("SOT563", "DRL", None):
        assert _data(STANDARD_AND_EVM, package=hint).composable_theta_jc()["value_k_w"] == 55.7
    got = {e.value_k_w: e for e in TT.parse_thermal_text(STANDARD_AND_EVM)
           if e.kind == TT.THETA_JA}
    assert {v: e.evaluation_board for v, e in got.items()} == {142.7: False, 91.4: True}
    assert [e.value_k_w for e in _data(STANDARD_AND_EVM, package="DRL").of_kind(TT.THETA_JA)] == [
        142.7]


@pytest.mark.parametrize(("part", "package", "value"), [
    ("OPA320AIDBVR", "SOT-23", 107.5), ("OPA320SAIDBVR", "DBV", 108.9),
    (None, "SOT-23-6", 108.9), (None, "SOT-23", None)])
def test_a_title_with_two_parts_leaves_the_choice_to_the_columns(part, package, value):
    assert _data(TITLE_WITH_TWO_PARTS, part, package).composable_theta_jc()["value_k_w"] == value


def test_one_code_printed_between_two_pin_counts_names_both():
    text = """
                    THERMAL METRIC(1)                         DBV                 DCK        UNIT
                                                           (SOT-23)              (SC70)
                                                    5 PINS         6 PINS        5 PINS
RθJC(top)  Junction-to-case (top) resistance         113.7          113.5         116.6      °C/W
"""
    assert {(e.package_code, e.package, e.pins): e.value_k_w
            for e in TT.parse_thermal_text(text)} == {
        ("DBV", "SOT-23", 5): 113.7, ("DBV", "SOT-23", 6): 113.5, ("DCK", "SC70", 5): 116.6}


def test_an_identical_heading_twice_names_the_package_and_refuses():
    comp = _data("""
                    THERMAL METRIC(1)                  D (SOIC)     D (SOIC)     UNIT
                                                        8 PINS       8 PINS
RθJC(top)  Junction-to-case (top) resistance             78.7         61.2       °C/W
""", package="SOIC").composable_theta_jc()
    assert comp["value_k_w"] is None
    assert "several columns for D (SOIC), 8 pins (78.7, 61.2; K/W)" in comp["reason"]


@pytest.mark.parametrize("board", ["TPS6291xEVM-077", "TPS62841-2EVM123", "TPS62913EVM", "EVM(2)"])
def test_evaluation_boards_by_part_number(board):
    ja = [e for e in TT.parse_thermal_text(f"""
                                                                    TPS6291x
                   THERMAL METRIC(1)                         RPU 10-pin QFN                     UNIT
                                                     JEDEC 51-7 PCB          {board}
RθJA       Junction-to-ambient thermal resistance         87.7                56.6              °C/W
""") if e.kind == TT.THETA_JA]
    assert [(e.value_k_w, e.jedec_board, e.evaluation_board) for e in ja] == [
        (87.7, "JESD51-7", False), (56.6, None, True)]
    assert (ja[0].package_code, ja[0].package) == ("RPU", "QFN")


def test_a_page_number_after_an_empty_cell_is_no_value():
    for gap in ("\n                        6\n", "\f                        6\n"):
        got = TT.parse_thermal_text(
            "          THERMAL METRIC(1)                         D (SOIC)    UNIT\n"
            "                                                     8 PINS\n"
            "RθJA      Junction-to-ambient thermal resistance     120         °C/W\n"
            "RθJC(bot) Junction-to-case (bottom) thermal resistance\n" + gap)
        assert [(e.kind, e.value_k_w, e.package) for e in got] == [(TT.THETA_JA, 120.0, "SOIC")]


def test_two_tables_for_one_package_give_the_larger_value_flagged():
    """A legacy and a new die, both in the KTT package (LM317)."""
    table = """
6.4 Thermal Information ({} Chip)
                    THERMAL METRIC(1)                  KTT (TO-263)     UNIT
                                                          3 PINS
RθJA       Junction-to-ambient thermal resistance          {}           °C/W
RθJC(bot)  Junction-to-case (bottom) resistance            {}           °C/W

""" + FOOTNOTE
    d = _data(table.format("Legacy", "38.0", "1.1") + table.format("New", "41.0", "0.9"),
              package="TO-263")
    comp = d.composable_theta_jc()
    assert (comp["value_k_w"], comp["confident"]) == (1.1, False)
    assert "also gives 0.9 K/W" in comp["reason"]
    r = TJ.jedec_cross_check(d, pad_size_mm=(5, 5))
    assert r["ok"] is False and "38.0, 41.0" in r["reason"]


def test_a_number_beside_a_stated_value_is_not_read():
    """TPS7301Q's dissipation chart prints "RθJC = 57°C/W" beside its axis; the
    axis number came back as the resistance."""
    entries = TT.parse_thermal_text(
        "   3600      RθJC = 37°C/W\n"
        "    600      RθJA = 172°C/W        2000\n"
        "    200      RθJC = 57°C/W\n")
    assert [(e.kind, e.value_k_w) for e in entries] == [
        (TT.THETA_JC, 37.0), (TT.THETA_JA, 172.0), (TT.THETA_JC, 57.0)]


#: One package centred over three devices (SN65HVD230).
ONE_PACKAGE_THREE_DEVICES = """
8.4 Thermal Information
                                                     SN65HVD230   SN65HVD231   SN65HVD232
                THERMAL METRIC (1)                                     D                     UNIT
                                                                    8 PINS
RθJA       Junction-to-ambient thermal resistance       76.8        101.5        101.5       °C/W
RθJC(top)  Junction-to-case (top) thermal resistance    33.4         43.3         43.3       °C/W

""" + FOOTNOTE


@pytest.mark.parametrize("package", ["D", "D-8", None])
@pytest.mark.parametrize(("part", "value"), [
    ("SN65HVD230DR", 33.4), ("SN65HVD231", 43.3), ("SN65HVD232", 43.3), (None, None)])
def test_one_package_over_several_devices_names_every_column(part, package, value):
    comp = _data(ONE_PACKAGE_THREE_DEVICES, part, package).composable_theta_jc()
    assert comp["value_k_w"] == value


def test_a_footnote_marker_before_a_package_heading():
    """LM3940: the title's superscript lands at the start of the line that
    names the packages, which is then no footnote."""
    text = """
6.4 Thermal Information
                                                                     LM3940
                          (1)                   SOT-223      TO-263 (KTT)   TO-220 (NDE)
           THERMAL METRIC                                                                   UNIT
                                                 (DCY)
                                                 4 PINS         3 PINS         3 PINS
RθJC(bot)  Junction-to-case (bottom) resistance   n/a             0.8            1.1        °C/W

""" + FOOTNOTE
    for package, value in (("KTT", 0.8), ("TO-263", 0.8), ("NDE", 1.1), ("DCY", None)):
        assert _data(text, package=package).composable_theta_jc()["value_k_w"] == value


def test_old_and_new_chip_over_the_same_packages():
    """LP2950: "Legacy Chip" / "New Chip" are no package codes; each package
    has two columns, so its figure is refused for that reason."""
    comp = _data("""
5.4 Thermal Information
                                                  Legacy Chip            New Chip
                                                 D         DRG         D         DRG
           THERMAL METRIC(1)                                                             UNIT
                                               8 PINS    8 PINS      8 PINS    8 PINS
RθJC(bot)  Junction-to-case (bottom) resistance   -         -          n/a       2.9     °C/W
""", package="DRG").composable_theta_jc()
    assert comp["value_k_w"] is None
    assert "several columns for DRG, 8 pins (2.9, not given; K/W)" in comp["reason"]


def test_extract_reports_the_asked_package(tmp_path, monkeypatch):
    pdf = tmp_path / "TLV9061.pdf"
    pdf.write_bytes(b"%PDF-")
    monkeypatch.setattr(TT, "pdf_to_text", lambda *_a, **_k: TWO_DEVICES)
    out = TT.extract_thermal_data(pdf, part="TLV9062", package_hint="SOT-23").to_dict()
    assert out["composable"]["value_k_w"] == 112.8       # the tool's own verdict
    assert {"DBV", "DDF"} <= {e["package_code"] for e in out["not_given"]}
    # The file's name is no statement about the part.
    out = TT.extract_thermal_data(pdf, package_hint="SOT-23").to_dict()
    assert out["part"] == "TLV9061" and out["composable"]["value_k_w"] is None
    out = TT.extract_thermal_data(pdf, part="TLV9062", package_hint="SOIC").to_dict()
    assert any("'SOIC'" in w for w in out["warnings"])


def test_cross_check_compares_one_package_with_itself():
    r = TJ.jedec_cross_check(_data(CODES_AND_EVM), pad_size_mm=(1.6, 2.1), package="DGR")
    assert r["ok"] and r["published_theta_ja_k_w"] == 54.4 and r["theta_jc_k_w"] == 11.7
    r = TJ.jedec_cross_check(_data(CODES_AND_EVM), pad_size_mm=(1.6, 2.1))
    assert r["ok"] is False and "name the package" in r["reason"]


@pytest.mark.skipif(not SOLAR.exists(), reason="board not present")
def test_analyze_thermal_takes_the_part_and_package(tmp_path, monkeypatch):
    from kicad_mcp.analysis.thermal import analyze_thermal
    pdf = tmp_path / "amp.pdf"
    pdf.write_bytes(b"%PDF-")
    monkeypatch.setattr(TT, "pdf_to_text", lambda *_a, **_k: TWO_DEVICES)
    ask = {"power_w": 0.8, "datasheet_pdf": str(pdf), "package": "SOT-23"}
    r = analyze_thermal(SOLAR, {"U1": ask}, thermal_extractor=TT.extract_thermal_data)
    assert r["parts"][0]["theta_jc_k_w"] == 0.0
    assert any("name the package (or the part)" in w for w in r["warnings"])
    r = analyze_thermal(SOLAR, {"U1": {**ask, "part": "TLV9062IDDFR"}},
                        thermal_extractor=TT.extract_thermal_data)
    assert r["parts"][0]["theta_jc_k_w"] == 112.8


def test_ranking_without_theta_jc_says_it_is_the_pad_temperature():
    from kicad_mcp.server import rank_thermal_via_arrays_tool
    r = rank_thermal_via_arrays_tool([3.0, 3.0], 1.0, via_counts=[0, 9])
    assert "thermal-pad temperature, not the junction" in r["note"]
    r = rank_thermal_via_arrays_tool([3.0, 3.0], 1.0, via_counts=[0, 9], theta_jc_k_w=2.0)
    assert "note" not in r
