"""Phase 7a — SPICE simulation tests.

Exercises the three main analysis kinds (op / ac / tran) against a minimal
RC low-pass filter emitted by Phase 4b-1's ``build_project``. Validates that
computed results match textbook expectations within tight tolerance —
ngspice's answers are the ground truth for "does this circuit actually work."

Skips cleanly when ``ngspice`` isn't on PATH, so CI that hasn't installed it
yet doesn't turn red.
"""
from __future__ import annotations

import math
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project
from kicad_mcp.simulation import (
    SpiceAnalysis, SpiceBackend, SpiceSource, _strip_slash_net_prefixes,
    simulate,
)


def _ngspice_available() -> bool:
    return SpiceBackend().available()["available"]


requires_ngspice = pytest.mark.skipif(
    not _ngspice_available(),
    reason="ngspice not on PATH — install via `brew install ngspice`",
)


# --- fixtures ---------------------------------------------------------------


@pytest.fixture(scope="module")
def rc_lowpass(tmp_path_factory) -> dict:
    """Emit a textbook RC low-pass: R1 = 10k series, C1 = 100n shunt to GND.

    Theoretical cutoff: f_c = 1 / (2π · R · C) = 159.15 Hz. Step-response
    time constant τ = RC = 1 ms.
    """
    out = tmp_path_factory.mktemp("rc_lpf")
    spec = {
        "parts": [
            {"ref": "R1", "value": "10k", "footprint": "0603",
             "at_mm": [100, 50]},
            {"ref": "C1", "value": "100n", "footprint": "0603",
             "at_mm": [110, 50], "symbol": "Device:C"},
        ],
        "nets": [
            {"name": "VIN",  "nodes": [["R1", "1"]]},
            {"name": "VOUT", "nodes": [["R1", "2"], ["C1", "1"]]},
            {"name": "GND",  "nodes": [["C1", "2"]]},
        ],
    }
    # SR-1001: pinned to legacy. Under SR-987's `engine="auto"` default the
    # sch_gd emit carries no VOUT net label, so the exported netlist names
    # that node `net-_r1-pad2_` and every probe by spec net name misses
    # ("VOUT not in op data"). Bisected: 2992b6c0 green -> d6862bd0 red.
    # The underlying node-addressing gap is tracked in SR-1001 for the SR-710
    # owners; this pin restores the signal, it does not fix the gap.
    return build_project(spec, out, project_name="lpf",
                         sch_gd_levers={"wire_net_names": True})  # SR-1732: name every net (legacy labelled them; sch_gd leaves 2-node nets bare)


@pytest.fixture(scope="module")
def resistive_divider(tmp_path_factory) -> dict:
    """Two 10k resistors between VIN and GND. VOUT/VIN = 0.5 flat."""
    out = tmp_path_factory.mktemp("div")
    spec = {
        "parts": [
            {"ref": "R1", "value": "10k", "footprint": "0603",
             "at_mm": [100, 50]},
            {"ref": "R2", "value": "10k", "footprint": "0603",
             "at_mm": [100, 55]},
        ],
        "nets": [
            {"name": "VIN",  "nodes": [["R1", "1"]]},
            {"name": "VOUT", "nodes": [["R1", "2"], ["R2", "1"]]},
            {"name": "GND",  "nodes": [["R2", "2"]]},
        ],
    }
    # SR-1001: pinned to legacy — same reason as the `lpf` fixture above
    # (sch_gd drops the VOUT label, so DC/sweep probes by net name miss).
    return build_project(spec, out, project_name="div",
                         sch_gd_levers={"wire_net_names": True})  # SR-1732: name every net (legacy labelled them; sch_gd leaves 2-node nets bare)


# --- backend discovery ------------------------------------------------------


def test_backend_diagnostic_shape():
    diag = SpiceBackend().available()
    assert "available" in diag
    if diag["available"]:
        assert "executable" in diag
        assert "version" in diag
    else:
        assert "reason" in diag
        assert "install" in diag["reason"].lower()


# --- netlist preprocessing --------------------------------------------------


def test_strip_slash_net_prefixes_simple():
    netlist = (
        ".title X\n"
        "C1 /VIN GND 100n\n"
        "R1 /VIN /VOUT 10k\n"
        ".end\n"
    )
    cleaned = _strip_slash_net_prefixes(netlist)
    assert "/VIN" not in cleaned
    assert "/VOUT" not in cleaned
    assert "C1 VIN GND 100n" in cleaned
    assert "R1 VIN VOUT 10k" in cleaned
    # Directives must be preserved verbatim.
    assert ".title X" in cleaned
    assert ".end" in cleaned


def test_strip_leaves_directives_with_path_args():
    """``.include /some/path`` must not have its path chewed up."""
    netlist = ".include /some/path.lib\n.end\n"
    cleaned = _strip_slash_net_prefixes(netlist)
    assert "/some/path.lib" in cleaned


# --- source serialization ---------------------------------------------------


def test_spice_source_to_line_dc():
    s = SpiceSource(ref="V1", net_pos="VIN", net_neg="GND", dc_v=1.5)
    line = s.to_spice_line()
    assert line.startswith("V1 VIN GND ")
    assert "DC 1.5" in line


