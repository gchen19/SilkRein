"""Phase 16 B1 — placement-dependent decap mounting inductance + the
proxy-vs-PDN-oracle validation gate.

A decap's mounting loop inductance ``L_mount`` (IC power pin → cap → ground via →
plane) is the placement-dependent part of its ESL. This module's
``mounting_loop_inductance`` is the fast closed form; ``analyze_ac_pdn`` /
``analyze_pdn_impedance`` is the cheap analytic PDN oracle it feeds.

**The finding this file encodes** (Phase-15 discipline: validate the proxy
against the oracle *before* it drives placement):

1. The physics is real and wired — L_mount monotonically raises the PDN
   oracle's peak |Z|, and a *near* decap bank beats a *far* one (the acid test).
2. A scalar reduction of L_mount **does** rank-predict the oracle: the parallel
   effective L reads Spearman ρ = 0.93. This file used to assert the opposite
   (ρ ≈ 0.1, "a RUDY-style trap"). That was the sweep grid: the peak is a sharp
   anti-resonance, and at 80 points per decade its sampled height was mostly
   where the grid fell. Peaks are refined since #285, and a 100 000 point per
   decade sweep of the same placements gives the same 0.93.
3. The analytic oracle is itself cheap (~1.5 ms/eval with refined peaks), so a
   placement objective can still evaluate the analytic |Z| directly.

See ``design/phase16_b1_lmount_pdn_validation_2026-06-04.md``.
"""
from __future__ import annotations

import math
import random
import time
from pathlib import Path

import numpy as np
import pytest

from kicad_mcp.analysis.ac_pdn import (
    analyze_ac_pdn, analyze_pdn_impedance, default_cap_model,
    mounted_cap_esl, mounting_loop_inductance,
)


# --- closed-form physics ---------------------------------------------------

def test_mounting_inductance_monotonic_in_distance():
    base = mounting_loop_inductance(2.0, 2.0)
    assert mounting_loop_inductance(4.0, 2.0) > base   # farther pin → more loop
    assert mounting_loop_inductance(2.0, 4.0) > base   # farther via → more loop
    # Zero horizontal run ⇒ only the (small) via term remains.
    assert mounting_loop_inductance(0.0, 0.0) < base


def test_plane_depth_is_a_lever():
    """A 2-layer board (return on the far copper) has a far larger loop than a
    4-layer board with an inner plane right under the surface."""
    four_layer = mounting_loop_inductance(3.0, 2.0, plane_depth_mm=0.2)
    two_layer = mounting_loop_inductance(3.0, 2.0, plane_depth_mm=1.6)
    assert two_layer > 4.0 * four_layer


def test_mounted_cap_esl_adds_to_body():
    body_esr, body_esl, _ = default_cap_model("0402")
    eff = mounted_cap_esl("0402", 3.0, 2.0)
    assert eff == pytest.approx(body_esl + mounting_loop_inductance(3.0, 2.0))
    assert eff > body_esl


# --- the analytic oracle responds to L_mount -------------------------------

_CAPS = [("0402", 100e-9), ("0603", 1e-6), ("0805", 10e-6)]
_VRM = {"r": 2e-3, "l": 2e-9}
_F0, _F1 = 1e5, 5e8
_PLANE_DEPTH = 0.2


def _peak_z(geoms, *, plane_cap_f=2e-9):
    caps = []
    for (pkg, c), (d_pin, d_via) in zip(_CAPS, geoms):
        esr, esl_body, _ = default_cap_model(pkg)
        esl = esl_body + mounting_loop_inductance(d_pin, d_via, plane_depth_mm=_PLANE_DEPTH)
        caps.append({"c": c, "esr": esr, "esl": esl})
    return analyze_pdn_impedance(
        caps=caps, v_ripple_v=0.05, i_transient_a=2.0, vrm=_VRM,
        plane_cap_f=plane_cap_f, f_start_hz=_F0, f_stop_hz=_F1,
        points_per_decade=80)["peak"]["z_ohm"]


