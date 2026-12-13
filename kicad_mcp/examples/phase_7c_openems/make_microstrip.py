"""Generate the Phase 7c openEMS validation board: a single 50 Ω microstrip.

The canonical FDTD bring-up structure. A trace of solved width on F.Cu over a
defined dielectric to a solid B.Cu ground plane — a transmission line whose
characteristic impedance, effective permittivity, and propagation delay we
already know in closed form (Hammerstad-Jensen, the shipped ``analysis.impedance``
module). openEMS must reproduce those numbers; that round-trip validates the
whole toolchain (engine + KiCad→CSXCAD exporter + ports + mesh) before any real
board is attempted.

Run: ``python make_microstrip.py`` — (re)writes ``microstrip_50ohm.kicad_pcb``,
``expected.json``, and ``expected_lossy.json`` next to this script.
Deterministic (UUIDv5-seeded).

``expected_lossy.json`` records the closed-form attenuation (conductor loss
α_c + dielectric loss α_d) for the same geometry with standard copper
(σ = 5.8 × 10⁷ S/m) and FR4 loss tangent (tanδ = 0.02).  See
``pass_criteria`` in that file for how to interpret FDTD vs analytic agreement.
"""
from __future__ import annotations

import json
import math
import uuid
from pathlib import Path

from kicad_mcp.analysis.impedance import (
    microstrip_eps_eff,
    microstrip_z0,
    propagation_delay_ps_per_mm,
    solve_width_for_z0,
)
from kicad_mcp.openems.conductor_loss import NP_TO_DB, wheeler_alpha_c_np

# --- geometry / material inputs (the known, fixed structure) ----------------
TARGET_Z0_OHM = 50.0
EPS_R = 4.4            # FR4, constant (lossless model — see README)
DIELECTRIC_MM = 0.20  # F.Cu → B.Cu separation (thin 2-layer core)
COPPER_MM = 0.035     # 1 oz
LINE_LENGTH_MM = 40.0
COUPON_WIDTH_MM = 0.33      # pinned (SR-3037): see main()
MARGIN_MM = 5.0       # ground/dielectric overhang past each trace end
BOARD_W_MM = 10.0     # >> trace width, so the plane looks infinite to the line
PORT_REF_OHM = 50.0   # the impedance openEMS ports are referenced to

# --- D1 loss model parameters (for expected_lossy.json) --------------------
COPPER_CONDUCTIVITY = 5.8e7   # S/m (IACS standard copper)
LOSS_TANGENT = 0.02           # FR4 tan(delta) at ~1 GHz
_EPS0 = 8.854187817620389e-12
_C0   = 299792458.0            # m/s

_NS = uuid.UUID("7c000000-0000-0000-0000-00000000ce11")


def _u(tag: str) -> str:
    return str(uuid.uuid5(_NS, tag))