def test_spice_source_to_line_ac():
    s = SpiceSource(ref="V1", net_pos="VIN", ac_mag_v=1.0, ac_phase_deg=90)
    line = s.to_spice_line()
    assert "AC 1 90" in line


def test_spice_source_current_vs_voltage_prefix_guard():
    """``is_current`` and the ref's first letter must agree."""
    # V-prefix + is_current=True is a caller mistake.
    with pytest.raises(ValueError, match="is_current=True"):
        SpiceSource(ref="V1", net_pos="VIN", is_current=True)
    # I-prefix + is_current=False is also a caller mistake.
    with pytest.raises(ValueError, match="is_current=False"):
        SpiceSource(ref="I1", net_pos="VIN")
    # Correct pairings instantiate.
    v = SpiceSource(ref="V1", net_pos="VIN", dc_v=1.0)
    i = SpiceSource(ref="I1", net_pos="VIN", dc_v=0.001, is_current=True)
    assert v.to_spice_line().startswith("V1 ")
    assert i.to_spice_line().startswith("I1 ")


@requires_ngspice
def test_current_source_op(tmp_path):
    """An injected current source drops its ``dc_v`` (in amps) across the
    circuit — 1 mA pushed into the VIN of a 1k|1k divider lands as a 0.5V
    bump at VOUT relative to open-circuit, confirming ngspice routes our
    I* line through the current-source solver.
    """
    cir = tmp_path / "idiv.cir"
    # Two resistors from VIN to GND (1k each, divider) with no voltage source.
    # Inject 1 mA INTO VIN (net_pos=VIN, net_neg=GND means current exits VIN →
    # negative voltage). Swap net_pos/net_neg so current flows INTO VIN.
    cir.write_text(
        ".title i-source divider\n"
        "R1 VIN VOUT 1k\n"
        "R2 VOUT GND 1k\n"
        ".end\n"
    )
    res = simulate(cir, {"kind": "op"}, sources=[{
        "ref": "I1", "net_pos": "GND", "net_neg": "VIN",
        "dc_v": 0.001, "is_current": True,
    }])
    assert res["ok"], res
    # Current source pushes 1 mA through R1+R2 = 2 kΩ total → V(VIN)=2V,
    # V(VOUT)=1V (midpoint). ngspice's lowercased keys.
    data = res["data"]
    vin = data.get("vin") or data.get("VIN")
    vout = data.get("vout") or data.get("VOUT")
    assert vin is not None and abs(vin - 2.0) < 1e-6, f"VIN={vin}"
    assert vout is not None and abs(vout - 1.0) < 1e-6, f"VOUT={vout}"


def test_spice_source_to_line_pulse():
    s = SpiceSource(ref="V1", net_pos="VIN",
                    pulse=(0.0, 1.0, 0.0, 1e-9, 1e-9, 1.0, 2.0))
    line = s.to_spice_line()
    assert "PULSE(0 1 0 1e-09 1e-09 1 2)" in line


# --- analysis validation ---------------------------------------------------


def test_analysis_validator_rejects_bad_ac():
    from kicad_mcp.simulation import _validate_analysis
    with pytest.raises(ValueError, match="missing"):
        _validate_analysis(SpiceAnalysis(kind="ac", params={}))
    with pytest.raises(ValueError, match="0 < start_hz"):
        _validate_analysis(SpiceAnalysis(
            kind="ac", params={"start_hz": 0, "stop_hz": 1e6},
        ))


def test_analysis_validator_rejects_unknown_kind():
    from kicad_mcp.simulation import _validate_analysis
    # ``noise`` is now a supported kind (issue SR-97); use a genuinely unknown
    # kind to exercise the reject path.
    with pytest.raises(ValueError, match="unsupported"):
        _validate_analysis(SpiceAnalysis(kind="pss", params={}))


def test_analysis_validator_rejects_bad_noise():
    from kicad_mcp.simulation import _validate_analysis
    with pytest.raises(ValueError, match="missing"):
        _validate_analysis(SpiceAnalysis(kind="noise", params={}))
    with pytest.raises(ValueError, match="0 < start_hz"):
        _validate_analysis(SpiceAnalysis(
            kind="noise",
            params={"source_ref": "V1", "start_hz": 0, "stop_hz": 1e6},
        ))


def test_analysis_validator_rejects_bad_fourier():
    from kicad_mcp.simulation import _validate_analysis
    # fourier must be a dict carrying freq_hz + probe.
    with pytest.raises(ValueError, match="fourier missing"):
        _validate_analysis(SpiceAnalysis(
            kind="tran",
            params={"step_s": 1e-6, "stop_s": 1e-3, "fourier": {"freq_hz": 1000}},
        ))
    with pytest.raises(ValueError, match="freq_hz must be"):
        _validate_analysis(SpiceAnalysis(
            kind="tran",
            params={"step_s": 1e-6, "stop_s": 1e-3,
                    "fourier": {"freq_hz": 0, "probe": "out"}},
        ))


