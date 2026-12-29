"""SR-2592 — OPTIONAL reliability outputs: a MIL-HDBK-217F Notice 2 Appendix A
parts-count estimate and an FMEA worksheet skeleton.

The fixture is an LDO stage: 3 chip resistors + 2 ceramic chip capacitors +
1 IC. The hand arithmetic below uses the handbook's numbers as printed
(Appendix A pages A-2, A-4, A-7, A-8), not values read back from the module.
"""
from __future__ import annotations

import asyncio
import copy
import csv
import hashlib
import json
import shutil
from pathlib import Path

import pytest

from kicad_mcp.analysis import annotate
from kicad_mcp.analysis.fmea import (
    BLANK_COLUMNS,
    FAILURE_MODES,
    build_fmea_skeleton,
)
from kicad_mcp.analysis.reliability import classify_part, estimate_reliability
from kicad_mcp.analysis.reliability_tables import (
    ENVIRONMENTS,
    GENERIC,
    QUALITY,
    QUALITY_PRESETS,
)
from kicad_mcp.authoring.connector_graph import graph_from_spec
from tests.util.product_tree import product_files

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
SOLAR = REPO / "solar_charger" / "solar_charger.kicad_pro"

SPEC = {
    "parts": [
        {"ref": "U1", "value": "AP2112K-3.3",
         "symbol": "Regulator_Linear:AP2112K-3.3",
         "footprint": "Package_TO_SOT_SMD:SOT-23-5"},
        {"ref": "R1", "value": "100k", "symbol": "Device:R",
         "footprint": "Resistor_SMD:R_0402_1005Metric"},
        {"ref": "R2", "value": "100k", "symbol": "Device:R",
         "footprint": "Resistor_SMD:R_0402_1005Metric"},
        {"ref": "R3", "value": "22k", "symbol": "Device:R",
         "footprint": "Resistor_SMD:R_0402_1005Metric"},
        {"ref": "C1", "value": "1uF", "symbol": "Device:C",
         "footprint": "Capacitor_SMD:C_0402_1005Metric"},
        {"ref": "C2", "value": "1uF", "symbol": "Device:C",
         "footprint": "Capacitor_SMD:C_0402_1005Metric"},
    ],
    "nets": [
        {"name": "+5V", "nodes": [["U1", "1"], ["R1", "1"], ["C1", "1"]]},
        {"name": "GND", "nodes": [["U1", "2"], ["C1", "2"], ["C2", "2"],
                                  ["R3", "2"]]},
        {"name": "LDO_EN", "nodes": [["U1", "3"], ["R1", "2"]]},
        {"name": "+3V3", "nodes": [["U1", "5"], ["C2", "1"], ["R2", "1"]]},
        {"name": "SENSE", "nodes": [["R2", "2"], ["R3", "1"]]},
    ],
}
IC = {"U1": "ic_mos_linear_100_transistors"}


def _graph(spec: dict = SPEC):
    g = graph_from_spec(copy.deepcopy(spec))
    annotate(g)
    return g


def _est(spec: dict = SPEC, **kw) -> dict:
    return estimate_reliability(_graph(spec), **kw)


# --- acceptance 1: hand-computed parts count --------------------------------

