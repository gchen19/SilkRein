"""Issue SR-744 — the meandered IFA at sub-GHz, end to end against the solver.

The generator's pieces each have their own tests (SR-803 fold arithmetic, SR-836
law + step policy, SR-837 tap law, SR-1047/SR-1056 detector). This file is the
issue's acceptance bar: a folded arm at 915 MHz, bracketed start, joint
arm+tap search, **matched** (S11 ≤ −10 dB at f0) with the bandwidth reported,
a span materially shorter than the straight quarter wave, the scaling law
graded over the solves — and the emitted board run through the SR-767 gate,
which is what makes "it works" a verdict rather than a number in a study file.

It used to be ONE test of ~2.5 h on every core of the old box (~5.5 h on a
hosted runner, past the job cap), so it ran nowhere hosted. Its three stages
share nothing but their hand-offs, so since SR-3573 it is three tests, each
holding the next stage's input in ``tests/fixtures/meander_915_split/``:

1. **coarse** — the joint arm+tap search from the fold-aware bracket, on the
   tuner's own rig (2 solves, ~15 min). Asserts it converges, that the law
   holds over its solves, and that it lands on the committed coarse result
   (``coarse.json``: the search's output, which stage 2 starts from).
2. **polish** — the SR-1127 re-tune on the verdict rig's 3.0 mm background
   (one 3.8 M-cell solve, ~80 min), run by ``tune_ifa`` itself with only the
   coarse search replaced by the committed result. Asserts everything the old
   test asserted about the shipped tune, and that the board it emits is the
   committed ``ifa_915.kicad_pcb``.
3. **gate** — the SR-767 gate on that committed board (~75 min), every
   assertion the old test made about it.

Chained, the three assert what the one test did: stage 1 reproduces stage 2's
input and stage 2 reproduces stage 3's. The hand-offs are compared with a
geometric tolerance (``GEOM_TOL_MM``), not byte for byte, because an FDTD solve
on another CPU may differ in its last bits; 0.02 mm on a 73 mm arm is a 0.03 %
shift in resonance, far inside the 1.5 % tuning tolerance and the gate's 5 %.

``SILKROUTE_UPDATE_MEANDER=1`` rewrites the hand-off a stage produces instead
of comparing it (run 1, then 2, then 3).

Sub-GHz solves are ~10–15 min each on a loaded box (1.2 M cells), so this is
``slow`` as well as ``openems``; the measured trajectory it pins is in
``design/openems_744_meander_closeout_2026-08-23.md``.
"""
from __future__ import annotations

import copy
import json
import os
import re
import shutil
import tempfile
from pathlib import Path

import pytest

from tests._fdtd_gate_health import assert_run_healthy
from tests.conftest import require_openems_solver_run

F0 = 915e6
BAND = [0.99 * F0, 1.01 * F0]
FIX = Path(__file__).resolve().parent / "fixtures" / "meander_915_split"
COARSE = FIX / "coarse.json"
BOARD = FIX / "ifa_915.kicad_pcb"
BOARD_META = FIX / "board.json"
GEOM_TOL_MM = 0.02

# The tune exactly as the single acceptance test ran it. Stage 1 runs it without
# the polish; stage 2 with it.
TUNE = {"f0_hz": F0, "max_iter": 8, "tol_pct": 1.5, "tune_tap": True,
        "match_target_db": -10.0, "arm_iter_per_tap": 3,
        "meander": {"n_limbs": 4, "amplitude_mm": 8.0},
        "gnd_len_mm": 60.0, "gnd_width_mm": 90.0,
        "band_span": 0.45, "n_band": 451}
POLISH_BG_MM = 3.0


def _updating() -> bool:
    return os.environ.get("SILKROUTE_UPDATE_MEANDER") == "1"


def _plain(obj, tmp: str = "\0"):
    """JSON of a tune result: numpy scalars and arrays as Python numbers/lists,
    and the solve directories under ``tmp`` (a machine's path) as ``sim/…``."""
    if isinstance(obj, dict):
        return {str(k): _plain(v, tmp) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_plain(v, tmp) for v in obj]
    if isinstance(obj, str) and tmp in obj:
        return obj.replace(tmp, "sim")
    if hasattr(obj, "tolist"):
        return obj.tolist()
    if isinstance(obj, complex):
        return {"re": obj.real, "im": obj.imag}
    return obj