# --- fourier parsing (offline, issue SR-97) -----------------------------------


def test_parse_fourier_extracts_thd_and_harmonics():
    from kicad_mcp.simulation import _parse_fourier
    stdout = (
        "Doing analysis at TEMP = 27.0\n"
        "Fourier analysis for v(out):\n"
        "  No. Harmonics: 10, THD: 29.0273 %, Gridsize: 200, "
        "Interpolation Degree: 1\n"
        "Harmonic Frequency Magnitude Phase Norm. Mag Norm. Phase\n"
        "-------- --------- --------- ----- --------- -----------\n"
        " 0       0           6.4e-16     0           0           0\n"
        " 1       1000        0.814337    0.000166    1           0\n"
        " 2       2000        8.5e-15     -36.254     1.05e-14    -36.254\n"
        " 3       3000        0.214792    0.000776    0.263763    0.00061\n"
    )
    out = _parse_fourier(stdout)
    assert out is not None
    assert out["probe"] == "v(out)"
    assert out["n_harmonics"] == 10
    assert abs(out["thd_pct"] - 29.0273) < 1e-6
    assert len(out["harmonics"]) == 4
    assert out["harmonics"][1]["n"] == 1
    assert out["harmonics"][1]["freq_hz"] == 1000.0
    assert abs(out["harmonics"][1]["magnitude"] - 0.814337) < 1e-6


def test_parse_fourier_returns_none_without_block():
    from kicad_mcp.simulation import _parse_fourier
    assert _parse_fourier("no fourier output here\n") is None


# --- integration: op -------------------------------------------------------


@requires_ngspice
def test_op_voltage_divider(resistive_divider):
    """1V DC in → 0.5V at the divider midpoint."""
    res = simulate(
        resistive_divider["files"]["sch"],
        {"kind": "op"},
        sources=[{"ref": "V1", "net_pos": "VIN", "dc_v": 1.0}],
    )
    assert res["ok"], res
    # Node names in ngspice output are lowercased.
    vin = res["data"].get("vin") or res["data"].get("VIN")
    vout = res["data"].get("vout") or res["data"].get("VOUT")
    assert vin is not None and abs(vin - 1.0) < 1e-6
    assert vout is not None and abs(vout - 0.5) < 1e-6
    # Branch current: -V/2R = -1V/20kΩ = -50µA (sign is ngspice convention).
    branch = res["data"].get("v1#branch")
    assert branch is not None
    assert abs(abs(branch) - 5e-5) < 1e-9


# --- integration: ac -------------------------------------------------------


@requires_ngspice
def test_ac_rc_lowpass_cutoff(rc_lowpass):
    """AC sweep of R=10k/C=100n should show -3dB at 159.15 Hz, -20 dB/dec rolloff."""
    res = simulate(
        rc_lowpass["files"]["sch"],
        {"kind": "ac", "start_hz": 1, "stop_hz": 1e6,
         "points_per_decade": 20},
        sources=[{"ref": "V1", "net_pos": "VIN", "ac_mag_v": 1.0}],
        probes=["VOUT"],
    )
    assert res["ok"], res
    freqs = res["freq_hz"]
    mag = res["data"]["VOUT"]["magnitude_db"]
    phase = res["data"]["VOUT"]["phase_deg"]
    assert len(freqs) == len(mag) == len(phase) > 100

    # DC asymptote: VOUT ≈ VIN → 0 dB.
    assert abs(mag[0]) < 0.1, f"DC gain should be ~0 dB, got {mag[0]}"
    assert abs(phase[0]) < 1.0, f"DC phase should be ~0°, got {phase[0]}"

    # -3 dB cutoff at f_c = 1/(2πRC). Find the closest frequency and check.
    target = -3.0103
    idx = min(range(len(mag)), key=lambda i: abs(mag[i] - target))
    f_c_theory = 1.0 / (2 * math.pi * 10e3 * 100e-9)
    rel_err = abs(freqs[idx] - f_c_theory) / f_c_theory
    assert rel_err < 0.05, (
        f"-3dB point {freqs[idx]:.2f} Hz differs from theory {f_c_theory:.2f} Hz "
        f"by {rel_err:.1%}"
    )
    # Phase at cutoff should be close to -45°.
    assert abs(phase[idx] + 45.0) < 2.0, (
        f"phase @ cutoff should be -45°, got {phase[idx]}°"
    )

    # High-frequency asymptote: -20 dB/decade. At 1 MHz (above cutoff by
    # ~3.8 decades), expect roughly -76 dB.
    expected_hf = -20 * math.log10(freqs[-1] / f_c_theory)
    assert abs(mag[-1] - expected_hf) < 2.0, (
        f"HF rolloff should be ~{expected_hf:.1f} dB, got {mag[-1]}"
    )


# --- integration: noise (issue SR-97) ----------------------------------------