def test_hand_computed_ground_benign_commercial():
    """lambda = sum N * lambda_g * pi_Q   (Appendix A, Equation 1)

    GB column, commercial quality (the handbook's lowest rung):

      3 x film chip resistor  RM   .0037 x pi_Q 10 ("Lower",  A-7) = 0.1110
      2 x ceramic chip cap    CDR  .0035 x pi_Q 10 ("Lower",  A-8) = 0.0700
      1 x MOS linear, 1-100 transistors
                                   .0095 x pi_Q 10 ("Other Commercial or
                                            Unknown Screening", A-4) = 0.0950
                                                             total = 0.2760
      MTBF = 1e6 / 0.2760 = 3,623,188 h
    """
    rep = _est(part_categories=IC)
    lam = 3 * .0037 * 10 + 2 * .0035 * 10 + 1 * .0095 * 10
    assert lam == pytest.approx(0.276, abs=1e-12)
    assert rep["verdict"] == "complete" and rep["complete"] is True
    assert rep["lambda_fpmh"] == pytest.approx(0.276, rel=1e-9)
    assert rep["lambda_fit"] == pytest.approx(276.0, rel=1e-9)
    assert rep["mtbf_hours"] == pytest.approx(1e6 / 0.276, abs=0.1)
    assert rep["mtbf_is_upper_bound"] is False
    per_part = {p["ref"]: (p["lambda_g_fpmh"], p["pi_q"], p["lambda_fpmh"])
                for p in rep["parts"]}
    assert per_part == {
        "C1": (.0035, 10.0, .035), "C2": (.0035, 10.0, .035),
        "R1": (.0037, 10.0, .037), "R2": (.0037, 10.0, .037),
        "R3": (.0037, 10.0, .037), "U1": (.0095, 10.0, .095)}


def test_hand_computed_ground_fixed_mil_spec():
    """GF column, mil_spec preset:

      3 x RM   .016 x pi_Q 3.0 ("MIL-SPEC", A-7) = 0.144
      2 x CDR  .053 x pi_Q 3.0 ("MIL-SPEC", A-8) = 0.318
      1 x MOS linear 1-100  .024 x pi_Q 1.0 (Class B, A-4) = 0.024
                                                   total = 0.486
    """
    rep = _est(part_categories=IC, environment="gf", quality="mil_spec")
    assert rep["environment"]["code"] == "GF"
    assert rep["lambda_fpmh"] == pytest.approx(0.486, rel=1e-9)
    assert rep["mtbf_hours"] == pytest.approx(1e6 / 0.486, abs=0.1)
    by = {g["category"]: g for g in rep["by_category"]}
    assert by["capacitor_ceramic_chip"]["quantity"] == 2
    assert by["capacitor_ceramic_chip"]["lambda_fpmh"] == pytest.approx(.318)
    assert rep["top_contributors"][0]["ref"] in ("C1", "C2")
    assert sum(g["share"] for g in rep["by_category"]) == pytest.approx(1, abs=1e-3)


def test_quality_by_family_changes_one_family_only():
    """Resistors at established-reliability level M (pi_Q 1.0, A-7):
    3 x .0037 x 1 = 0.0111; the rest as commercial: 0.0700 + 0.0950."""
    rep = _est(part_categories=IC, quality_by_family={"resistor": "m"})
    assert rep["lambda_fpmh"] == pytest.approx(0.0111 + 0.07 + 0.095, rel=1e-9)
    assert rep["quality"]["levels"]["resistor"] == "m"
    assert rep["quality"]["levels"]["capacitor"] == "lower"


def test_every_result_states_the_standard_and_what_is_not_modelled():
    rep = _est(part_categories=IC)
    assert rep["standard"]["name"] == "MIL-HDBK-217F Notice 2"
    assert "Appendix A" in rep["standard"]["method"]
    assert rep["optional"] is True
    text = " ".join(rep["not_modelled"])
    assert "check_derating_tool" in text and "NOT applied" in text
    assert "solder" in text
    for p in rep["parts"]:
        assert p["source"].startswith("MIL-HDBK-217F Notice 2 Appendix A page")
    r1 = next(p for p in rep["parts"] if p["ref"] == "R1")
    assert "A-7" in r1["source"] and r1["assumed"] is True


# --- acceptance 2: an unrated part makes the result incomplete, by name ------

