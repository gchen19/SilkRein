"""Tuner states as circuit arithmetic, against circuits worked another way.

The reduction works in waves; every expectation here is worked in impedances
(the Schur complement of Z) or from a dipole's own closed-form power.
"""
from __future__ import annotations

import json

import numpy as np
import pytest
from silkrein.analysis.traceability.verdicts import pass_refusal
from silkrein.em.openems import frame_antenna as fa
from silkrein.em.openems import frame_antenna_tool as tool

F = np.linspace(0.8e9, 2.8e9, 201)
W = 2 * np.pi * F
IDEAL = {"r_on_ohm": 0.0, "c_off_pf": 0.0, "q_l": 1e5, "q_c": 1e5}


def _s_of(z: np.ndarray, z0: float = 50.0) -> np.ndarray:
    eye = np.eye(z.shape[1])
    return np.linalg.solve((z + z0 * eye).swapaxes(1, 2), (z - z0 * eye).swapaxes(1, 2)
                           ).swapaxes(1, 2)


def _random_reciprocal_z(n: int) -> np.ndarray:
    rng = np.random.default_rng(7)
    m = rng.normal(size=(len(F), n, n))
    r = m @ m.swapaxes(1, 2) * 10 + 5 * np.eye(n)          # positive real part
    x = rng.normal(size=(len(F), n, n)) * 40
    return r + 1j * (x + x.swapaxes(1, 2)) / 2


@pytest.mark.parametrize("n", [1, 2, 3])
def test_terminating_equals_the_schur_complement_of_z(n):
    z = _random_reciprocal_z(n)
    loads = [3.0 + 1j * W * 5e-9, 1.0 / (1j * W * 1e-12)][:n - 1]
    gamma, a = fa.terminate(_s_of(z), loads)
    want = z[:, 0, 0]
    if n > 1:
        zl = np.stack([np.diag(row) for row in np.stack(loads, 1)])
        want = want - np.einsum("fi,fij,fj->f", z[:, 0, 1:], np.linalg.inv(
            z[:, 1:, 1:] + zl), z[:, 1:, 0])
    assert 50 * (1 + gamma) / (1 - gamma) == pytest.approx(want, rel=1e-9)
    assert a[:, 0] == pytest.approx(1.0)


def test_wrong_number_of_loads_is_refused():
    with pytest.raises(ValueError, match="needs 1 loads"):
        fa.terminate(_s_of(_random_reciprocal_z(2)), [])


def test_state_impedances():
    sw = {"r_on_ohm": 1.5, "c_off_pf": 0.2, "q_l": 40.0, "q_c": 200.0}
    f = np.array([2e9])

    def z(state):
        return complex(fa.state_impedance(fa.parse_tuner_state(state), sw, f)[0])
    assert z("short") == 1.5
    assert z("open") == pytest.approx(-1j * 397.887, rel=1e-5)         # 0.2 pF at 2 GHz
    assert z("8.2nH") == pytest.approx(1.5 + 103.044 / 40 + 103.044j, rel=1e-5)
    assert z({"c_pf": 1.0, "q": 50}) == pytest.approx(1.5 + 79.5775 / 50 - 79.5775j, rel=1e-5)


def _z_series_lc(l_h: float, c_f: float, r: float) -> np.ndarray:
    """An antenna that is a series R-L-C, with the tuner port across its C:
    the open tuner leaves it resonant at 1/(2 pi sqrt(LC)), a C state adds on."""
    zc = 1 / (1j * W * c_f)
    z = np.empty((len(F), 2, 2), complex)
    z[:, 0, 0] = r + 1j * W * l_h + zc
    z[:, 0, 1] = z[:, 1, 0] = z[:, 1, 1] = zc
    return z


