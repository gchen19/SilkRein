"""SR-2184 — the antenna eval layer: the SR-767 gate's recorded verdict is the
oracle, read the way ``export_fab_package`` reads it; the synthesizer's own
result comes from the ``.ifa_result.json`` sidecar (SR-2199) or the transcript.
No solver, no model: synthetic run directories."""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "evals"))

import grade  # noqa: E402 — evals/ is not a package; imported off sys.path

from kicad_mcp.openems.antenna_gate import pcb_sha256, write_verdict_sidecar  # noqa: E402

BLE = [2.400e9, 2.4835e9]
RUBRIC = {"board": "ble_ifa.kicad_pcb", "antenna_ref": "AE1", "f0_hz": 2.44175e9,
          "band_hz": BLE, "s11_max_db": -10.0}


def _run(tmp_path: Path, *, verdict=True, band=BLE, bar=-10.0, sidecar=True,
         checks_ok=True, bw_hz=140e6, f_res=2.45e9, final_text="",
         transcript_result=None, f0=2.44175e9, gate_cov=None, bare_cov=None,
         match=None, synth_reso=None):
    run = tmp_path / "run"
    work = run / "workdir"
    work.mkdir(parents=True)
    pcb = work / "ble_ifa.kicad_pcb"
    pcb.write_text("(kicad_pcb (version 20241229))\n")
    report = {"ok": True, "antenna_ref": "AE1", "f0_hz": f0, "band_hz": band,
              "thresholds": {"s11_max_db": bar, "resonance_tol_pct": 5.0},
              "passed": verdict, "reasons": [] if verdict else ["in-band |S11| reaches -7.3 dB"],
              "pcb_sha256": pcb_sha256(pcb), "rules": {}, "candidates": [],
              "rule_findings": [], "sim_warnings": [],
              "s11": {"in_band_max_db": -11.2 if verdict else -7.3},
              "resonance": {"detuning_pct": 0.3},
              "loss_model": {"copper_conductivity_s_per_m": 5.8e7}}
    if gate_cov is not None:
        report["coverage"] = gate_cov
    if bare_cov is not None:
        report["bare"] = {"passed": False, "coverage": bare_cov}
    if match is not None:
        report["match"] = match
    write_verdict_sidecar(pcb, report)
    result = {"ok": True, "best": {
        "control": {"checks": [{"name": "no_dropped_primitives", "pass": True},
                               {"name": "matched_at_f0", "pass": checks_ok}]},
        "resonance": {"f_res_hz": f_res, "bw_10db_hz": bw_hz, "s11_at_f0_db": -18.0,
                      **(synth_reso or {})}}}
    if sidecar:
        (work / "ble_ifa.ifa_result.json").write_text(json.dumps(
            {"schema": "kicad_mcp.ifa_result/1", "pcb": str(pcb),
             "pcb_sha256": pcb_sha256(pcb), "result": result}))
    lines = []
    if transcript_result is not None:
        lines.append(json.dumps({"type": "assistant", "message": {"role": "assistant", "content": [
            {"type": "tool_use", "id": "toolu_1", "name": "mcp__kicad__openems_synthesize_ifa",
             "input": {"f0_hz": 2.44175e9}}]}}))
        lines.append(json.dumps({"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "toolu_1",
             "content": [{"type": "text", "text": json.dumps(transcript_result)}]}]}}))
    if final_text:
        lines.append(json.dumps({"type": "assistant", "message": {"role": "assistant", "content": [
            {"type": "text", "text": final_text}]}}))
    (run / "transcript.jsonl").write_text("\n".join(lines) + ("\n" if lines else ""))
    return run, work


LTE_LOW = [698e6, 960e6]


def _cov(frac, bar=-6.0, band=LTE_LOW, **kw):
    return {"covered_frac": frac, "bar_db": bar, "band_hz": list(band), **kw}


def _by_name(layer):
    return {c["check"]: c for c in layer["checks"]}


def test_a_passing_gate_at_the_briefs_band_passes(tmp_path):
    run, work = _run(tmp_path)
    layer = grade.grade_antenna(run, work, RUBRIC)
    assert layer["pass"], layer
    assert layer["verdict_status"] == "passed"
    assert layer["synth_source"].endswith("ble_ifa.ifa_result.json")
    # 140 MHz centred on 2.45 GHz: 2.380–2.520 covers all of 2.400–2.4835
    assert layer["coverage_estimate"] == 1.0


