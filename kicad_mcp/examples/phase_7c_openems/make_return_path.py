"""Scaffold the issue-SR-91 return-path (slotted-reference-plane) fixture.

The follow-on that grounds the **return-path field validation** flagged in
``LIMITATIONS.md`` (the ``authoring.return_path.add_return_path_vias`` fixer
"openEMS return-path field validation pending").  A single F.Cu microstrip
crosses a **slot in its B.Cu reference plane**: the return current can no longer
flow directly under the trace and must detour around the slot, adding series
inductance — an impedance discontinuity / ``|S21|`` dip a solid plane doesn't
have.

Emits an A/B pair, identical except the slot:
* ``return_path_slot.kicad_pcb`` — B.Cu split into two GND pours with a
  ``SLOT_W_MM`` gap crossing under the trace at mid-span.
* ``return_path_solid.kicad_pcb`` — the control: one solid B.Cu GND pour.

The study question (the ``@openems`` skeleton, run later): a two-port
``simulate_ports`` over each board — the slot should show up as an ``|S21|`` dip
/ input-impedance bump vs the solid control, and a return-path stitch via across
the slot (the fixer under validation) should recover it.  There is no clean
closed form for the slotted discontinuity, so the FDTD run is graded *against
the solid control*, with the closed-form solid-plane ``Z0`` recorded as the
sanity anchor.

Run:  ``python make_return_path.py`` — (re)writes both boards +
``expected_return_path.json``.  Deterministic (UUIDv5-seeded).
"""
from __future__ import annotations

import json
import uuid
from pathlib import Path

from kicad_mcp.analysis.impedance import microstrip_eps_eff, microstrip_z0

# --- geometry / material inputs ---------------------------------------------
EPS_R = 4.4
DIELECTRIC_MM = 0.20
COPPER_MM = 0.035
BOARD_L_MM = 40.0
BOARD_W_MM = 20.0
TRACE_W_MM = 0.3            # ~50 Ω-class microstrip over 0.2 mm FR4
TRACE_Y_MM = BOARD_W_MM / 2.0
TRACE_X0_MM = 5.0
TRACE_X1_MM = 35.0
SLOT_X_MM = BOARD_L_MM / 2.0   # slot centred at mid-span (under the trace), in x
SLOT_W_MM = 1.0                # gap width (x extent) in the reference plane
# The slot is a FINITE vertical gap [SLOT_Y0, SLOT_Y1] straddling the trace (at
# y=10) — NOT full-width. The plane stays one connected conductor via the y<Y0
# and y>Y1 margins, so the return current *detours around* the slot ends (adding
# series L) instead of the plane being severed (which would float the two ports).
SLOT_Y0_MM = 5.0
SLOT_Y1_MM = 15.0
PORT_REF_OHM = 50.0

# Slot bridge (the fix, third variant): a small F.Cu GND jumper spanning the slot
# just beside the trace, tied to both B.Cu halves by two stitch vias — a return
# path across the gap. add_return_path_vias keys off *signal* vias (this trace
# has none), so the bridge is the manual field analog of that fixer.
BRIDGE_Y_MM = 8.0              # 2 mm off the trace (at y=10), clear of the 0.3 mm line
BRIDGE_HALF_L_MM = 2.0        # F.Cu GND patch spans SLOT_X ± this in x
BRIDGE_HALF_W_MM = 1.0        # …and BRIDGE_Y ± this in y
VIA_SIZE_MM = 0.6
VIA_DRILL_MM = 0.3

_NS = uuid.UUID("7c000000-0000-0000-0000-00000053107e")  # "slot"


def _u(tag: str) -> str:
    return str(uuid.uuid5(_NS, tag))


