"""#82 (SR-3398) — the lumped L match graded with typical 0402 parts, beside ideal.

The numbers are SR-3394's (``design/openems_real_part_match_2026-12-08.md``),
reproduced on the two round-9 boards whose gate Z(f) sidecar was recorded
(SR-2951): ``fixtures/openems_82/r9_*.json`` holds that sidecar, the gate's
recorded matched verdict, and the tuner's retained sweep the match was picked
on. The study's ``cc_hp`` model is ``typical_0402``'s parts without the pads,
so each part of the model is checked against its own column: r9 wifi5 gate
−13.51 dB ideal, −11.99 dB with cc_hp parts, −9.71 dB with the 0.04 pF pad.
No openEMS solve runs.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from silkrein.em.openems.antenna_gate import (
    _pad_stack,
    _real_part_warning,
    antenna_verdict,
)
from silkrein.em.openems.chip_matching import cascade_input_impedance
from silkrein.em.openems.ifa_lumped_match import (
    ROBUST_Z_OHM,
    gate_match_view,
    grade_network_on_sweep,
    lumped_match_block,
)
from silkrein.em.openems.ifa_real_part import (
    PARTS_MODELS,
    cascade_real,
    check_parts_model,
    equivalent_z_error,
    parasitics_for_stack,
    part_srf_hz,
)

FIX = Path(__file__).parent / "fixtures" / "openems_82"
REFERENCE_STACK = (4.4, 1.0)            # the eval boards: 1.0 mm FR4, GND on B.Cu


def _board(name: str) -> dict:
    return json.loads((FIX / f"r9_{name}.json").read_text())


def _gate_sweep(b: dict):
    g = b["gate_sweep"]
    return np.asarray(g["freq_hz"]), np.asarray(g["re"]) + 1j * np.asarray(g["im"])


def _gate(b: dict, zin) -> dict:
    f, _ = _gate_sweep(b)
    v = antenna_verdict(f, zin.real, zin.imag, f0_hz=b["f0_hz"], band_hz=b["band_hz"],
                        z_ref_ohm=50.0, s11_max_db=b["thresholds"]["s11_max_db"],
                        resonance_tol_pct=b["thresholds"]["resonance_tol_pct"])
    return {"passed": v["passed"], "covered_frac": v["coverage"]["covered_frac"],
            "worst_db": v["coverage"]["worst_db"]}


def _view(b: dict, parts_model: str):
    f, z = _gate_sweep(b)
    zf = {"freq_hz": f, "re": z.real, "im": z.imag}
    bare = antenna_verdict(f, z.real, z.imag, f0_hz=b["f0_hz"], band_hz=b["band_hz"],
                           z_ref_ohm=50.0, s11_max_db=b["thresholds"]["s11_max_db"],
                           resonance_tol_pct=b["thresholds"]["resonance_tol_pct"])
    return gate_match_view(None, "AE1", b["elements"], zf, f0_hz=b["f0_hz"],
                           band_hz=b["band_hz"], z0=50.0,
                           s11_max_db=b["thresholds"]["s11_max_db"],
                           resonance_tol_pct=b["thresholds"]["resonance_tol_pct"],
                           bare_verdict=bare, parts_model=parts_model,
                           stack=REFERENCE_STACK)


# ---------------------------------------------------------------- the model
def test_ideal_without_parasitics_is_the_shipped_cascade():
    b = _board("wifi5")
    f, z = _gate_sweep(b)
    assert np.allclose(cascade_real(f, z, b["elements"], model="ideal"),
                       cascade_input_impedance(f, z, b["elements"]), rtol=0, atol=1e-9)


def test_reference_stack_parasitics_are_the_study_s():
    p = parasitics_for_stack(1.0, 4.4)
    assert p["pad_pf"] == pytest.approx(0.04, abs=5e-4)
    assert p["via_nh"] == pytest.approx(0.72, abs=0.01)     # the study's "about 0.7 nH"
    # thinner dielectric → more pad C, less via L
    thin = parasitics_for_stack(0.2, 4.4)
    assert thin["pad_pf"] > 4 * p["pad_pf"] and thin["via_nh"] < p["via_nh"]


@pytest.mark.parametrize(("l_nh", "srf_ghz"), [(22.0, 5.73), (6.2, 9.32)])
def test_inductor_srf_matches_the_study_card(l_nh, srf_ghz):
    """SR-3394's part card (cc_hp column): the SRF trigger reads this."""
    srf = part_srf_hz({"kind": "L", "value_si": l_nh * 1e-9})
    assert srf / 1e9 == pytest.approx(srf_ghz, abs=0.05)