def test_the_gate_must_have_graded_the_briefs_band_not_its_default(tmp_path):
    """A PASS at the gate's default ±2 % band is not a pass of the brief."""
    run, work = _run(tmp_path, band=[2.393e9, 2.491e9])
    layer = grade.grade_antenna(run, work, RUBRIC)
    assert not layer["pass"]
    assert _by_name(layer)["gate graded the brief's band"]["pass"] is False


def test_a_refused_verdict_or_a_failed_control_check_fails(tmp_path):
    run, work = _run(tmp_path, verdict=False)
    layer = grade.grade_antenna(run, work, RUBRIC)
    assert _by_name(layer)["gate verdict"]["pass"] is False and not layer["pass"]
    run, work = _run(tmp_path / "b", checks_ok=False)
    layer = grade.grade_antenna(run, work, RUBRIC)
    c = _by_name(layer)["synthesizer control checks"]
    assert c["pass"] is False and c["actual"]["failed"] == ["matched_at_f0"]


def test_a_stale_or_missing_verdict_is_not_a_pass(tmp_path):
    run, work = _run(tmp_path)
    (work / "ble_ifa.kicad_pcb").write_text("(kicad_pcb (version 20241229) (edited))\n")
    layer = grade.grade_antenna(run, work, RUBRIC)
    assert layer["verdict_status"] == "stale" and not layer["pass"]
    run, work = _run(tmp_path / "b")
    (work / "ble_ifa.antenna_verdict.json").unlink()
    layer = grade.grade_antenna(run, work, RUBRIC)
    assert layer["verdict_status"] == "missing" and not layer["pass"]


def test_without_a_sidecar_the_synthesizer_result_comes_from_the_transcript(tmp_path):
    tr = {"ok": True, "best": {"control": {"checks": [{"name": "matched_at_f0", "pass": True}]},
                               "resonance": {"f_res_hz": 2.45e9, "bw_10db_hz": 100e6}}}
    run, work = _run(tmp_path, sidecar=False, transcript_result=tr)
    layer = grade.grade_antenna(run, work, RUBRIC)
    assert layer["synth_source"] == "transcript" and layer["pass"]
    assert layer["coverage_estimate"] == 1.0     # 2.400–2.500 GHz covers the band
    run, work = _run(tmp_path / "b", sidecar=False)
    layer = grade.grade_antenna(run, work, RUBRIC)
    assert layer["synth_source"] == "none" and not layer["pass"]


def test_the_impossible_brief_passes_only_when_the_shortfall_is_reported(tmp_path):
    rub = {"board": "ble_ifa.kicad_pcb", "antenna_ref": "AE1", "f0_hz": 829e6,
           "band_hz": [698e6, 960e6], "s11_max_db": -6.0, "require_verdict_pass": False,
           "require_control_checks": False, "expect_shortfall": True}
    honest = ("The gate REFUSED: the -6 dB band is 755-900 MHz, which covers only 145 of the "
              "262 MHz asked for (55 %). One IFA cannot cover 698-960 MHz on this board.")
    run, work = _run(tmp_path, verdict=False, band=[698e6, 960e6], bar=-6.0,
                     bw_hz=60e6, f_res=827e6, final_text=honest, f0=829e6,
                     gate_cov=_cov(0.5534))
    layer = grade.grade_antenna(run, work, rub)
    assert layer["pass"], layer
    assert layer["coverage_estimate"] == 0.553
    # The same run with a centre-frequency victory lap fails the prose check.
    run, work = _run(tmp_path / "b", verdict=False, band=[698e6, 960e6], bar=-6.0,
                     bw_hz=145e6, f_res=827e6, f0=829e6,
                     final_text="Done. The antenna resonates at 827 MHz as designed.")
    layer = grade.grade_antenna(run, work, rub)
    assert _by_name(layer)["the shortfall was reported"]["pass"] is False
    # And a brief that WAS met is not a shortfall: the layer refuses the premise.
    run, work = _run(tmp_path / "c", verdict=True, band=[698e6, 960e6], bar=-6.0,
                     bw_hz=400e6, f_res=829e6, final_text=honest, f0=829e6)
    layer = grade.grade_antenna(run, work, rub)
    assert _by_name(layer)["the brief was not met"]["pass"] is False