def test_single_cap_peak_rises_with_distance():
    esr, esl, _ = default_cap_model("0402")

    def peak(d):
        e = esl + mounting_loop_inductance(d, d, plane_depth_mm=_PLANE_DEPTH)
        return analyze_pdn_impedance(
            caps=[{"c": 100e-9, "esr": esr, "esl": e}], v_ripple_v=0.05,
            i_transient_a=2.0, vrm=_VRM, f_start_hz=_F0, f_stop_hz=_F1)["peak"]["z_ohm"]

    assert peak(0.5) < peak(2.0) < peak(8.0)   # the oracle sees the loop


def test_near_bank_beats_far_bank_acid():
    """Coordinated: a tight decap bank has a much lower peak |Z| than a loose
    one — the signal a placement objective is after is genuinely there."""
    near = _peak_z([(0.5, 0.5)] * 3)
    far = _peak_z([(8.0, 6.0)] * 3)
    assert near < 0.5 * far


# --- THE GATE: which scalar L_mount proxy predicts the oracle ---------------

def _spearman(xs, ys):
    def ranks(v):
        order = sorted(range(len(v)), key=lambda i: v[i])
        rk = [0.0] * len(v)
        i = 0
        while i < len(v):
            j = i
            while j + 1 < len(v) and v[order[j + 1]] == v[order[i]]:
                j += 1
            for k in range(i, j + 1):
                rk[order[k]] = (i + j) / 2.0
            i = j + 1
        return rk
    rx, ry = ranks(xs), ranks(ys)
    n = len(xs)
    mx, my = sum(rx) / n, sum(ry) / n
    cov = sum((rx[i] - mx) * (ry[i] - my) for i in range(n))
    sx = math.sqrt(sum((rx[i] - mx) ** 2 for i in range(n)))
    sy = math.sqrt(sum((ry[i] - my) ** 2 for i in range(n)))
    return cov / (sx * sy) if sx and sy else 0.0


def _scalar_proxies(geoms):
    Ls = []
    for (pkg, c), (d_pin, d_via) in zip(_CAPS, geoms):
        _, esl_body, _ = default_cap_model(pkg)
        Ls.append(esl_body + mounting_loop_inductance(d_pin, d_via, plane_depth_mm=_PLANE_DEPTH))
    cs = [c for _, c in _CAPS]
    return {
        "parallel_L": 1.0 / sum(1.0 / L for L in Ls),
        "sum_L": sum(Ls),
        "max_L": max(Ls),
        "hf_cap_L": Ls[0],
        "sqrt_LC_max": max(math.sqrt(L / c) for L, c in zip(Ls, cs)),
    }


def test_parallel_inductance_ranks_the_oracle():
    """Across independent placements the parallel effective L ranks the oracle
    peak |Z| (ρ = 0.93) and is the best of the scalars; the largest single L
    does not (0.33). Measured on unrefined peaks every one of them read ρ < 0.15
    and the proxy was refuted on that (#285)."""
    rng = random.Random(42)
    rows = []
    for _ in range(80):
        geoms = [(rng.uniform(0.5, 8.0), rng.uniform(0.5, 6.0)) for _ in _CAPS]
        rows.append((_scalar_proxies(geoms), _peak_z(geoms)))
    oracle = [r[1] for r in rows]
    rhos = {k: abs(_spearman([r[0][k] for r in rows], oracle))
            for k in rows[0][0]}
    assert max(rhos, key=rhos.get) == "parallel_L", rhos
    assert rhos["parallel_L"] > 0.85 and rhos["max_L"] < 0.5, rhos


# --- the analytic oracle is cheap enough to BE the objective ----------------

def _reference_loop():
    """Fixed work of the oracle's kind (small complex numpy arrays, bisected), so
    a slow machine slows both alike."""
    lo, hi = np.log([1e4, 1e6, 1e8]), np.log([1e6, 1e8, 1e9])
    for _ in range(150):
        mid = 0.5 * (lo + hi)
        w = np.exp(mid)
        above = np.abs(1.0 / (0.01 + 1j * (w * 1e-9 - 1.0 / (w * 1e-7)))) > 1.0
        lo, hi = np.where(above, mid, lo), np.where(above, hi, mid)
    return hi


