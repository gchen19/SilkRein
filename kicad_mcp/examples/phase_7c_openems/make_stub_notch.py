"""Issue-SR-95 open-stub notch fixture — the distributed-element field anchor.

The first structure out of ``authoring.distributed_elements`` with a crisp
closed-form frequency oracle: a shunt **open λ/4 stub** on a 50 Ω through
line shorts the line at the stub's resonant frequency (``Zin = −jZ0·cotθ →
0`` at θ = 90°), carving a deep ``|S21|`` notch whose frequency the synthesis
must predict.  Unlike the slot/fence studies (comparisons against a control),
the notch frequency is a **known answer** — the natural FDTD gate for the
distributed-element synthesis path.

The board is emitted by the *product* code path
(``synthesize_distributed_element`` → ``emit_microstrip_board``), not a
bespoke fixture emitter — the gate exercises exactly what a user gets.  The
stub length carries the Hammerstad open-end correction ΔL, so the FDTD notch
(which sees the real fringing) should land near f0, not below it.

Since SR-3330 the board outline is 0.5 mm outside the ground pour on every side
(it was flush on it) and the whole plan is shifted by that 0.5 mm, so the
outline starts at the origin: the copper and the ports keep their places
relative to each other, the substrate and the simulation box grew by 0.5 mm a
side.

Run:  ``python make_stub_notch.py`` — (re)writes ``stub_notch.kicad_pcb`` +
``expected_stub_notch.json`` next to this script.  Deterministic
(UUIDv5-seeded emitter).
"""
from __future__ import annotations

import json
from pathlib import Path

from kicad_mcp.authoring.distributed_elements import (
    emit_microstrip_board, synthesize_distributed_element,
)

F0_HZ = 2.5e9               # notch target — mid-band of a 5 GHz sweep
# SR-1286: the laminate is DECLARED, not assumed. The emitter used to write
# `(material "FR4") (loss_tangent 0.02)` into every board regardless; it now
# writes only what the request carries, so this fixture -- whose FDTD notch
# gate is graded on a lossy FR4 substrate -- has to say so itself.
STACKUP = {"height_mm": 0.20, "eps_r": 4.4, "copper_mm": 0.035,
           "material": "FR4", "loss_tangent": 0.02}
Z0_OHM = 50.0

# FDTD grading: the synthesis rides Hammerstad-Jensen Z0 and εeff (with the copper
# thickness since SR-3160; εeff was the thin Hammerstad form) plus the
# Hammerstad ΔL open-end model; ±6 % on the notch frequency is the honest bar
# (same spirit as the ±5 % cavity-mode bar, plus the open-end model residual).
NOTCH_FREQ_TOL_PCT = 6.0
NOTCH_MIN_DEPTH_DB = 15.0   # below the low-frequency passband |S21|

# The rig the gate solves (``run_two_port``), SR-3352. PML_8, not MUR: under MUR
# this board is one mesh line from diverging (the energy climbed 30-41 dB with
# the ground pour 0.5 mm in or the outline 0.5 mm out). The measured matrix is
# in the gate's docstring (``tests/test_openems_stub_notch.py``). The board is
# solved on the laminate it declares (SR-3367): until then ``run_two_port``
# passed no loss on and every run was lossless. tan δ is pinned at F0, where
# the gate grades, not at the sweep's 5 GHz centre (constant-κ rolls it 1/f).
# #103: the box is simulate_ports' default, at least 6 mm of air above and
# below (it was 2 mm / 0.5 mm, where the PML_8 absorber reached through the
# board and the run never decayed), and the run is sized to the excitation:
# the engine is asked how long its pulse is (6 050 steps on this mesh) and the
# budget is 8 of them, not a fixed 30 000. The end criterion stops it sooner.
RIG = {"f_max_hz": 10e9, "n_freq": 1001, "nr_timesteps": 10000,
       "excitation_multiple": 8, "boundary": "PML_8",
       "loss_tangent": "stackup", "df_f0_hz": F0_HZ}

