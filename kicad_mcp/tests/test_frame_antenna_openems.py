"""One solver-backed gate on the frame antenna: a strap that is arithmetic
against the same strap drawn in metal, and the arm's quarter wave.

Three coarse solves of a 100 x 50 mm device: two for the N-port of an
ungrounded rim segment with a tuner port, one for the segment with a metal
strap where that port was. Shorting the port must give the drawn antenna.
"""
from __future__ import annotations

import json

import numpy as np
import pytest
from silkroute.em.openems.frame_antenna_tool import STATES_FILE, openems_frame_antenna

from tests._fdtd_gate_health import run_health_misses
from tests.conftest import requires_openems_bindings

LAMBDA_4 = 299792458e3 / 4                     # mm Hz
ASK = {
    "device": {"length_mm": 100, "width_mm": 50, "thickness_mm": 7},
    "frame": {"height_mm": 4, "width_mm": 2, "clearance_mm": 3, "fill": None},
    "cuts": [{"side": "bottom", "at_mm": 6, "gap_mm": 2},
             {"side": "bottom", "at_mm": 43, "gap_mm": 4}],
    "feed": {"side": "bottom", "at_mm": 15}, "bands": {"b": [1.5e9, 2.5e9]},
}
IDEAL = {"r_on_ohm": 0.0, "c_off_pf": 0.0, "q_l": 1e5, "q_c": 1e5}


@pytest.fixture
def healthy_runs(monkeypatch):
    """Grade every engine run the tool makes before its answer is read."""
    from silkroute.em.openems import run_ports
    real, seen = run_ports.simulate_ports, []

    def graded(*a, **k):
        out = real(*a, **k)
        assert not run_health_misses(out), run_health_misses(out)
        seen.append(out["mesh"]["estimated_cells"])
        return out
    monkeypatch.setattr(run_ports, "simulate_ports", graded)
    return seen


def _gamma(out: dict, state: str) -> tuple[np.ndarray, np.ndarray]:
    with open(out["files"]["z_of_every_state"], encoding="utf-8") as fh:
        z = json.load(fh)[state]
    zz = np.asarray(z["re"]) + 1j * np.asarray(z["im"])
    return np.asarray(z["freq_hz"], float), (zz - 50) / (zz + 50)


@pytest.mark.openems
@requires_openems_bindings
def test_shorted_tuner_port_is_the_strap_drawn_in_metal(healthy_runs, tmp_path):
    strap = {"side": "bottom", "at_mm": 9.5}
    port = openems_frame_antenna(**ASK, out_dir=str(tmp_path / "port"), tuners=[
        {**strap, "width_mm": 2, "states": ["short"], "switch": IDEAL}])
    drawn = openems_frame_antenna(**ASK, out_dir=str(tmp_path / "drawn"),
                                  grounds=[{**strap, "width_mm": 2}])
    assert port["ok"] and drawn["ok"], (port, drawn)
    assert STATES_FILE in port["files"]["z_of_every_state"]
    assert len(healthy_runs) == 3 and port["quality"]["reciprocity_error"] < 0.03
    f, g_port = _gamma(port, "t1=short")
    _f, g_drawn = _gamma(drawn, "as drawn")
    dip = [f[int(np.argmin(np.abs(g)))] for g in (g_port, g_drawn)]
    # measured 1.935 against 1.946 GHz and 0.100 rms, which is 0.25 nH of port cell
    # in series with the strap; an open there instead is over 1 rms
    assert dip[0] == pytest.approx(dip[1], rel=0.015)
    assert np.sqrt(np.mean(np.abs(g_port - g_drawn) ** 2)) < 0.12
    # strap centre to the open end, plus the slot and half the rim it stands off:
    # 35.5 mm drawn, 38.5 measured with the end's fringing
    assert LAMBDA_4 / dip[1] == pytest.approx((41 - 9.5) + 3 + 1, rel=0.15)
    eff = [o["states"][0]["bands"]["b"]["at_centre"]["total_efficiency"] for o in (port, drawn)]
    assert eff[0] == pytest.approx(eff[1], abs=0.08)
