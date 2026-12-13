"""Generate the issue-SR-91 ``ac_pdn`` plane-cap vs cavity-resonance fixture.

A **bare power/ground plane pair** — no traces, no parts: a full VCC pour on
F.Cu directly over a full GND pour on B.Cu, separated by one thin FR4
dielectric.  This is the structure ``analysis.ac_pdn.analyze_ac_pdn`` collapses
to a single lumped ``plane_capacitance = ε·A/d``; the openEMS oracle meshes it
full-wave and shows the **2-D cavity resonances** the lumped model is blind to.

Closed-form ground truth (rectangular cavity, magnetic side walls — the
standard PDN plane-pair model):

    f_mn = (c / (2·√εr)) · √( (m/Lx)² + (n/Ly)² ),   m,n = 0,1,2… (not both 0)

The plates are made **rectangular** (Lx ≠ Ly) so the modes are non-degenerate
and separable in the measured ``Z_in(f)``.

Run:  ``python make_plane_pair.py``  — (re)writes ``plane_pair.kicad_pcb`` +
``expected_cavity.json`` next to this script.  Deterministic (UUIDv5-seeded).

The FDTD leg (a single vertical lumped port between the planes, swept past the
first few modes) lives in the solver-tier test; this emitter only writes the
board and the closed-form answer it must reproduce.  See
``design/openems_ac_pdn_cavity_session_plan_2026-07-13.md``.
"""
from __future__ import annotations

import json
import math
import uuid
from pathlib import Path

from kicad_mcp.analysis.ac_pdn import plane_capacitance

# --- geometry / material inputs (fixed, deterministic) ----------------------
EPS_R = 4.4              # FR4, constant, lossless model
DIELECTRIC_MM = 0.20    # F.Cu → B.Cu separation (thin 2-layer core)
COPPER_MM = 0.035       # 1 oz
LX_MM = 50.0            # plate extent in x (board length)
LY_MM = 30.0            # plate extent in y (board width) — Lx≠Ly ⇒ modes split
PORT_REF_OHM = 50.0     # the impedance openEMS ports are referenced to

# Asymmetric interior port site for the FDTD leg — off the modal nodal lines of
# the first four modes so a single port excites f10 / f01 / f11 / f20 together,
# and strongly. (Lx/6, Ly/6): coupling ∝ cos(mπ/6)·cos(nπ/6) is 0.87/0.87/0.75/
# 0.50 for (1,0)/(0,1)/(1,1)/(2,0) — none nulled. The obvious (Lx/4, Ly/4) sits
# on the (2,0) x-node (cos(2π·¼)=0) and nulls it; (Lx/3, Ly/3) excites all four
# but only weakly (0.5). Recorded here so the solver test and fixture agree.
PORT_XY_MM = (LX_MM / 6.0, LY_MM / 6.0)

_C0 = 299792458.0        # m/s

_NS = uuid.UUID("7c000000-0000-0000-0000-0000000ca71e")  # "cavity"


def _u(tag: str) -> str:
    return str(uuid.uuid5(_NS, tag))


def cavity_modes(lx_mm: float, ly_mm: float, eps_r: float,
                 max_order: int = 2) -> list[dict]:
    """Closed-form rectangular-cavity resonances up to ``max_order`` in each
    index, sorted ascending. Excludes the (0,0) DC mode."""
    lx, ly = lx_mm * 1e-3, ly_mm * 1e-3
    v = _C0 / math.sqrt(eps_r)          # phase velocity in the dielectric
    modes = []
    for m in range(max_order + 1):
        for n in range(max_order + 1):
            if m == 0 and n == 0:
                continue
            f = (v / 2.0) * math.hypot(m / lx, n / ly)
            modes.append({"m": m, "n": n, "f_hz": f, "f_ghz": round(f / 1e9, 4)})
    modes.sort(key=lambda d: d["f_hz"])
    return modes