def _dims_match(a: dict, b: dict) -> list[str]:
    """Where two tunes' geometries differ by more than ``GEOM_TOL_MM``."""
    bad = [f"{k}: {a['dims'][k]} vs {b['dims'][k]}"
           for k in ("arm_mm", "height_mm", "feed_offset_mm")
           if abs(float(a["dims"][k]) - float(b["dims"][k])) > GEOM_TOL_MM]
    la, lb = a.get("layout") or {}, b.get("layout") or {}
    k = "feed_arc_mm"
    if ((la.get(k) is not None or lb.get(k) is not None)
            and abs(float(la[k]) - float(lb[k])) > GEOM_TOL_MM):
        bad.append(f"layout.{k}: {la[k]} vs {lb[k]}")
    return bad


_NUM = re.compile(r"-?\d+\.\d+|-?\d+")


def _boards_match(a: str, b: str) -> list[str]:
    """Same text outside numbers; every number within ``GEOM_TOL_MM``."""
    if _NUM.sub("#", a) != _NUM.sub("#", b):
        return ["the boards differ outside their numbers"]
    na, nb = _NUM.findall(a), _NUM.findall(b)
    return [f"{x} vs {y}" for x, y in zip(na, nb, strict=True)
            if abs(float(x) - float(y)) > GEOM_TOL_MM][:10]


@pytest.mark.openems
@pytest.mark.slow
def test_a_coarse_fold_at_915_mhz_converges_from_its_bracket():
    """Stage 1: the joint search from the fold-aware bracket, on the tuner's rig."""
    from kicad_mcp.openems import ifa_tune
    from kicad_mcp.openems.ifa import tune_ifa

    seen = {}
    real = ifa_tune._tune_arm_and_tap

    def recorded(**kw):
        out = real(**kw)
        # A copy: ``tune_ifa`` finishes the result in place after this returns,
        # and stage 2's ``tune_ifa`` does that finishing itself.
        seen["coarse"] = copy.deepcopy(out)
        return out

    with tempfile.TemporaryDirectory() as tmp, pytest.MonkeyPatch.context() as mp:
        mp.setattr(ifa_tune, "_tune_arm_and_tap", recorded)
        t = tune_ifa(**TUNE, sim_dir=str(Path(tmp) / "tune"))
        tmpdir = str(tmp)
    # SR-1177: on the ``-m openems`` tier a solve that never ran is a false green,
    # so under ``KICAD_MCP_OPENEMS_SOLVER_REQUIRED=1`` it is a hard failure.
    require_openems_solver_run(t)

    assert t["converged"] is True, (t.get("stop_reason"), t["history"])
    best = t["best"]
    assert_run_healthy(best)                    # #257: grade the run first
    res = best["resonance"]
    assert abs(res["detuning_pct"]) <= 1.5
    # The law, graded over the solves it walked — not assumed.
    law = t["scaling_law"]
    assert law["ok"] is True and law["product_spread_pct"] <= 5.0, law

    if _updating():
        FIX.mkdir(parents=True, exist_ok=True)
        COARSE.write_text(json.dumps(_plain(seen["coarse"], tmpdir), indent=1,
                                     sort_keys=True) + "\n")
        return
    committed = json.loads(COARSE.read_text())
    assert not _dims_match(best, committed["best"]), _dims_match(best, committed["best"])
    fr, fc = res["f_res_hz"], committed["best"]["resonance"]["f_res_hz"]
    assert abs(fr / fc - 1.0) <= 1e-3, (fr, fc)