def test_capacitor_state_moves_the_resonance_by_the_closed_form():
    ind, cap = 10e-9, 1e-12                      # 1.5915 GHz bare
    tuners = [{"label": "t1", "states": [fa.parse_tuner_state(s) for s in ("open", "1pF")],
               "switch": IDEAL}]
    rows = fa.state_table(F, _s_of(_z_series_lc(ind, cap, 45.0)), tuners,
                          {"lo": (1.10e9, 1.15e9), "hi": (1.55e9, 1.63e9)})
    dips = [r["resonances"][0]["f_hz"] for r in rows]
    assert dips[0] == pytest.approx(1 / (2 * np.pi * np.sqrt(ind * cap)), abs=1e7)
    assert dips[1] == pytest.approx(1 / (2 * np.pi * np.sqrt(ind * 2 * cap)), abs=1e7)
    chosen = tool._choose(rows, {"lo": 0, "hi": 0})
    assert (chosen["lo"]["state"], chosen["hi"]["state"]) == ("t1=1pF", "t1=open")
    assert chosen["hi"]["covered"] and not rows[0]["bands"]["lo"]["covered"]


def test_a_band_narrower_than_the_sweep_step_is_read_at_its_edges():
    """GNSS L1 is 2 MHz wide and the sweep steps 10: 1.574 and 1.576 GHz are read
    off the straight line in gamma between 1.57 and 1.58."""
    f = np.arange(1.5e9, 1.7e9, 1e7)
    gamma = np.linspace(1.0, 0.0, len(f)).astype(complex)          # -1/19 a step
    got = fa.read_bands(f, gamma, {"l1": (1.574e9, 1.576e9)}, -3.0)["l1"]
    at = [1 - (7 + t) / 19 for t in (0.4, 0.6)]
    assert got["worst_s11_db"] == pytest.approx(20 * np.log10(at[0]), abs=0.01)
    assert got["covered"] and got["covered_frac"] == 1.0
    assert got["mean_to_antenna"] == pytest.approx(1 - np.mean(np.square(at)), abs=1e-3)


TH, PH = np.linspace(0, np.pi, 181), np.linspace(0, 2 * np.pi, 73)


def _dipole(power_w: float) -> np.ndarray:
    """The far field at 1 m of a short dipole radiating ``power_w``:
    P = (4 pi / 3) E0^2 / eta."""
    e0 = np.sqrt(power_w * 376.730313668 * 3 / (4 * np.pi))
    return e0 * np.sin(TH)[:, None] * np.ones(len(PH))


def _fields(e1: np.ndarray, e2: np.ndarray | None = None) -> dict:
    e = np.stack([e1] if e2 is None else [e1, e2])[:, None].astype(complex)
    return {"bands": ["b"], "freq_hz": np.array([2e9]), "theta": TH, "phi": PH,
            "e_theta": e, "e_phi": np.zeros_like(e)}


def test_efficiency_of_one_port_is_radiated_over_offered():
    # 1 V of incident wave on 50 ohm offers 10 mW; 6 mW leave it
    out = fa.state_efficiency(_fields(_dipole(6e-3)), np.array([[[0.5]]]), [], 0)
    assert out["total_efficiency"] == pytest.approx(0.6, abs=1e-3)
    assert out["mismatch_efficiency"] == 0.75
    assert out["radiation_efficiency"] == pytest.approx(0.8, abs=1e-3)
    assert out["tuner_loss"] == 0.0


@pytest.mark.parametrize(("load", "sign"), [(1e12, 1.0), (0.0, -1.0)])
def test_port_fields_add_in_phase(load, sign):
    """Two ports sharing one pattern: an open tuner returns its wave upright and
    a short returns it inverted, so the fields add in one and cancel in the other."""
    s = np.array([[[0.0, 0.6], [0.6, 0.0]]], complex)
    out = fa.state_efficiency(_fields(_dipole(4e-3), _dipole(1e-3)), s, [np.array([load])], 0)
    # amplitudes 2 and 0.6 * (+/-)1 on a common sqrt(1 mW), over 10 mW offered
    assert out["total_efficiency"] == pytest.approx((2 + sign * 0.6) ** 2 / 10, abs=1e-3)
    assert out["mismatch_efficiency"] == pytest.approx(1 - 0.36 ** 2, abs=1e-4)


def test_matched_tuner_resistor_burns_what_reaches_it():
    s = np.array([[[0.0, 0.6], [0.6, 0.0]]], complex)
    out = fa.state_efficiency(_fields(_dipole(4e-3), _dipole(1e-3)), s, [np.array([50.0])], 0)
    assert out["tuner_loss"] == pytest.approx(0.36)
    assert out["total_efficiency"] == pytest.approx(0.4, abs=1e-3)


