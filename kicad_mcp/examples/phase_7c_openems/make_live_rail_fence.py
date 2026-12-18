"""Scaffold the issue-#244 live-rail via-fence fixtures.

The SR-91 via-fence study (``make_via_fence.py``,
``design/openems_via_fence_2026-07-13.md``) ran on a **grounded** cavity: both
plates GND, so the perimeter ring shorts plate to plate and turns the open
edges into electric walls (the m·n = 0 ladder is deleted, first resonance
1.87× f10).  A PDN cavity is not that.  Its plates are VCC and GND, and a GND
ring can only pass *through* the VCC plane on anti-pads — it never touches
VCC.  This script emits the live-rail case on the SR-91 site (same 50×30 mm
plates, same 0.2 mm FR4 gap under the port, same 38 ring positions, same
(Lx/6, Ly/6) probe):

* ``live_rail_fence_2l.kicad_pcb`` — the issue as written: VCC on F.Cu over
  GND on B.Cu, the GND ring through VCC anti-pads. Control: the existing
  unfenced ``plane_pair.kicad_pcb`` (VCC over GND, identical plates).
* ``live_rail_fence_4l.kicad_pcb`` — what ``build_pcb(generate_stitching=True)``
  pours on a four-layer power board (``assign_planes``: In2.Cu is the power
  plane, every other layer GND): GND / GND / VCC / GND, the ring tying the three
  GND planes through the VCC anti-pads on In2.Cu. Control:
  ``live_rail_open_4l.kicad_pcb``, the same stack with no vias.

The anti-pad is the board rule, not a guess: ``build_pcb`` gives every pour a
``(connect_pads (clearance …))`` of ``resolve_design_rules(board)
.default_clearance_mm`` (0.15 mm for a default board), so a 0.6 mm via pad
clears VCC by a 0.9 mm hole. The zones carry no ``filled_polygon``: the openEMS
exporter then takes the outline path and carves each anti-pad as a cylinder at
``pad radius + zone clearance`` (``_via_antipads``) — the hole KiCad's filler
would cut.

Run:  ``python make_live_rail_fence.py`` — (re)writes the three boards and
``expected_live_rail_fence.json`` next to this script. Deterministic
(UUIDv5-seeded).
"""
from __future__ import annotations

import importlib.util
import json
import math
import uuid
from pathlib import Path

_HERE = Path(__file__).resolve().parent


