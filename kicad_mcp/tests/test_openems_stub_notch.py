"""Issue SR-95 — open-stub notch FDTD gate (+ fast fixture pins).

The distributed-element synthesis' field anchor: ``make_stub_notch.py`` emits
a 50 Ω through line with a shunt open λ/4 stub **through the product code
path** (``synthesize_distributed_element`` → ``emit_microstrip_board``), and
the solver-tier test grades the FDTD ``|S21|`` notch frequency against the
synthesis' prediction — a known-answer oracle, not an A/B comparison.  Fast
tier pins the committed fixture to the emitter (byte determinism) and the
recorded expectations to a fresh synthesis run.
"""
from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

import numpy as np
import pytest

from tests.conftest import requires_openems_bindings

REPO = Path(__file__).resolve().parents[2]
EX = REPO / "kicad_mcp" / "examples" / "phase_7c_openems"
BOARD = EX / "stub_notch.kicad_pcb"
EXPECTED = EX / "expected_stub_notch.json"

#: SR-1177 — the shared bindings gate. This was a module-local
#: ``pytest.mark.skipif(not <bindings>, …)``, and a ``skipif`` can only ever
#: *skip*: on a runner that is supposed to carry CSXCAD these tests vanished
#: silently and the lane read green. Absence is now a hard FAILURE under
#: ``KICAD_MCP_OPENEMS_REQUIRED=1`` (SR-1112's convention).
requires_openems = requires_openems_bindings


@pytest.fixture(scope="module")
def expected():
    return json.loads(EXPECTED.read_text())


def _fresh_result(expected):
    from kicad_mcp.authoring.distributed_elements import (
        synthesize_distributed_element,
    )
    return synthesize_distributed_element({
        "kind": "open_stub_notch", **expected["inputs"]})


def test_fixture_is_byte_deterministic(tmp_path: Path, expected):
    """Committed board == what the product emitter produces from the recorded
    inputs right now."""
    from kicad_mcp.authoring.distributed_elements import emit_microstrip_board

    out = tmp_path / "regen.kicad_pcb"
    emit_microstrip_board(_fresh_result(expected), out)
    assert out.read_text() == BOARD.read_text()