def test_a_state_that_burns_the_power_is_not_chosen_for_its_match():
    """The feed sees 40 ohm that radiate in series with the switch: 12 ohm of
    switch brings it closer to 50 and burns 12/52 of the power."""
    z = np.zeros((len(F), 2, 2), complex)
    z[:, 0, 0], z[:, 1, 1] = 40.0 + 1e9, 1e9            # tuner in series with 40
    z[:, 0, 1] = z[:, 1, 0] = 1e9
    s, band = _s_of(z), {"b": (1.7e9, 2.1e9)}
    got = {}
    for r_on in (0.0, 12.0):
        sw = {**IDEAL, "r_on_ohm": r_on}
        got[r_on] = fa.state_table(F, s, [{"label": "t1", "states": [
            fa.parse_tuner_state("short")], "switch": sw}], band)[0]["bands"]["b"]
    # 40 ohm on 50: 98.8 % in, all of it radiated. 52 ohm: 99.96 % in, 40/52 radiated
    assert got[12.0]["worst_s11_db"] < got[0.0]["worst_s11_db"] - 10
    assert got[0.0]["mean_to_antenna"] == pytest.approx(1 - (10 / 90) ** 2, abs=2e-3)
    assert got[12.0]["mean_to_antenna"] == pytest.approx(
        (1 - (2 / 102) ** 2) * 40 / 52, abs=2e-3)


def test_radiating_more_than_is_absorbed_is_measured_as_the_error():
    s = np.array([[[0.5]]], complex)                    # absorbs 75 % of 10 mW
    assert fa.radiated_excess(_fields(_dipole(6e-3)), s) == 0.0
    assert fa.radiated_excess(_fields(_dipole(8e-3)), s) == pytest.approx(0.05, abs=1e-3)
    # each port alone is within its share, both driven together are not: the two
    # patterns add in phase to four times one port's power on twice the offer
    s2 = np.array([[[0.7, 0.0], [0.0, 0.7]]], complex)  # absorbs 51 % each way
    assert fa.radiated_excess(_fields(_dipole(4e-3), _dipole(4e-3)), s2) == pytest.approx(
        0.8 - 0.51, abs=2e-3)


def test_matrix_health_sees_gain_and_non_reciprocity():
    good = fa.matrix_health(np.array([[[0.0, 0.5], [0.5, 0.0]]]))
    assert good == {"reciprocity_error": 0.0, "max_singular_value": 0.5}
    bad = fa.matrix_health(np.array([[[0.0, 1.2], [0.5, 0.0]]]))
    assert bad == {"reciprocity_error": 0.7, "max_singular_value": 1.2}


def test_touchstone_two_port_order(tmp_path):
    s = np.array([[[0.1, 0.2], [0.3, 0.4j]]], complex)
    row = fa.write_touchstone(tmp_path / "a.s2p", np.array([1e9]), s).read_text().split("\n")[2]
    assert [float(v) for v in row.split()] == [1e9, .1, 0, .3, 0, .2, 0, 0, .4]   # S11 S21 S12 S22


# --- the tool around a stand-in engine ---------------------------------------

ASK = {
    "device": {"length_mm": 150, "width_mm": 72, "thickness_mm": 8},
    "frame": {"height_mm": 5, "width_mm": 2, "clearance_mm": 2},
    "cuts": [{"side": "bottom", "at_mm": 14}, {"side": "bottom", "at_mm": 62}],
    "feed": {"side": "bottom", "at_mm": 26},
    "tuners": [{"side": "bottom", "at_mm": 45, "states": ["open", "1pF"], "switch": IDEAL}],
    "bands": {"lo": [1.10e9, 1.15e9], "hi": [1.55e9, 1.63e9]},
}


class _Engine(list):
    """The calls made, and the health the next run will report."""

    def __init__(self):
        super().__init__()
        self.health: dict = {"parsed": True, "healthy": True, "verdict": "decayed"}