def _load_sibling(name: str):
    spec = importlib.util.spec_from_file_location(f"_{name}", _HERE / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_VF = _load_sibling("make_via_fence")

# --- shared with the grounded SR-91 fixture (one source of truth) -----------
EPS_R = _VF.EPS_R
DIELECTRIC_MM = _VF.DIELECTRIC_MM        # the gap the port spans, both legs
COPPER_MM = _VF.COPPER_MM
LX_MM, LY_MM = _VF.LX_MM, _VF.LY_MM
F_REF_HZ = _VF.F_REF_HZ
FENCE_PITCH_MM = _VF.FENCE_PITCH_MM
FENCE_INSET_MM = _VF.FENCE_INSET_MM
VIA_SIZE_MM = _VF.VIA_SIZE_MM
VIA_DRILL_MM = _VF.VIA_DRILL_MM
PORT_XY_MM = _VF.PORT_XY_MM
cavity_modes = _VF.cavity_modes

#: ``resolve_design_rules(BoardSpec()).default_clearance_mm`` — the pour pad
#: clearance ``build_pcb`` emits for a board with no fab profile (pinned by
#: ``tests/test_openems_live_rail_fence.py``).
ANTIPAD_CLEARANCE_MM = 0.15
ANTIPAD_DIAMETER_MM = VIA_SIZE_MM + 2 * ANTIPAD_CLEARANCE_MM

#: Four-layer stack, top → bottom: (copper layer, net) and the dielectric
#: below it. In2.Cu → B.Cu is the same 0.2 mm FR4 gap the 2-layer leg probes.
STACK_4L = (("F.Cu", "GND", 0.2), ("In1.Cu", "GND", 1.0),
            ("In2.Cu", "VCC", 0.2), ("B.Cu", "GND", None))
PORT_4L = {"signal_layer": "In2.Cu", "ref_layer": "B.Cu"}

_NS = uuid.UUID("7c000000-0000-0000-0000-000000000244")


def _u(tag: str) -> str:
    return str(uuid.uuid5(_NS, tag))


def fence_vias() -> list[tuple]:
    """The SR-91 ring, unchanged: 38 vias at 4 mm pitch, 1 mm inset."""
    return _VF._fence_via_xy(LX_MM, LY_MM, FENCE_PITCH_MM, FENCE_INSET_MM)


_LAYER_ID = {"F.Cu": 0, "In1.Cu": 1, "In2.Cu": 2, "B.Cu": 31}


def _emit_pcb(*, name: str, stack: tuple, vias: list[tuple]) -> str:
    """One board: ``stack`` is ``((layer, net, dielectric_below_mm|None), …)``
    top → bottom; every layer carries a whole-plate pour on its net."""
    nets = {"VCC": 1, "GND": 2}
    rect = f"(xy 0 0) (xy {LX_MM} 0) (xy {LX_MM} {LY_MM}) (xy 0 {LY_MM})"
    thickness = sum(COPPER_MM + (d or 0.0) for _, _, d in stack)

    layer_rows = []
    for ly, _, _ in stack:
        kind = "signal" if ly in ("F.Cu", "B.Cu") else "power"
        layer_rows.append(f'\t\t({_LAYER_ID[ly]} "{ly}" {kind})')
    stack_rows = []
    for i, (ly, _, d) in enumerate(stack, start=1):
        stack_rows.append(f'\t\t\t(layer "{ly}" (type "copper") (thickness {COPPER_MM}))')
        if d is not None:
            stack_rows.append(
                f'\t\t\t(layer "dielectric {i}" (type "core") (thickness {d}) '
                f'(material "FR4") (epsilon_r {EPS_R}) (loss_tangent 0.02))')

    def pour(ly: str, net: str) -> str:
        return "\n".join([
            f'\t(zone (net {nets[net]}) (net_name "{net}") (layer "{ly}")',
            f'\t\t(uuid "{_u(f"{name}/zone/{ly}")}")',
            "\t\t(hatch edge 0.5)",
            f"\t\t(connect_pads (clearance {ANTIPAD_CLEARANCE_MM}))",
            f"\t\t(polygon (pts {rect})))",
        ])

    def via(x: float, y: float, i: int) -> str:
        return (f'\t(via (at {x} {y}) (size {VIA_SIZE_MM}) (drill {VIA_DRILL_MM}) '
                f'(layers "F.Cu" "B.Cu") (net 2) (uuid "{_u(f"{name}/via/{i}")}"))')

    def edge(ax, ay, bx, by, tag):
        return (f'\t(gr_line (start {ax} {ay}) (end {bx} {by}) '
                f'(stroke (width 0.1) (type solid)) (layer "Edge.Cuts") '
                f'(uuid "{_u(f"{name}/{tag}")}"))')

    lines = [
        "(kicad_pcb",
        "\t(version 20241229)",
        '\t(generator "kicad_mcp_phase7c")',
        f"\t(general (thickness {round(thickness, 3)}))",
        '\t(paper "A4")',
        "\t(layers",
        *layer_rows,
        '\t\t(36 "B.SilkS" user "B.Silkscreen")',
        '\t\t(37 "F.SilkS" user "F.Silkscreen")',
        '\t\t(38 "F.Mask" user)',
        '\t\t(39 "B.Mask" user)',
        '\t\t(44 "Edge.Cuts" user)',
        "\t)",
        "\t(setup",
        "\t\t(stackup",
        *stack_rows,
        "\t\t)",
        "\t)",
        '\t(net 0 "")',
        '\t(net 1 "VCC")',
        '\t(net 2 "GND")',
        *[pour(ly, net) for ly, net, _ in stack],
        *[via(x, y, i) for i, (x, y) in enumerate(vias)],
        edge(0, 0, LX_MM, 0, "edge-top"),
        edge(LX_MM, 0, LX_MM, LY_MM, "edge-right"),
        edge(LX_MM, LY_MM, 0, LY_MM, "edge-bottom"),
        edge(0, LY_MM, 0, 0, "edge-left"),
        ")",
    ]
    return "\n".join(lines) + "\n"


STACK_2L = (("F.Cu", "VCC", DIELECTRIC_MM), ("B.Cu", "GND", None))

#: board file → (stack, fenced?)
BOARDS = {
    "live_rail_fence_2l.kicad_pcb": (STACK_2L, True),
    "live_rail_fence_4l.kicad_pcb": (STACK_4L, True),
    "live_rail_open_4l.kicad_pcb": (STACK_4L, False),
}


def emit(name: str) -> str:
    stack, fenced = BOARDS[name]
    return _emit_pcb(name=name, stack=stack, vias=fence_vias() if fenced else [])


def expected() -> dict:
    vias = fence_vias()
    modes = cavity_modes(LX_MM, LY_MM, EPS_R, max_order=2)
    lambda_g_mm = _VF._C0 / (F_REF_HZ * math.sqrt(EPS_R)) * 1e3
    # Electric walls at the ring (1 mm inset) — the grounded study's reading of
    # where its wall sat; the f11 an ideal PEC ring would leave as fundamental.
    lx_in, ly_in = LX_MM - 2 * FENCE_INSET_MM, LY_MM - 2 * FENCE_INSET_MM
    pec_f11 = (_VF._C0 / (2 * math.sqrt(EPS_R))) * math.hypot(1e3 / lx_in, 1e3 / ly_in)
    return {
        "structure": "live-rail (VCC/GND) plane cavity with a λ/10 perimeter GND "
                     "via ring through VCC anti-pads (issue #244)",
        "inputs": {
            "eps_r": EPS_R, "copper_thickness_mm": COPPER_MM,
            "plate_lx_mm": LX_MM, "plate_ly_mm": LY_MM,
            "port_gap_dielectric_mm": DIELECTRIC_MM,
        },
        "fence": {
            "net": "GND", "pitch_mm": FENCE_PITCH_MM, "inset_mm": FENCE_INSET_MM,
            "via_size_mm": VIA_SIZE_MM, "via_drill_mm": VIA_DRILL_MM,
            "via_count": len(vias),
            "antipad_clearance_mm": ANTIPAD_CLEARANCE_MM,
            "antipad_diameter_mm": round(ANTIPAD_DIAMETER_MM, 4),
            "antipad_source": "resolve_design_rules(BoardSpec()).default_clearance_mm "
                              "— the pour pad clearance build_pcb emits",
            "pitch_over_lambda": round(FENCE_PITCH_MM / lambda_g_mm, 4),
        },
        "legs": {
            "2l": {"fenced": "live_rail_fence_2l.kicad_pcb",
                   "control": "plane_pair.kicad_pcb",
                   "stack": [[ly, net] for ly, net, _ in STACK_2L],
                   "port": {"signal_layer": "F.Cu", "ref_layer": "B.Cu"}},
            "4l": {"fenced": "live_rail_fence_4l.kicad_pcb",
                   "control": "live_rail_open_4l.kicad_pcb",
                   "stack": [[ly, net] for ly, net, _ in STACK_4L],
                   "port": dict(PORT_4L)},
        },
        "fdtd_port": {"at_mm": list(PORT_XY_MM)},
        "closed_form": {
            "open_edge_modes": modes,
            "mode_formula": "f_mn = (c / (2*sqrt(eps_r))) * hypot(m/Lx, n/Ly)",
            "pec_ring_f11_hz": pec_f11,
            "note": "magnetic (open) VCC edges keep every f_mn incl. m·n = 0; an "
                    "electric wall would delete m·n = 0 and leave f11 first. "
                    "A ring that never touches VCC cannot impose E_z = 0 at the "
                    "VCC edge, so the open-edge ladder is the prediction.",
        },
        "grounded_reference": {
            "doc": "design/openems_via_fence_2026-07-13.md",
            "first_fenced_peak_hz": 2.6662e9,
            "ratio_to_f10": 1.87,
        },
    }


def main() -> None:
    for name in BOARDS:
        (_HERE / name).write_text(emit(name))
    (_HERE / "expected_live_rail_fence.json").write_text(
        json.dumps(expected(), indent=2, ensure_ascii=False) + "\n")
    print(f"wrote {', '.join(BOARDS)} + expected_live_rail_fence.json")


if __name__ == "__main__":
    main()