def main() -> None:
    here = Path(__file__).resolve().parent

    z0 = microstrip_z0(TRACE_W_MM, DIELECTRIC_MM, COPPER_MM, EPS_R)
    # t = 0 (SR-3160): the thin-strip figure, as recorded since the study
    eps_eff = microstrip_eps_eff(TRACE_W_MM, DIELECTRIC_MM, EPS_R, thickness_mm=0.0)

    (here / "return_path_solid.kicad_pcb").write_text(_emit_pcb(variant="solid"))
    (here / "return_path_slot.kicad_pcb").write_text(_emit_pcb(variant="slot"))
    (here / "return_path_bridged.kicad_pcb").write_text(_emit_pcb(variant="bridged"))

    expected = {
        "structure": "F.Cu microstrip crossing a slot in its B.Cu reference plane "
                     "(+ a solid-plane control)",
        "model": "return-current detour around a FINITE reference-plane slot adds "
                 "series inductance — an impedance discontinuity vs a solid plane. "
                 "The plane stays connected via the y-margins (not severed).",
        "inputs": {
            "eps_r": EPS_R,
            "dielectric_height_mm": DIELECTRIC_MM,
            "copper_thickness_mm": COPPER_MM,
            "trace_width_mm": TRACE_W_MM,
            "trace_length_mm": TRACE_X1_MM - TRACE_X0_MM,
            "board_l_mm": BOARD_L_MM,
            "board_w_mm": BOARD_W_MM,
            "signal_net": "SIG",
            "return_net": "GND",
            "port_reference_ohm": PORT_REF_OHM,
        },
        "boards": {
            "solid": "return_path_solid.kicad_pcb",
            "slot": "return_path_slot.kicad_pcb",
            "bridged": "return_path_bridged.kicad_pcb",
        },
        "slot": {
            "at_x_mm": SLOT_X_MM,
            "width_mm": SLOT_W_MM,
            "y_extent_mm": [SLOT_Y0_MM, SLOT_Y1_MM],
            "orientation": "finite vertical gap straddling the trace (y "
                           f"{SLOT_Y0_MM}-{SLOT_Y1_MM}); plane connected via the "
                           "y-margins so the return current detours around the ends",
        },
        "bridge": {
            "at_y_mm": BRIDGE_Y_MM,
            "patch_x_mm": [SLOT_X_MM - BRIDGE_HALF_L_MM, SLOT_X_MM + BRIDGE_HALF_L_MM],
            "via_xy_mm": [[SLOT_X_MM - 1.5, BRIDGE_Y_MM], [SLOT_X_MM + 1.5, BRIDGE_Y_MM]],
            "via_size_mm": VIA_SIZE_MM,
            "via_drill_mm": VIA_DRILL_MM,
            "note": "F.Cu GND jumper across the slot beside the trace + two stitch "
                    "vias to the two B.Cu halves — a return path over the gap; the "
                    "manual field analog of authoring.return_path.add_return_path_vias "
                    "(which keys off signal vias this trace doesn't have).",
        },
        "known_answer": {
            "baseline_z0_ohm": round(z0, 3),
            "eps_eff": round(eps_eff, 4),
            "note": "solid-plane closed-form microstrip Z0 (Hammerstad-Jensen) — the "
                    "sanity anchor. The slot adds series L; graded vs the solid "
                    "control board, not this number.",
        },
        "fdtd_ports": {
            "P1": {"at_mm": [TRACE_X0_MM, TRACE_Y_MM], "signal_layer": "F.Cu",
                   "ref_layer": "B.Cu"},
            "P2": {"at_mm": [TRACE_X1_MM, TRACE_Y_MM], "signal_layer": "F.Cu",
                   "ref_layer": "B.Cu"},
        },
        "pass_criteria": {
            "study_status": "not yet run — see SR-91 / verdict doc",
            "note": "PRIMARY: two-port simulate_ports (drive P1 → |S21|) on the "
                    "A/B/C set — the slot board has excess insertion loss vs the "
                    "solid control (return-current detour = series L), and the "
                    "bridged board recovers most of it. Compare solid vs slot vs "
                    "bridged; no closed-form slotted answer. Requires a quiet box.",
        },
    }
    (here / "expected_return_path.json").write_text(json.dumps(expected, indent=2) + "\n")

    print(f"return-path boards {BOARD_L_MM:.0f}×{BOARD_W_MM:.0f} mm, "
          f"trace {TRACE_W_MM} mm, slot {SLOT_W_MM} mm @ x={SLOT_X_MM}")
    print(f"  solid-plane baseline Z0 = {z0:.2f} Ω  eps_eff = {eps_eff:.3f}")
    print(f"  bridge: F.Cu GND jumper @ y={BRIDGE_Y_MM} + 2 vias across the slot")
    print(f"wrote return_path_{{solid,slot,bridged}}.kicad_pcb + "
          f"expected_return_path.json to {here}")