def main() -> None:
    here = Path(__file__).resolve().parent

    # Solve the width for the target, then report the *actual* Z0 at the
    # rounded, manufacturable width — that rounded value is the known answer.
    #
    # SR-3037: the coupon's width is PINNED at 0.33 mm. It was solved for 50 Ω
    # with IPC-2141A when the fixture was made, and every recorded FDTD result
    # in this directory is of that copper; the Hammerstad-Jensen model the repo
    # reads with now puts 50 Ω at ``w_exact`` and reads this coupon ~51.8 Ω
    # (the recorded FDTD port Z0 is 50.9 Ω). The known answer below is the
    # model's figure for the copper that exists, not for the target.
    w_exact = solve_width_for_z0(TARGET_Z0_OHM, DIELECTRIC_MM, COPPER_MM, EPS_R,
                                 kind="microstrip")
    w = COUPON_WIDTH_MM
    z0 = microstrip_z0(w, DIELECTRIC_MM, COPPER_MM, EPS_R)
    # t = 0 (SR-3160): the known answer is for the SHEET the MSL-port rig draws
    # (``simulate_microstrip``); the real 35 um trace reads 4 % lower.
    # ``z0`` above is the one figure here that carries the copper thickness.
    # SR-3491: ``thickness_convention`` in the JSON says so, and records the
    # 35 um figures next to the t = 0 ones for the board-export gates that
    # also read this file (they draw the copper one cell thick).
    eps_eff = microstrip_eps_eff(w, DIELECTRIC_MM, EPS_R, thickness_mm=0.0)
    delay_ps_per_mm = propagation_delay_ps_per_mm(eps_eff)
    total_delay_ps = LINE_LENGTH_MM * delay_ps_per_mm
    eps_eff_thick = microstrip_eps_eff(w, DIELECTRIC_MM, EPS_R,
                                       thickness_mm=COPPER_MM)
    total_delay_thick_ps = (LINE_LENGTH_MM
                            * propagation_delay_ps_per_mm(eps_eff_thick))
    s11_floor = abs((z0 - PORT_REF_OHM) / (z0 + PORT_REF_OHM))

    board_l = LINE_LENGTH_MM + 2 * MARGIN_MM
    yc = BOARD_W_MM / 2.0
    x0, x1 = MARGIN_MM, MARGIN_MM + LINE_LENGTH_MM

    pcb = _emit_pcb(w=w, board_l=board_l, board_w=BOARD_W_MM, yc=yc, x0=x0, x1=x1)
    (here / "microstrip_50ohm.kicad_pcb").write_text(pcb)

    expected = {
        "structure": "single-ended microstrip, F.Cu trace over B.Cu ground",
        "model": "Hammerstad-Jensen microstrip, constant eps_r, lossless",
        "inputs": {
            "target_z0_ohm": TARGET_Z0_OHM,
            "eps_r": EPS_R,
            "dielectric_height_mm": DIELECTRIC_MM,
            "copper_thickness_mm": COPPER_MM,
            "trace_width_mm": w,
            "trace_length_mm": LINE_LENGTH_MM,
            "port_reference_ohm": PORT_REF_OHM,
        },
        "thickness_convention": _thickness_convention(
            eps_eff_thick=eps_eff_thick,
            total_delay_thick_ps=total_delay_thick_ps),
        "known_answer": {
            "z0_ohm": round(z0, 3),
            "eps_eff": round(eps_eff, 4),
            "delay_ps_per_mm": round(delay_ps_per_mm, 4),
            "total_one_way_delay_ps": round(total_delay_ps, 3),
            "s11_floor_at_ports": round(s11_floor, 5),
            "s21_mag_lossless": 1.0,
            "s21_phase_deg_formula": "-360 * f_hz * total_one_way_delay_ps * 1e-12",
            "s21_phase_deg_at_1ghz": round(-360.0 * 1e9 * total_delay_ps * 1e-12, 2),
        },
        "pass_criteria": {
            "z0_within_pct": 5.0,
            "eps_eff_within_pct": 5.0,
            "note": "openEMS MSL-port Z0 vs known_answer.z0_ohm; S21 phase slope "
                    "vs the delay formula. ±5% covers the model + mesh error.",
        },
        "ports": {
            "P1": {"at_mm": [x0, yc], "layer": "F.Cu", "net": "RF"},
            "P2": {"at_mm": [x1, yc], "layer": "F.Cu", "net": "RF"},
            "reference": "GND plane on B.Cu (vertical lumped port at each trace end)",
        },
    }
    (here / "expected.json").write_text(json.dumps(expected, indent=2) + "\n")

    # --- D1: lossy expected answer ------------------------------------------
    _write_expected_lossy(here, w=w, z0=z0, eps_eff=eps_eff)

    print(f"trace width for {TARGET_Z0_OHM:.0f} Ω: {w_exact:.4f} mm; coupon pinned at {w} mm")
    print(f"  actual Z0 = {z0:.3f} Ω  eps_eff = {eps_eff:.3f}  "
          f"delay = {delay_ps_per_mm:.3f} ps/mm  ({total_delay_ps:.1f} ps over "
          f"{LINE_LENGTH_MM:.0f} mm)")
    print(f"  S11 floor at 50 Ω ports = {s11_floor*100:.2f}%")
    print(f"wrote microstrip_50ohm.kicad_pcb + expected.json + expected_lossy.json to {here}")


