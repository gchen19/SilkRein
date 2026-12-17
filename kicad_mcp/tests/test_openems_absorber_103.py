"""#103 — simulate_ports' z box: at least 6 mm of air each side by default, and
a structured refusal when the absorber is deeper than the air it is given.

On the stub-notch fixture's old box (2 mm above, 0.5 mm below a 0.2 mm
laminate) the bottom ``PML_8`` ran through the ground plane, the laminate and
the trace: the run never decayed and the notch read -0.4 %, against -6.8 % in
6 mm of air where it did. The pure parts are tested here without an engine;
the setup-only tests need the bindings but never timestep.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.conftest import requires_openems_bindings

EX = Path(__file__).resolve().parents[1] / "examples" / "phase_7c_openems"
BOARD = EX / "stub_notch.kicad_pcb"


def test_the_default_z_air_is_at_least_6_mm_each_side():
    from silkroute.em.openems.mesh import DEFAULT_Z_AIR_MIN_MM, default_z_air_mm

    assert DEFAULT_Z_AIR_MIN_MM == 6.0
    assert default_z_air_mm(0.2) == (6.0, 6.0)      # was (2.0, 0.5)
    assert default_z_air_mm(1.6) == (16.0, 6.0)     # the laminate term wins


@pytest.mark.parametrize("boundary, cells", [
    ("PML_8", 8), ("pml_8", 8), ("PML_12", 12), ("PML", 8), ("MUR", 0)])
def test_absorber_cells(boundary, cells):
    from silkroute.em.openems.absorber import absorber_cells

    assert absorber_cells(boundary) == cells


def _lines(lo_wall: float, hi_wall: float, cell: float) -> list[float]:
    n = round((hi_wall - lo_wall) / cell)
    return [lo_wall + i * cell for i in range(n + 1)]


def test_a_pml_deeper_than_its_z_air_is_refused_with_both_numbers():
    from silkroute.em.openems.absorber import absorber_refusal, absorber_report

    # 0.25 mm cells, board z 0..0.2, 1 mm of air below, 3 mm above:
    # 8 cells = 2 mm of absorber, deeper than the 1 mm below
    lines = {"x": _lines(-10, 10, 0.25), "y": _lines(-10, 10, 0.25),
             "z": _lines(-1.0, 3.2, 0.25 / 1.0)}
    rep = absorber_report(lines, {"x": (-5, 5), "y": (-5, 5), "z": (0.0, 0.2)},
                          "PML_8")
    assert rep["faces"]["z_lo"] == {"depth_mm": 2.0, "air_mm": 1.0,
                                    "inside_board": True}
    assert rep["faces"]["z_hi"]["inside_board"] is False
    ref = absorber_refusal(rep)
    assert ref["ok"] is False and ref["refused"] == "absorber_exceeds_air"
    assert "below the board: 8-cell absorber 2 mm deep in 1 mm of air" in ref["error"]
    assert "above" not in ref["error"].split("(", 1)[1].split(")", 1)[0]
    assert ref["absorber"] is rep


def test_mur_and_a_clear_pml_are_not_refused():
    from silkroute.em.openems.absorber import absorber_refusal, absorber_report

    lines = {"z": _lines(-1.0, 3.2, 0.25)}
    assert absorber_refusal(absorber_report(lines, {"z": (0.0, 0.2)}, "MUR")) is None
    clear = {"z": _lines(-6.0, 6.2, 0.25)}
    assert absorber_refusal(absorber_report(clear, {"z": (0.0, 0.2)}, "PML_8")) is None
    # an absorber that ends exactly on the board is not inside it
    exact = {"z": _lines(-2.0, 2.2, 0.25)}
    assert absorber_refusal(absorber_report(exact, {"z": (0.0, 0.2)}, "PML_8")) is None


def test_x_and_y_are_not_refused_by_default():
    """#185: an x/y face deeper than its air is not refused by default; the
    mesher widens the x/y air instead (``tests/test_openems_absorber_xy_185``)."""
    from silkroute.em.openems.absorber import (
        XY_POLICY,
        absorber_refusal,
        absorber_report,
    )

    assert XY_POLICY == "widen"

    lines = {"x": _lines(-1.0, 1.0, 0.25), "z": _lines(-6.0, 6.2, 0.25)}
    rep = absorber_report(lines, {"x": (-0.5, 0.5), "z": (0.0, 0.2)}, "PML_8")
    assert rep["faces"]["x_lo"]["inside_board"] is True
    assert absorber_refusal(rep) is None


def _stub_ports():
    exp = json.loads((EX / "expected_stub_notch.json").read_text())
    w = exp["synthesized"]["through_line"]["width_mm"]
    return [{"at": p["at"], "width_mm": w, "axis": "y"} for p in exp["fdtd_ports"]]


def _prepare(**kw):
    from silkroute.em.openems import run_ports as rp

    args = {"signal_layer": "F.Cu", "ref_layer": "B.Cu", "driven_port": 0,
            "f_max_hz": 10e9, "lambda_frac": 50, "resolution_mm": None,
            "air_margin_mm": 5.0, "boundary": "PML_8", "end_criteria": 1e-4,
            "nr_timesteps": 30000, "mesh_override": None, "mesh_keep": None,
            "min_gap_mm": None, "max_cells": 12_000_000, "region_mm": None,
            "draw_pads": False, "stitch_crop_nets": None}
    args.update(kw)
    return rp._prepare_sim(BOARD, _stub_ports(), **args)


@requires_openems_bindings
def test_the_stub_notch_box_is_6_mm_by_default_and_clear_of_the_absorber():
    """Setup only. The stub-notch fixture on simulate_ports' default box."""
    prep = _prepare()
    assert prep["ok"], prep.get("error")
    ms = prep["mesh_summary"]
    assert ms["z_air_mm"] == {"above": 6.0, "below": 6.0,
                              "default": {"above": True, "below": True}}
    faces = ms["absorber"]["faces"]
    assert not faces["z_lo"]["inside_board"] and not faces["z_hi"]["inside_board"]
    assert faces["z_lo"]["depth_mm"] < faces["z_lo"]["air_mm"] == 6.0


@requires_openems_bindings
def test_the_old_gate_box_is_refused_before_the_engine_starts():
    """Setup only. The stub-notch gate's box until #103, asked for explicitly:
    0.87 mm of PML_8 under the board in 0.5 mm of air."""
    prep = _prepare(z_air_above_mm=2.0, z_air_below_mm=0.5)
    assert prep["ok"] is False
    assert prep["refused"] == "absorber_exceeds_air"
    face = prep["absorber"]["faces"]["z_lo"]
    assert face["air_mm"] == 0.5 and face["depth_mm"] > 0.5
    assert f"{face['depth_mm']:g} mm deep in 0.5 mm of air" in prep["error"]
    assert "fdtd" not in prep                  # nothing was handed to an engine


@requires_openems_bindings
def test_simulate_ports_returns_the_refusal(tmp_path):
    from silkroute.em.openems.run_ports import simulate_ports

    r = simulate_ports(BOARD, _stub_ports(), boundary="PML_8",
                       z_air_above_mm=2.0, z_air_below_mm=0.5,
                       sim_dir=str(tmp_path / "sim"))
    assert r["ok"] is False and r["refused"] == "absorber_exceeds_air"
    assert "s_db" not in r