@requires_ngspice
def test_noise_resistor_thermal_floor(tmp_path):
    """A single resistor's input-referred noise is its Johnson floor.

    R1 = 1k from ``in`` to ``out`` with a huge resistor defining the DC path
    to ground: the transfer ``v(out)/v(in) ≈ 1`` is flat, so the input-
    referred spectral density is the resistor's thermal floor sqrt(4kTR)
    (V/√Hz) and the integrated total is sqrt(4kTR·BW) (V RMS). This is the
    textbook ground truth for the noise analysis.
    """
    cir = tmp_path / "noise.cir"
    r = 1e3
    f0, f1 = 1.0, 1e6
    cir.write_text(
        ".title thermal noise floor\n"
        "Vin in 0 DC 0 AC 1\n"
        f"R1 in out {r:g}\n"
        "Rbig out 0 1e12\n"
        ".end\n"
    )
    res = simulate(
        cir,
        {"kind": "noise", "source_ref": "Vin",
         "start_hz": f0, "stop_hz": f1, "points_per_decade": 10},
        probes=["out"],
    )
    assert res["ok"], res

    # ngspice runs at TNOM = 27 °C = 300.15 K by default.
    k_b = 1.380649e-23
    temp_k = 300.15
    bw = f1 - f0
    expected_total = math.sqrt(4 * k_b * temp_k * r * bw)
    inoise_total = res["inoise_total"]
    assert inoise_total is not None
    rel_err = abs(inoise_total - expected_total) / expected_total
    assert rel_err < 0.05, (
        f"inoise_total {inoise_total:.4e} V vs thermal floor "
        f"{expected_total:.4e} V (BW={bw:g} Hz), rel err {rel_err:.1%}"
    )
    # For a flat transfer, input- and output-referred totals coincide.
    assert abs(res["onoise_total"] - inoise_total) / inoise_total < 1e-3

    # Spectral density is flat at sqrt(4kTR) V/√Hz across the band.
    freqs = res["freq_hz"]
    spec = res["data"]["inoise_spectrum"]
    assert len(freqs) == len(spec) > 50
    expected_density = math.sqrt(4 * k_b * temp_k * r)
    assert abs(spec[0] - expected_density) / expected_density < 0.02, (
        f"inoise density {spec[0]:.4e} vs sqrt(4kTR)={expected_density:.4e}"
    )
    # Flatness: last sample matches the first within 1 %.
    assert abs(spec[-1] - spec[0]) / spec[0] < 0.01


@requires_ngspice
def test_noise_scales_with_resistance(tmp_path):
    """Johnson noise power ∝ R: 4× the resistance → 2× the RMS noise."""
    def _floor(r_ohm: float) -> float:
        cir = tmp_path / f"noise_{int(r_ohm)}.cir"
        cir.write_text(
            ".title noise scaling\n"
            "Vin in 0 DC 0 AC 1\n"
            f"R1 in out {r_ohm:g}\n"
            "Rbig out 0 1e12\n"
            ".end\n"
        )
        res = simulate(
            cir,
            {"kind": "noise", "source_ref": "Vin",
             "start_hz": 1.0, "stop_hz": 1e6},
            probes=["out"],
        )
        assert res["ok"], res
        return res["inoise_total"]

    lo = _floor(1e3)
    hi = _floor(4e3)
    # sqrt(4R/R) = 2.
    assert abs(hi / lo - 2.0) < 0.05, f"ratio {hi / lo:.3f}, expected ~2"


# --- integration: tran -----------------------------------------------------


@requires_ngspice
def test_tran_rc_step_response(rc_lowpass):
    """1V step → VOUT(τ=RC=1ms) = 63.2% of step (1 - 1/e)."""
    res = simulate(
        rc_lowpass["files"]["sch"],
        {"kind": "tran", "step_s": 10e-6, "stop_s": 5e-3},
        sources=[{
            "ref": "V1", "net_pos": "VIN",
            # PULSE(v1, v2, td, tr, tf, pw, per) — step at t=0.
            "pulse": (0.0, 1.0, 0.0, 1e-9, 1e-9, 1.0, 2.0),
        }],
        probes=["VIN", "VOUT"],
    )
    assert res["ok"], res
    times = res["time_s"]
    vout = res["data"]["VOUT"]
    vin = res["data"]["VIN"]

    # Grab sample at t ≈ 1 ms (one time constant).
    idx_tau = min(range(len(times)), key=lambda i: abs(times[i] - 1e-3))
    # Theoretical: 1 - e^(-1) ≈ 0.6321.
    assert abs(vout[idx_tau] - 0.6321) < 0.01, (
        f"VOUT at τ should be ~0.632 V, got {vout[idx_tau]}"
    )
    # At 5τ, VOUT should be ~99.3% of step.
    idx_end = len(times) - 1
    assert vout[idx_end] > 0.99, (
        f"VOUT at 5τ should be >0.99 V, got {vout[idx_end]}"
    )
    # VIN should settle quickly after the pulse edge (the pulse rise time is
    # 1 ns; sample at any t >= ~10 µs should show VIN=1V).
    idx_settled = min(range(len(times)), key=lambda i: abs(times[i] - 1e-4))
    assert abs(vin[idx_settled] - 1.0) < 1e-3, (
        f"VIN should settle to 1 V, got {vin[idx_settled]}"
    )