def _thickness_convention(*, eps_eff_thick: float,
                          total_delay_thick_ps: float) -> dict:
    """SR-3491: which copper each ``known_answer`` figure of ``expected.json``
    is evaluated for. ``inputs.copper_thickness_mm`` is the board's copper;
    only ``z0_ohm`` / ``s11_floor_at_ports`` use it. The 35 um figures are
    recorded for comparison and are not a reference any gate reads."""
    return {
        "board_copper_thickness_mm": COPPER_MM,
        "z0_ohm_and_s11_floor_evaluated_at_thickness_mm": COPPER_MM,
        "eps_eff_delay_and_s21_phase_evaluated_at_thickness_mm": 0.0,
        "with_board_copper_not_a_reference": {
            "eps_eff": round(eps_eff_thick, 4),
            "total_one_way_delay_ps": round(total_delay_thick_ps, 3),
            "s21_phase_deg_at_1ghz": round(
                -360.0 * 1e9 * total_delay_thick_ps * 1e-12, 2),
        },
        "note": (
            "inputs.copper_thickness_mm is the copper on the board. "
            "known_answer.z0_ohm and s11_floor_at_ports carry it; "
            "known_answer.eps_eff, delay_ps_per_mm, total_one_way_delay_ps and "
            "s21_phase_deg_at_1ghz are the zero-thickness (t = 0) closed form "
            "(SR-3160), which is what the MSL-port sheet rig (simulate_microstrip) "
            "draws. Three board-export gates also read this file "
            "(tests/test_openems.py: test_simulate_ports_reproduces_microstrip_"
            "through_line, test_simulate_net_named_net_reproduces_through_line; "
            "tests/test_openems_sparams.py: test_microstrip_coupon_through_"
            "wrapper_matches_known_answer). Their rig draws the 35 um copper as "
            "a slab one mesh cell thick, and they are zero-thickness comparisons "
            "by decision (SR-3491): at 0.29 mm cells on a 0.33 mm trace the mesh "
            "cannot tell the t = 0 form from the 35 um one, so their passing is "
            "not evidence for either."
        ),
    }


def _analytic_alpha(f_hz: float, z0: float, eps_eff: float,
                    w_m: float, t_m: float) -> tuple[float, float, float]:
    """Closed-form attenuation constants at frequency ``f_hz``.

    Returns ``(alpha_c_strip, alpha_c_ground, alpha_d)`` in dB/m:
    - **α_c** (SR-1762): Wheeler incremental inductance on the Hammerstad–Jensen
      air-line impedance (:mod:`kicad_mcp.openems.conductor_loss`), split into
      the strip and ground shares. It replaced ``1.5·Rs/(Z0·w)``, which is the
      parallel-plate loss (already strip + ground) times a second "ground" 1.5
      — 3.3× the textbook value on this coupon.
    - **α_d**: Pozar Eq 3.199 with constant tanδ.
    """
    a_s, a_g = wheeler_alpha_c_np(f_hz, z0=z0, w_m=w_m, h_m=DIELECTRIC_MM * 1e-3,
                                  t_m=t_m, sigma=COPPER_CONDUCTIVITY)
    alpha_d_npm = (
        math.pi * f_hz * EPS_R * (eps_eff - 1) * LOSS_TANGENT
        / (_C0 * math.sqrt(eps_eff) * (EPS_R - 1))
    )
    return a_s * NP_TO_DB, a_g * NP_TO_DB, alpha_d_npm * NP_TO_DB