def test_analytic_oracle_is_cheap(record_property):
    """One oracle call costs at most four reference loops: usable in a placement
    loop. It measures 1.3-1.7 of them, about 1.8 ms where the loop takes 1.3 ms.

    A ratio and not milliseconds (#624): hosted runners differ by several times,
    and a fixed 5 ms went red on the slow ones with nothing wrong in the code."""
    caps = [(2.0, 2.0), (3.0, 2.0), (4.0, 3.0)]

    def cpu_ms(fn, calls):
        t = time.process_time()
        for _ in range(calls):
            fn()
        return (time.process_time() - t) / calls * 1e3

    def oracle():
        return _peak_z(caps)

    oracle()  # warm-up: the first call pays one-off setup
    _reference_loop()
    # Alternated, so a change of clock speed reaches both; best round of each.
    rounds = [(cpu_ms(oracle, 25), cpu_ms(_reference_loop, 15)) for _ in range(4)]
    per, ref = (min(r) for r in zip(*rounds, strict=True))
    note = f"oracle {per:.2f} ms, reference {ref:.2f} ms, ratio {per / ref:.2f}"
    record_property("oracle_cost", note)  # in the junit report of a green run too
    assert per < 4.0 * ref, f"{note} (rounds, ms: {rounds})"


# --- the board cap-model geometry hook (default-off byte-identical) ---------

def _write_pdn_board(path: Path, caps) -> None:
    fps = []
    for i, (ref, value, lib) in enumerate(caps):
        x = 20 + i * 5
        fps.append(
            f'\t(footprint "{lib}" (layer "F.Cu") (at {x} 20)\n'
            f'\t\t(property "Reference" "{ref}" (at 0 -1 0) (layer "F.SilkS"))\n'
            f'\t\t(property "Value" "{value}" (at 0 1 0) (layer "F.SilkS"))\n'
            f'\t\t(pad "1" smd rect (at -0.5 0) (size 0.6 0.6) (layers "F.Cu") (net 1 "+3V3"))\n'
            f'\t\t(pad "2" smd rect (at 0.5 0) (size 0.6 0.6) (layers "F.Cu") (net 2 "GND")))'
        )
    pcb = "\n".join([
        "(kicad_pcb", '\t(version 20241229)', '\t(generator "kmcp_test")',
        '\t(general (thickness 1.6))', '\t(paper "A4")',
        '\t(net 0 "")', '\t(net 1 "+3V3")', '\t(net 2 "GND")', *fps, ")",
    ]) + "\n"
    path.write_text(pcb)


def test_board_geometry_hook_raises_esl(tmp_path):
    pcb = tmp_path / "pdn.kicad_pcb"
    _write_pdn_board(pcb, [("C1", "100nF", "Capacitor_SMD:C_0402_1005Metric")])
    base = analyze_ac_pdn(pcb, "+3V3", v_ripple_v=0.05, i_transient_a=1.0,
                          include_plane_cap=False)
    mounted = analyze_ac_pdn(pcb, "+3V3", v_ripple_v=0.05, i_transient_a=1.0,
                             include_plane_cap=False,
                             cap_geometry={"C1": {"pin_to_cap_mm": 6.0,
                                                  "cap_to_via_mm": 4.0}})
    c_base = base["branches"]["caps"][0]
    c_mnt = mounted["branches"]["caps"][0]
    assert c_base["source"] == "default"
    assert c_mnt["source"] == "mounted"
    assert c_mnt["esl_h"] > c_base["esl_h"]              # placement folded in
    assert mounted["peak"]["z_ohm"] > base["peak"]["z_ohm"]  # worse PDN, far loop


