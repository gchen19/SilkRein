"""#863 — synthesize_filter builds the passband gain it was asked for, or refuses it.

A gain of 10 gave 0 dB from a Sallen-Key and 40 dB from a fourth-order MFB (applied once
per stage), both with ``meets_spec: true``; a misspelt key was read as its default.
"""
from __future__ import annotations

import math

import pytest

from kicad_mcp.authoring.design_orchestrator import synthesize_design
from kicad_mcp.authoring.filter_synthesis import synthesize_filter
from kicad_mcp.simulation import SpiceBackend, simulate

LP = {"kind": "lowpass", "family": "butterworth", "cutoff_hz": 1e3}
BP = {"kind": "bandpass", "family": "butterworth", "center_hz": 1e3, "topology": "mfb"}
requires_ngspice = pytest.mark.skipif(
    not SpiceBackend().available()["available"], reason="ngspice not on PATH")


def _row(ver: dict) -> dict:
    return next(c for c in ver["checks"] if c["check"] == "passband_gain")


def _simulated_db(res: dict, at_hz: float, tmp_path) -> float:
    deck = tmp_path / "f.cir"
    deck.write_text(res["spice_deck"])
    models = {"models": ["opamp"]} if "opamp" in res["spice_deck"] else {}
    sim = simulate(deck, {"kind": "ac", "start_hz": at_hz, "stop_hz": at_hz * 10,
                          "points_per_decade": 10},
                   probes=["OUT"], **models)
    assert sim["ok"], sim.get("errors")
    return sim["data"]["OUT"]["magnitude_db"][0]


# --- refused where the topology cannot build it ----------------------------------


@pytest.mark.parametrize("extra", [
    {"topology": "sallen_key", "order": 2}, {"topology": "rc", "order": 1},
    {"topology": "passive_lc", "order": 3}, {"order": 3}])
def test_a_unity_gain_topology_refuses_a_gain(extra):
    topology = extra.get("topology", "passive_lc")
    with pytest.raises(ValueError, match=(
            f"gain = 10 is not available with topology '{topology}'.*Use topology 'mfb'")):
        synthesize_filter({**LP, **extra, "gain": 10})
    assert synthesize_filter({**LP, **extra, "gain": 1})["meets_spec"]


def test_a_high_pass_is_not_sent_to_a_topology_it_does_not_have():
    with pytest.raises(ValueError, match=r"\(unity gain\). Add a gain stage") as exc:
        synthesize_filter({**LP, "kind": "highpass", "topology": "sallen_key",
                           "order": 2, "gain": 2})
    assert "mfb" not in str(exc.value)


def test_a_first_order_mfb_has_no_stage_to_amplify():
    with pytest.raises(ValueError, match="first-order mfb"):
        synthesize_filter({**LP, "topology": "mfb", "order": 1, "gain": 2})


@pytest.mark.parametrize("gain", [0, -4, float("nan"), float("inf")])
def test_a_gain_that_is_no_magnitude_is_refused(gain):
    with pytest.raises(ValueError, match="gain must be a magnitude above 0"):
        synthesize_filter({**LP, "topology": "mfb", "order": 2, "gain": gain})


# --- built, once, and measured -----------------------------------------------------


@pytest.mark.parametrize("order", [2, 3, 4, 5, 6, 8])
@pytest.mark.parametrize("gain", [0.5, 1, 10])
def test_the_mfb_stages_share_the_gain(order, gain):
    res = synthesize_filter({**LP, "topology": "mfb", "order": order, "gain": gain})
    row = _row(res["verification"]["snapped"])
    assert res["meets_spec"] and row["ok"]
    assert row["target_db"] == pytest.approx(20 * math.log10(gain))
    assert row["measured_db"] == pytest.approx(row["target_db"], abs=0.5)
    gains = [s["gain"] for s in res["stages"] if "gain" in s]
    assert len(gains) == order // 2
    assert math.prod(gains) == pytest.approx(gain, rel=0.06)


@requires_ngspice
@pytest.mark.parametrize(("req", "at_hz"), [
    ({**LP, "topology": "mfb", "order": 2, "gain": 10}, 10),
    ({**LP, "topology": "mfb", "order": 4, "gain": 10}, 10),
    ({**LP, "topology": "mfb", "order": 5, "gain": 4, "e_series": "E24"}, 10),
    ({**LP, "topology": "mfb", "order": 4, "family": "chebyshev", "gain": 3}, 10),
    ({**LP, "topology": "sallen_key", "order": 4}, 10),
    ({**BP, "bandwidth_hz": 200, "order": 1, "gain": 5}, 1e3),
    ({**BP, "bandwidth_hz": 200, "order": 2, "gain": 1}, 1e3),
    ({**BP, "bandwidth_hz": 200, "order": 2, "gain": 10}, 1e3),
    ({**BP, "bandwidth_hz": 500, "order": 3, "gain": 4}, 1e3),
])
def test_ngspice_reads_the_gain_that_was_asked(req, at_hz, tmp_path):
    res = synthesize_filter(req)
    assert res["meets_spec"], res["verification"]
    want = 20 * math.log10(req.get("gain", 1))
    got = _simulated_db(res, at_hz, tmp_path)
    assert got == pytest.approx(want, abs=0.6)
    row = _row(res["verification"]["snapped"])
    assert _simulated_db(res, row["at_hz"], tmp_path) == pytest.approx(
        row["measured_db"], abs=0.1)


