"""Issue SR-91 — return-path / reference-plane-slot field validation.

Fast pure-math tests for the S21 comparison helpers (default suite, no solver)
plus the one ``@pytest.mark.openems`` end-to-end point: a two-port FDTD over the
solid / slot / bridged boards showing the slot adds insertion loss and the slot
bridge recovers it. The tight numbers live in the verdict doc
``design/openems_return_path_2026-07-13.md``; this is a harness sanity check.

Fixtures (deterministic emitter + geometry/meshability self-checks) live in
``test_openems_field_scaffolds.py``; the study logic is in
``kicad_mcp.openems.return_path``.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from kicad_mcp.openems.return_path import (
    compare_insertion_loss,
    run_two_port,
    s21_db_at,
)
from kicad_mcp.openems.sparams import health_verdict
from tests._fdtd_gate_health import assert_run_healthy
from tests.conftest import requires_openems_bindings

REPO = Path(__file__).resolve().parents[2]
EX = REPO / "kicad_mcp" / "examples" / "phase_7c_openems"

#: SR-1177 — the shared bindings gate. This was a module-local
#: ``pytest.mark.skipif(not <bindings>, …)``, and a ``skipif`` can only ever
#: *skip*: on a runner that is supposed to carry CSXCAD these tests vanished
#: silently and the lane read green. Absence is now a hard FAILURE under
#: ``KICAD_MCP_OPENEMS_REQUIRED=1`` (SR-1112's convention).
requires_openems = requires_openems_bindings


def _synth_result(freq_hz, s21_db):
    return {"freq_hz": list(freq_hz), "s_db": {"S21": list(s21_db)},
            "ok": True, "driven_port": 0}


# --- pure-math helpers (no solver) ------------------------------------------

def test_s21_db_at_picks_nearest_sample():
    f = np.linspace(1e8, 1e10, 100)
    s = -f / 1e9            # monotone, easy to check
    r = _synth_result(f, s)
    assert s21_db_at(r, 5e9) == pytest.approx(-5.0, abs=0.1)


def test_compare_insertion_loss_sign_and_worst():
    """Excess loss is positive where the discontinuity transmits less, and
    `worst` finds the largest gap."""
    f = np.linspace(1e8, 1e10, 200)
    control = _synth_result(f, np.full_like(f, -0.5))         # flat, near-lossless
    # discontinuity: a notch that deepens toward a dip at 6 GHz
    disc = _synth_result(f, -0.5 - 8.0 * np.exp(-((f - 6e9) / 5e8) ** 2))
    out = compare_insertion_loss(control, disc, spot_freqs_hz=[1e9, 6e9])
    spot_1g = next(s for s in out["spots"] if s["f_hz"] == 1e9)
    spot_6g = next(s for s in out["spots"] if s["f_hz"] == 6e9)
    assert spot_1g["excess_loss_db"] == pytest.approx(0.0, abs=0.2)   # no notch at 1 GHz
    assert spot_6g["excess_loss_db"] > 5.0                            # deep at 6 GHz
    assert out["worst"]["f_hz"] == pytest.approx(6e9, abs=1e8)
    assert out["worst"]["excess_loss_db"] > 7.0


def test_compare_insertion_loss_zero_for_identical():
    f = np.linspace(1e8, 1e10, 50)
    s = -np.sqrt(f / 1e9)
    r = _synth_result(f, s)
    out = compare_insertion_loss(r, r, spot_freqs_hz=[2e9, 8e9])
    assert all(abs(sp["excess_loss_db"]) < 1e-6 for sp in out["spots"])
    assert abs(out["worst"]["excess_loss_db"]) < 1e-6


# --- solver tier: slot degrades S21, bridge recovers it ---------------------

@pytest.mark.openems
@requires_openems
def test_slot_degrades_and_bridge_recovers():
    """PRIMARY field validation (issue SR-91): a two-port sweep over the A/B/C set.
    The slot in the reference plane forces a return-current detour → excess
    insertion loss vs the solid control; the slot bridge (F.Cu GND jumper + stitch
    vias) recovers most of it. Loose, deterministic harness check — tight numbers
    in the verdict doc.

    Rig (issue SR-727 — do not "simplify" either knob):

    * **PML_8, not MUR.** MUR is measured unstable on the two slotted boards:
      energy decays to −24 dB, then climbs 21 orders of magnitude, and the run
      reports S21 = +16 dB. The excess loss between two such spectra was
      −10.4 dB — a wrong-signed number that read as "the slot transmits
      better".
    * **Per-board budgets (SR-2287), and never 60 k.** The engine stops at the
      −40 dB end criteria, so a cap above a board's decay costs nothing.

      - **Slotted boards: a 1 M cap, and they must reach ``decayed``.** The
        slot board decays at ~174–181 k. The BRIDGED board took **474 606**,
        **576 147** and **491 436** steps in three identical solves
        (2026-10-30). The
        engine samples energy on a wall-clock cadence, and this tail hovers
        at −38…−40 dB, so where it crosses the end criteria moves with box
        load. The excitation is 8 606 steps, so even the shorter run is
        ≈ 55×. At 200 k the bridged board stopped ``ringing`` near −26 dB,
        leaving truncation ripple in a narrow S21 spike at 3.50–3.55 GHz:
        +0.586 dB at 199 k, on a structure that cannot gain. Re-graded from
        one decayed solve's port time series cut at each length, the spike
        runs +0.62 dB at 190 k, first drops under the 0.5 dB bar at ~256 k,
        and reaches +0.05…+0.10 dB once decayed. It went unseen until SR-2197
        stopped striding ``s_db`` to ~60 points, because the stride stepped
        over the spike (+0.024 dB at ``[::13]``).
      - **Solid control: 200 k, and it is NOT asked to decay.** At 200 k it
        ends ``ringing`` or ``rising`` at −31.6…−36.2 dB, passive (+0.03 dB). Given 600 k it
        still never reaches −40 dB: it ran all 597 870 steps, ended at −35.4 dB
        with a ``rising`` tail, and stayed passive (max +0.05 dB). More steps
        buy it nothing, so it keeps the SR-727 budget.

      Don't lower the slotted boards' cap to "speed the test up": the
      passivity check would go back to grading ripple."""
    exp = json.loads((EX / "expected_return_path.json").read_text())
    p1 = exp["fdtd_ports"]["P1"]["at_mm"]
    p2 = exp["fdtd_ports"]["P2"]["at_mm"]
    w = exp["inputs"]["trace_width_mm"]

    def run(board, *, nr_timesteps, must_decay):
        r = run_two_port(EX / board, port_a_mm=p1, port_b_mm=p2, port_width_mm=w,
                         f_max_hz=10e9, n_freq=801, boundary="PML_8",
                         nr_timesteps=nr_timesteps)
        assert r["ok"], r.get("error")
        # Issue SR-727: grade the *run* before grading the physics. A diverging
        # solve reports passive gain (measured: slot S21 +16 dB), and excess
        # loss computed from two such spectra is a plausible-looking number
        # with the wrong sign — the failure this test shipped for 17 days.
        hv = health_verdict(r)
        assert hv["trusted"], f"{board}: untrusted solver run — {hv['reasons']}"
        assert_run_healthy(r)       # #257: the gate rule (no-evidence refused)
        # SR-2287: a `ringing` run is trusted, but its spectrum carries truncation
        # ripple, and on the slotted boards that ripple is enough to fail
        # passivity. Ask them for the decay outright, so a budget that is too
        # short fails here and names the cause, rather than as a passivity
        # reading.
        assert not must_decay or hv["engine_verdict"] == "decayed", (
            f"{board}: engine {hv['engine_verdict']!r} at "
            f"{(r.get('engine_health') or {}).get('last_timestep')} steps — "
            "raise nr_timesteps until it decays (SR-2287)")
        return r

    solid = run("return_path_solid.kicad_pcb",
                nr_timesteps=200_000, must_decay=False)
    slot = run("return_path_slot.kicad_pcb",
               nr_timesteps=1_000_000, must_decay=True)
    bridged = run("return_path_bridged.kicad_pcb",
                  nr_timesteps=1_000_000, must_decay=True)

    # Graded at 10 GHz, the top of the band, where the return-current detour's
    # ωL is largest and the effect is monotone (0.0 → 0.2 → 0.6 → 1.8 → 14.5 dB
    # at 1/4/6/8/10 GHz). NOT on the band `worst` (issue SR-727): with the run
    # stable enough to resolve it, the slot's own ~3.3 GHz resonance is a narrow
    # high-Q notch whose depth moves with integration length, so `worst` grades
    # the sampling grid rather than the physics.
    def excess_at_10g(disc):
        return compare_insertion_loss(
            solid, disc, spot_freqs_hz=[10e9])["spots"][0]["excess_loss_db"]

    # Measured, slot / bridged:
    #   2026-07-31 (SR-727, PML_8 at 5 mm of x/y air)     14.513 / 2.388
    #   2026-12-15, #103's 6 mm z box, 5 mm x/y           10.829 / 2.704
    #   2026-12-15 (#185, x/y air widened to 12.86 mm)   10.841 / 2.704
    # The move is the tree's since 2026-07-31, #103's z box among it, not
    # #185's: on the #103 box all three boards already decay (solid 13 140,
    # slot 28 908, bridged 23 808 steps) and widening the x/y air (the PML_8
    # had been 4.90-5.10 mm deep in 5 mm, over the board's edge) moves the
    # slot by +0.012 dB and the bridged board by nothing (solid 14 016, slot
    # 26 572, bridged 23 994 steps). The budgets below were sized on the old
    # box's tails and are kept.
    slot_excess = excess_at_10g(slot)
    bridged_excess = excess_at_10g(bridged)
    # The slot heavily degrades transmission, and the bridge recovers most of it.
    assert slot_excess > 5.0, slot_excess
    assert bridged_excess < slot_excess / 2.0, (bridged_excess, slot_excess)
