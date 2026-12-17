"""Issue-SR-3157 edge-coupled bandpass fixture — the coupled-line field anchor.

A 3rd-order 0.5 dB Chebyshev parallel-coupled bandpass at 2.4 GHz, 10 % ripple
bandwidth, on 1.53 mm of eps_r 4.5 (the 2-layer board), emitted by the
*product* code path (``synthesize_distributed_element`` →
``emit_microstrip_board``). Its gaps are 0.444 and 1.668 mm, so a λ/50 mesh
resolves them without a hand-tuned override.

The synthesis grades its own response with a quasi-TEM cascade of the same
sections; that cannot see the resonators' open ends. The FDTD gate
(``tests/test_openems_edge_coupled_bandpass.py``, ``-m openems``) reads the
passband centre, 3 dB bandwidth and in-band return loss off the solved
``|S21|`` / ``|S11|`` and compares them with the design.

No laminate loss is declared: the gate grades where the passband is, and a
lossless board keeps the in-band return loss a property of the copper alone.

Run:  ``python make_edge_coupled_bandpass.py`` — (re)writes
``edge_coupled_bandpass.kicad_pcb`` + ``expected_edge_coupled_bandpass.json``
next to this script.  Deterministic (UUIDv5-seeded emitter).
"""
from __future__ import annotations

import json
from pathlib import Path

from kicad_mcp.authoring.distributed_elements import (
    emit_microstrip_board, synthesize_distributed_element,
)

F0_HZ = 2.4e9
INPUTS = {
    "frequency_hz": F0_HZ, "order": 3, "fractional_bw": 0.10,
    "family": "chebyshev", "ripple_db": 0.5, "z0_ohm": 50.0,
    "stackup": {"height_mm": 1.53, "eps_r": 4.5, "copper_mm": 0.035},
}

# The rig the gate runs (``simulate_ports``). f_max 4 GHz puts the λ/50 cell at
# 0.71 mm. 1 MHz frequency grid. The window is the timestep cap, 14.4 ns: the
# engine's total energy never reaches the -40 dB end criterion on this board
# (it sits near -10 dB while the port signals fall by more than 40 dB), and
# the passband read off 160 000 steps of the earlier rig was the one read off
# 200 000 (centre within 0.03 %).
#
# SR-3317: ``GAP_CELLS`` mesh cells across the 0.444 mm coupled gap of each end
# section. λ/50 with a line on every metal edge gives that gap three (its two
# edges plus the two width-step edges of the neighbouring strips that happen
# to fall inside it: 0.19 / 0.11 / 0.15 mm); ``GAP_LINES_Y`` halves the two
# wider ones (``coupled_gap_lines_y``; 0.097 / 0.097 / 0.105 / 0.073 /
# 0.073 mm) and rides ``mesh_keep``. ``min_gap_mm`` is the mesher's smallest
# in-plane cell and has to sit under the 0.0726 mm one, or the floor takes a
# width-step edge's line for the kept line beside it (it was 0.1). The 35 um
# copper slab still bounds the timestep: 0.087 ps against 0.090, so 166 100
# steps for the same 14.4 ns. The wider 1.668 mm gaps get five and seven cells
# from the mesher itself; the mesh test in
# ``tests/test_openems_edge_coupled_bandpass.py`` holds all four.
GAP_CELLS = 5
GAP_LINES_Y = [7.21475, 7.489375, 18.683625, 18.95825]
RIG = {"f_max_hz": 4.0e9, "n_freq": 3961, "lambda_frac": 50,
       "min_gap_mm": 0.07, "mesh_keep": {"y": GAP_LINES_Y},
       "nr_timesteps": 166100, "boundary": "MUR"}