@requires_ngspice
def test_ngspice_agrees_that_a_ladders_unity_is_the_matched_divider(tmp_path):
    res = synthesize_filter({**LP, "topology": "passive_lc", "order": 3, "gain": 1})
    assert res["meets_spec"] and _row(res["verification"]["snapped"])["ok"]
    assert _simulated_db(res, 10, tmp_path) == pytest.approx(-6.02, abs=0.1)


def test_a_wide_band_pass_that_cannot_carry_the_gain_does_not_meet_spec():
    """One stage at Q = 1 has less than 2 Q^2 = 2 to give."""
    res = synthesize_filter({**BP, "bandwidth_hz": 1000, "order": 1, "gain": 10})
    row = _row(res["verification"]["snapped"])
    assert res["meets_spec"] is False and row["ok"] is False
    assert row["measured_db"] < 6.1


@pytest.mark.parametrize("extra", [
    {"bandwidth_hz": 200, "order": 1}, {"bandwidth_hz": 200, "order": 2},
    {"bandwidth_hz": 500, "order": 3}, {"bandwidth_hz": 3000, "order": 1},
    {"bandwidth_hz": 200, "order": 2, "topology": "passive_lc"}])
def test_a_band_pass_that_names_no_gain_is_the_one_that_asks_for_unity(extra):
    """Unity at the centre of the whole filter, not of each stage (#1287)."""
    res, unity = synthesize_filter({**BP, **extra}), synthesize_filter(
        {**BP, **extra, "gain": 1})
    assert res.get("stages") == unity.get("stages")
    assert res["verification"] == unity["verification"]
    assert res["meets_spec"] == unity["meets_spec"]
    assert _row(res["verification"]["snapped"])["target_db"] == 0


def test_a_band_pass_that_names_no_gain_is_at_unity_at_its_centre():
    res = synthesize_filter({**BP, "bandwidth_hz": 200, "order": 2})
    row = _row(res["verification"]["snapped"])
    assert res["meets_spec"] and row["ok"] and abs(row["measured_db"]) <= 0.5
    assert not [w for w in res["warnings"] if "no gain was asked" in w]


def test_a_band_pass_too_wide_for_the_default_says_that_it_is_the_default():
    """Q = 1/3: the stage has less than 2 Q^2 to give, so unity is out of reach."""
    res = synthesize_filter({**BP, "bandwidth_hz": 3000, "order": 1})
    assert res["meets_spec"] is False
    assert any("no gain was asked" in w and "unity" in w for w in res["warnings"])
    asked = synthesize_filter({**BP, "bandwidth_hz": 3000, "order": 1, "gain": 1})
    assert not [w for w in asked["warnings"] if "no gain was asked" in w]


def test_a_real_op_amp_is_held_to_the_gain_too():
    req = {**LP, "topology": "mfb", "order": 2, "gain": 10}
    good = synthesize_filter({**req, "opamp": {"gbw_hz": 10e6}})["opamp_check"]["response"]
    assert good["ok"] and _row(good["verification"])["ok"]
    bad = synthesize_filter({**req, "opamp": {"gbw_hz": 10e6, "aol": 100}})
    assert _row(bad["opamp_check"]["response"]["verification"])["ok"] is False
    assert bad["meets_spec"] is False


# --- unknown keys --------------------------------------------------------------------


@pytest.mark.parametrize(("extra", "said"), [
    ({"gian": 10}, r"unknown request key\(s\): gian \(did you mean gain\?\)"),
    ({"stopband_hz": 2e3, "stopband_attn_db": 80},
     r"stopband_attn_db \(did you mean stopband_atten_db\?\)"),
    ({"e_series": {"R": "E96"}}, r"unknown e_series key\(s\): R \(did you mean r\?\)"),
    ({"signal": {"vpeak": 1}}, r"unknown signal key\(s\): vpeak \(did you mean v_peak\?\)"),
    ({"zzz": 1}, r"unknown request key\(s\): zzz; known: "),
])
def test_an_unknown_key_is_refused_by_name(extra, said):
    with pytest.raises(ValueError, match=said):
        synthesize_filter({**LP, "topology": "mfb", "order": 2, **extra})


# --- the orchestrator hands over the total ----------------------------------------------


def test_the_orchestrated_order_4_mfb_has_20_db_in_all():
    res = synthesize_design({
        "bode_mask": {"kind": "lowpass", "cutoff_hz": 10e3, "order": 4}, "gain_db": 20,
        "constraints": {"supplies_v": [12, -12]}})
    gains = res["attempts"][0]["synthesis"]["stage_gains"]
    assert math.prod(gains) == pytest.approx(10, rel=0.06)


def test_an_order_1_mfb_design_still_ships_with_its_gain_named_as_missing():
    res = synthesize_design({
        "bode_mask": {"kind": "lowpass", "cutoff_hz": 10e3, "order": 1}, "gain_db": 20,
        "constraints": {"supplies_v": [12, -12]}})
    assert res["ok"], res.get("why")
    assert any("dedicated amplifier" in w for w in res["warnings"])