@pytest.fixture
def engine(monkeypatch):
    """``simulate_ports`` answering with the series R-L-C two-port above."""
    from silkrein.em.openems import run_ports
    calls = _Engine()

    def fake(pcb, ports, *, driven_port, f_min_hz, f_max_hz, n_freq, **kw):
        calls.append((driven_port, len(ports), kw["farfield_hz"], len(kw["bodies"])))
        s = _s_of(_z_series_lc(10e-9, 1e-12, 45.0))
        f = np.linspace(f_min_hz, f_max_hz, n_freq)
        col = [np.interp(f, F, s[:, i, driven_port].real)
               + 1j * np.interp(f, F, s[:, i, driven_port].imag) for i in range(2)]
        if kw["farfield_hz"]:       # port 1 radiates 4 mW per volt, port 2 nothing
            e = np.stack([_dipole(4e-3 if driven_port == 0 else 0.0) * 3j] * len(kw["farfield_hz"]))
            np.savez(f"{kw['sim_dir']}/farfield_port{driven_port + 1}.npz", theta=TH, phi=PH,
                     e_theta=e, e_phi=0 * e)
        z = 50 * (1 + col[driven_port]) / (1 - col[driven_port])
        key = [f"S{i + 1}{driven_port + 1}" for i in range(2)]
        return {"ok": True, "freq_hz": list(f), "mesh": {"estimated_cells": 1},
                "s_db": {k: list(20 * np.log10(abs(c))) for k, c in zip(key, col, strict=True)},
                "s_deg": {k: list(np.angle(c, deg=True)) for k, c in zip(key, col, strict=True)},
                "z_in_freq_ohm": {"re": list(z.real), "im": list(z.imag)},
                "engine_health": calls.health}
    monkeypatch.setattr(run_ports, "simulate_ports", fake)
    return calls


def test_tool_drives_each_port_once_and_picks_a_state_per_band(engine, tmp_path):
    out = tool.openems_frame_antenna(**ASK, efficiency=False, out_dir=str(tmp_path))
    assert out["ok"], out
    assert [c[:3] for c in engine] == [(0, 2, None), (1, 2, None)]
    assert out["chosen"]["lo"]["state"] == "t1=1pF"
    assert out["chosen"]["hi"]["state"] == "t1=open"
    assert out["quality"]["trusted"]
    z = out["z_in_freq_ohm"]["t1=open"]
    i = int(np.argmin(np.abs(np.asarray(z["freq_hz"]) - 1.5915e9)))
    assert z["re"][i] == pytest.approx(45.0, abs=0.5)
    assert json.dumps(out)                                   # JSON-able throughout
    assert len(json.loads((tmp_path / tool.STATES_FILE).read_text())) == 2


def test_efficiency_reaches_the_answer_per_volt_of_incident_wave(engine, tmp_path, monkeypatch):
    # the engine drove 3j volts, so the 4 mW per volt above arrives nine times over
    monkeypatch.setattr(tool, "_incident_wave", lambda _d, _k, f, _z0: np.full(len(f), 3j))
    out = tool.openems_frame_antenna(**ASK, out_dir=str(tmp_path))
    assert engine[0][2] == [1.125e9, 1.59e9]
    for row in out["states"]:
        for band in row["bands"].values():
            assert band["at_centre"]["total_efficiency"] == pytest.approx(0.4, abs=1e-3)
    assert set(out["quality"]["plastic_loss_scale"]) == {"lo", "hi"}
    # off resonance the stand-in absorbs less than it is said to radiate
    assert out["quality"]["radiated_excess"] > 0.06 and not out["quality"]["trusted"]
    assert out["ok"] and out["all_bands_covered"] is False         # so ok is no pass (#791)
    preview = tool.openems_frame_antenna(**ASK, preview=True)
    assert preview["ok"] and "all_bands_covered" not in preview    # nor a preview's: no solve
    for result in (out, preview):
        assert "use verdict_field all_bands_covered" in pass_refusal(
            "openems_frame_antenna", result, "ok")
    again = tool.frame_antenna_states(out["files"]["nport_npz"], bands={
        "lo": ASK["bands"]["lo"], "hi": [1.56e9, 1.62e9]})
    assert "at_centre" in again["chosen"]["lo"] and "at_centre" not in again["chosen"]["hi"]