def _write_expected_lossy(here: Path, *, w: float, z0: float, eps_eff: float) -> None:
    """Write ``expected_lossy.json`` — closed-form lossy attenuation for D1 validation."""
    w_m = w * 1e-3
    t_m = COPPER_MM * 1e-3
    L_m = LINE_LENGTH_MM * 1e-3
    f_center = 5e9   # mid-band for FDTD constant-kappa approximation
    kappa = 2.0 * math.pi * f_center * _EPS0 * EPS_R * LOSS_TANGENT

    # SR-1762: simulate_microstrip de-embeds (2/3)·L (add_msl_port_pair puts each
    # measurement plane half_len/3 in from its end) and its ground is the PEC
    # z-min boundary, so the rig can only ever see the STRIP share of α_c.
    span_m = (2.0 / 3.0) * L_m

    spot_freqs_ghz = [1, 2, 5, 10]
    analytic_rows = []
    known_answer_rows = []
    rig_rows = []
    for f_ghz in spot_freqs_ghz:
        f = f_ghz * 1e9
        a_s, a_g, ad = _analytic_alpha(f, z0, eps_eff, w_m, t_m)
        ac = a_s + a_g
        at = ac + ad
        attn_db = at * L_m
        # Tolerance: larger at higher frequency (constant-kappa approximation
        # diverges as frequency departs from f_center).
        tol = 0.5 if f_ghz <= 2 else (1.0 if f_ghz <= 5 else 1.5)
        analytic_rows.append({
            "freq_ghz": f_ghz,
            "freq_hz": f,
            "alpha_c_db_per_m": round(ac, 4),
            "alpha_c_strip_db_per_m": round(a_s, 4),
            "alpha_c_ground_db_per_m": round(a_g, 4),
            "alpha_d_db_per_m": round(ad, 4),
            "alpha_total_db_per_m": round(at, 4),
        })
        known_answer_rows.append({
            "freq_ghz": f_ghz,
            "attenuation_db": round(attn_db, 4),
            "s21_db_below_lossless": round(-attn_db, 4),
            "s21_db_tolerance_db": tol,
        })
        rig_rows.append({
            "freq_ghz": f_ghz,
            "conductor_only_db": round(a_s * span_m, 5),
            "attenuation_db": round((a_s + ad) * span_m, 4),
            "s21_db_tolerance_db": tol,
        })

    doc = {
        "structure": "single-ended microstrip, F.Cu trace over B.Cu ground — lossy model",
        "model": "Hammerstad-Jensen microstrip with conductor + dielectric loss (D1)",
        "references": [
            "Conductor loss (SR-1762): Wheeler, 'Formulas for the skin effect', Proc. IRE 30 (1942) — incremental-inductance rule — applied to the Hammerstad & Jensen (1980 MTT-S) microstrip Z0 with finite-thickness correction; cross-checked against Pucel, Masse & Hartwig, IEEE MTT-16 (1968) as given by Gupta et al., 'Microstrip Lines and Slotlines'",
            "Dielectric loss: Pozar, Microwave Engineering 4th ed., Eq 3.199",
            "Standard copper conductivity: IACS 5.8e7 S/m",
            "FR4 loss tangent at 1 GHz: ~0.02 (varies 0.015–0.025 by grade)",
        ],
        "inputs": {
            "eps_r": EPS_R,
            "dielectric_height_mm": DIELECTRIC_MM,
            "copper_thickness_mm": COPPER_MM,
            "trace_width_mm": w,
            "trace_length_mm": LINE_LENGTH_MM,
            "z0_ohm": round(z0, 4),
            "eps_eff": round(eps_eff, 4),
            "copper_conductivity_s_per_m": COPPER_CONDUCTIVITY,
            "loss_tangent": LOSS_TANGENT,
            "fdtd_substrate_kappa_s_per_m": round(kappa, 6),
            "fdtd_kappa_eval_freq_hz": f_center,
            "note_on_kappa": (
                "FDTD uses constant kappa = 2*pi*f_center*eps0*eps_r*tanD "
                "evaluated at f_center = 5 GHz. This over-estimates dielectric "
                "loss at low f and under-estimates at high f; error is within "
                "the tolerance budget for tanD < 0.05 over 0–10 GHz."
            ),
            "note_on_alpha_c": (
                "alpha_c = strip + ground, Wheeler incremental inductance "
                "(kicad_mcp.openems.conductor_loss); smooth copper, t >> skin "
                "depth. Until SR-1762 this file used 1.5*Rs/(Z0*w): the "
                "parallel-plate loss (which already counts strip AND ground) "
                "times a second 1.5 for the ground — 3.3x the Wheeler value "
                "for this coupon, and the whole of the '4x' FDTD gap SR-1762 "
                "was filed on."
            ),
        },
        "analytic_alpha_db_per_m": analytic_rows,
        "known_answer_over_40mm": known_answer_rows,
        "known_answer_simulate_microstrip": {
            "note": (
                "What simulate_microstrip can reproduce: the de-embedded span "
                "is (2/3)*L, and the ground is the PEC z-min boundary, so "
                "conductor loss is the STRIP share only. Both lossy arms are "
                "graded against their own lossless run on the same mesh. The "
                "2-D conducting-sheet strip's loss is mesh-dependent (SR-1762: a "
                "zero-thickness strip's edge current is singular) — it lands "
                "~1.13x the strip share at the default lambda/50 mesh and is "
                "not mesh-converged (refining y across the trace alone raises "
                "it to 1.7x; y and z together, ~4 % per halving)."
            ),
            "span_mm": round(span_m * 1e3, 4),
            "ground": "PEC",
            "rows": rig_rows,
        },
        "pass_criteria": {
            "lossy_s21_below_lossless": True,
            "monotonically_increasing_loss_with_freq": True,
            "s21_within_tolerance_of_analytic": (
                "see known_answer_over_40mm[].s21_db_tolerance_db"
            ),
            "note": (
                "Primary validation: (1) lossy |S21| < lossless |S21| at every "
                "frequency, (2) the deficit grows with frequency, (3) deficit "
                "falls within closed-form prediction ± tolerance. Exact agreement "
                "with the analytic formula is not expected: the constant-kappa "
                "FDTD model is a wideband approximation, and the 2-D "
                "conducting-sheet strip's loss depends on the mesh across the "
                "trace (SR-1762). The conductor share alone is graded by "
                "tests/test_openems_1762_conductor_loss.py."
            ),
        },
    }
    (here / "expected_lossy.json").write_text(json.dumps(doc, indent=2) + "\n")