# --- integration: THD via tran fourier (issue SR-97) -------------------------


def _diode_clipper_cir(tmp_path) -> Path:
    """Anti-parallel diode clipper: nonlinear above ~0.6 V → generates
    harmonics. The ``Dgen`` model comes from ``models=["diode"]``."""
    cir = tmp_path / "clipper.cir"
    cir.write_text(
        ".title diode clipper\n"
        "R1 in out 1k\n"
        "D1 out 0 Dgen\n"
        "D2 0 out Dgen\n"
        ".end\n"
    )
    return cir


def _thd_at_amplitude(tmp_path, cir: Path, amp: float, models=("diode",)) -> dict:
    return simulate(
        cir,
        {"kind": "tran", "step_s": 5e-6, "stop_s": 5e-3,
         "fourier": {"freq_hz": 1000, "probe": "out"}},
        sources=[{"ref": "Vin", "net_pos": "in",
                  "sin": (0.0, amp, 1000.0, 0.0, 0.0)}],
        probes=["out"],
        models=list(models),
    )


@requires_ngspice
def test_thd_diode_clipper_rises_with_amplitude(tmp_path):
    """THD of a diode clipper is > 0 and grows as the drive approaches and
    exceeds the diode conduction threshold."""
    cir = _diode_clipper_cir(tmp_path)

    res_lo = _thd_at_amplitude(tmp_path, cir, 0.3)
    res_hi = _thd_at_amplitude(tmp_path, cir, 2.0)
    assert res_lo["ok"], res_lo
    assert res_hi["ok"], res_hi

    four_lo = res_lo["fourier"]
    four_hi = res_hi["fourier"]
    assert four_lo is not None and four_hi is not None
    # Fourier block carries the fundamental + harmonics.
    assert four_lo["harmonics"][1]["freq_hz"] == 1000.0
    assert four_hi["n_harmonics"] >= 5

    thd_lo = four_lo["thd_pct"]
    thd_hi = four_hi["thd_pct"]
    assert thd_lo > 0.0, f"THD should be > 0, got {thd_lo}"
    assert thd_hi > 0.0
    # Hard clipping at 2 V is far more distorted than the near-linear 0.3 V.
    assert thd_hi > thd_lo, f"THD didn't rise: {thd_lo} -> {thd_hi}"
    assert thd_hi > 1.0, f"clipped THD should be large, got {thd_hi}%"


@requires_ngspice
def test_thd_linear_rc_is_negligible(tmp_path):
    """A linear RC has no harmonic distortion → THD ≈ 0."""
    cir = tmp_path / "linear_rc.cir"
    cir.write_text(
        ".title linear rc\n"
        "R1 in out 1k\n"
        "C1 out 0 100n\n"
        ".end\n"
    )
    res = simulate(
        cir,
        {"kind": "tran", "step_s": 5e-6, "stop_s": 5e-3,
         "fourier": {"freq_hz": 1000, "probe": "out"}},
        sources=[{"ref": "Vin", "net_pos": "in",
                  "sin": (0.0, 1.0, 1000.0, 0.0, 0.0)}],
        probes=["out"],
    )
    assert res["ok"], res
    thd = res["fourier"]["thd_pct"]
    assert thd < 0.01, f"linear RC THD should be ~0, got {thd}%"


# --- integration: dc sweep -------------------------------------------------


@requires_ngspice
def test_dc_sweep_voltage_divider(resistive_divider):
    """Sweep V1 from 0→5V; VOUT must track VIN/2 linearly."""
    res = simulate(
        resistive_divider["files"]["sch"],
        {"kind": "dc", "source_ref": "V1",
         "start_v": 0, "stop_v": 5.0, "step_v": 0.5},
        sources=[{"ref": "V1", "net_pos": "VIN", "dc_v": 0.0}],
        probes=["VOUT"],
    )
    assert res["ok"], res
    sweep = res["sweep_v"]
    vout = res["data"]["VOUT"]
    assert len(sweep) == len(vout) == 11  # 0..5 step 0.5
    for v_in, v_out in zip(sweep, vout):
        assert abs(v_out - v_in / 2) < 1e-9, (
            f"VOUT({v_in}) = {v_out}, expected {v_in/2}"
        )


# --- error surfacing -------------------------------------------------------


@requires_ngspice
def test_errors_surface_in_result(tmp_path):
    """A syntax error in the netlist should return ok=False with log."""
    cir = tmp_path / "broken.cir"
    cir.write_text(
        ".title broken\n"
        "R1 VIN VOUT not_a_number\n"  # invalid value triggers ngspice error
        ".end\n"
    )
    res = simulate(
        cir,
        {"kind": "op"},
        sources=[{"ref": "V1", "net_pos": "VIN", "dc_v": 1.0}],
    )
    assert res["ok"] is False
    # Log artifact should exist even on failure so the agent can inspect.
    from pathlib import Path as P
    assert P(res["artifacts"]["log"]).is_file()


# --- parameter sweeps (phase 7a close-out) ---------------------------------


