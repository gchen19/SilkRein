"""Generate the Phase 7c / D4 coupled-line validation board: a differential pair.

Two parallel x-propagating microstrip traces on F.Cu over a B.Cu ground plane —
the canonical edge-coupled differential-pair structure.  Ports P1/P2 are on the
near end (x0) and P3/P4 are on the far end (x1).

    Line A (DP, upper trace):  y-centre = yA
    Line B (DN, lower trace):  y-centre = yB = yA + w + gap

The board's quasi-static differential impedance comes from
``kicad_mcp.analysis.impedance.differential_z0_microstrip`` (SR-3037):

    Zdiff = 2 · Z0 · (Z_odd / Z_single)

with the ratio from a 2-D boundary-element solve of the pair

where Z0 is the single-ended impedance of one trace, s is the edge-to-edge gap,
and h is the dielectric height.  For 0.20 mm traces / 0.20 mm gap / 0.20 mm
dielectric (FR4) this gives Zdiff ≈ 94 Ω — close to the 90 Ω USB / 100 Ω LVDS
targets.

Run:  ``python make_coupled_lines.py``  — (re)writes
``coupled_lines_diff.kicad_pcb`` and ``expected_diff.json`` next to this script.
Deterministic (UUIDv5-seeded).
"""
from __future__ import annotations

import json
import math
import uuid
from pathlib import Path

from kicad_mcp.analysis.impedance import (
    microstrip_z0, microstrip_eps_eff, propagation_delay_ps_per_mm,
    differential_z0_microstrip,
)

# --- geometry / material inputs (fixed, deterministic) ----------------------
EPS_R = 4.4               # FR4, constant, lossless model
DIELECTRIC_MM = 0.20      # F.Cu → B.Cu separation
COPPER_MM = 0.035         # 1 oz
TRACE_WIDTH_MM = 0.20     # each leg
TRACE_GAP_MM = 0.20       # edge-to-edge
LINE_LENGTH_MM = 40.0     # propagation length
MARGIN_MM = 5.0           # ground/dielectric overhang past each trace end
PORT_REF_OHM = 50.0       # single-ended reference impedance

# Board width: must accommodate both traces + gaps to board edges.
# yA = centre of line A,  yB = centre of line B = yA + TRACE_WIDTH + TRACE_GAP
BOARD_W_MM = 8.0

_NS = uuid.UUID("7c000000-0000-0000-0000-00000000d4cc")


def _u(tag: str) -> str:
    return str(uuid.uuid5(_NS, tag))