# What RIG read on 2026-12-15 (#185) with the x/y air widened to fit the PML:
# simulate_ports now treats air_margin_mm (5 mm) as a floor under PML_N and
# widens it to 9 background cells, 12.86 mm, because the 8 outermost x/y cells
# were 5.40-5.50 mm deep and reached into the board. 828 000 cells on the
# fixture (was 720 090), 787 920-848 400 on the moved boxes. One solve each
# under the solver lock, on a loaded box (1-min load 9-15; 120-154 s engine).
# Every run DECAYED (-40.0..-40.8 dB at 17 292-17 947 steps). The notch stayed
# in its bin, 2.4859 GHz (-0.56 %), on all four boxes; depth 27.36 / 27.36 /
# 27.39 / 27.86 dB (fixture / pour in 0.5 / outline out 0.5 / out 1.0; was
# 27.42 / 27.37 / 27.36 / 27.42), max |S21| -0.26..-0.28 dB.
#
# What RIG read on 2026-12-14 (#103) on simulate_ports' new default box (6 mm
# of z air each side, was 2 mm / 0.5 mm) with the run sized to the excitation
# (6 050 steps, budget 8x = 48 400; the end criterion stopped every run at
# 17 161-17 554 steps, -40.1..-41.0 dB). Same board, mesher and laminate as the
# 2026-12-12 row below; 720 090 cells on the fixture (z 15 -> 30 lines). One
# solve each, under the box's shared solver lock. Every run DECAYED (tails
# -10.0..-12.5 dB; on the old box they rang at -25..-30 dB). The notch stayed
# in its bin, 2.4859 GHz (-0.56 %; a parabola through the minimum puts it at
# 2.4822-2.4829 GHz), on all four boxes; the depth is 27.36-27.42 dB (was
# 29.37-29.46) and max |S21| -0.28 dB (was -0.33). Lossless on the same box:
# the same bin, 37.80 dB deep.
#
# The 6.4-point split #103 reported between the two boxes (-0.37 % against
# -6.79 %) was measured on a tree from before SR-3348, which put each lumped
# port's faces on their mesh lines (a face one ulp off a line had dropped a
# column of the excitation). On this tree the two boxes read the same bin: the
# old rig solved again on 2026-12-14 (the tree before #103) read 2.4859 GHz,
# 29.46 dB, still ringing at -27.2 dB after 29 393 of its 30 000 steps.
#
# What RIG read on 2026-12-12 on the SR-3160 board (the SR-3330 plan with its
# lines sized for 35 um copper), on the mesher of SR-3414 (every metal edge on a
# mesh line), with the laminate's declared Df 0.02 pinned at F0 (SR-3367): the
# fixture, and the same board with its pour pulled in or its outline pushed
# out (the gate's moved-box rows), one solve each, 31-36 s apiece at
# 309-343 MC/s, 1-min load 2.8-4.5. The energy tail is sampled on a wall-clock
# cadence off an energy that wobbles 2-3 dB, so it is not a property of the
# board: the same solve reads a different one each time (SR-3352).
#
# History of this reading, same board and rig unless said:
#   before SR-3352 (MUR)                     2.5156 GHz +0.62 %  54.2 dB
#   PML_8, outline flush on the pour       2.5255 GHz +1.02 %  48.30 dB
#   PML_8, SR-3330 board, before SR-3414       2.5255 GHz +1.02 %  46.65 dB
#       (moved boxes 47.17 / 46.97 / 47.06 dB)
#     the same, lossy (SR-3367, 2026-12-09)  2.5255 GHz +1.02 %  31.23 dB
#       (moved boxes 31.03 / 31.21 / 31.21 dB)
#   PML_8, SR-3330 board, SR-3414 mesher       2.5354 GHz +1.42 %  43.00 dB
#   SR-3160 board (stub 16.7285 mm)          2.4859 GHz -0.56 %  42.80 dB
#       (moved boxes 42.65 / 42.95 / 43.00 dB)
#   SR-3160 board, lossy (SR-3367)             2.4859 GHz -0.56 %  29.46 dB
#       (moved boxes 29.37 / 29.44 / 29.44 dB)
#   6 mm z box, run sized to the pulse (#103)  2.4859 GHz -0.56 %  27.42 dB
#       (moved boxes 27.37 / 27.36 / 27.42 dB)
#   x/y air widened to fit the PML (#185)      2.4859 GHz -0.56 %  27.36 dB  <- MEASURED
#       (moved boxes 27.36 / 27.39 / 27.86 dB)
# Lossless vs lossy on the SR-3160 board: the same bin on all four boxes; the
# loss takes 13.3-13.6 dB off the depth and moves max |S21| from -0.012 to
# -0.333 dB. Every row but the two lossy ones is lossless (run_two_port
# passed no loss on before SR-3367).
# SR-3160 (2026-12-10) sized the lines with the copper's thickness
# (Hammerstad-Jensen eps_eff 3.1821, was the thin form's 3.3084): the stub and
# both launches are 1.97 % longer, the board 0.65 mm longer (360 045 cells),
# and the notch came down by the same 1.98 %. This rig draws PEC copper as a
# 35 um slab one cell thick, so it carries the thickness the synthesis now
# assumes.
# Before SR-3414 the sliver merge had averaged three edge lines 7.1 um off
# their edges (y 5.6774, the through line's side; y 21.9061, the stub's open
# end; x 5.6763) with a thirds-rule line of a neighbouring edge; the cell
# count is the same (350 625). The notch moved one bin of the 9.9 MHz
# grid. Re-measure and update when RIG, the mesher or the synthesis changes;
# the solver-tier test is what reads the live board.
MEASURED = {
    "fixture": {"notch_hz": 2.4859e9, "notch_err_pct": -0.56, "depth_db": 27.36,
                "verdict": "decayed", "tail_slope_db": -7.52,
                "max_s21_db": -0.281, "max_s11_db": -0.646},
    "moved_boxes": {
        "pour_in_0p5": {"notch_hz": 2.4859e9, "depth_db": 27.36,
                        "verdict": "decayed", "tail_slope_db": -9.32},
        "outline_out_0p5": {"notch_hz": 2.4859e9, "depth_db": 27.39,
                            "verdict": "decayed", "tail_slope_db": -10.33},
        "outline_out_1p0": {"notch_hz": 2.4859e9, "depth_db": 27.86,
                            "verdict": "decayed", "tail_slope_db": -7.74},
    },
}