def test_an_undeclared_ic_is_unrated_and_named():
    rep = _est()
    assert rep["verdict"] == "incomplete" and rep["complete"] is False
    assert [u["ref"] for u in rep["unrated"]] == ["U1"]
    assert "gate / transistor count" in rep["unrated"][0]["reason"]
    assert "U1" in rep["summary"] and rep["summary"].startswith("INCOMPLETE")
    # the five rated parts only: 0.111 + 0.070
    assert rep["lambda_fpmh"] == pytest.approx(0.181, rel=1e-9)
    assert rep["lambda_is_lower_bound"] and rep["mtbf_is_upper_bound"]
    assert rep["counts"] == {"rated": 5, "unrated": 1, "excluded": 0,
                             "overridden": 0, "assumed": 5}


def test_nothing_rated_reports_no_number():
    spec = {"parts": [SPEC["parts"][0]],
            "nets": [{"name": "+5V", "nodes": [["U1", "1"]]}]}
    rep = _est(spec)
    assert rep["verdict"] == "no_rated_parts"
    assert rep["lambda_fpmh"] is None and rep["mtbf_hours"] is None


def test_dnp_and_test_points_are_excluded_not_rated():
    spec = copy.deepcopy(SPEC)
    spec["parts"] += [
        {"ref": "R9", "value": "DNP", "symbol": "Device:R",
         "footprint": "Resistor_SMD:R_0402_1005Metric"},
        {"ref": "TP1", "value": "TestPoint", "symbol": "Connector:TestPoint",
         "footprint": "TestPoint:TestPoint_Pad_D1.0mm"}]
    spec["nets"][4]["nodes"] += [["R9", "1"], ["TP1", "1"]]
    spec["nets"][1]["nodes"] += [["R9", "2"]]
    rep = _est(spec, part_categories=IC)
    assert {e["ref"] for e in rep["excluded"]} == {"R9", "TP1"}
    assert rep["lambda_fpmh"] == pytest.approx(0.276, rel=1e-9)
    assert rep["verdict"] == "complete"


# --- acceptance 3: overrides take precedence and are labelled ---------------

def test_override_beats_the_handbook_and_is_labelled():
    """U1 from a manufacturer FIT of 4 (0.004 FPMH) instead of the handbook's
    0.095; R1 at 0.5 FIT. Total = 0.0005 + 2 x 0.037 + 0.070 + 0.004."""
    rep = _est(part_categories=IC, lambda_overrides={
        "U1": {"fit": 4, "source": "vendor reliability report 2026Q3"},
        "R1": {"fpmh": 0.0005, "source": "vendor FIT table"}})
    assert rep["lambda_fpmh"] == pytest.approx(0.0005 + 0.074 + 0.07 + 0.004,
                                               rel=1e-9)
    u1 = next(p for p in rep["parts"] if p["ref"] == "U1")
    assert u1["source_kind"] == "override"
    assert u1["source"] == "vendor reliability report 2026Q3"
    assert u1["lambda_fpmh"] == pytest.approx(0.004) and u1["pi_q"] is None
    assert rep["counts"]["overridden"] == 2
    r2 = next(p for p in rep["parts"] if p["ref"] == "R2")
    assert r2["source_kind"] == "handbook"


def test_override_rates_an_otherwise_unrated_part():
    rep = _est(lambda_overrides={"U1": {"fit": 10, "source": "datasheet"}})
    assert rep["verdict"] == "complete" and rep["unrated"] == []
    assert rep["lambda_fpmh"] == pytest.approx(0.181 + 0.010, rel=1e-9)


@pytest.mark.parametrize("kw, needle", [
    ({"lambda_overrides": {"U1": {"fit": 4}}}, "source"),
    ({"lambda_overrides": {"U1": {"fit": 4, "fpmh": 1, "source": "x"}}},
     "exactly one"),
    ({"lambda_overrides": {"U9": {"fit": 4, "source": "x"}}}, "not in the design"),
    ({"part_categories": {"U1": "ic_made_up"}}, "unknown category"),
    ({"environment": "AIC"}, "not vendored"),
    ({"environment": "ZZ"}, "not available"),
    ({"quality": "space"}, "unknown quality"),
    ({"quality_by_family": {"resistor": "jan"}}, "unknown level"),
])
def test_bad_inputs_refuse_instead_of_returning_a_number(kw, needle):
    with pytest.raises(ValueError, match=needle):
        _est(**kw)