def section_gaps_y(geometry: dict, ports: list[dict]) -> list[tuple[float, float]]:
    """Board-y ``(lo, hi)`` of each coupled section's gap, in section order.

    ``geometry`` is the synthesis' plan (strips along x, ``strip_<k>_upper`` /
    ``strip_<k>_lower`` per section); ``ports`` the emitted board's, which
    places the plan on the board."""
    dy = ports[0]["at"][1] - geometry["ports"][0]["at"][1]
    strips = {t["role"]: t for t in geometry["traces"]
              if t["role"].startswith("strip_")}
    gaps = []
    for k in range(1, len(strips) // 2 + 1):
        up, low = strips[f"strip_{k}_upper"], strips[f"strip_{k}_lower"]
        gaps.append((round(low["start"][1] + low["width"] / 2.0 + dy, 6),
                     round(up["start"][1] - up["width"] / 2.0 + dy, 6)))
    return gaps


def coupled_gap_lines_y(geometry: dict, ports: list[dict], gap_mm: float,
                        cells: int = GAP_CELLS) -> list[float]:
    """The y lines that, with the strip edges, put ``cells`` mesh cells across
    every coupled gap ``gap_mm`` wide.

    A strip edge already has a line, so the edges that fall inside the gap
    count; the widest interval left is halved until there are ``cells``."""
    edges = sorted({round(t["start"][1] + sign * t["width"] / 2.0
                          + ports[0]["at"][1] - geometry["ports"][0]["at"][1], 6)
                    for t in geometry["traces"] for sign in (-1.0, 1.0)})
    lines = []
    for lo, hi in section_gaps_y(geometry, ports):
        if abs((hi - lo) - gap_mm) > 1e-6:
            continue
        pts = [lo, *(e for e in edges if lo + 1e-6 < e < hi - 1e-6), hi]
        added = []
        while len(pts) - 1 < cells:
            i = max(range(len(pts) - 1),
                    key=lambda k: (round(pts[k + 1] - pts[k], 6), -k))
            mid = round(0.5 * (pts[i] + pts[i + 1]), 6)
            pts.insert(i + 1, mid)
            added.append(mid)
        lines += added
    return sorted(lines)

# FDTD grading, set AFTER the solves (SR-3157) from what this rig read
# (2026-12-07, 349 398 cells):
#
#                                centre            3 dB bw   in-band RL  min IL
#   sections at the full λ/4     2.2569 GHz -5.96 %  0.1135   8.45 dB    0.40 dB
#   sections less ΔL (emitted)   2.3325 GHz -2.81 %  0.1172   8.35 dB    0.40 dB
#   the module's own cascade     2.3890 GHz -0.46 %  0.1147   7.85 dB    0.00 dB
#
# SR-3315 re-emitted the board with every strip end squared (a pulled-back
# segment plus a copper rectangle; the rig's copper is the same rectangles as
# before, drawn in two pieces, so 14 more mesh lines and 384 930 cells). It
# reads 2.3324 GHz -2.82 %, 0.1172, 8.28 dB, 0.41 dB: nothing moved.
#
# SR-3330 re-emitted the board again: the outline is 0.5 mm OUTSIDE the ground
# pour on every side (it was flush on it), the whole plan is shifted by that
# 0.5 mm so the outline starts at the origin, and the five pieces are five
# nets. Every strip, the pour and both ports keep their places relative to
# each other; the substrate, and with it the simulation box, is 0.5 mm larger
# each side (384 930 cells, as before). Re-solved 2026-12-08: 2.3321 GHz
# -2.83 %, 0.1174, 8.25 dB, 0.40 dB, energy tail +0.05 dB —
# the SR-3330 row below. (Pulling the pour IN by 0.5 mm instead read
# 2.3327 GHz -2.80 %, 0.1169, 8.28 dB, 0.42 dB.)
#
# SR-3343 re-emitted it once more: each of the four width steps (feed to first
# strip, the two stepped resonators, last strip to feed) is set back from the
# junction by the 0.444 mm gap beside it, so no piece's corner is closer to
# its neighbour than that gap (the feed's was 0.1452 mm away, under the
# 0.15 mm floor). Centrelines, widths, gaps, lengths, board and ports are
# unchanged; 0.975 mm2 of 390 mm2 of copper is gone. Solved 2026-12-08 on
# this rig and, as a diagnostic, at lambda_frac 60 (not this rig):
#
#                                   cells    centre   3 dB bw  in-band RL  min IL  tail
#   SR-3330 board (steps at the x)    384 930  -2.83 %  0.1174   8.25 dB    0.40 dB  +0.05
#   SR-3343 board, set back (emitted) 400 722  -2.82 %  0.1174   8.32 dB    0.39 dB  +0.10
#   SR-3330 board, lambda_frac 60     681 036  -2.80 %  0.1157   7.77 dB    0.32 dB  +0.14
#   SR-3343 board, lambda_frac 60     695 971  -2.81 %  0.1158   7.41 dB    0.30 dB  +0.09
#
# MEASURED["emitted"] is the second row. The other way to clear the corner —
# every strip moved SIDEWAYS so the step is on the far edge (the strips of a
# piece no longer on one centreline, board 1.1 mm wider) — was solved too and
# rejected: -3.15 %, 0.1173, 6.81 dB, 0.68 dB on this rig (348 075 cells) and
# -3.67 %, 0.1234, 2.89 dB, 1.48 dB at lambda_frac 60 (588 468 cells), which
# fails this gate.
#
# SR-3414 (2026-12-08): the rows above were read on a mesh that did not draw
# the board. The mesher's sliver merge had averaged 16 of this board's 47
# metal-edge lines with a thirds-rule line of a neighbouring edge (10 y edges
# up to 0.056 mm off, 6 strip-end x edges 0.0135 mm off), and openEMS takes a
# strip only as far as the last mesh line inside it: the 0.444 mm gaps were
# solved 0.4995 mm wide and the two strips of an end section 1.988 and
# 2.196 mm instead of 2.237. Since SR-3414 a metal edge keeps its line. Same
# RIG, same 400 722 cells, same timestep, every edge on a line:
#
#                                   cells    centre   3 dB bw  in-band RL  min IL  tail
#   emitted, before SR-3414           400 722  -2.82 %  0.1174   8.32 dB    0.39 dB  +0.10
#   emitted, SR-3414 mesher           400 722  -2.52 %  0.1174   8.99 dB    0.25 dB  -0.28
#   no open-end ΔL, SR-3414 mesher    408 618  -5.68 %  0.1136   9.16 dB    0.24 dB  +0.19
#
# MEASURED is the last two rows (the third is this script's synthesis with
# the open-end correction switched off, emitted and solved the same way; it
# fails PASS on its centre alone). RIG and PASS are unchanged. SR-3392's "AK"
# point — this rig with a ``mesh_keep`` line on the 18 strip side edges — read
# -4.04 %. It is not this mesh: its y lines are these to 0.1 um, but its six
# strip-end x lines stayed 0.0135 mm off their edges and four of its keep
# lines were rounded 0.05 um off theirs. Which of those carries the 1.5
# points was not solved for (a line just outside a strip costs it a whole
# cell: 0.25 mm of a 17 mm resonator in x). SR-3392 also found this rig's three
# cells across the gap too few for a converged return loss (five read 9.96 dB
# there, on meshes with the same x lines); that is a question for the rig,
# not changed here.
#
# SR-3317 (2026-12-10): the rig now puts five cells across each 0.444 mm gap
# (``GAP_CELLS`` above; nothing else in it changed but the floor that lets
# them stand and the step count for the same window). Solved on both boards:
#
#                                   cells    centre   3 dB bw  in-band RL  min IL  tail
#   emitted, three across the gap   400 722  -2.52 %  0.1174   8.99 dB    0.25 dB  -0.28
#   emitted, five across the gap    426 300  -2.52 %  0.1176   9.20 dB    0.25 dB  +0.01
#   no open-end ΔL, five across     434 700  -5.68 %  0.1138   9.37 dB    0.25 dB  -0.24
#
# SR-3160 (2026-12-10) then re-emitted the board: the feeds' quarter wave and
# the open-end ΔL are read at the eps_eff that carries the copper thickness
# (the coupled sections already were, SR-3119). Each feed is 0.040 mm longer
# (9.773 mm), each section 0.8-1.0 um shorter (ΔL 0.5694 / 0.5900 mm, was
# 0.5685 / 0.5892), the board 0.076 mm longer (98.5 mm). GAP_LINES_Y and
# RIG_MESH did not move (the plan grew along x only). Same RIG:
#
#   emitted, SR-3160 board            426 300  -2.52 %  0.1176   9.24 dB    0.25 dB  +0.03
#
# #103 (2026-12-14): simulate_ports' default z box grew to at least 6 mm of
# air each side. This board's 1.53 mm laminate already had 15.3 mm above it;
# below it had 3.06 mm and now has 6 mm (z 21 -> 31 lines, 426 300 -> 629 300
# cells). RIG is otherwise unchanged (MUR has no absorber depth, so nothing is
# refused); one solve under the box's shared solver lock, 8 min wall:
#
#   emitted, #103 box                 629 300  -2.54 %  0.1186   9.32 dB    0.26 dB  +0.30
#
# (engine verdict ringing, final energy -7.5 dB at the 166 100-step cap, as
# before: the energy criterion never fires on this board.) MEASURED["emitted"]
# is that row. The row without the open-end ΔL was not re-solved on the new box.
#
# Before #103, MEASURED["emitted"] was the SR-3160 row below.
#
# MEASURED["emitted"] was that row; the row without the open-end ΔL is SR-3317's
# and was not re-solved (that board's sections are the pair model's full
# quarter wave, which SR-3160 does not touch; only its feeds would be 0.04 mm
# longer).
#
# Before SR-3160 MEASURED was the last two rows of the SR-3317 table. Five cells across the gap moved the
# return loss by 0.2 dB and the centre not at all. SR-3392's "K5" point, which
# read -1.96 % / 0.1068 / 9.96 dB, was these five cells AND 0.111 mm cells
# beside every strip side edge AND sixteen cells through the laminate (this
# rig has three, which SR-3317's own study priced at about one point of
# centre); the gap cells are not what moved its centre. That whole recipe was
# solved again on today's mesher as a diagnostic (not this rig; 924 868
# cells, 169 500 steps): -1.28 % / 0.1093 / 8.88 dB / 0.31 dB, tail -0.18.
# Its 9.96 dB was read with six strip-end x lines 0.0135 mm off their edges
# and does not come back with them on.
#
# The decision behind the five cells was to tighten the centre to 3 % and the
# return-loss floor to 8 dB once the rig read about -1.96 % / 9.96 dB. At
# -2.52 % a 3 % window would be passed by 0.48 of a point; on the full recipe
# the centre would have 1.7 points and the 8 dB floor 0.88 dB. Neither is the
# margin the tightening assumed, so the windows were left for a second
# decision (SR-3317).
#
# That decision (2026-12-11): on this rig only the return-loss floor moves,
# 6 dB -> 8 dB. The recorded readings clear it by 1.20 dB (9.20, SR-3317's
# board) and 1.24 dB (9.24, the SR-3160 board, MEASURED["emitted"]); the board
# without the open-end ΔL reads 9.37 dB and still fails on its centre alone.
# No solve was run for it: the floor is not an input of the solve. The centre
# stays at 4 %, the bandwidth window and the insertion-loss cap are as they
# were.
#
# The correction moved the centre by +3.35 %; ΔL / length predicted +3.4 %
# (+3.16 % between the two SR-3414 rows).
# (+3.16 % again between the two SR-3317 rows.)
# The 2.81 % left is not the open ends. The same board at 0.5 mm cells reads
# 0.5 % higher, so part of it is this mesh (two points extrapolate to 1.4-2.2 %);
# the rest is unattributed (SR-3317). ``centre_within_pct`` is that reading plus
# 1.2 points, and is 2 points short of passing the uncorrected board. The
# bandwidth window is the reading -10 % / +11 %; the return-loss floor was that
# reading (8.3 dB) less 2.3 dB and is, since the 2026-12-11 decision, 8 dB:
# the five-cell rig's 9.24 dB less 1.24 (an ideal 0.5 dB Chebyshev is 9.6 dB);
# a lossless filter that passes at all has ``min_il`` well under 1 dB.
PASS = {
    "centre_within_pct": 4.0,
    "bw3_frac_range": [0.105, 0.13],
    "core_min_return_loss_db": 8.0,
    "max_min_il_db": 1.0,
    "core_fraction": 0.8,
}

# What RIG read (2026-12-10: the SR-3160 board, and from the SR-3317 table the
# same synthesis without the open-end ΔL), recorded so the fast tier can hold
# the criteria to it: the emitted board passes, and the same filter drawn
# without the open-end ΔL does not. Re-measure and update both when RIG, the
# mesher or the synthesis changes; the solver-tier test is what reads the
# live board.
MEASURED = {
    "emitted": {
        "centre_err_pct": -2.54, "bw3_frac": 0.1186,
        "core_min_return_loss_db": 9.32, "min_il_db": 0.26},
    "without_open_end_correction": {
        "centre_err_pct": -5.68, "bw3_frac": 0.1138,
        "core_min_return_loss_db": 9.37, "min_il_db": 0.25},
}

# The mesh RIG makes of the emitted board (setup only; the mesh test holds
# it): a change here means MEASURED was read on another mesh.
RIG_MESH = {"cells": 629300, "lines": {"x": 203, "y": 100, "z": 31}}


def main() -> None:
    here = Path(__file__).resolve().parent
    result = synthesize_distributed_element(
        {"kind": "edge_coupled_bandpass", **INPUTS})
    emitted = emit_microstrip_board(
        result, here / "edge_coupled_bandpass.kicad_pcb")
    # RIG's gap lines are written out above; a synthesis that moves a strip
    # must move them with it.
    narrow = min(s["gap_mm"] for s in result["sections"])
    lines = coupled_gap_lines_y(result["geometry"], emitted["ports"], narrow)
    if lines != GAP_LINES_Y:
        raise SystemExit(f"GAP_LINES_Y is stale: the board needs {lines}")

    keep = ("width_mm", "gap_mm", "length_mm", "electrical_length_mm",
            "open_end_correction_mm", "achieved_z0e_ohm", "achieved_z0o_ohm",
            "eps_eff_even", "eps_eff_odd")
    expected = {
        "structure": "3rd-order 0.5 dB Chebyshev edge-coupled bandpass, "
                     "2.4 GHz, 10 % ripple bandwidth, 50 Ω",
        "model": "authoring.distributed_elements synthesis (coupled sections "
                 "on the coupled-microstrip pair model, Hammerstad open-end "
                 "ΔL on each section)",
        "inputs": INPUTS,
        "synthesized": {
            "sections": [{k: s[k] for k in keep} for s in result["sections"]],
            "feed_width_mm": result["geometry"]["traces"][0]["width"],
        },
        "analytic_verification": result["verification"],
        "fdtd_ports": emitted["ports"],
        "board": {"l_mm": emitted["board_l_mm"], "w_mm": emitted["board_w_mm"]},
        "rig": RIG,
        "pass_criteria": PASS,
        "measured": MEASURED,
        "rig_mesh": RIG_MESH,
    }
    (here / "expected_edge_coupled_bandpass.json").write_text(
        json.dumps(expected, indent=2) + "\n")

    v = result["verification"]
    print(f"bandpass @ {F0_HZ / 1e9} GHz: sections "
          f"{[(s['width_mm'], s['gap_mm'], s['length_mm']) for s in result['sections']]}"
          f", cascade centre {v['passband_centre_err_pct']} %, "
          f"3 dB bw {v['achieved_fractional_bw_3db']}")
    print(f"board {emitted['board_l_mm']}×{emitted['board_w_mm']} mm, "
          f"ports {[p['at'] for p in emitted['ports']]}")
    print(f"wrote edge_coupled_bandpass.kicad_pcb + "
          f"expected_edge_coupled_bandpass.json to {here}")


if __name__ == "__main__":
    main()
