"""#185 — the x/y absorber against ``air_margin_mm``: widened by default,
refused or merely reported on request.

On the stub-notch gate's rig (``PML_8``, ``air_margin_mm`` 5.0) the outermost
8 x/y cells are 5.40-5.50 mm deep, so the absorber reaches 0.4-0.5 mm into the
board. ``XY_POLICY = "refuse"`` refuses that box as #103 refuses a z face;
``"widen"`` (the default) has the mesher widen the x/y air until the absorber
fits; ``"report"`` is the behaviour before #185. The pure parts run without an engine; the
setup-only tests need the bindings but never timestep.
"""
from __future__ import annotations

import pytest

from tests.conftest import requires_openems_bindings
from tests.test_openems_absorber_103 import _lines, _prepare


def test_the_default_policy_is_widen():
    from silkroute.em.openems import absorber

    assert absorber.XY_POLICY == "widen"
    assert absorber.xy_policy() == "widen"


def test_an_unknown_policy_is_an_error(monkeypatch):
    from silkroute.em.openems import absorber

    monkeypatch.setattr(absorber, "XY_POLICY", "shrink")
    with pytest.raises(ValueError, match="XY_POLICY"):
        absorber.xy_policy()


@pytest.mark.parametrize("cells, res_bg, want", [
    (8, 1.4292, 9 * 1.4292), (12, 1.0, 13.0), (0, 1.4292, 0.0)])
def test_min_xy_air_is_the_absorber_plus_one_background_cell(cells, res_bg, want):
    from silkroute.em.openems.absorber import min_xy_air_mm

    assert min_xy_air_mm(cells, res_bg) == pytest.approx(want)


def _xy_report():
    from silkroute.em.openems.absorber import absorber_report

    lines = {"x": _lines(-1.0, 1.0, 0.25), "z": _lines(-6.0, 6.2, 0.25)}
    return absorber_report(lines, {"x": (-0.5, 0.5), "z": (0.0, 0.2)}, "PML_8")


def test_refuse_refuses_an_x_face_and_names_air_margin(monkeypatch):
    from silkroute.em.openems import absorber

    monkeypatch.setattr(absorber, "XY_POLICY", "refuse")
    ref = absorber.absorber_refusal(_xy_report())
    assert ref["refused"] == "absorber_exceeds_air"
    assert "x_lo of the board: 8-cell absorber 2 mm deep in 0.5 mm of air" in ref["error"]
    assert "x_hi of the board" in ref["error"] and "air_margin_mm" in ref["error"]
    assert "the board: " not in ref["error"].replace("of the board: ", "")  # z clear


@pytest.mark.parametrize("policy", ["report", "widen"])
def test_only_refuse_refuses_an_x_face(monkeypatch, policy):
    from silkroute.em.openems import absorber

    monkeypatch.setattr(absorber, "XY_POLICY", policy)
    assert absorber.absorber_refusal(_xy_report()) is None


@requires_openems_bindings
def test_report_leaves_the_stub_notch_mesh_as_it_was(monkeypatch):
    """Setup only. ``"report"`` meshes the gate's box as #103 did."""
    from silkroute.em.openems import absorber

    monkeypatch.setattr(absorber, "XY_POLICY", "report")
    prep = _prepare()
    ms = prep["mesh_summary"]
    assert prep["ok"] and "xy_air_mm" not in ms
    assert ms["estimated_cells"] == 720_090
    assert ms["absorber"]["faces"]["x_hi"] == {
        "depth_mm": 5.5, "air_mm": 5.0, "inside_board": True}


@requires_openems_bindings
def test_refuse_refuses_the_stub_notch_gate_box(monkeypatch):
    """Setup only. The gate's own rig, 5 mm of x/y air, refused."""
    from silkroute.em.openems import absorber

    monkeypatch.setattr(absorber, "XY_POLICY", "refuse")
    prep = _prepare()
    assert prep["ok"] is False and prep["refused"] == "absorber_exceeds_air"
    assert "x_hi of the board: 8-cell absorber 5.5 mm deep in 5 mm" in prep["error"]
    assert "fdtd" not in prep


@requires_openems_bindings
def test_widen_puts_the_stub_notch_absorber_in_air():
    """Setup only, the default policy. 9 background cells (1.4292 mm) of x/y
    air: no face inside."""
    prep = _prepare()
    assert prep["ok"], prep.get("error")
    ms = prep["mesh_summary"]
    assert ms["xy_air_mm"] == {"asked": 5.0, "given": pytest.approx(12.8628),
                               "widened": True}
    faces = ms["absorber"]["faces"]
    assert not any(f["inside_board"] for f in faces.values()), faces
    assert ms["estimated_cells"] == 828_000      # 720 090 at 5 mm