def test_rewrite_component_value_replaces_fourth_field():
    from kicad_mcp.simulation import _rewrite_component_value
    netlist = (
        ".title X\n"
        "R1 VIN VOUT 10k\n"
        "C1 VOUT GND 100n\n"
        ".end\n"
    )
    out = _rewrite_component_value(netlist, "R1", "22k")
    assert "R1 VIN VOUT 22k" in out
    # Other component lines untouched.
    assert "C1 VOUT GND 100n" in out
    # Directives preserved.
    assert ".title X" in out and ".end" in out


def test_rewrite_component_value_preserves_trailing_fields():
    """Source lines with PULSE/SIN params must not lose their params
    when we only rewrite the value."""
    from kicad_mcp.simulation import _rewrite_component_value
    netlist = "* t\nV1 VIN GND DC 1.0 AC 1.0 0\n"
    # Replacing the 4th field (DC marker) is pathological but shouldn't mangle
    # the trailing AC part — test that the trailing fields pass through.
    out = _rewrite_component_value(netlist, "V1", "DC")
    assert "AC 1.0 0" in out


def test_rewrite_component_value_case_insensitive():
    from kicad_mcp.simulation import _rewrite_component_value
    out = _rewrite_component_value("* t\nr1 n1 n2 10k\n", "R1", "22k")
    assert "r1 n1 n2 22k" in out  # original casing preserved


def test_rewrite_component_value_raises_on_missing():
    from kicad_mcp.simulation import _rewrite_component_value
    with pytest.raises(ValueError, match="R99"):
        _rewrite_component_value("* t\nR1 n1 n2 10k\n", "R99", "1k")


@requires_ngspice
def test_sweep_component_value_rc_cutoff(rc_lowpass):
    """Sweep R1 across decades on the RC LPF; -3dB cutoff must track
    1 / (2π·R·C). C = 100 nF, so R=1k → 1.59 kHz, 10k → 159 Hz, 100k → 15.9 Hz."""
    from kicad_mcp.simulation import sweep_parameter
    res = sweep_parameter(
        rc_lowpass["files"]["sch"],
        analysis={"kind": "ac", "start_hz": 1.0, "stop_hz": 1e5,
                  "points_per_decade": 20, "sweep": "dec"},
        parameter={"kind": "component", "ref": "R1",
                   "values": ["1k", "10k", "100k"]},
        sources=[{"ref": "V1", "net_pos": "VIN", "ac_mag_v": 1.0}],
        probes=["VOUT"],
    )
    assert res["ok"], res["failures"]
    assert len(res["points"]) == 3
    for point, r_val in zip(res["points"], [1e3, 1e4, 1e5]):
        ac = point["result"]
        freqs = ac["freq_hz"]
        mags = ac["data"]["VOUT"]["magnitude_db"]
        # Find the frequency where |H| crosses -3 dB.
        cutoff = next(
            (f for f, m in zip(freqs, mags) if m <= -3.0),
            None,
        )
        assert cutoff is not None, f"no -3 dB crossover found for R={r_val}"
        expected = 1.0 / (2 * math.pi * r_val * 100e-9)
        assert abs(cutoff - expected) / expected < 0.15, (
            f"R={r_val}: cutoff={cutoff:.2f} Hz, expected ~{expected:.2f} Hz"
        )


@requires_ngspice
def test_sweep_source_magnitude_dc_divider(resistive_divider):
    """Sweep V1's dc_v across three values; VOUT on the 10k/10k divider must
    be VIN/2 every time."""
    from kicad_mcp.simulation import sweep_parameter
    res = sweep_parameter(
        resistive_divider["files"]["sch"],
        analysis={"kind": "op"},
        parameter={"kind": "source", "ref": "V1", "field": "dc_v",
                   "values": [0.5, 1.0, 2.5]},
        sources=[{"ref": "V1", "net_pos": "VIN", "dc_v": 0.0}],
    )
    assert res["ok"], res["failures"]
    assert len(res["points"]) == 3
    for point, v_in in zip(res["points"], [0.5, 1.0, 2.5]):
        data = point["result"]["data"]
        # VOUT node appears as "vout" (lower) or "VOUT" depending on kicad; just match substring.
        vout_key = next(
            (k for k in data if k.upper() == "VOUT"), None,
        )
        assert vout_key is not None, f"VOUT not in op data: {list(data.keys())}"
        assert abs(data[vout_key] - v_in / 2) < 1e-6


def test_sweep_rejects_bad_parameter_shape():
    from kicad_mcp.simulation import sweep_parameter
    with pytest.raises(ValueError, match="kind"):
        sweep_parameter(
            "/tmp/nonexistent.cir",
            analysis={"kind": "op"},
            parameter={"kind": "invalid", "values": [1]},
        )
    with pytest.raises(ValueError, match="values"):
        sweep_parameter(
            "/tmp/nonexistent.cir",
            analysis={"kind": "op"},
            parameter={"kind": "component", "ref": "R1", "values": []},
        )