@pytest.mark.openems
@pytest.mark.slow
def test_the_915_mhz_fold_polished_on_the_verdict_mesh_matches_and_fits(tmp_path):
    """Stage 2: ``tune_ifa`` from the committed coarse result, polish included."""
    from kicad_mcp.openems import ifa_tune
    from kicad_mcp.openems.ifa import emit_ifa_board, tune_ifa

    coarse = json.loads(COARSE.read_text())
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(ifa_tune, "_tune_arm_and_tap", lambda **kw: json.loads(json.dumps(coarse)))
        t = tune_ifa(**TUNE, polish_res_bg_mm=POLISH_BG_MM,
                     sim_dir=str(tmp_path / "tune"))
    require_openems_solver_run(t)

    # Converges on frequency AND match — and the number that ships is the
    # VERDICT rig's (SR-1127): the λ/30 background mis-measures sub-GHz resonance
    # by ~2 % (design/openems_1127_rig_calibration_2026-08-23.md), so the polish
    # re-tunes on the gate recipe's 3.0 mm background and must itself have seen
    # that shift.
    assert t["converged"] is True, (t.get("stop_reason"), t["history"])
    pol = t["polish"]
    assert pol["ok"] and pol["on_frequency"], pol
    assert abs(pol["mesh_shift_pct"]) >= 0.5, \
        (pol, ("the rig disagreement SR-1127 measured has vanished — if the "
               "rigs now agree, the polish stage may no longer be needed"))
    best = t["best"]
    assert_run_healthy(best)                    # #257: grade the run first
    res = best["resonance"]
    assert abs(res["detuning_pct"]) <= 1.5
    assert res["s11_at_f0_db"] <= -10.0, res
    assert res["bw_10db_hz"] > 0, "the achieved bandwidth is REPORTED"
    assert res["passive_ok"] and res["resonance_in_window"]
    checks = {c["name"]: c["pass"] for c in best["control"]["checks"]}
    assert checks["feed_and_short_touch_the_radiator"]
    assert checks["no_dropped_primitives"] and checks["matched_at_f0"]

    # The whole point: the fold fits a span materially shorter than the
    # straight λ/4 it replaces (measured 41.6 mm vs 73.6 mm unfolded).
    fold = best["layout"]["meander"]
    assert fold["span_mm"] < 0.65 * best["dims"]["arm_mm"], fold
    assert fold["gap_mm"] >= 0.30, "the fab-minimum limb gap holds"
    law = t["scaling_law"]
    assert law["ok"] is True and law["product_spread_pct"] <= 5.0, law

    board = emit_ifa_board(t, tmp_path / "ifa_915.kicad_pcb")
    if _updating():
        shutil.copy(board["path"], BOARD)
        BOARD_META.write_text(json.dumps(_plain({k: v for k, v in board.items()
                                                 if k != "path"}),
                                         indent=1, sort_keys=True) + "\n")
        return
    diff = _boards_match(Path(board["path"]).read_text(), BOARD.read_text())
    assert not diff, ("the polished tune no longer emits the board stage 3 gates", diff)


@pytest.mark.openems
@pytest.mark.slow
def test_the_emitted_915_mhz_fold_passes_the_antenna_gate(tmp_path):
    """Stage 3: the SR-767 gate on the board stage 2 emits (committed)."""
    from kicad_mcp.openems.antenna_gate import antenna_gate, check_antenna_verdicts

    pcb = tmp_path / BOARD.name           # the gate writes its verdict beside it
    shutil.copy(BOARD, pcb)
    port = json.loads(BOARD_META.read_text())["port"]
    # The emitted board — the file that would be fabricated — passes the gate on
    # its own sweep, at a sub-GHz-appropriate resolution.
    g = antenna_gate(str(pcb), antenna_ref="AE1", f0_hz=F0, band_hz=BAND,
                     port=port, signal_layer="F.Cu", ref_layer="B.Cu",
                     resolution_mm=0.6, min_gap_mm=0.2,
                     sim_dir=str(tmp_path / "gate"))
    assert g.get("ok"), g.get("error")
    assert_run_healthy(g)                       # #257: grade the run first
    assert g["recipe"]["air_margin_mm"] > 80.0, "λ0/4 at 915 MHz, not 30 mm"
    # SR-1095: the run itself must be trustworthy — budget measured and raised
    # to cover the excitation, engine not condemned, port passive. A refusal
    # on rig grounds would mean SR-1095 regressed.
    assert g["timestep_budget"]["raised"] is True, g["timestep_budget"]
    assert g["engine_health"]["healthy"] is not False, g["engine_health"]
    assert g["s11"]["passive_ok"] is True, g["s11"]
    assert g["refused_on"] != "rig", g["reasons"]
    # The physics on the gate's rig: resonant near f0 with real bandwidth.
    assert abs(g["resonance"]["detuning_pct"]) <= 5.0, g["resonance"]
    assert g["s11"]["bandwidth_at_bar_hz"] > 0, g["s11"]
    # SR-1127 closed the rig gap: tuned on the verdict mesh, the board PASSES
    # the gate outright (measured 2026-08-24: 915 polished to 922.63 MHz on
    # the fine rig; gate PASS at in-band max −8.48 dB against the −6 bar).
    # A refusal here is a real regression now — of the tuner, the polish, or
    # the gate — not the old rig-shaped miss.
    assert g["passed"] is True, (g["reasons"], g["resonance"], g["s11"])
    assert check_antenna_verdicts(str(pcb), [{"ref": "AE1", "f0_hz": F0}])["ok"]