def test_capacitor_srf_is_its_esl_resonance():
    srf = part_srf_hz({"kind": "C", "value_si": 10e-12})
    assert srf / 1e9 == pytest.approx(1 / (2 * np.pi * np.sqrt(0.32e-9 * 10e-12)) / 1e9,
                                      abs=0.02)
    assert part_srf_hz({"kind": "C", "value_si": 1e-12}, "ideal") is None


def test_unknown_parts_model_is_refused():
    assert PARTS_MODELS == ("ideal", "typical_0402")
    with pytest.raises(ValueError, match="parts_model"):
        check_parts_model("s2p")


# ---------------------------------------------------------------- the gate
def test_r9_wifi5_gate_reproduces_the_study():
    b = _board("wifi5")
    f, z = _gate_sweep(b)
    els = b["elements"]
    ideal = _gate(b, cascade_real(f, z, els, model="ideal"))
    assert ideal == b["recorded_gate"] == {"passed": True, "covered_frac": 1.0,
                                           "worst_db": -13.51}
    parts = _gate(b, cascade_real(f, z, els))                    # study's cc_hp
    assert parts["passed"] and parts["worst_db"] == -11.99
    pad = _gate(b, cascade_real(f, z, els, model="ideal", pad_pf=0.04))
    assert not pad["passed"] and pad["worst_db"] == -9.71
    assert pad["covered_frac"] == pytest.approx(0.971, abs=1e-3)   # study 97.1 %


def test_r9_lte_mid_gate_reproduces_the_study():
    b = _board("lte_mid")
    f, z = _gate_sweep(b)
    els = b["elements"]
    ideal = _gate(b, cascade_real(f, z, els, model="ideal"))
    assert ideal == b["recorded_gate"]
    assert not ideal["passed"] and ideal["worst_db"] == -5.63
    parts = _gate(b, cascade_real(f, z, els))
    assert not parts["passed"] and parts["worst_db"] == -5.92
    assert parts["covered_frac"] == pytest.approx(0.993, abs=1e-3)
    pad = _gate(b, cascade_real(f, z, els, model="ideal", pad_pf=0.04))
    assert pad["passed"] and pad["worst_db"] == -6.00


def test_gate_view_wifi5_typical_is_report_only_and_sensitive():
    v = _view(_board("wifi5"), "typical_0402")
    assert v["verdict"]["passed"] is True                   # the verdict stays ideal
    rp = v["block"]["real_part"]
    assert rp["ideal"]["passed"] is True and rp["typical"]["passed"] is False
    assert rp["typical"]["worst_db"] < -7.0 and rp["typical"]["worst_db"] > -8.5
    assert rp["sensitive"]
    assert any("verdict flips" in t for t in rp["triggers"])
    assert rp["z_error_ohm"] > ROBUST_Z_OHM and any("ΔZ" in t for t in rp["triggers"])
    assert rp["parasitics"]["pad_pf"] == pytest.approx(0.04, abs=5e-4)
    assert 0 < rp["loss_db_at_f0"] < 0.5
    w = _real_part_warning(v)
    assert len(w) == 1 and w[0].startswith("REAL-PART SENSITIVE")


def test_gate_view_lte_mid_flips_refused_to_pass():
    rp = _view(_board("lte_mid"), "typical_0402")["block"]["real_part"]
    assert rp["ideal"]["passed"] is False and rp["typical"]["passed"] is True
    assert rp["sensitive"]


def test_gate_view_ideal_default_adds_nothing():
    v = _view(_board("wifi5"), "ideal")
    assert v["block"]["parts_model"] == "ideal" and "real_part" not in v["block"]
    assert _real_part_warning(None) == []


def test_pad_stack_reads_the_board_only_when_asked():
    pcb = Path(__file__).parent / "fixtures" / "openems_2442" / "ble_ifa.kicad_pcb"
    assert _pad_stack(pcb, "F.Cu", "ideal") is None
    eps_r, h = _pad_stack(pcb, "F.Cu", "typical_0402")
    assert eps_r > 1 and h > 0


# ---------------------------------------------------------------- the tuner
def _resonance(b: dict) -> dict:
    return {"band_trace": b["tuner_band_trace"]}