def test_sweep_rejects_missing_source_ref(tmp_path):
    from kicad_mcp.simulation import sweep_parameter
    cir = tmp_path / "tiny.cir"
    cir.write_text("R1 n1 n2 10k\n.end\n")
    with pytest.raises(ValueError, match="V99"):
        sweep_parameter(
            cir,
            analysis={"kind": "op"},
            parameter={"kind": "source", "ref": "V99", "field": "dc_v",
                       "values": [1.0]},
            sources=[{"ref": "V1", "net_pos": "n1", "dc_v": 0.0}],
        )


# --- model plumbing (phase 7a-models) ---------------------------------------


def _kicad_spice_available() -> bool:
    from kicad_mcp.simulation import find_kicad_spice_library
    return find_kicad_spice_library() is not None


requires_kicad_sp = pytest.mark.skipif(
    not _kicad_spice_available(),
    reason="KiCad's bundled Simulation_SPICE.sp not found",
)


def test_resolve_models_diode_card():
    from kicad_mcp.simulation import resolve_models
    out = resolve_models(["diode"])
    assert len(out) == 1
    assert out[0].startswith(".model Dgen D(")


def test_resolve_models_unknown_raises():
    from kicad_mcp.simulation import resolve_models
    with pytest.raises(ValueError, match="unknown SPICE model"):
        resolve_models(["flux_capacitor"])


def test_resolve_models_dedups_card():
    from kicad_mcp.simulation import resolve_models
    # Same card requested twice → emitted once.
    assert resolve_models(["diode", "diode"]) == resolve_models(["diode"])


@requires_kicad_sp
def test_resolve_models_opamp_emits_single_include():
    from kicad_mcp.simulation import resolve_models
    out = resolve_models(["opamp", "opamp_dual"])
    includes = [ln for ln in out if ln.startswith(".include")]
    assert len(includes) == 1, "KiCad .sp should be included exactly once"
    assert includes[0].endswith("Simulation_SPICE.sp")


def _opamp_inverter_cir(tmp_path, vin_dc: float = 0.0) -> Path:
    """Inverting amp: gain = -Rf/Rin = -100k/10k = -10. ±15 V rails.

    The op-amp instantiates the bundled ``kicad_builtin_opamp`` subckt; the
    ``.include`` is spliced by ``models=["opamp"]``, not written here.
    """
    cir = tmp_path / "opamp_inv.cir"
    cir.write_text(
        ".title opamp inverter\n"
        "Vcc VCC 0 DC 15\n"
        "Vee VEE 0 DC -15\n"
        f"Vin VIN 0 DC {vin_dc:g} AC 1\n"
        "Rin VIN NINV 10k\n"
        "Rf OUT NINV 100k\n"
        "XU1 0 NINV VCC VEE OUT kicad_builtin_opamp\n"
        ".end\n"
    )
    return cir


@requires_ngspice
@requires_kicad_sp
def test_opamp_inverter_ac_gain(tmp_path):
    """AC magnitude of the inverting amp is +20 dB (×10) in the flat band."""
    cir = _opamp_inverter_cir(tmp_path)
    res = simulate(
        cir,
        {"kind": "ac", "start_hz": 1, "stop_hz": 100, "points_per_decade": 5},
        models=["opamp"],
        probes=["OUT"],
    )
    assert res["ok"], res
    mag = res["data"]["OUT"]["magnitude_db"]
    # 20·log10(10) = 20 dB. Below the model's 20 Hz pole the gain is flat.
    assert abs(mag[0] - 20.0) < 0.1, f"expected ~20 dB, got {mag[0]}"


@requires_ngspice
@requires_kicad_sp
def test_opamp_inverter_dc_gain(tmp_path):
    """DC out tracks -10·Vin (plus the model's small input-offset term)."""
    cir = _opamp_inverter_cir(tmp_path, vin_dc=0.1)
    res = simulate(cir, {"kind": "op"}, models=["opamp"])
    assert res["ok"], res
    vout = res["data"].get("out")
    assert vout is not None
    # Ideal -1.0 V; the subckt's 10 mV offset × noise-gain 11 ≈ -0.11 V more.
    assert -1.2 < vout < -1.0, f"expected ~-1.1 V, got {vout}"


@requires_ngspice
def test_diode_forward_drop_via_model(tmp_path):
    """A forward-biased generic diode drops ~0.6 V at sub-mA current."""
    cir = tmp_path / "diode.cir"
    cir.write_text(
        ".title diode\n"
        "V1 A 0 DC 1\n"
        "R1 A K 1k\n"
        "D1 K 0 Dgen\n"
        ".end\n"
    )
    res = simulate(cir, {"kind": "op"}, models=["diode"])
    assert res["ok"], res
    vk = res["data"].get("k")
    assert vk is not None
    assert 0.5 < vk < 0.75, f"diode forward drop out of range: {vk}"