def _emit_pcb(*, variant: str) -> str:
    """variant ∈ {"solid", "slot", "bridged"}."""
    if variant not in ("solid", "slot", "bridged"):
        raise ValueError(f"unknown variant {variant!r}")
    tag_suffix = variant

    def edge(ax, ay, bx, by, tag):
        return (f'\t(gr_line (start {ax} {ay}) (end {bx} {by}) '
                f'(stroke (width 0.1) (type solid)) (layer "Edge.Cuts") '
                f'(uuid "{_u(tag + tag_suffix)}"))')

    def zone_rect(net_id, net_name, layer, x0, y0, x1, y1, tag):
        rect = f"(xy {x0} {y0}) (xy {x1} {y0}) (xy {x1} {y1}) (xy {x0} {y1})"
        return "\n".join([
            f'\t(zone (net {net_id}) (net_name "{net_name}") (layer "{layer}")',
            f'\t\t(uuid "{_u(tag + tag_suffix)}")',
            "\t\t(hatch edge 0.5)",
            f"\t\t(polygon (pts {rect}))",
            f'\t\t(filled_polygon (layer "{layer}") (pts {rect})))',
        ])

    def via(x, y, tag):
        return (f'\t(via (at {x} {y}) (size {VIA_SIZE_MM}) (drill {VIA_DRILL_MM}) '
                f'(layers "F.Cu" "B.Cu") (net 2) (uuid "{_u(tag + tag_suffix)}"))')

    if variant == "solid":
        gnd = [zone_rect(2, "GND", "B.Cu", 0, 0, BOARD_L_MM, BOARD_W_MM, "gnd-solid")]
        bridge = []
    else:  # slot or bridged — a FINITE slot; plane connected via y-margins
        half = SLOT_W_MM / 2.0
        # Left/right full-height blocks + two center connectors (overlapping the
        # blocks by 0.5 mm so the metal definitely merges) that bridge across the
        # slot-x only in the y<SLOT_Y0 and y>SLOT_Y1 margins. The empty region
        # (SLOT_X±half, SLOT_Y0..SLOT_Y1) is the slot.
        gnd = [
            zone_rect(2, "GND", "B.Cu", 0, 0, SLOT_X_MM - half, BOARD_W_MM, "gnd-left"),
            zone_rect(2, "GND", "B.Cu", SLOT_X_MM + half, 0, BOARD_L_MM, BOARD_W_MM,
                      "gnd-right"),
            zone_rect(2, "GND", "B.Cu", SLOT_X_MM - half - 0.5, 0,
                      SLOT_X_MM + half + 0.5, SLOT_Y0_MM, "gnd-conn-bot"),
            zone_rect(2, "GND", "B.Cu", SLOT_X_MM - half - 0.5, SLOT_Y1_MM,
                      SLOT_X_MM + half + 0.5, BOARD_W_MM, "gnd-conn-top"),
        ]
        bridge = []
        if variant == "bridged":
            # F.Cu GND jumper across the slot beside the trace + two stitch vias
            # landing on the left/right B.Cu halves — a return path over the gap.
            bridge = [
                zone_rect(2, "GND", "F.Cu",
                          SLOT_X_MM - BRIDGE_HALF_L_MM, BRIDGE_Y_MM - BRIDGE_HALF_W_MM,
                          SLOT_X_MM + BRIDGE_HALF_L_MM, BRIDGE_Y_MM + BRIDGE_HALF_W_MM,
                          "gnd-bridge"),
                via(SLOT_X_MM - 1.5, BRIDGE_Y_MM, "via-l"),
                via(SLOT_X_MM + 1.5, BRIDGE_Y_MM, "via-r"),
            ]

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
        '\t(net 1 "SIG")',
        '\t(net 2 "GND")',
        # Signal microstrip on F.Cu crossing the slot at mid-span.
        f'\t(segment (start {TRACE_X0_MM} {TRACE_Y_MM}) (end {TRACE_X1_MM} '
        f'{TRACE_Y_MM}) (width {TRACE_W_MM}) (layer "F.Cu") (net 1) '
        f'(uuid "{_u("trace" + tag_suffix)}"))',
        # Reference plane on B.Cu (split by the slot, or solid).
        *gnd,
        # Slot bridge (bridged variant only): F.Cu GND jumper + 2 stitch vias.
        *bridge,
        # Board outline.
        edge(0, 0, BOARD_L_MM, 0, "edge-top"),
        edge(BOARD_L_MM, 0, BOARD_L_MM, BOARD_W_MM, "edge-right"),
        edge(BOARD_L_MM, BOARD_W_MM, 0, BOARD_W_MM, "edge-bottom"),
        edge(0, BOARD_W_MM, 0, 0, "edge-left"),
        ")",
    ]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    main()