# --- classification ----------------------------------------------------------

@pytest.mark.parametrize("comp, category, assumed", [
    ({"ref": "D1", "lib_id": "Device:D", "value": "MBR0540T1G"},
     "diode_power_rectifier_schottky", False),
    ({"ref": "D2", "lib_id": "Device:LED", "value": "Red"}, "led", False),
    ({"ref": "D3", "lib_id": "Device:D_Zener", "value": "5V1"},
     "diode_zener_reference", False),
    ({"ref": "D4", "lib_id": "Device:D", "value": "1N4148"},
     "diode_switching", False),
    ({"ref": "D5", "lib_id": "Device:D", "value": "D"},
     "diode_general_purpose", True),
    ({"ref": "Q1", "lib_id": "Transistor_FET:Si1308EDL", "value": "Si1308EDL"},
     "transistor_fet", False),
    ({"ref": "L1", "lib_id": "Device:L", "value": "1uH"}, "inductor_fixed", False),
    ({"ref": "FB1", "lib_id": "Device:FerriteBead", "value": "600R"},
     "inductor_fixed", True),
    ({"ref": "SW1", "lib_id": "Switch:SW_Push", "value": "SW"},
     "switch_pushbutton", False),
    ({"ref": "Y1", "lib_id": "Device:Crystal", "value": "8MHz"}, "crystal", False),
    ({"ref": "F1", "lib_id": "Device:Fuse", "value": "1A"}, "fuse", False),
    ({"ref": "J1", "lib_id": "Connector:Conn_Coaxial", "value": "SMA"},
     "connector_rf_coaxial", False),
    ({"ref": "J2", "lib_id": "Connector_Generic:Conn_01x04", "value": "HDR"},
     "connector_rectangular", True),
    ({"ref": "C1", "lib_id": "Device:C_Polarized", "value": "100uF",
      "footprint": "Capacitor_THT:CP_Radial_D8.0mm_P3.50mm"},
     "capacitor_aluminum_electrolytic", False),
    ({"ref": "C2", "lib_id": "Device:C", "value": "100n",
      "footprint": "Capacitor_THT:C_Rect_L7.0mm"}, None, False),
    ({"ref": "C3", "lib_id": "Device:C_Polarized", "value": "10uF"}, None, False),
    ({"ref": "Q2", "lib_id": "Device:Q", "value": "X"}, None, False),
    ({"ref": "SW2", "lib_id": "Switch:SW_SPDT", "value": "SW"}, None, False),
    ({"ref": "U1", "lib_id": "MCU_ST_STM32L4:STM32L451CETx", "value": "x"},
     None, False),
])
def test_classify_part(comp, category, assumed):
    got = classify_part(comp, 2)
    assert got["category"] == category, got
    assert got["assumed"] is assumed
    if category is None:
        assert got["reason"]


def test_tables_are_internally_consistent():
    """Every row carries all three environments, a known family with a quality
    table, and a rate that does not fall as the environment gets harsher."""
    assert set(ENVIRONMENTS) == {"GB", "GF", "GM"}
    for key, row in GENERIC.items():
        lam = row["lambda_g"]
        assert set(lam) == set(ENVIRONMENTS), key
        assert 0 < lam["GB"] <= lam["GF"] <= lam["GM"], key
        assert row["family"] in QUALITY, key
        assert row["page"].startswith("A-") and row["section"], key
    for preset in QUALITY_PRESETS.values():
        assert set(preset) == set(QUALITY)
        for family, level in preset.items():
            assert level in QUALITY[family]


# --- FMEA skeleton -----------------------------------------------------------