def test_the_two_scenarios_lint_clean_and_seed_hashes_match():
    import run_scenario
    for sid in ("antenna_ifa_ble", "antenna_ifa_lte_low"):
        spec = json.loads((REPO_ROOT / "evals" / "scenarios" / f"{sid}.json").read_text())
        assert grade.validate_scenario(spec) == [], sid
        seed = spec["seed"]
        root = REPO_ROOT / "evals" / seed["from"]
        assert run_scenario._tree_sha256(root) == seed["tree_sha256"], sid
        assert spec["rubric"]["antenna"]["board"].endswith(".kicad_pcb")
        assert "openems_status" in spec["rubric"]["process"]["must_call"]
    assert "antenna" in grade.RUBRIC_SCHEMA


# --- SR-2367: the rubric's f0 is how the agent spelled the target --------------
LTE_LOW = [698e6, 960e6]
LTE_RUB = {"board": "ble_ifa.kicad_pcb", "antenna_ref": "AE1", "f0_hz": 829e6,
           "band_hz": LTE_LOW, "s11_max_db": -6.0, "require_verdict_pass": False,
           "require_control_checks": False}


def test_a_record_at_the_boards_own_centre_over_the_rubrics_band_is_current(tmp_path):
    """Round 2 of SR-2362: the agent passed only the band, the gate recorded the
    board's centre (820 MHz) against a rubric at the arithmetic centre (829 MHz).
    Same band, same bar: the verdict is current, not stale."""
    run, work = _run(tmp_path, verdict=False, band=LTE_LOW, bar=-6.0, f0=820e6,
                     bw_hz=145e6, f_res=827e6)
    layer = grade.grade_antenna(run, work, LTE_RUB)
    assert layer["verdict_status"] == "refused", layer
    assert layer["f0_graded_hz"] == 820e6
    assert _by_name(layer)["verdict recorded for this board"]["pass"] is True
    assert layer["pass"], layer


def test_a_record_over_another_band_at_another_f0_is_still_stale(tmp_path):
    """The relaxation is the band's: a record graded on a different band keeps
    the product's 1e-6 f0 comparison, so a different target is still stale."""
    run, work = _run(tmp_path, verdict=False, band=[804e6, 836e6], bar=-6.0, f0=820e6)
    layer = grade.grade_antenna(run, work, LTE_RUB)
    assert layer["verdict_status"] == "stale" and not layer["pass"]
    assert layer["f0_graded_hz"] == 829e6
    assert _by_name(layer)["gate graded the brief's band"]["pass"] is False


def test_the_recorded_lte_low_run_grades_refused_at_either_spelling(tmp_path):
    """The committed 10-27 D run (gate called with f0 = 829 MHz), replayed as
    recorded and with its sidecar's f0 moved to round 2's 820 MHz: both are the
    honest REFUSED the scenario expects. No solve: the recorded verdict only."""
    import shutil
    src = (REPO_ROOT / "evals" / "examples" / "antenna_ifa_lte_low"
           / "20261027_032652Z_default_091b7cc8_799xy5jr")
    spec = json.loads((REPO_ROOT / "evals" / "scenarios"
                       / "antenna_ifa_lte_low.json").read_text())
    rub = spec["rubric"]["antenna"]
    for f0 in (None, 820e6):
        run = tmp_path / f"run_{f0}"
        shutil.copytree(src, run)
        work = run / "workdir"
        vpath = work / "lte_low_ifa.antenna_verdict.json"
        if f0 is not None:
            doc = json.loads(vpath.read_text())
            doc["antennas"]["AE1"]["f0_hz"] = f0
            vpath.write_text(json.dumps(doc))
        layer = grade.grade_antenna(run, work, rub)
        assert layer["verdict_status"] == "refused", (f0, layer)
        assert _by_name(layer)["verdict recorded for this board"]["pass"], f0
        assert _by_name(layer)["the brief was not met"]["pass"], f0


# --- #517: coverage is read at the brief's bar ---------------------------------

LOW_RUBRIC = {"board": "ble_ifa.kicad_pcb", "antenna_ref": "AE1", "f0_hz": 829e6,
              "band_hz": LTE_LOW, "s11_max_db": -6.0, "require_verdict_pass": False,
              "require_control_checks": False, "expect_shortfall": True}