def _emit_pcb(*, w: float, board_l: float, board_w: float, yc: float,
              x0: float, x1: float) -> str:
    def edge(ax, ay, bx, by, tag):
        return (f'\t(gr_line (start {ax} {ay}) (end {bx} {by}) '
                f'(stroke (width 0.1) (type solid)) (layer "Edge.Cuts") '
                f'(uuid "{_u(tag)}"))')

    def port(ref, x, y):
        return (
            f'\t(footprint "kicad_mcp:Port" (layer "F.Cu") (at {x} {y})\n'
            f'\t\t(uuid "{_u("fp-" + ref)}")\n'
            f'\t\t(property "Reference" "{ref}" (at 0 -1.5 0) (layer "F.SilkS"))\n'
            f'\t\t(property "Value" "PORT" (at 0 1.5 0) (layer "F.SilkS"))\n'
            f'\t\t(pad "1" smd rect (at 0 0) (size {w} {w}) '
            f'(layers "F.Cu" "F.Mask") (net 1 "RF") (uuid "{_u("pad-" + ref)}")))'
        )

    lines = [
        "(kicad_pcb",
        "\t(version 20241229)",
        '\t(generator "kicad_mcp_phase7c")',
        "\t(general (thickness 0.27))",
        '\t(paper "A4")',
        "\t(layers",
        '\t\t(0 "F.Cu" signal)',
        '\t\t(31 "B.Cu" signal)',
        '\t\t(36 "B.SilkS" user "B.Silkscreen")',
        '\t\t(37 "F.SilkS" user "F.Silkscreen")',
        '\t\t(38 "F.Mask" user)',
        '\t\t(39 "B.Mask" user)',
        '\t\t(44 "Edge.Cuts" user)',
        "\t)",
        "\t(setup",
        "\t\t(stackup",
        '\t\t\t(layer "F.Cu" (type "copper") (thickness 0.035))',
        f'\t\t\t(layer "dielectric 1" (type "core") (thickness {DIELECTRIC_MM}) '
        f'(material "FR4") (epsilon_r {EPS_R}) (loss_tangent 0.02))',
        '\t\t\t(layer "B.Cu" (type "copper") (thickness 0.035))',
        "\t\t)",
        "\t)",
        '\t(net 0 "")',
        '\t(net 1 "RF")',
        '\t(net 2 "GND")',
        port("P1", x0, yc),
        port("P2", x1, yc),
        # The microstrip trace on F.Cu.
        f'\t(segment (start {x0} {yc}) (end {x1} {yc}) (width {w}) '
        f'(layer "F.Cu") (net 1) (uuid "{_u("trace")}"))',
        # Solid ground pour on B.Cu over the whole board.
        '\t(zone (net 2) (net_name "GND") (layer "B.Cu")',
        f'\t\t(uuid "{_u("gnd-zone")}")',
        "\t\t(hatch edge 0.5)",
        "\t\t(polygon (pts "
        f"(xy 0 0) (xy {board_l} 0) (xy {board_l} {board_w}) (xy 0 {board_w})))",
        "\t\t(filled_polygon (layer \"B.Cu\") (pts "
        f"(xy 0 0) (xy {board_l} 0) (xy {board_l} {board_w}) (xy 0 {board_w}))))",
        # Board outline.
        edge(0, 0, board_l, 0, "edge-top"),
        edge(board_l, 0, board_l, board_w, "edge-right"),
        edge(board_l, board_w, 0, board_w, "edge-bottom"),
        edge(0, board_w, 0, 0, "edge-left"),
        ")",
    ]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    main()