def _fmea(spec: dict = SPEC, **kw) -> dict:
    return build_fmea_skeleton(_graph(spec), **kw)


def _row(rep: dict, ref: str, mode: str) -> dict:
    return next(r for r in rep["rows"]
                if r["ref"] == ref and r["failure_mode"] == mode)


def test_fmea_row_count_is_parts_times_modes():
    """3 resistors x 3 + 2 capacitors x 3 + 1 IC x 5 = 20 rows."""
    rep = _fmea()
    assert len(FAILURE_MODES["resistor"]) == 3
    assert len(FAILURE_MODES["capacitor"]) == 3
    assert len(FAILURE_MODES["ic"]) == 5
    assert rep["row_count"] == len(rep["rows"]) == 3 * 3 + 2 * 3 + 1 * 5 == 20
    assert rep["part_count"] == 6
    assert rep["row_count"] == sum(
        len(FAILURE_MODES[p["part_class"]]) for p in rep["parts"])
    assert len({r["id"] for r in rep["rows"]}) == 20


def test_fmea_decoupling_cap_short_names_its_rail():
    rep = _fmea()
    short = _row(rep, "C2", "short")
    assert short["rails_affected"] == ["+3V3"]
    assert short["effect_basis"] == "netlist"
    assert "rail +3V3 shorted to GND through C2" in short["local_effect"]
    assert "source: U1" in short["local_effect"]
    assert _row(rep, "C1", "short")["rails_affected"] == ["+5V"]
    opened = _row(rep, "C2", "open")
    assert "rail +3V3 loses the capacitance of C2" in opened["local_effect"]
    assert "0 other capacitor(s)" in opened["local_effect"]


def test_fmea_effects_that_follow_from_the_netlist():
    rep = _fmea()
    pull = _row(rep, "R1", "open")
    assert pull["enables_affected"] == ["U1.3 (enable)"]
    assert "loses its pull-up to +5V" in pull["local_effect"]
    assert "floats" in pull["local_effect"]
    assert "LDO_EN tied directly to +5V" in _row(rep, "R1", "short")["local_effect"]
    top = _row(rep, "R2", "open")
    assert "SENSE loses its connection to +3V3" in top["local_effect"]
    assert "still on SENSE: R3" in top["local_effect"]
    lost = _row(rep, "U1", "loss_of_function")
    assert lost["rails_affected"] == ["+3V3"] and "is lost" in lost["local_effect"]
    assert _row(rep, "U1", "supply_short")["rails_affected"] == ["+5V"]


def test_fmea_judgment_columns_are_blank_and_there_is_no_rpn():
    rep = _fmea()
    assert rep["verdict"] == "skeleton" and rep["assessment"] is False
    assert {"severity", "occurrence", "detection"} <= set(BLANK_COLUMNS)
    for row in rep["rows"]:
        assert all(row[col] == "" for col in BLANK_COLUMNS), row["id"]
        assert not any("rpn" in k.lower() for k in row)
    assert not any("rpn" in k.lower() for k in rep)
    # what the netlist cannot say stays empty, and says so
    drift = _row(rep, "R2", "drift")
    assert drift["local_effect"] == "" and drift["effect_basis"] == "not_derived"
    assert rep["effect_coverage"]["netlist"] + \
        rep["effect_coverage"]["not_derived"] == 20


def test_fmea_excludes_unpopulated_parts():
    spec = copy.deepcopy(SPEC)
    spec["parts"].append({"ref": "R9", "value": "DNP", "symbol": "Device:R",
                          "footprint": "Resistor_SMD:R_0402_1005Metric"})
    spec["nets"][4]["nodes"].append(["R9", "1"])
    spec["nets"][1]["nodes"].append(["R9", "2"])
    rep = _fmea(spec)
    assert rep["row_count"] == 20 and [e["ref"] for e in rep["excluded"]] == ["R9"]


# --- the MCP seam ------------------------------------------------------------