def main() -> None:
    here = Path(__file__).resolve().parent

    w = TRACE_WIDTH_MM
    gap = TRACE_GAP_MM
    h = DIELECTRIC_MM
    eps_r = EPS_R

    # Closed-form single-ended Z0 of one leg
    z0_single = microstrip_z0(w, h, COPPER_MM, eps_r)
    # t = 0 (SR-3160): the single-line figure of a strip drawn as a sheet
    eps_eff = microstrip_eps_eff(w, h, eps_r, thickness_mm=0.0)
    delay_ps_per_mm = propagation_delay_ps_per_mm(eps_eff)
    total_delay_ps = LINE_LENGTH_MM * delay_ps_per_mm

    # Differential impedance (analysis.line_models edge-coupled microstrip, SR-3037)
    z_diff = differential_z0_microstrip(w, h, COPPER_MM, gap, eps_r)

    board_l = LINE_LENGTH_MM + 2 * MARGIN_MM

    # Trace centres: line A at yA, line B at yA + w + gap
    yA = BOARD_W_MM / 2.0 - (w + gap) / 2.0
    yB = yA + w + gap

    x0, x1 = MARGIN_MM, MARGIN_MM + LINE_LENGTH_MM

    pcb = _emit_pcb(w=w, gap=gap, board_l=board_l, board_w=BOARD_W_MM,
                    yA=yA, yB=yB, x0=x0, x1=x1)
    (here / "coupled_lines_diff.kicad_pcb").write_text(pcb)

    expected = {
        "structure": "edge-coupled microstrip differential pair, F.Cu over B.Cu ground",
        "model": "Hammerstad-Jensen microstrip x 2-D boundary-element odd-mode ratio, constant eps_r, lossless",
        "inputs": {
            "eps_r": eps_r,
            "dielectric_height_mm": h,
            "copper_thickness_mm": COPPER_MM,
            "trace_width_mm": w,
            "trace_gap_edge_to_edge_mm": gap,
            "trace_length_mm": LINE_LENGTH_MM,
            "port_reference_ohm": PORT_REF_OHM,
        },
        "known_answer": {
            "z0_single_ohm": round(z0_single, 3),
            "zdiff_ohm": round(z_diff, 3),
            "eps_eff": round(eps_eff, 4),
            "delay_ps_per_mm": round(delay_ps_per_mm, 4),
            "total_one_way_delay_ps": round(total_delay_ps, 3),
            "zdiff_formula": "2*Z0*(Z_odd/Z_single), ratio from analysis.line_models.microstrip_pair_ratio",
        },
        "port_convention": {
            "P1": {"line": "A (DP)", "end": "near (x0)", "at_mm": [x0, yA]},
            "P2": {"line": "B (DN)", "end": "near (x0)", "at_mm": [x0, yB]},
            "P3": {"line": "A (DP)", "end": "far  (x1)", "at_mm": [x1, yA]},
            "P4": {"line": "B (DN)", "end": "far  (x1)", "at_mm": [x1, yB]},
            "mixed_mode_ordering": (
                "port 1=P1, port 2=P2, port 3=P3, port 4=P4; "
                "diff ports d1=P1-P2, d2=P3-P4; common ports c1=(P1+P2)/2, c2=(P3+P4)/2"
            ),
        },
        "invariants": {
            "reciprocity": "|Sij| ≈ |Sji| (dB), max diff < 1 dB",
            "passivity": "|Sij| ≤ 1 everywhere (no gain)",
            "mode_conversion": "Sdc/Scd < −20 dB for a symmetric pair",
            "through_path": "|Sdd21| ≈ 0 dB for a matched lossless diff line",
        },
    }
    (here / "expected_diff.json").write_text(json.dumps(expected, indent=2) + "\n")

    print(f"trace width: {w} mm  gap: {gap} mm  dielectric: {h} mm  εr: {eps_r}")
    print(f"  single-ended Z0 = {z0_single:.3f} Ω")
    print(f"  differential Z0 = {z_diff:.3f} Ω  (edge-coupled microstrip)")
    print(f"  εeff = {eps_eff:.4f}  delay = {delay_ps_per_mm:.3f} ps/mm  "
          f"({total_delay_ps:.1f} ps over {LINE_LENGTH_MM:.0f} mm)")
    print(f"  yA = {yA:.3f} mm  yB = {yB:.3f} mm")
    print(f"wrote coupled_lines_diff.kicad_pcb + expected_diff.json to {here}")


def _emit_pcb(*, w: float, gap: float, board_l: float, board_w: float,
               yA: float, yB: float, x0: float, x1: float) -> str:
    def edge(ax, ay, bx, by, tag):
        return (
            f'\t(gr_line (start {ax} {ay}) (end {bx} {by}) '
            f'(stroke (width 0.1) (type solid)) (layer "Edge.Cuts") '
            f'(uuid "{_u(tag)}"))'
        )

    def port_fp(ref, x, y, net_id, net_name):
        return (
            f'\t(footprint "kicad_mcp:Port" (layer "F.Cu") (at {x} {y})\n'
            f'\t\t(uuid "{_u("fp-" + ref)}")\n'
            f'\t\t(property "Reference" "{ref}" (at 0 -1.5 0) (layer "F.SilkS"))\n'
            f'\t\t(property "Value" "PORT" (at 0 1.5 0) (layer "F.SilkS"))\n'
            f'\t\t(pad "1" smd rect (at 0 0) (size {w} {w}) '
            f'(layers "F.Cu" "F.Mask") (net {net_id} "{net_name}") '
            f'(uuid "{_u("pad-" + ref)}")))'
        )

    lines = [
        "(kicad_pcb",
        "\t(version 20241229)",
        '\t(generator "kicad_mcp_phase7c_d4")',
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
        '\t(net 1 "DP")',
        '\t(net 2 "DN")',
        '\t(net 3 "GND")',
        port_fp("P1", x0, yA, 1, "DP"),
        port_fp("P2", x0, yB, 2, "DN"),
        port_fp("P3", x1, yA, 1, "DP"),
        port_fp("P4", x1, yB, 2, "DN"),
        # Line A (DP) on F.Cu.
        f'\t(segment (start {x0} {yA}) (end {x1} {yA}) (width {w}) '
        f'(layer "F.Cu") (net 1) (uuid "{_u("trace-DP")}"))',
        # Line B (DN) on F.Cu.
        f'\t(segment (start {x0} {yB}) (end {x1} {yB}) (width {w}) '
        f'(layer "F.Cu") (net 2) (uuid "{_u("trace-DN")}"))',
        # Solid ground pour on B.Cu over the whole board.
        '\t(zone (net 3) (net_name "GND") (layer "B.Cu")',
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