def test_expected_matches_fresh_synthesis(expected):
    r = _fresh_result(expected)
    assert expected["synthesized"]["stub"]["length_mm"] == \
        pytest.approx(r["stub"]["length_mm"])
    assert expected["synthesized"]["through_line"]["width_mm"] == \
        pytest.approx(r["through_line"]["width_mm"])
    assert expected["analytic_verification"]["notch_freq_err_pct"] < 0.5
    # The make script's docstring promise: fixture generated via product code.
    spec = importlib.util.spec_from_file_location(
        "make_stub_notch", EX / "make_stub_notch.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.F0_HZ == expected["inputs"]["frequency_hz"]
    assert expected["rig"] == mod.RIG == RIG
    assert expected["measured"] == mod.MEASURED


def test_the_recorded_reading_passes_the_criteria(expected):
    """The reading stored beside the fixture is one the gate passes — and the
    stored windows are the ones the gate has always had."""
    crit = expected["pass_criteria"]
    assert (crit["notch_freq_within_pct"], crit["notch_min_depth_db"]) == (6.0, 15.0)
    m = expected["measured"]["fixture"]
    assert abs(m["notch_err_pct"]) <= crit["notch_freq_within_pct"]
    assert m["depth_db"] >= crit["notch_min_depth_db"]
    assert abs(m["tail_slope_db"]) < 18.0
    assert max(m["max_s21_db"], m["max_s11_db"]) <= 0.5
    # every moved box read the same notch
    assert {b["notch_hz"] for b in expected["measured"]["moved_boxes"].values()
            } == {m["notch_hz"]}


def test_ports_sit_on_the_through_line(expected):
    p1, p2 = (p["at"] for p in expected["fdtd_ports"])
    assert p1[1] == pytest.approx(p2[1])            # same y — the trace row
    assert p2[0] - p1[0] > 20.0                     # spans the through line


def test_the_rig_solves_the_declared_laminate(expected, monkeypatch):
    """SR-3367: the fixture declares FR4 at Df 0.02, and the gate said it was
    graded on a lossy substrate, but ``run_two_port`` had no loss argument
    and every run's ``loss_model`` read ``lossless``. The rig now asks for the
    stackup's tan δ, pinned at the notch, and ``run_two_port`` has to hand all
    of it to ``simulate_ports`` (where substrate loss is opt-in, SR-593)."""
    from kicad_mcp.openems import run as run_mod
    from kicad_mcp.openems.return_path import run_two_port

    assert expected["inputs"]["stackup"]["loss_tangent"] == 0.02
    assert RIG["loss_tangent"] == "stackup"
    assert RIG["df_f0_hz"] == expected["inputs"]["frequency_hz"]

    seen = {}

    def fake_simulate_ports(pcb_path, ports, **kw):
        seen.update(kw)
        return {"ok": True}

    monkeypatch.setattr(run_mod, "simulate_ports", fake_simulate_ports)
    p1, p2 = (p["at"] for p in expected["fdtd_ports"])
    assert run_two_port(BOARD, port_a_mm=p1, port_b_mm=p2, **RIG)["ok"]
    assert seen["loss_tangent"] == "stackup"
    assert seen["df_f0_hz"] == 2.5e9
    assert seen["dielectric_model"] == "constant_kappa"
    # #103: the run is sized to the excitation, and the box is the default
    assert seen["excitation_multiple"] == 8
    assert "z_air_above_mm" not in seen and "z_air_below_mm" not in seen
    # and a caller that names no loss still gets the lossless default
    seen.clear()
    run_two_port(BOARD, port_a_mm=p1, port_b_mm=p2)
    assert seen["loss_tangent"] is None


def test_stackup_resolves():
    from kicad_mcp.analysis.impedance import parse_stackup
    su = parse_stackup(BOARD)
    assert [layer.kind for layer in su] == ["copper", "dielectric", "copper"]
    assert su[1].thickness_mm == pytest.approx(0.20)


@requires_openems
def test_stub_notch_meshes():
    from kicad_mcp.openems.export import export_to_csxcad
    model = export_to_csxcad(BOARD)
    assert set(model.layer_z_mm) >= {"F.Cu", "B.Cu"}


# --- the gate's reading and its rig ---------------------------------------------

#: The rig the gate solves (``run_two_port``). See the solver test's docstring
#: for why each value is what it is; ``boundary`` is SR-3352's. The laminate is
#: the one the board declares (SR-3367): ``loss_tangent="stackup"``, with tan δ
#: pinned at the notch frequency the gate grades (the default pin is the
#: sweep's centre, 5 GHz, and constant-κ rolls tan δ as 1/f, which would solve
#: Df 0.04 at the notch). Held equal to the make script's ``RIG`` (and so to
#: ``expected["rig"]``) by ``test_expected_matches_fresh_synthesis``.
#: #103: the box is ``simulate_ports``' default (at least 6 mm of z air each
#: side) and the budget is sized to the excitation (``excitation_multiple``),
#: not a fixed 30 000 steps.
RIG = {"f_max_hz": 10e9, "n_freq": 1001, "nr_timesteps": 10000,
       "excitation_multiple": 8, "boundary": "PML_8",
       "loss_tangent": "stackup", "df_f0_hz": 2.5e9}


def read_notch(result: dict, f0_hz: float) -> dict:
    """The notch off a solved ``|S21|``: its frequency (the minimum over
    1.2-3.5 GHz), its error against ``f0_hz`` and its depth below the
    0.5-1 GHz passband median."""
    f = np.asarray(result["freq_hz"])
    s21 = np.asarray(result["s_db"]["S21"])
    band = (f >= 1.2e9) & (f <= 3.5e9)
    i_notch = np.where(band)[0][int(np.argmin(s21[band]))]
    passband = float(np.median(s21[(f >= 0.5e9) & (f <= 1.0e9)]))
    return {"notch_hz": float(f[i_notch]),
            "notch_err_pct": float((f[i_notch] - f0_hz) / f0_hz * 100.0),
            "depth_db": passband - float(s21[i_notch])}


def grade_notch(result: dict, expected: dict) -> tuple[dict, list[str]]:
    """``(reading, misses)`` of a solved stub notch. The RUN is graded first
    (SR-3352: :func:`tests._fdtd_gate_health.run_health_misses`); a run that is
    not one to grade is not read."""
    from tests._fdtd_gate_health import run_health_misses

    misses = run_health_misses(result)
    if misses:
        return {}, misses
    crit = expected["pass_criteria"]
    f0 = expected["inputs"]["frequency_hz"]
    read = read_notch(result, f0)
    if abs(read["notch_err_pct"]) > crit["notch_freq_within_pct"]:
        misses.append(f"notch at {read['notch_hz'] / 1e9:.3f} GHz vs f0 "
                      f"{f0 / 1e9} GHz ({read['notch_err_pct']:+.2f} %)")
    if read["depth_db"] < crit["notch_min_depth_db"]:
        misses.append(f"notch only {read['depth_db']:.1f} dB below passband")
    return read, misses


_XY = r"\(xy (-?[\d.]+) (-?[\d.]+)\)"
_RECT = re.compile(r"\(pts " + " ".join([_XY] * 4) + r"\)")
_EDGE = re.compile(r'\(gr_line \(start (-?[\d.]+) (-?[\d.]+)\) '
                   r'\(end (-?[\d.]+) (-?[\d.]+)\)(?=[^\n]*"Edge\.Cuts")')


def moved_box(text: str, *, pour_in_mm: float = 0.0,
              outline_out_mm: float = 0.0) -> str:
    """The fixture board with its ground pour pulled in from where it is, or
    its ``Edge.Cuts`` rectangle (so the substrate, and the simulation box
    around it) pushed out. Strips and ports are not touched. These are the
    changes that tipped the MUR rig (SR-3352)."""
    def num(v: float) -> str:
        return f"{round(v, 6):g}"

    def rect(m: re.Match, grow: float) -> str:
        xs = [float(m.group(i)) for i in (1, 3, 5, 7)]
        ys = [float(m.group(i)) for i in (2, 4, 6, 8)]
        cx, cy = 0.5 * (min(xs) + max(xs)), 0.5 * (min(ys) + max(ys))
        pts = " ".join(f"(xy {num(x + (grow if x > cx else -grow))} "
                       f"{num(y + (grow if y > cy else -grow))})"
                       for x, y in zip(xs, ys, strict=True))
        return f"(pts {pts})"

    zone = text.index("(zone")
    out, n = _RECT.subn(lambda m: rect(m, -pour_in_mm), text[zone:])
    assert n == 2, n                       # the zone's outline and its fill
    text = text[:zone] + out
    edges = _EDGE.findall(text)
    assert len(edges) == 4, len(edges)
    xs = [float(v) for e in edges for v in (e[0], e[2])]
    ys = [float(v) for e in edges for v in (e[1], e[3])]
    cx, cy = 0.5 * (min(xs) + max(xs)), 0.5 * (min(ys) + max(ys))

    def edge(m: re.Match) -> str:
        x1, y1, x2, y2 = (float(g) for g in m.groups())
        d = outline_out_mm
        return (f"(gr_line (start {num(x1 + (d if x1 > cx else -d))} "
                f"{num(y1 + (d if y1 > cy else -d))}) "
                f"(end {num(x2 + (d if x2 > cx else -d))} "
                f"{num(y2 + (d if y2 > cy else -d))})")

    return _EDGE.sub(edge, text)


#: The boxes the rig has to survive besides the fixture's own (SR-3352). The
#: first two are the changes SR-3330 tried; under MUR the first went non-passive
#: and the second passed the old assertions while diverging.
MOVED_BOXES = {
    "pour_in_0p5": {"pour_in_mm": 0.5},
    "outline_out_0p5": {"outline_out_mm": 0.5},
    "outline_out_1p0": {"outline_out_mm": 1.0},
}


def _extent(text: str) -> tuple:
    zone = text.index("(zone")
    m = _RECT.search(text[zone:])
    pour = [float(g) for g in m.groups()]
    edges = _EDGE.findall(text)
    xs = [float(v) for e in edges for v in (e[0], e[2])]
    ys = [float(v) for e in edges for v in (e[1], e[3])]
    return ((min(pour[0::2]), min(pour[1::2]), max(pour[0::2]), max(pour[1::2])),
            (min(xs), min(ys), max(xs), max(ys)))


def test_moved_box_moves_the_pour_or_the_outline_and_nothing_else():
    text = BOARD.read_text()
    pour, outline = _extent(text)
    assert moved_box(text) == text or _extent(moved_box(text)) == (pour, outline)
    p_in, o_in = _extent(moved_box(text, pour_in_mm=0.5))
    assert o_in == outline
    assert p_in == pytest.approx((pour[0] + 0.5, pour[1] + 0.5,
                                  pour[2] - 0.5, pour[3] - 0.5))
    p_out, o_out = _extent(moved_box(text, outline_out_mm=1.0))
    assert p_out == pour
    assert o_out == pytest.approx((outline[0] - 1.0, outline[1] - 1.0,
                                   outline[2] + 1.0, outline[3] + 1.0))

    def strips(t: str) -> list[str]:
        return [ln for ln in t.splitlines() if '"F.Cu"' in ln]

    for kw in MOVED_BOXES.values():
        assert strips(moved_box(text, **kw)) == strips(text)


#: What the gate's rig read under MUR on 2026-12-07/08 (SR-3352), one solve
#: each: the fixture, and the two boxes SR-3330 tried — lossless (the rig as it
#: was) and with the laminate's declared loss. Engine health and the largest
#: S-parameter sample, as the runs returned them.
MUR_RUNS_3352 = {
    "fixture": {"verdict": "ringing", "healthy": True, "tail_slope_db": 0.05,
                "max_s21_db": -0.007, "max_s11_db": -0.035},
    "pour_in_0p5": {"verdict": "rising", "healthy": None, "tail_slope_db": 30.18,
                    "max_s21_db": 1.176, "max_s11_db": 0.725},
    "outline_out_0p5": {"verdict": "rising", "healthy": None,
                        "tail_slope_db": 40.75,
                        "max_s21_db": 0.219, "max_s11_db": 0.229},
    "pour_in_0p5_lossy": {"verdict": "rising", "healthy": None,
                          "tail_slope_db": 27.21,
                          "max_s21_db": -0.068, "max_s11_db": -0.561},
    "outline_out_0p5_lossy": {"verdict": "rising", "healthy": None,
                              "tail_slope_db": 29.72,
                              "max_s21_db": -0.661, "max_s11_db": -0.88},
}
#: The diverging ones, and which of them ``max S <= +0.5 dB`` let through.
_DIVERGING = {"pour_in_0p5": False, "outline_out_0p5": True,
              "pour_in_0p5_lossy": True, "outline_out_0p5_lossy": True}


def _as_result(run: dict) -> dict:
    return {"s_db": {"S21": [run["max_s21_db"]], "S11": [run["max_s11_db"]]},
            "engine_health": {"parsed": True, "verdict": run["verdict"],
                              "healthy": run["healthy"],
                              "tail_slope_db": run["tail_slope_db"],
                              "last_timestep": 30000}}


def test_the_health_check_fails_the_diverging_runs_the_old_gate_let_through():
    """SR-3352: the gate's only rig check was ``max S <= +0.5 dB``. Of the four
    diverging MUR runs measured (energy 27-41 dB back up), that fails ONE
    (+1.176 dB) and passes three — with the laminate's loss in, a diverging
    run's spectrum does not even come near 0 dB. The health check fails all
    four on the engine's energy tail, and passes the run that was fine."""
    from tests._fdtd_gate_health import run_health_misses

    def old_check(run: dict) -> bool:
        return run["max_s21_db"] <= 0.5 and run["max_s11_db"] <= 0.5

    assert old_check(MUR_RUNS_3352["fixture"])
    assert {k: old_check(MUR_RUNS_3352[k]) for k in _DIVERGING} == _DIVERGING
    assert run_health_misses(_as_result(MUR_RUNS_3352["fixture"])) == []
    for name, old_passed in _DIVERGING.items():
        misses = run_health_misses(_as_result(MUR_RUNS_3352[name]))
        assert any("engine energy rising" in m for m in misses), (name, misses)
        # what the old check let through fails on the energy alone
        assert any("non-passive" in m for m in misses) is not old_passed


#: Energy tails of healthy PML_8 solves of this gate (SR-3352): the largest and
#: smallest of 23, and the four repeated lossless ones that the engine flagged
#: ``rising`` the first time and ``ringing`` the second, spectrum unchanged.
_HEALTHY_PML_TAILS = (-3.28, -2.66, -1.99, 0.3, 1.26, 1.61, 2.44, 2.99)


def test_the_health_check_does_not_fail_a_wobbling_plateau():
    """The engine's ``rising`` flag is a tail over +1 dB between energy
    samples taken on a wall-clock cadence. On this board the same solve read
    +1.61 dB and then -1.99 dB, so the flag alone is not a verdict; the check
    fails a tail of 18 dB or more and passes these."""
    from kicad_mcp.openems.sparams import RISING_TAIL_MAX_DB
    from tests._fdtd_gate_health import run_health_misses

    assert RISING_TAIL_MAX_DB == 18.0
    for tail in _HEALTHY_PML_TAILS:
        run = {"verdict": "rising" if tail > 1.0 else "ringing",
               "healthy": None if tail > 1.0 else True, "tail_slope_db": tail,
               "max_s21_db": -0.007, "max_s11_db": -0.016}
        assert run_health_misses(_as_result(run)) == [], tail
    assert max(_HEALTHY_PML_TAILS) < RISING_TAIL_MAX_DB < min(
        MUR_RUNS_3352[k]["tail_slope_db"] for k in _DIVERGING)


@pytest.mark.parametrize("verdict", ["undersampled", "coverage_unknown",
                                     "under_integrated", "aborted"])
def test_the_health_check_fails_a_run_with_no_evidence(verdict):
    from tests._fdtd_gate_health import run_health_misses

    run = {"verdict": verdict, "tail_slope_db": None, "max_s21_db": -0.1,
           "max_s11_db": -0.1,
           "healthy": False if verdict in ("under_integrated", "aborted") else None}
    assert run_health_misses(_as_result(run))
    assert run_health_misses({"s_db": {"S21": [-0.1]}})      # no engine log


# --- solver tier --------------------------------------------------------------

def _solve(board: Path, expected: dict) -> dict:
    from kicad_mcp.openems.return_path import run_two_port
    from tests._fdtd_gate_health import health_record

    p1, p2 = (p["at"] for p in expected["fdtd_ports"])
    w = expected["synthesized"]["through_line"]["width_mm"]
    r = run_two_port(board, port_a_mm=p1, port_b_mm=p2, port_width_mm=w, **RIG)
    assert r["ok"], r.get("error")
    f0 = expected["inputs"]["frequency_hz"]
    loss = r.get("loss_model") or {}
    # shown by ``pytest -rA``: the reading and the run it came from
    print("STUB_NOTCH_RUN " + json.dumps(
        {"board": board.name, **read_notch(r, f0), **health_record(r),
         "loss_tangent": loss.get("loss_tangent"),
         "lossless": loss.get("lossless")}))
    # SR-3367: the solve carried the laminate the fixture declares
    assert loss.get("lossless") is False, loss
    assert loss.get("loss_tangent") == pytest.approx(
        expected["inputs"]["stackup"]["loss_tangent"]), loss
    return r


@pytest.mark.openems
@requires_openems
def test_stub_notch_fdtd_frequency(expected):
    """STUDY GATE (issue SR-95): the FDTD |S21| notch lands where the synthesis
    said it would — within ``notch_freq_within_pct`` of f0, and at least
    ``notch_min_depth_db`` below the low-band passband.  Quiet box only
    (~2–4 min).

    f_max is 10 GHz — the configuration the return-path study validated for
    this board class.  MUR stability is config+board coupled: the plane-pair
    cavity studies run at 4 GHz (5 GHz destabilized them), but a *thin-trace
    microstrip* board at 4 GHz meshes at λ/50 = 0.71 mm — coarser than the
    0.33 mm trace — and goes numerically unstable the other way (measured
    here: energy grew 1e-13 → 1e+5 on the return-path solid control at
    4 GHz, S21 = +15 dB).  At 10 GHz the λ/50 cell (0.29 mm) resolves the
    trace and the rig is the validated one.

    **Boundary (SR-3352): PML_8, not MUR.** Until SR-3352 this rig was MUR, with
    ``nr_timesteps`` cut from 60000 to 30000 in SR-3037 because the MUR run
    diverged past that. It was one box from diverging at 30000 too: with the
    ground pour 0.5 mm in, or the outline 0.5 mm out — the copper the notch
    depends on untouched — the energy climbed 30 and 41 dB back to the
    excitation peak. Measured 2026-12-07/08, one solve at a time (fixture /
    pour in 0.5 / outline out 0.5 / outline out 1.0; energy tail in dB, ``R``
    = the engine said ``rising``, i.e. over +1 dB):

        rig                          tails                        notch     depth
        MUR, lossless, 30k (old)     +0.05  +30.2R +40.8R  -      +0.62 %   54 dB
        MUR, lossy, 30k              -      +27.2R +29.7R  -      +0.62 %   25 dB
        PML_8, lossless, 30k (THIS)  +1.6R  +0.3   +1.3R  -0.3    +1.02 %   46.6-48.3 dB
          the same four, again       -2.0   -0.9   -2.2   -2.7    +1.02 %   46.6-48.3 dB
        PML_8, lossless, 60k         +2.4R  +2.0R   0.0   -3.3    +1.02 %   47.4-48.1 dB
        PML_8, lossless, 200k        -2.2   -      -      -       +1.02 %   48.1 dB
        PML_8, lossless, 15 mm air   +2.3R  -      +1.2R  -       +1.02 %   46.7-48.3 dB
        PML_8, lossy, 30k            -0.6   -1.4   -0.6   -1.1    +1.02 %   25.3-25.4 dB
          the same four, again       -0.5   +0.1   -0.8   +3.0R   +1.02 %   25.3-25.4 dB

    PML_8 stops the divergence: on all 23 PML solves max S is +0.03 dB or
    less, the tail is within -3.3..+3.0 dB, and the notch is the same bin on
    every box. Loss alone does not (MUR with the laminate's loss still
    diverges — and passes ``max S <= +0.5 dB`` while doing it). What PML does
    not give is a run that rings down: the energy sits at -25..-30 dB through
    200 000 steps and wobbles by 2-3 dB, with or without loss. The engine
    samples it on a wall-clock cadence, so the SAME solve — same spectrum to
    the last digit — reads a different tail each time (the repeated rows), and
    its ``rising`` flag (over +1 dB) fired on 7 of the 23. That flag is
    therefore not what this gate asks; see ``tests/_fdtd_gate_health.py``. A
    longer window, a wider air margin and the laminate's loss were each tried
    and none was kept: none changes the notch or steadies the tail.

    The READING moved with the boundary: 2.5156 GHz (+0.62 %) and 54.2 dB
    under MUR, 2.5255 GHz (+1.02 %) and 48.3 dB under PML_8 — one bin of the
    9.9 MHz grid. (SR-3330 then put the outline 0.5 mm outside the pour: the
    same notch, 46.65 dB — that table's "outline out 0.5" column.)
    ``nr_timesteps`` stays 30000.

    **SR-3414: the mesher puts a line on every metal edge.** Until then the
    sliver merge had averaged three of this board's edge lines 7.1 um off
    their edges (the through line's side, the stub's open end, one x edge).
    Same rig, same 350 625 cells, solved 2026-12-08: 2.5354 GHz (+1.42 %) and
    43.00 dB on the fixture, 43.44 / 43.06 / 43.08 dB on the three moved boxes
    — one bin up and 3.6 dB shallower than the row above, tails -0.5..-1.3 dB.
    That was the reading until SR-3160.

    **SR-3160: the lines are sized with the copper's thickness.** The synthesis
    took its eps_eff from the thin-strip form (3.3084 here); it is
    Hammerstad-Jensen's with the 35 um in it now (3.1821), so the stub and
    both launches are 1.97 % longer. Same rig (360 045 cells on the longer
    board), solved 2026-12-10: 2.4859 GHz (-0.56 %) and 42.80 dB on the
    fixture, 42.65 / 42.95 / 43.00 dB at the same bin on the three moved
    boxes, tails -2.95..+1.18 dB. The notch came down by the 1.98 % the stub
    grew. This rig draws its PEC copper as a 35 um slab (one cell), so the
    thickness is on both sides of the comparison; at one cell it cannot say
    which form is right — a line resolved to 10 cells in the copper does
    (``test_eps_eff_thick_copper_3160.py``). That was the reading until
    SR-3367.

    **Loss (SR-3367).** Every row above is lossless: ``run_two_port`` passed no
    loss on, although the fixture declares FR4 at Df 0.02 (the "lossy" rows
    of the first table were a local pass-through with tan δ pinned at the
    5 GHz sweep centre, which under constant-κ is Df 0.04 at the notch). The
    rig now solves the declared Df pinned at f0. Same board, mesher and
    cells as the SR-3160 row, solved 2026-12-12, one solve each, 31-36 s at
    309-343 MC/s, 1-min load 2.8-4.5 at start: fixture / pour in 0.5 /
    outline out 0.5 / out 1.0 all at 2.4859 GHz (-0.56 %), 29.46 / 29.37 /
    29.44 / 29.44 dB deep (lossless 42.80 / 42.65 / 42.95 / 43.00), max S
    -0.33 dB, tails -1.83..+1.03 dB. The notch frequency did not move; the
    depth is ~13.4 dB shallower than lossless and still clears 15 dB by
    14.4 dB. (On the SR-3330 board before SR-3414 and SR-3160 the same lossy rig
    read 2.5255 GHz and 31.03-31.23 dB.) That was the reading until #103.

    **The box (#103).** Until #103 ``simulate_ports`` gave this board 2 mm of
    air above and 0.5 mm below, and the ``PML_8`` absorber (5.7 mm of graded
    cells on the 6 mm box, 0.87 mm under the board on the old one) reached
    through the ground plane, the laminate and the trace: every run above
    rang at -25..-30 dB and never decayed. The default is now at least 6 mm
    each side, a box whose absorber is deeper than its z air is refused, and
    the rig sizes its run to the excitation (6 050 steps, ``excitation_multiple``
    8) instead of a fixed 30 000. Solved 2026-12-14, one solve each under the
    box's shared solver lock: 720 090 cells on the fixture, every run
    ``decayed`` (-40.1..-41.0 dB at 17 161-17 554 steps, tails -10.0..-12.5 dB),
    the notch at 2.4859 GHz (-0.56 %) on all four boxes, 27.36-27.42 dB deep,
    max |S21| -0.28 dB. The notch did not leave its bin; the depth is 2 dB
    shallower.

    **The x/y air (#185).** The 8 outermost x/y cells were 5.40-5.50 mm deep
    in the 5 mm ``air_margin_mm``, so the absorber reached into the board.
    Under ``PML_N`` ``simulate_ports`` now widens the x/y air to 9 background
    cells (12.86 mm here; 828 000 cells on the fixture). Solved 2026-12-15, one
    solve each: every run ``decayed`` (-40.0..-40.8 dB), the notch at 2.4859
    GHz on all four boxes, 27.36-27.86 dB deep. ``MEASURED`` in the make
    script is this reading.

    **The run is graded before the notch (SR-3352).** The old rig check was
    ``max S <= +0.5 dB`` alone; :func:`grade_notch` now asks
    :func:`tests._fdtd_gate_health.run_health_misses` first, which fails an
    energy tail of 18 dB or more whatever the spectrum shows. The pass
    criteria (6 %, 15 dB, +0.5 dB) are unchanged."""
    r = _solve(BOARD, expected)
    read, misses = grade_notch(r, expected)
    assert not misses, f"{misses} (read: {read})"


@pytest.mark.openems
@requires_openems
@pytest.mark.parametrize("name", sorted(MOVED_BOXES))
def test_stub_notch_rig_survives_a_moved_box(name, expected, tmp_path: Path):
    """SR-3352: the same gate, on the fixture with its ground pour pulled in or
    its outline pushed out. The copper the notch depends on is untouched, so
    the run has to stay healthy and the notch has to stay where the fixture's
    is — a rig that only works for one box is grading the box."""
    board = tmp_path / f"stub_notch_{name}.kicad_pcb"
    board.write_text(moved_box(BOARD.read_text(), **MOVED_BOXES[name]))
    r = _solve(board, expected)
    read, misses = grade_notch(r, expected)
    assert not misses, f"{misses} (read: {read})"