@requires_ngspice
def test_directives_raw_escape_hatch(tmp_path):
    """A custom .model passed via `directives` simulates the same circuit."""
    cir = tmp_path / "diode2.cir"
    cir.write_text(
        ".title diode\n"
        "V1 A 0 DC 1\n"
        "R1 A K 1k\n"
        "D1 K 0 MyDiode\n"
        ".end\n"
    )
    res = simulate(
        cir, {"kind": "op"},
        directives=[".model MyDiode D(IS=1e-14 N=1.0 RS=0.1)"],
    )
    assert res["ok"], res
    assert res["data"].get("k") is not None


# --- spec→sim bridge (phase 7a-models, slice 2) -----------------------------


@requires_ngspice
@requires_kicad_sp
def test_spec_opamp_inverter_end_to_end(tmp_path):
    """PartSpec.spice → build_project → simulate recovers gain ×10 (+20 dB).

    Proves the SPICE model gets set up end-to-end: the op-amp stand-in
    (Conn_01x08) carries a `spice` annotation, build_project emits the Sim.*
    instance properties, kicad-cli's netlist export turns that into an
    `XU1 … kicad_builtin_opamp` device line + `.include`, and ngspice runs it.
    """
    spec = {
        "parts": [
            {"ref": "U1", "value": "LM358",
             "symbol": "Connector_Generic:Conn_01x08", "footprint": "SOIC-8",
             "at_mm": [110, 90],
             "spice": {
                 "device": "SUBCKT",
                 "name": "kicad_builtin_opamp",
                 "library": "kicad_builtin",
                 "pins": "3=in+ 2=in- 8=vcc 4=vee 1=out",
             }},
            {"ref": "Rin", "value": "10k", "footprint": "0402",
             "symbol": "Device:R", "at_mm": [95, 87]},
            {"ref": "Rf", "value": "100k", "footprint": "0402",
             "symbol": "Device:R", "at_mm": [110, 78]},
        ],
        "nets": [
            {"name": "VIN",  "nodes": [["Rin", "1"]]},
            {"name": "NINV", "nodes": [["Rin", "2"], ["U1", "2"], ["Rf", "1"]]},
            {"name": "OUT",  "nodes": [["U1", "1"], ["Rf", "2"]]},
            {"name": "VCC",  "nodes": [["U1", "8"]]},
            {"name": "VEE",  "nodes": [["U1", "4"]]},
            {"name": "GND",  "nodes": [["U1", "3"]]},  # +IN grounded
        ],
    }
    # SR-1001: pinned to legacy — this test simulates the emitted opamp and
    # probes OUT by net name, which sch_gd's label-free emit cannot address.
    built = build_project(spec, tmp_path, project_name="opamp_inv",
                          sch_gd_levers={"wire_net_names": True})  # SR-1732: name every net (legacy labelled them; sch_gd leaves 2-node nets bare)
    sch = built["files"]["sch"]

    # Confirm the emitter wrote the model into the schematic.
    sch_text = Path(sch).read_text()
    assert '(property "Sim.Name" "kicad_builtin_opamp"' in sch_text
    assert '(property "Sim.Pins" "3=in+ 2=in- 8=vcc 4=vee 1=out"' in sch_text

    res = simulate(
        sch,
        {"kind": "ac", "start_hz": 1, "stop_hz": 100, "points_per_decade": 5},
        sources=[
            {"ref": "Vin", "net_pos": "VIN", "ac_mag_v": 1.0},
            {"ref": "Vcc", "net_pos": "VCC", "dc_v": 15.0},
            {"ref": "Vee", "net_pos": "VEE", "dc_v": -15.0},
        ],
        probes=["OUT"],
    )
    assert res["ok"], res
    mag = res["data"]["OUT"]["magnitude_db"]
    # -Rf/Rin = -10 → |gain| = 20·log10(10) = 20 dB in the flat band.
    assert abs(mag[0] - 20.0) < 0.2, f"expected ~20 dB, got {mag[0]}"


def test_spec_spice_passthrough_emits_sim_props(tmp_path):
    """Offline (no ngspice): build_project emits all Sim.* props from spec."""
    spec = {
        "parts": [
            {"ref": "D1", "value": "1N4148", "footprint": "0402",
             "symbol": "Device:R",
             "spice": {"device": "SUBCKT", "type": "D", "name": "Dgen",
                       "library": "/abs/path/diodes.lib", "params": "X=1"}},
        ],
        "nets": [{"name": "A", "nodes": [["D1", "1"]]},
                 {"name": "GND", "nodes": [["D1", "2"]]}],
    }
    built = build_project(spec, tmp_path, project_name="diode")
    txt = Path(built["files"]["sch"]).read_text()
    for needle in ('(property "Sim.Device" "SUBCKT"',
                   '(property "Sim.Type" "D"',
                   '(property "Sim.Name" "Dgen"',
                   '(property "Sim.Library" "/abs/path/diodes.lib"',
                   '(property "Sim.Params" "X=1"'):
        assert needle in txt, needle


def test_parse_spec_rejects_non_dict_spice():
    from kicad_mcp.authoring.pcb_writer import parse_spec
    with pytest.raises(ValueError, match="spice must be dict"):
        parse_spec({
            "parts": [{"ref": "U1", "value": "x", "footprint": "0402",
                       "spice": "not-a-dict"}],
            "nets": [],
        })
