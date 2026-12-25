"""#102 — the MSL-port line rigs carry the solder mask a board declares.

``simulate_microstrip`` and the coupled-pair / crosstalk rig solved bare copper whatever
the board said. These tests build each rig on a recorder in place of CSXCAD and stop it
where the engine would start. What the coat does to the figures was measured:
``design/openems_102_line_rigs_mask_2026-12-25.md``.
"""
from __future__ import annotations

import sys
import types
from typing import ClassVar

import numpy as np
import pytest
from silkrein.core.analysis import line_models
from silkrein.em.openems import rig_mask, run_coupled, run_microstrip
from silkrein.em.openems.mask_coat import NOT_DECLARED, effective_eps
from silkrein.em.openems.xtalk import emit_coupled_pair_pcb, emit_coupled_stripline_pcb

from tests import _csx_recorder

#: JLCPCB's published coat, which ``fab_profile="jlcpcb"`` declares.
COAT = {"thickness_mm": 0.01524, "epsilon_r": 3.8, "over_laminate_mm": 0.03048}
W, GAP, H, T = 0.37, 0.2, 0.2, 0.035


class _BuiltError(Exception):
    """Raised where the engine would start."""


class _Grid:
    def __init__(self) -> None:
        self.lines: dict[str, list] = {"x": [], "y": [], "z": []}

    def SetDeltaUnit(self, _unit) -> None:
        pass

    def AddLine(self, axis, at) -> None:
        self.lines[axis] += np.atleast_1d(at).tolist()

    def SmoothMeshLines(self, *_a) -> None:
        pass


class _Structure(_csx_recorder.ContinuousStructure):
    built: ClassVar[list] = []

    def __init__(self) -> None:
        super().__init__()
        self.grid = _Grid()
        self.built.append(self)

    def GetGrid(self):
        return self.grid


class _Engine:
    def SetCSX(self, _csx) -> None:
        pass

    SetBoundaryCond = SetCSX

    def AddMSLPort(self, *_a, **_k):
        return types.SimpleNamespace()

    AddStripLinePort = AddMSLPort


@pytest.fixture
def rig(monkeypatch):
    """``rig(simulate, board, **kw)`` -> the structure the first engine run would get."""
    csx, constants = types.ModuleType("CSXCAD"), types.ModuleType("openEMS.physical_constants")
    csx.ContinuousStructure, constants.C0 = _Structure, 299792458.0
    monkeypatch.setitem(sys.modules, "CSXCAD", csx)
    monkeypatch.setitem(sys.modules, "openEMS", types.ModuleType("openEMS"))
    monkeypatch.setitem(sys.modules, "openEMS.physical_constants", constants)

    def stop(*_a, **_k):
        raise _BuiltError

    for module in (run_microstrip, run_coupled):
        monkeypatch.setattr(module, "_require_backend", lambda: None)
        monkeypatch.setattr(module, "_new_fdtd", lambda *_a: _Engine())
        monkeypatch.setattr(module, "run_engine_logged", stop)

    def run(simulate, board, **kw):
        _Structure.built.clear()
        with pytest.raises(_BuiltError):
            simulate(board, **kw)
        return _Structure.built[0]
    return run


def _board(tmp_path, mask, name="pair.kicad_pcb", **kw):
    return emit_coupled_pair_pcb(tmp_path / name, width_mm=W, gap_mm=GAP, h_mm=H,
                                 solder_mask=mask, **kw)


def _coat(csx) -> list[dict]:
    return [p for p in csx.prims if p["name"].startswith("mask_")]


RIGS = [(run_microstrip.simulate_microstrip, {"signal_net": "DP"}, 1),
        (run_coupled.simulate_coupled_lines, {}, 2)]


@pytest.mark.parametrize(("simulate", "kw", "n_strips"), RIGS, ids=["microstrip", "pair"])
def test_a_declared_mask_is_drawn_over_laminate_and_traces(rig, tmp_path, simulate, kw, n_strips):
    csx = rig(simulate, _board(tmp_path, COAT), **kw)
    by_name: dict[str, list] = {}
    for p in _coat(csx):
        by_name.setdefault(p["name"], []).append(p)
    lam, = by_name["mask_F_Cu_laminate_a"]
    assert lam["spans"][2] == pytest.approx((H, H + T))
    par, perp = effective_eps(3.8, 0.03048 / T)
    assert lam["epsilon"] == pytest.approx([par, par, perp])
    strips = by_name["mask_F_Cu_copper_a"]
    assert len(strips) == n_strips
    for s in strips:
        ys = [y for _x, y in s["pts"]]
        assert max(ys) - min(ys) == pytest.approx(W)
        assert s["epsilon"][0] == pytest.approx(effective_eps(3.8, 0.01524 / T)[0])
    # the board's pads are opened, and the coat has its own mesh line
    assert by_name["mask_F_Cu_opening"]
    assert any(abs(z - (H + T)) < 1e-9 for z in csx.grid.lines["z"])


@pytest.mark.parametrize(("simulate", "kw", "n_strips"), RIGS, ids=["microstrip", "pair"])
def test_a_board_without_a_mask_builds_the_rig_it_always_did(rig, tmp_path, simulate, kw, n_strips):
    csx = rig(simulate, _board(tmp_path, False), **kw)
    assert [p["name"] for p in csx.prims] == ["substrate"]
    assert sorted(set(np.round(csx.grid.lines["z"], 9))) == pytest.approx(
        [*np.linspace(0.0, H, 5), H + max(10 * H, 2.0)])