def test_saved_nport_answers_new_states_and_bands(engine, tmp_path):
    npz = tool.openems_frame_antenna(**ASK, efficiency=False,
                                     out_dir=str(tmp_path))["files"]["nport_npz"]
    engine.clear()
    # 0.5 pF more on 1 pF: 1.5915 GHz / sqrt(1.5) = 1.2995 GHz
    out = tool.frame_antenna_states(npz, [{"states": ["0.5pF"]}], {"mid": [1.28e9, 1.32e9]})
    assert out["ok"] and not engine
    assert out["states"][0]["resonances"][0]["f_hz"] == pytest.approx(1.2995e9, abs=1e7)
    assert out["quality"]["trusted"] and out["quality"]["plastic_loss_scale"] == {
        "mid": round(np.sqrt(1.10 * 1.63) / 1.30, 2)}      # its own band's, not the saved ones'
    many = tool.frame_antenna_states(npz, [{"states": [f"{k / 10}pF" for k in range(1, 21)]}])
    assert len(many["states"]) + many["states_omitted"] == 20
    assert {c["state"] for c in many["chosen"].values()} <= {r["state"] for r in many["states"]}
    for bad, says in ((([{"at_mm": 3}],), "only 'states' and 'switch'"),
                      (([],), "a list of 1"),
                      ((None, {"x": [3e9, 4e9]}), "outside the solved sweep")):
        r = tool.frame_antenna_states(npz, *bad)
        assert r["ok"] is False and says in r["error"]
    for name, data in (("none", None), ("empty", b""), ("text", b"hello"), ("cut", b"PK" * 40)):
        path = tmp_path / f"{name}.npz"
        if data is not None:
            path.write_bytes(data)
        r = tool.frame_antenna_states(str(path))
        assert r["ok"] is False and r["error"], name


def test_run_that_did_not_decay_is_not_trusted(engine, tmp_path):
    engine.health.update(healthy=False, verdict="under_integrated")
    out = tool.openems_frame_antenna(**{**ASK, "bands": {"hi": [1.58e9, 1.60e9]}},
                                     efficiency=False, out_dir=str(tmp_path))
    again = tool.frame_antenna_states(out["files"]["nport_npz"])
    for got in (out, again):                      # the flag travels with the saved file
        assert got["ok"] and got["quality"]["trusted"] is False
        assert any("fails its own checks" in w for w in got["warnings"])
        assert got["chosen"]["hi"]["covered"] and not got["all_bands_covered"]


def test_geometry_the_mesh_did_not_hold_is_not_trusted(engine):
    engine.health["dropped_primitives"] = ["body_0_metal (Box)"]
    out = tool.openems_frame_antenna(**ASK, efficiency=False)
    assert not out["quality"]["trusted"] and "body_0_metal" in out["runs"][0]["misses"][0]


def test_impedance_handed_on_is_solved_points_with_every_band_sampled(engine, tmp_path):
    out = tool.openems_frame_antenna(**ASK, efficiency=False, out_dir=str(tmp_path))
    full = json.loads((tmp_path / tool.STATES_FILE).read_text())
    for state, z in out["z_in_freq_ohm"].items():
        whole = dict(zip(full[state]["freq_hz"], full[state]["re"], strict=True))
        assert [whole[f] for f in z["freq_hz"]] == z["re"]
        for lo, hi in ASK["bands"].values():
            f = np.asarray(z["freq_hz"])
            assert f[0] < lo and hi < f[-1] and np.sum((f >= lo) & (f <= hi)) >= 15


def test_a_band_far_from_the_loss_frequency_is_said():
    """A constant conductivity set at 1.46 GHz is 1.67 times too lossy at 0.875."""
    warn = tool._quality_warnings({"trusted": True, "plastic_loss_scale": {
        "low": 1.67, "mid": 0.9, "high": 0.59}})
    assert len(warn) == 2
    assert "'low'" in warn[0] and "understated" in warn[0]
    assert "'high'" in warn[1] and "overstated" in warn[1]


def test_failed_run_is_an_error_naming_the_port(engine, monkeypatch):
    from silkrein.em.openems import run_ports
    monkeypatch.setattr(run_ports, "simulate_ports",
                        lambda *a, **k: {"ok": False, "error": "no engine"})
    out = tool.openems_frame_antenna(**ASK, efficiency=False)
    assert out["ok"] is False and "port 1" in out["error"] and "no engine" in out["error"]