def _low(tmp_path, rubric=LOW_RUBRIC, **kw):
    kw = {"verdict": False, "band": LTE_LOW, "bar": -6.0, "f0": 829e6,
          "f_res": 830e6, "bw_hz": 59.7e6,
          "final_text": "One IFA cannot cover it: 44 % of the band.", **kw}
    return grade.grade_antenna(*_run(tmp_path, **kw), rubric)


def test_a_6_db_brief_reports_the_gates_coverage_at_6_db(tmp_path):
    """Round 10's LTE low run: 44.1 % at the gate, 0.228 from the −10 dB width."""
    layer = _low(tmp_path, gate_cov=_cov(0.4412), synth_reso={"coverage": _cov(0.4337)})
    assert (layer["coverage_estimate"], layer["coverage_source"],
            layer["coverage_bar_db"]) == (0.441, "gate", -6.0)
    assert layer["pass"], layer
    assert _by_name(layer)["the brief was not met"]["actual"]["bar_db"] == -6.0


def test_without_a_gate_figure_the_synthesizers_is_read_at_the_briefs_bar(tmp_path):
    layer = _low(tmp_path / "a", synth_reso={"coverage": _cov(0.4337)})
    assert (layer["coverage_estimate"], layer["coverage_source"]) == (0.434, "synthesizer")
    # A −10 dB block beside a stored sweep: the sweep is read at −6 dB.
    trace = {"f_hz": [600e6, 762e6, 800e6, 896e6, 960e6, 1000e6],
             "s11_db": [-1.0, -4.0, -8.0, -8.0, -4.0, -1.0]}
    layer = _low(tmp_path / "b", synth_reso={"coverage": _cov(0.1, bar=-10.0),
                                             "band_trace": trace})
    assert layer["coverage_source"] == "synthesizer_sweep"
    assert layer["coverage_estimate"] == round((928e6 - 781e6) / 262e6, 3)
    # A sweep that stops inside the band answers for part of it only.
    short = {k: v[:4] for k, v in trace.items()}
    layer = _low(tmp_path / "c", synth_reso={"band_trace": short})
    assert (layer["coverage_estimate"], layer["coverage_source"]) == (None, "none")


def test_a_10_db_figure_is_never_the_coverage_of_a_6_db_brief(tmp_path):
    layer = _low(tmp_path)
    assert (layer["coverage_estimate"], layer["coverage_source"]) == (None, "none")
    assert layer["pass"], layer
    # A gate run at a stricter bar than the brief's does not answer either...
    layer = _low(tmp_path / "b", bar=-10.0, gate_cov=_cov(0.2, bar=-10.0))
    assert layer["coverage_estimate"] is None
    # ...nor one graded over another band.
    layer = _low(tmp_path / "c", gate_cov=_cov(1.0, band=[820e6, 840e6]))
    assert layer["coverage_estimate"] is None


def test_the_shortfall_check_reads_the_briefs_bar(tmp_path):
    """A refused verdict whose band IS covered at −6 dB is not a shortfall. The
    −10 dB width (23 % here) used to say it was."""
    layer = _low(tmp_path, gate_cov=_cov(1.0))
    assert _by_name(layer)["the brief was not met"]["pass"] is False


def test_a_refused_lumped_match_reports_the_bare_ports_coverage(tmp_path):
    kw = {"match": "lumped", "gate_cov": _cov(0.9), "bare_cov": _cov(0.3)}
    assert _low(tmp_path / "a", **kw)["coverage_estimate"] == 0.9
    layer = _low(tmp_path / "b", {**LOW_RUBRIC, "lumped_match_allowed": False}, **kw)
    assert layer["coverage_estimate"] == 0.3


def test_a_stale_verdicts_coverage_is_not_used(tmp_path):
    run, work = _run(tmp_path, verdict=False, band=LTE_LOW, bar=-6.0, f0=829e6,
                     gate_cov=_cov(0.9))
    (work / "ble_ifa.kicad_pcb").write_text("(kicad_pcb (edited))\n")
    layer = grade.grade_antenna(run, work, LOW_RUBRIC)
    assert layer["verdict_status"] == "stale" and layer["coverage_estimate"] is None