def main() -> None:
    here = Path(__file__).resolve().parent
    result = synthesize_distributed_element({
        "kind": "open_stub_notch", "frequency_hz": F0_HZ,
        "z0_ohm": Z0_OHM, "stackup": STACKUP,
    })
    emitted = emit_microstrip_board(result, here / "stub_notch.kicad_pcb")

    expected = {
        "structure": "open-circuit shunt λ/4 stub notch on a 50 Ω microstrip",
        "model": "authoring.distributed_elements synthesis (Hammerstad-Jensen widths "
                 "and εeff, copper thickness in both; Hammerstad open-end ΔL); "
                 "notch at θ_stub = 90°",
        "inputs": {"frequency_hz": F0_HZ, "z0_ohm": Z0_OHM, "stackup": STACKUP},
        "synthesized": {
            "through_line": result["through_line"],
            "stub": result["stub"],
        },
        "analytic_verification": result["verification"],
        "fdtd_ports": emitted["ports"],
        "board": {"l_mm": emitted["board_l_mm"], "w_mm": emitted["board_w_mm"]},
        "pass_criteria": {
            "notch_freq_within_pct": NOTCH_FREQ_TOL_PCT,
            "notch_min_depth_db": NOTCH_MIN_DEPTH_DB,
            "note": "PRIMARY: the FDTD |S21| minimum lands within "
                    f"{NOTCH_FREQ_TOL_PCT}% of f0 = {F0_HZ / 1e9} GHz and cuts "
                    f"≥ {NOTCH_MIN_DEPTH_DB} dB below the low-band passband — "
                    "the synthesis' frequency prediction is field-accurate. "
                    "Requires a quiet box (see operational notes).",
        },
        "rig": RIG,
        "measured": MEASURED,
    }
    (here / "expected_stub_notch.json").write_text(
        json.dumps(expected, indent=2) + "\n")

    v = result["verification"]
    print(f"stub notch @ {F0_HZ / 1e9} GHz: stub "
          f"{result['stub']['length_mm']} mm (ΔL "
          f"{result['stub']['open_end_correction_mm']} mm), analytic notch "
          f"err {v['notch_freq_err_pct']}%, depth {v['notch_depth_db']} dB")
    print(f"board {emitted['board_l_mm']}×{emitted['board_w_mm']} mm, "
          f"ports {[p['at'] for p in emitted['ports']]}")
    print(f"wrote stub_notch.kicad_pcb + expected_stub_notch.json to {here}")


if __name__ == "__main__":
    main()