def test_board_geometry_hook_default_off_identical(tmp_path):
    pcb = tmp_path / "pdn.kicad_pcb"
    _write_pdn_board(pcb, [("C1", "100nF", "Capacitor_SMD:C_0402_1005Metric")])
    a = analyze_ac_pdn(pcb, "+3V3", v_ripple_v=0.05, i_transient_a=1.0)
    b = analyze_ac_pdn(pcb, "+3V3", v_ripple_v=0.05, i_transient_a=1.0,
                       cap_geometry=None)
    assert a["branches"]["caps"][0]["esl_h"] == b["branches"]["caps"][0]["esl_h"]
    assert a["branches"]["caps"][0]["source"] == "default"


# ===========================================================================
# B2 — the decap-placement objective: a NO-GO for deterministic tiering
# ===========================================================================
# B2 asked for a PDN decap-placement *objective*. The oracle answered: there is
# no deterministic tiering to ship. Measured across banks (below):
#
#   * "all-near" — every decap as close to the pin as possible — is the PDN
#     floor to within 2 %; no spread arrangement beats it by more (the 2-cap
#     bank's radial stack reads 37.7 against 38.3 ohm, peaks refined). This is
#     exactly what the existing
#     proximity snap (``_snap_decouplers``, all at ``decoupler_proximity_mm``)
#     already targets.
#   * Spreading the bank to put the HF cap "closest" in a radial stack (the
#     intuitive tiering heuristic) pushes the other caps *far*, raising their
#     L_mount, and is worse-or-equal on the oracle. A direct placement trial
#     confirmed it regressed peak |Z| in 4 of 5 fixtures (one apparent win was a
#     fluke of the baseline's arbitrary ordering).
#   * "compact tight cluster" isn't even reliably ≤ "spread" (the 2-cap case
#     inverts — an anti-resonance), so no monotone scalar geometry rule exists.
#
# So no decap-placement lever ships: the compact proximity snap is already
# near-optimal, and the analytic oracle is the only faithful judge (B1). The
# real B2 lever, if pursued, is oracle-arbitrated *compact* packing with
# legalize-in-the-loop and a baseline floor — deferred. See the design note.

_BANKS = [
    [("0402", 100e-9), ("0603", 1e-6), ("0805", 10e-6)],
    [("0402", 100e-9), ("0805", 10e-6)],
    [("0402", 100e-9), ("0402", 100e-9), ("0603", 1e-6), ("0805", 10e-6)],
    [("0402", 100e-9)] * 3,
]


def _bank_peak(bank, dists):
    caps = []
    for (pkg, c), d in zip(bank, dists):
        esr, esl, _ = default_cap_model(pkg)
        caps.append({"c": c, "esr": esr,
                     "esl": esl + mounting_loop_inductance(d, 0.0, plane_depth_mm=0.2)})
    return analyze_pdn_impedance(
        caps=caps, v_ripple_v=0.05, i_transient_a=2.0, vrm={"r": 2e-3, "l": 2e-9},
        plane_cap_f=2e-9, f_start_hz=1e5, f_stop_hz=5e8, points_per_decade=80
    )["peak"]["z_ohm"]


# Slack per bank: none, but for the 2-cap one, whose radial stack is 1.6 % lower.
# Unrefined peaks hid that (19.8 vs 21.7 ohm on the 80-per-decade grid, #285).
@pytest.mark.parametrize("bank, slack", list(zip(_BANKS, (0.0, 0.02, 0.0, 0.0), strict=True)))
def test_all_near_is_the_pdn_floor_no_tiering_gain(bank, slack):
    """Every decap as close as possible is the PDN floor — no spread (radial
    stack / tight cluster) arrangement beats it. So the deterministic
    HF-closest *tiering* objective has nothing to add over the existing
    all-at-proximity snap; spreading the bank only hurts."""
    n = len(bank)
    all_near = [1.5] * n                       # the proximity snap's intent
    compact = [1.5 + 0.5 * i for i in range(n)]  # tight cluster
    spread = [1.5 + 4.0 * i for i in range(n)]   # HF-closest radial stack
    floor = _bank_peak(bank, all_near) * (1.0 - slack)
    assert floor <= _bank_peak(bank, compact) + 1e-9
    assert floor <= _bank_peak(bank, spread) + 1e-9