def main() -> None:
    here = Path(__file__).resolve().parent

    area_mm2 = LX_MM * LY_MM
    c_plane = plane_capacitance(area_mm2, EPS_R, DIELECTRIC_MM)
    modes = cavity_modes(LX_MM, LY_MM, EPS_R, max_order=2)
    f10 = next(md["f_hz"] for md in modes if (md["m"], md["n"]) == (1, 0))

    pcb = _emit_pcb(board_l=LX_MM, board_w=LY_MM)
    (here / "plane_pair.kicad_pcb").write_text(pcb)

    expected = {
        "structure": "bare plane pair — VCC pour on F.Cu over GND pour on B.Cu",
        "model": "rectangular cavity (magnetic side walls) + lossless parallel-plate C",
        "inputs": {
            "eps_r": EPS_R,
            "dielectric_height_mm": DIELECTRIC_MM,
            "copper_thickness_mm": COPPER_MM,
            "plate_lx_mm": LX_MM,
            "plate_ly_mm": LY_MM,
            "plate_area_mm2": area_mm2,
            "rail_net": "VCC",
            "return_net": "GND",
            "port_reference_ohm": PORT_REF_OHM,
        },
        "known_answer": {
            "plane_capacitance_f": c_plane,
            "plane_capacitance_pf": round(c_plane * 1e12, 4),
            "first_mode_hz": f10,
            "first_mode_ghz": round(f10 / 1e9, 4),
            "cavity_modes": modes,
            "mode_formula": "f_mn = (c / (2*sqrt(eps_r))) * hypot(m/Lx, n/Ly)",
        },
        "fdtd_port": {
            "at_mm": list(PORT_XY_MM),
            "signal_layer": "F.Cu",
            "ref_layer": "B.Cu",
            "kind": "single vertical lumped port between the planes",
            "note": "asymmetric interior site (Lx/6, Ly/6) — coupling cos(mπ/6)"
                    "·cos(nπ/6) = 0.87/0.87/0.75/0.50 for the first four modes, "
                    "none nulled; (Lx/4, Ly/4) sits on the (2,0) x-node. Search "
                    "the FDTD Z_in(f) peaks in ~[1 GHz, f_max·0.8] to skip the "
                    "low-f capacitive tail + near-f_max absorbing-boundary artifact.",
        },
        "pass_criteria": {
            "mode_freq_within_pct": 5.0,
            "n_modes_checked": 4,
            "note": "PRIMARY (oracle check): the first 4 FDTD Z_in(f) peak "
                    "frequencies match known_answer.cavity_modes within ±5% — "
                    "compare peak FREQUENCY, not magnitude (the simulate_ports "
                    "vertical-port discontinuity offsets z_in, not the poles). "
                    "SECONDARY (validity ceiling): lumped analyze_ac_pdn |Z(f)| "
                    "tracks FDTD |Z(f)| below ~first_mode/N, then diverges at the "
                    "first cavity mode — report N in the verdict doc.",
        },
    }
    (here / "expected_cavity.json").write_text(json.dumps(expected, indent=2) + "\n")

    print(f"plane pair {LX_MM:.0f}×{LY_MM:.0f} mm, d={DIELECTRIC_MM} mm FR4")
    print(f"  plane capacitance = {c_plane * 1e12:.3f} pF")
    print(f"  first cavity mode (1,0) = {f10 / 1e9:.4f} GHz")
    print("  modes: " + ", ".join(
        f"({md['m']},{md['n']})={md['f_ghz']}GHz" for md in modes[:5]))
    print(f"wrote plane_pair.kicad_pcb + expected_cavity.json to {here}")


def _emit_pcb(*, board_l: float, board_w: float) -> str:
    def edge(ax, ay, bx, by, tag):
        return (f'\t(gr_line (start {ax} {ay}) (end {bx} {by}) '
                f'(stroke (width 0.1) (type solid)) (layer "Edge.Cuts") '
                f'(uuid "{_u(tag)}"))')

    def pour(net_id, net_name, layer, tag):
        rect = (f"(xy 0 0) (xy {board_l} 0) (xy {board_l} {board_w}) "
                f"(xy 0 {board_w})")
        return "\n".join([
            f'\t(zone (net {net_id}) (net_name "{net_name}") (layer "{layer}")',
            f'\t\t(uuid "{_u(tag)}")',
            "\t\t(hatch edge 0.5)",
            f"\t\t(polygon (pts {rect}))",
            f'\t\t(filled_polygon (layer "{layer}") (pts {rect})))',
        ])

    lines = [
        "(kicad_pcb",
        "\t(version 20241229)",
        '\t(generator "kicad_mcp_phase7c")',
        f"\t(general (thickness {round(DIELECTRIC_MM + 2 * COPPER_MM, 3)}))",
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
        '\t(net 1 "VCC")',
        '\t(net 2 "GND")',
        # Full VCC pour on F.Cu directly over the full GND pour on B.Cu.
        pour(1, "VCC", "F.Cu", "vcc-zone"),
        pour(2, "GND", "B.Cu", "gnd-zone"),
        # Board outline flush to the plate extent.
        edge(0, 0, board_l, 0, "edge-top"),
        edge(board_l, 0, board_l, board_w, "edge-right"),
        edge(board_l, board_w, 0, board_w, "edge-bottom"),
        edge(0, board_w, 0, 0, "edge-left"),
        ")",
    ]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    main()