def test_a_buried_pair_has_no_mask_over_it(rig, tmp_path):
    board = emit_coupled_stripline_pcb(tmp_path / "s.kicad_pcb", width_mm=0.2, gap_mm=0.2)
    text = board.read_text().replace(
        "\t\t(stackup\n", '\t\t(stackup\n\t\t\t(layer "F.Mask" (type "Top Solder Mask") '
        "(thickness 0.01524) (epsilon_r 3.8))\n", 1)
    assert "F.Mask" in text
    board.write_text(text)
    assert not _coat(rig(run_coupled.simulate_coupled_lines, board))


def test_the_closed_form_moves_with_the_mask(tmp_path):
    coat = rig_mask.declared(_board(tmp_path, COAT), "F.Cu", ("DP",))
    assert coat.basis == "masked"
    ratio = line_models.microstrip_mask_ratio(W, H, T, 4.4, 0.01524, 3.8, 0.03048)
    z0, eps, says = rig_mask.line_reference(coat, W, 50.0, 3.2)
    assert (z0, eps) == pytest.approx((50.0 * ratio, 3.2 / ratio ** 2))
    assert ratio < 0.97 and says == {"basis": "masked", "z0_bare_ohm": 50.0, "eps_eff_bare": 3.2}
    assert rig_mask.line_reference(None, W, 50.0, 3.2) == (50.0, 3.2, {})


def test_a_trace_the_board_opens_is_compared_with_bare_copper(rig, tmp_path):
    board = _board(tmp_path, COAT)
    board.write_text("\n".join(
        ln.replace('(layer "F.Cu")', '(layers "F.Cu" "F.Mask")') if "(segment" in ln else ln
        for ln in board.read_text().splitlines()))
    coat = rig_mask.declared(board, "F.Cu", ("DP",))
    assert coat.open_mm == pytest.approx(coat.line_mm) and coat.basis == "bare_copper"
    z0, _eps, says = rig_mask.line_reference(coat, W, 50.0, 3.2)
    assert z0 == 50.0 and "opens the mask" in says["basis_reason"]
    # the rig still carries the coat over the laminate, and air over the whole trace
    csx = rig(run_microstrip.simulate_microstrip, board, signal_net="DP")
    assert {"mask_F_Cu_laminate_a", "mask_F_Cu_opening"} <= {p["name"] for p in _coat(csx)}
    assert not [p for p in _coat(csx) if p["name"].endswith("copper_a")]


def test_the_result_says_whether_the_mask_was_drawn(tmp_path):
    assert rig_mask.summary_of(None) == {"modelled": False, "reason": NOT_DECLARED}
    coat = rig_mask.declared(_board(tmp_path, COAT), "F.Cu", ("DP", "DN"))
    said = rig_mask.summary_of(coat)
    assert said["modelled"] and said["line_mm"] == pytest.approx(80.0)
    assert 0.0 <= said["line_open_mm"] < 1.0


def test_the_mask_raises_the_coupling_and_the_models_do_not_know(tmp_path):
    """The coupling models beside a crosstalk point are bare copper."""
    coat = rig_mask.declared(_board(tmp_path, COAT), "F.Cu", ("DP", "DN"))
    assert 1.03 < coat.coupling_ratio(W, GAP) < 1.15


# --- the chip-antenna surrogate: bare, and says so --------------------------------------


def test_a_chip_antenna_solve_says_the_mask_is_not_in_it(tmp_path):
    from silkrein.em.openems.chip_antenna import load_calibration
    from silkrein.em.openems.chip_antenna_static import evaluate_chip_antenna

    from tests.test_fdtd_solder_mask_3305 import _chip_board
    mpn = "2450AT18A100"
    drawn: list = []

    def simulate(_entry, geometry, _params, **_kw):
        drawn.append(geometry)
        return {**load_calibration(mpn)["measured"], "ok": True,
                "engine_health": {"verdict": "decayed", "healthy": True}}

    def solve(name: str, mask: bool) -> dict:
        (tmp_path / name).mkdir()
        board = _chip_board(tmp_path / name, mask=mask)
        return evaluate_chip_antenna(str(board), mpn, "AE1", stage="solve", simulate=simulate)

    bare, masked = solve("bare", mask=False), solve("masked", mask=True)
    assert len(drawn) == 2, (bare, masked)
    assert masked["solder_mask"]["modelled"] is False
    assert masked["solder_mask"]["declared_on"] == ["B.Cu", "F.Cu"]
    said = [w for w in masked["warnings"] if "is not in this solve" in w]
    assert len(said) == 1 and "Read the deltas" in said[0]
    assert not [w for w in bare["warnings"] if "is not in this solve" in w]
    assert bare["solder_mask"] == {"modelled": False, "reason": NOT_DECLARED}


@pytest.mark.parametrize("modelled", [True, False])
def test_a_crosstalk_point_under_a_mask_says_the_models_are_bare(monkeypatch, modelled):
    from silkrein.em.openems import run, xtalk
    solved = {
        "ok": True, "sim_path": "", "freq_hz": [1e9, 2e9], "validation": {},
        "geometry": {"width_mm": W, "gap_mm": GAP, "h_mm": H, "ref_sep_mm": H,
                     "kind": "microstrip"},
        "s4_db": {k: [-20.0, -21.0] for k in ("S21", "S31", "S41")},
        "solder_mask": {"modelled": modelled}}
    monkeypatch.setattr(run, "simulate_coupled_lines", lambda *_a, **_k: solved)
    point = xtalk.run_calibration_point("x.kicad_pcb")
    assert point["ok"] and point["solder_mask"] == solved["solder_mask"]
    assert (xtalk.MASKED_CAVEAT in point["caveats"]) is modelled