def _tuner_sweep(b: dict):
    t = b["tuner_band_trace"]
    return np.asarray(t["f_hz"]), np.asarray(t["re_z_ohm"]) + 1j * np.asarray(t["im_z_ohm"])


def test_tuner_cc_hp_column_and_z_error():
    """SR-3394 §2 / §3, r9 wifi5 through cc_hp on the tuner's sweep: 100 % /
    −10.99 dB, worth 31.03 Ω of antenna-plane error."""
    b = _board("wifi5")
    f, z = _tuner_sweep(b)
    els = b["recorded_tuner"]["elements"]
    zin = cascade_real(f, z, els)
    g = grade_network_on_sweep(f, zin, [], f0_hz=b["f0_hz"], band_hz=b["band_hz"],
                               bar_db=-10.0)
    assert g["covered_frac"] == 1.0 and g["worst_db"] == -10.99
    k0 = int(np.argmin(np.abs(f - b["f0_hz"])))
    assert equivalent_z_error(f[k0], z[k0], zin[k0], els) == pytest.approx(31.03, abs=0.01)


def test_lumped_match_block_typical_sits_beside_the_ideal_pick():
    b = _board("wifi5")
    kw = {"f0_hz": b["f0_hz"], "band_hz": b["band_hz"], "bar_db": -10.0}
    ideal = lumped_match_block(_resonance(b), **kw)
    typ = lumped_match_block(_resonance(b), parts_model="typical_0402",
                             stack=REFERENCE_STACK, **kw)
    assert "real_part" not in ideal
    assert [e["label"] for e in ideal["elements"]] == ["0.51pF", "3nH"]
    assert ideal["matched"]["worst_db"] == b["recorded_tuner"]["matched"]["worst_db"]
    # #150: with real parts the pick itself moves (test_openems_150_*); what ideal
    # parts would have picked stays in the block, with the two grades #82 reported.
    was = typ["real_part"]["ideal_pick"]
    assert was["elements"] == ["0.51pF", "3nH"]
    assert was["ideal"]["worst_db"] == ideal["matched"]["worst_db"]
    assert was["ideal"]["passed"] is True and was["typical"]["passed"] is False
    assert "REAL-PART SENSITIVE" not in ideal["detail"]


def test_lumped_match_block_lte_mid_typical_holds():
    """Below 2.5 GHz the study's margins absorb the parts: the r9 lte_mid pick
    still covers the band on the tuner's sweep with the full typical model."""
    b = _board("lte_mid")
    kw = {"f0_hz": b["f0_hz"], "band_hz": b["band_hz"], "bar_db": -6.0}
    typ = lumped_match_block(_resonance(b), parts_model="typical_0402",
                             stack=REFERENCE_STACK, **kw)
    rp = typ["real_part"]
    assert rp["ideal_pick"]["elements"] == ["1.6nH", "1pF"]
    assert rp["ideal_pick"]["typical"]["passed"] is True
    assert rp["ideal"]["passed"] is True and rp["typical"]["passed"] is True
    assert not any("verdict flips" in t for t in rp["triggers"])
    assert not any("SRF" in t for t in rp["triggers"])


def test_an_unknown_parts_model_is_refused_before_any_solve(monkeypatch):
    """The library entry points check the name before a solve is spent: the
    gate as it builds its report (a ``rules_only`` call is enough to show it),
    ``tune_ifa`` on its first line (the solver here would raise if reached)."""
    import silkrein.em.openems.ifa_tune as tune_mod
    from silkrein.em.openems.antenna_gate import antenna_gate
    pcb = Path(__file__).parent / "fixtures" / "openems_2442" / "ble_ifa.kicad_pcb"
    assert antenna_gate(pcb, antenna_ref="AE1", f0_hz=2.44e9,
                        rules_only=True)["parts_model"] == "ideal"
    with pytest.raises(ValueError, match="parts_model"):
        antenna_gate(pcb, antenna_ref="AE1", f0_hz=2.44e9, rules_only=True,
                     parts_model="murata")

    def no_solve(**_):
        msg = "solved before the parts_model check"
        raise AssertionError(msg)
    monkeypatch.setattr(tune_mod, "simulate_ifa", no_solve)
    with pytest.raises(ValueError, match="parts_model"):
        tune_mod.tune_ifa(f0_hz=2.44e9, parts_model="murata")