def _csv_rows(rep: dict) -> list[dict]:
    with open(rep["artifacts"]["csv"]["path"], newline="",
              encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def _call(tool: str, args: dict) -> dict:
    import kicad_mcp.server as server
    out = asyncio.run(server.mcp._tool_manager.call_tool(tool, args))
    return out if isinstance(out, dict) else out[1]


def test_mcp_seam_estimate_and_artifacts(tmp_path):
    rep = _call("estimate_reliability", {
        "spec": SPEC, "part_categories": IC, "out_dir": str(tmp_path)})
    assert rep["source"] == "spec" and rep["verdict"] == "complete"
    assert rep["lambda_fpmh"] == pytest.approx(0.276, rel=1e-9)
    for kind in ("json", "csv"):
        art = rep["artifacts"][kind]
        data = Path(art["path"]).read_bytes()
        assert hashlib.sha256(data).hexdigest() == art["sha256"]
        assert art["bytes"] == len(data)
    saved = json.loads(Path(rep["artifacts"]["json"]["path"]).read_text())
    assert saved["verdict"] == "complete" and saved["summary"] == rep["summary"]
    rows = _csv_rows(rep)
    assert [r["ref"] for r in rows] == ["C1", "C2", "R1", "R2", "R3", "U1"]
    assert {r["status"] for r in rows} == {"rated"}
    # same input, same bytes: the hash is usable as evidence
    again = _call("estimate_reliability", {
        "spec": SPEC, "part_categories": IC, "out_dir": str(tmp_path / "b")})
    assert again["artifacts"]["json"]["sha256"] == rep["artifacts"]["json"]["sha256"]
    assert again["artifacts"]["csv"]["sha256"] == rep["artifacts"]["csv"]["sha256"]


def test_mcp_seam_incomplete_csv_lists_the_unrated_part(tmp_path):
    rep = _call("estimate_reliability", {"spec": SPEC, "out_dir": str(tmp_path)})
    assert rep["verdict"] == "incomplete"
    rows = _csv_rows(rep)
    u1 = next(r for r in rows if r["ref"] == "U1")
    assert u1["status"] == "unrated" and u1["lambda_fpmh"] == "" and u1["reason"]


def test_mcp_seam_fmea_json_and_csv(tmp_path):
    rep = _call("fmea_skeleton", {"spec": SPEC, "out_dir": str(tmp_path)})
    assert rep["source"] == "spec" and rep["row_count"] == 20
    rows = _csv_rows(rep)
    assert len(rows) == 20
    assert all(r["severity"] == r["occurrence"] == r["detection"] == ""
               for r in rows)
    c2 = next(r for r in rows if r["id"] == "C2-1")
    assert c2["failure_mode"] == "short" and c2["rails_affected"] == "+3V3"
    for kind in ("json", "csv"):
        art = rep["artifacts"][kind]
        assert hashlib.sha256(
            Path(art["path"]).read_bytes()).hexdigest() == art["sha256"]


def test_mcp_seam_errors_are_structured():
    for tool in ("estimate_reliability", "fmea_skeleton"):
        assert _call(tool, {})["ok"] is False
        assert _call(tool, {"spec": SPEC, "project_path": "x.kicad_pro"})[
            "verdict"] == "error"
    bad = _call("estimate_reliability", {"spec": SPEC, "environment": "SF"})
    assert bad["ok"] is False and "not vendored" in bad["error"]
    bad = _call("fmea_skeleton", {"spec": SPEC,
                                  "part_categories": {"U1": "nope"}})
    assert bad["ok"] is False and "unknown category" in bad["error"]


def test_tools_are_registered_grouped_and_opt_in():
    import kicad_mcp.server as server
    names = {t.name for t in server.mcp._tool_manager.list_tools()}
    doc = json.loads((REPO / "evals" / "tool_groups.json").read_text())
    for tool in ("estimate_reliability", "fmea_skeleton"):
        assert tool in names
        assert tool in doc["groups"]["safety"]["tools"]
    carrying = {name for name, p in doc["profiles"].items()
                if "safety" in p["groups"]}
    assert carrying == {"analysis", "fab"}
    # opt-in: no other product module calls either function
    users = [rel for rel, p in product_files().items()      # moved code too (SR-3087)
             if "estimate_reliability" in p.read_text(encoding="utf-8")
             or "build_fmea_skeleton" in p.read_text(encoding="utf-8")]
    assert sorted(users) == ["analysis/fmea.py", "analysis/reliability.py",
                             "server.py",
                             "tool_effects.py",          # names it, calls nothing (#871)
                             "tools/reliability.py"]


# --- solar_charger (the real board; kicad-cli netlist) ----------------------

@pytest.fixture(scope="module")
def solar(tmp_path_factory) -> dict:
    if not SOLAR.exists():
        pytest.skip("solar_charger project not found")
    work = tmp_path_factory.mktemp("solar_2592")
    for f in SOLAR.parent.iterdir():
        if f.suffix in (".kicad_sch", ".kicad_pro") or f.name == "sym-lib-table":
            shutil.copy(f, work / f.name)
    try:
        project = str(work / SOLAR.name)
        return {"rel": _call("estimate_reliability", {"project_path": project}),
                "fmea": _call("fmea_skeleton", {"project_path": project})}
    except Exception as exc:                       # no kicad-cli on this box
        pytest.skip(f"netlist export unavailable: {exc}")


def test_solar_charger_estimate_is_incomplete_by_name(solar):
    """Measured 2026-11-10: 115 components — 95 rated, the 8 ICs unrated
    (nothing declares their complexity), 4 DNP connectors and 8 test points
    excluded."""
    rel = solar["rel"]
    assert rel["verdict"] == "incomplete"
    assert [u["ref"] for u in rel["unrated"]] == [f"U{i}" for i in range(1, 9)]
    assert rel["counts"]["rated"] == 95 and rel["counts"]["excluded"] == 12
    by = {g["category"]: g["quantity"] for g in rel["by_category"]}
    assert by == {"capacitor_ceramic_chip": 40, "resistor_film_chip": 37,
                  "connector_rectangular": 4, "switch_pushbutton": 2,
                  "transistor_fet": 1, "diode_power_rectifier_schottky": 3,
                  "led": 4, "inductor_fixed": 4}
    # 40 x .0035 x 10 + 37 x .0037 x 10 + 4 x .050 x 2 + 2 x .10 x 2
    #   + 1 x .014 x 8 + 3 x .0028 x 8 + 4 x .00047 x 8 + 4 x .000032 x 3
    hand = (40 * .0035 * 10 + 37 * .0037 * 10 + 4 * .050 * 2 + 2 * .10 * 2
            + .014 * 8 + 3 * .0028 * 8 + 4 * .00047 * 8 + 4 * .000032 * 3)
    assert rel["lambda_fpmh"] == pytest.approx(hand, rel=1e-6)
    assert rel["mtbf_is_upper_bound"] is True


def test_solar_charger_fmea_counts_and_a_rail_short(solar):
    fmea = solar["fmea"]
    assert fmea["part_count"] == 103
    assert fmea["row_count"] == sum(
        len(FAILURE_MODES[p["part_class"]]) for p in fmea["parts"]) == 321
    shorts = [r for r in fmea["rows"] if r["part_class"] == "capacitor"
              and r["failure_mode"] == "short" and r["rails_affected"]]
    assert shorts and all("collapses" in r["local_effect"] or
                          "tied" in r["local_effect"] for r in shorts)
    c1 = next(r for r in fmea["rows"] if r["id"] == "C1-1")
    assert c1["rails_affected"] == ["+VDC"]
    assert "rail +VDC shorted to GND through C1" in c1["local_effect"]
