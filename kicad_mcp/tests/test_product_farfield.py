"""Far field on a board file: the correlation of two antennas, the link figures,
and the quick tier's reading of one sweep."""
from __future__ import annotations

import numpy as np
import pytest
from silkroute.em.openems.board_farfield import ecc_from_fields, link_figures, open_farfield
from silkroute.em.openems.quick_solve import quick_recipe, read_sweep

TH, PH = np.radians(np.linspace(0, 180, 37)), np.radians(np.linspace(0, 360, 73))


def dipole(axis, phase=0.0):
    """The far field of a short dipole along ``axis`` (textbook projections)."""
    t, p = np.meshgrid(TH, PH, indexing="ij")
    comp = {"x": (np.cos(t) * np.cos(p), -np.sin(p)),
            "y": (np.cos(t) * np.sin(p), np.cos(p)),
            "z": (-np.sin(t), np.zeros_like(t))}[axis]
    e = [c * np.exp(1j * phase) for c in comp]
    return {"theta": TH, "phi": PH, "e_theta": e[0][None], "e_phi": e[1][None]}


def test_ecc_is_one_with_itself_and_zero_for_crossed_dipoles():
    assert ecc_from_fields(dipole("x"), dipole("x", 0.7)) == pytest.approx(1.0)
    for a, b in (("x", "y"), ("x", "z"), ("y", "z")):
        assert ecc_from_fields(dipole(a), dipole(b)) == pytest.approx(0.0, abs=1e-9)
    mixed = {**dipole("x"), "e_theta": dipole("x")["e_theta"] + dipole("z")["e_theta"],
             "e_phi": dipole("x")["e_phi"] + dipole("z")["e_phi"]}
    assert ecc_from_fields(mixed, dipole("x")) == pytest.approx(0.5, abs=0.01)


def test_link_figures_are_powers_in_db():
    r = link_figures({"total_efficiency": 0.5, "realized_gain_dbi": -1.0}, 8.0)
    assert (r["trp_dbm"], r["eirp_dbm"]) == (pytest.approx(4.99), 7.0)
    assert link_figures({"total_efficiency": 0.0}, 0.0)["trp_dbm"] is None


def test_a_far_field_without_an_absorber_is_refused():
    box, refusal = open_farfield(None, [2.4e9], "MUR")
    assert box is None and refusal["refused"] == "farfield_needs_pml"
    assert open_farfield(None, None, "MUR") == (None, None)


@pytest.mark.parametrize("asked", [2.44e9, [2440], [2.4e9, 9e9], [float("nan")], [None]])
def test_a_far_field_outside_the_sweep_is_refused_before_the_run(asked):
    box, refusal = open_farfield(None, asked, "PML_8", window_hz=(1.3e9, 3.5e9))
    assert box is None and refusal["refused"] == "farfield_hz"


def test_the_gate_returns_the_far_field_it_was_asked_for_and_no_housed_verdict(
        monkeypatch, tmp_path):
    from silkroute.em.openems import antenna_gate as ag
    from silkroute.em.openems import run as run_mod

    from tests.util.rebind import rebind_everywhere
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text("(kicad_pcb (version 20241229))\n")
    f = np.linspace(1.4e9, 3.5e9, 401)
    sim = {"ok": True, "warnings": [], "engine_health": {"verdict": "decayed", "healthy": True},
           "z_in_freq_ohm": {"freq_hz": list(f), "re": [50.0] * 401,
                             "im": list(1e-7 * (f - 2.44e9))},
           "farfield": [{"total_efficiency": 0.5}],
           "bodies": {"digest": "x", "drawn": [{"name": "case.top"}]}}
    rebind_everywhere(monkeypatch, run_mod, "simulate_ports", lambda *a, **k: sim)
    r = ag.antenna_gate(pcb, antenna_ref="AE1", f0_hz=2.44e9, farfield_hz=[2.44e9],
                        port={"at": [1.0, 1.0], "width_mm": 0.5, "axis": "x"})
    assert r["farfield"] == sim["farfield"]
    assert "case" in r["caveats"][0] and "verdict_path" not in r
    assert [p.name for p in tmp_path.iterdir()] == ["b.kicad_pcb"]


def test_an_arc_shares_the_point_written_beside_it():
    """The ends of a flattened arc come back a last bit off the points in the file."""
    from silkroute.core import sexpr
    from silkroute.core.analysis.pdn_graphics import outline_points
    ring = outline_points(sexpr.loads(
        "(pts (xy 0 0) (arc (start 10.1 0.3) (mid 12.23 2.1) (end 10.07 4.13))"
        " (xy 10.07 4.13) (xy 0 4))"))
    steps = np.diff(np.array([*ring, ring[0]]), axis=0)
    assert np.hypot(*steps.T).min() > 1e-3


def test_read_sweep_on_a_series_resonator():
    f = np.linspace(2.0e9, 3.0e9, 501)
    x = 2 * np.pi * 10e-9 * (f - 2.5e9**2 / f)               # 50 ohm, 10 nH, 2.5 GHz
    r = read_sweep(f, np.full(f.size, 50.0), x, f0_hz=2.5e9, band_hz=[2.4e9, 2.6e9])
    assert r["f_dip_hz"] == pytest.approx(2.5e9, abs=1e6)
    assert not r["dip_at_sweep_edge"]
    x_edge = 2 * np.pi * 10e-9 * (2.4e9 - 2.5e9**2 / 2.4e9)   # the worst point is an edge
    assert r["worst_in_band_db"] == pytest.approx(
        20 * np.log10(abs(1j * x_edge / (100 + 1j * x_edge))), abs=0.05)
    assert r["covered_frac"] == pytest.approx(1.0)


def test_the_quick_recipe_scales_the_cell_and_never_the_finest_gap():
    hi, lo = quick_recipe(2.45e9), quick_recipe(868e6)
    assert (hi["resolution_mm"], hi["min_gap_mm"], hi["end_criteria"]) == (0.8, 0.1, 1e-3)
    assert lo["resolution_mm"] == pytest.approx(2.26, abs=0.01) and lo["min_gap_mm"] == 0.1
    assert quick_recipe(2.45e9, resolution_mm=0.5)["resolution_mm"] == 0.5
    assert hi["pin_via_lines"]
