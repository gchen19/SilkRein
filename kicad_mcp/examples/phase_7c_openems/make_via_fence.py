"""Scaffold the issue-SR-91 edge via-fence cavity-suppression fixture.

The follow-on to the bare plane-pair cavity study (``make_plane_pair.py``): a
**grounded plane-pair cavity with a λ/10 perimeter via fence**.  Two GND pours
(F.Cu over B.Cu, thin FR4 core) with a ring of GND through-vias shorting the
plates around the edge at ``FENCE_PITCH_MM`` — the "edge via-fence (λ/10
perimeter ring)" that ``LIMITATIONS.md`` flags as *needing openEMS cavity
validation*.

The study question (the ``@openems`` skeleton, run later): an open-edge plate
pair is a magnetic-side-wall cavity with modes ``f_mn`` (=
``make_plane_pair.cavity_modes``).  A dense-enough perimeter via fence turns the
edges into (approximately) electric walls, which **shifts and damps** those
modes — that is how the fence suppresses edge radiation.  There is no clean
closed form for the fenced cavity, so the FDTD run is graded *against the
open-edge baseline* recorded here, not a new analytic answer.  ``FENCE_PITCH_MM``
is chosen ≤ λ/10 at ``F_REF_HZ`` so the ring acts as a wall through the band.

This is a **ground cavity** (both planes GND) so the ring can short the plates
without shorting a live rail; the live-rail PDN-fence case is a further
follow-on.

Run:  ``python make_via_fence.py``  — (re)writes ``via_fence.kicad_pcb`` +
``expected_via_fence.json`` next to this script.  Deterministic (UUIDv5-seeded).
See ``design/openems_ac_pdn_cavity_session_plan_2026-07-13.md`` (scope: via
fence is the honest next study).
"""
from __future__ import annotations

import json
import math
import uuid
from pathlib import Path

# --- geometry / material inputs (shared with the bare plane-pair fixture) ----
EPS_R = 4.4              # FR4, constant, lossless model
DIELECTRIC_MM = 0.20    # F.Cu → B.Cu separation
COPPER_MM = 0.035       # 1 oz
LX_MM = 50.0            # plate extent in x
LY_MM = 30.0            # plate extent in y — Lx≠Ly ⇒ modes split
PORT_REF_OHM = 50.0

# --- edge via-fence parameters ----------------------------------------------
F_REF_HZ = 3.0e9        # highest frequency the fence must behave as a wall at
FENCE_PITCH_MM = 4.0    # via-to-via spacing along each edge (≤ λ/10 at F_REF_HZ)
FENCE_INSET_MM = 1.0    # via centres this far inside the plate edge (antipad fits)
VIA_SIZE_MM = 0.6       # annular pad diameter
VIA_DRILL_MM = 0.3      # plated-hole diameter

# Asymmetric interior port site for the FDTD leg — off the modal nodal lines of
# the first four *baseline* modes so a single port excites f10 / f01 / f11 / f20
# together, and strongly. (Lx/6, Ly/6): coupling ∝ cos(mπ/6)·cos(nπ/6) is 0.87/
# 0.87/0.75/0.50 for (1,0)/(0,1)/(1,1)/(2,0) — none nulled. The obvious
# (Lx/4, Ly/4) sits on the (2,0) x-node (cos(2π·¼)=0) and nulls it. Mirrors
# make_plane_pair.PORT_XY_MM so fenced vs unfenced runs probe the same site.
PORT_XY_MM = (LX_MM / 6.0, LY_MM / 6.0)

_C0 = 299792458.0
_NS = uuid.UUID("7c000000-0000-0000-0000-0000000fe11e")  # "fence"


def _u(tag: str) -> str:
    return str(uuid.uuid5(_NS, tag))


def cavity_modes(lx_mm: float, ly_mm: float, eps_r: float,
                 max_order: int = 2) -> list[dict]:
    """Open-edge (magnetic side wall) rectangular-cavity resonances — the fence's
    baseline. Mirrors ``make_plane_pair.cavity_modes`` (kept in sync by test)."""
    lx, ly = lx_mm * 1e-3, ly_mm * 1e-3
    v = _C0 / math.sqrt(eps_r)
    modes = []
    for m in range(max_order + 1):
        for n in range(max_order + 1):
            if m == 0 and n == 0:
                continue
            f = (v / 2.0) * math.hypot(m / lx, n / ly)
            modes.append({"m": m, "n": n, "f_hz": f, "f_ghz": round(f / 1e9, 4)})
    modes.sort(key=lambda d: d["f_hz"])
    return modes


def _fence_via_xy(lx: float, ly: float, pitch: float, inset: float) -> list[tuple]:
    """Deterministic perimeter via centres (rounded to 3 dp), corners once."""
    def _span(a: float, b: float) -> list[float]:
        n = max(1, int(round((b - a) / pitch)))
        return [round(a + (b - a) * i / n, 3) for i in range(n + 1)]

    x0, x1 = inset, lx - inset
    y0, y1 = inset, ly - inset
    xs, ys = _span(x0, x1), _span(y0, y1)
    pts: list[tuple] = []
    for x in xs:                       # bottom + top edges (include corners)
        pts.append((x, y0))
        pts.append((x, y1))
    for y in ys[1:-1]:                 # left + right edges (skip shared corners)
        pts.append((x0, y))
        pts.append((x1, y))
    # Stable order + dedup.
    return sorted(set(pts))


def main() -> None:
    here = Path(__file__).resolve().parent

    vias = _fence_via_xy(LX_MM, LY_MM, FENCE_PITCH_MM, FENCE_INSET_MM)
    modes = cavity_modes(LX_MM, LY_MM, EPS_R, max_order=2)
    lambda_g_mm = _C0 / (F_REF_HZ * math.sqrt(EPS_R)) * 1e3
    pitch_over_lambda = FENCE_PITCH_MM / lambda_g_mm

    pcb = _emit_pcb(board_l=LX_MM, board_w=LY_MM, vias=vias)
    (here / "via_fence.kicad_pcb").write_text(pcb)

    expected = {
        "structure": "grounded plane-pair cavity with a λ/10 perimeter GND via fence",
        "model": "open-edge (magnetic wall) baseline modes + edge fence that "
                 "shifts/damps them toward electric-wall behaviour",
        "inputs": {
            "eps_r": EPS_R,
            "dielectric_height_mm": DIELECTRIC_MM,
            "copper_thickness_mm": COPPER_MM,
            "plate_lx_mm": LX_MM,
            "plate_ly_mm": LY_MM,
            "plate_area_mm2": LX_MM * LY_MM,
            "fence_net": "GND",
            "port_reference_ohm": PORT_REF_OHM,
        },
        "fence": {
            "pitch_mm": FENCE_PITCH_MM,
            "inset_mm": FENCE_INSET_MM,
            "via_size_mm": VIA_SIZE_MM,
            "via_drill_mm": VIA_DRILL_MM,
            "via_count": len(vias),
            "f_ref_hz": F_REF_HZ,
            "lambda_g_at_f_ref_mm": round(lambda_g_mm, 4),
            "pitch_over_lambda": round(pitch_over_lambda, 4),
            "design_rule": "pitch ≤ λ_g/10 at f_ref for the ring to act as a wall",
        },
        "baseline_open_cavity": {
            "cavity_modes": modes,
            "mode_formula": "f_mn = (c / (2*sqrt(eps_r))) * hypot(m/Lx, n/Ly)",
            "note": "the UNFENCED open-edge modes — the FDTD fenced result is "
                    "graded against these (shift up + Q reduction), not a new "
                    "closed form",
        },
        "fdtd_port": {
            "at_mm": list(PORT_XY_MM),
            "signal_layer": "F.Cu",
            "ref_layer": "B.Cu",
            "kind": "single vertical lumped port between the plates",
        },
        "pass_criteria": {
            "study_status": "not yet run — see SR-91 / verdict doc",
            "note": "PRIMARY: the fenced FDTD |Z_in(f)| edge-mode peaks shift "
                    "upward and/or lose Q (broaden) vs baseline_open_cavity — "
                    "the fence suppresses the edge modes; validates the λ/10 "
                    "design rule. Compare fenced-vs-baseline, no closed-form "
                    "fenced answer. Requires a quiet box (see operational notes).",
        },
    }
    (here / "expected_via_fence.json").write_text(json.dumps(expected, indent=2) + "\n")

    print(f"via-fence cavity {LX_MM:.0f}×{LY_MM:.0f} mm, d={DIELECTRIC_MM} mm FR4")
    print(f"  fence: {len(vias)} vias @ {FENCE_PITCH_MM} mm pitch, "
          f"λ_g/10 at {F_REF_HZ/1e9:.1f} GHz = {lambda_g_mm/10:.3f} mm "
          f"(pitch/λ = {pitch_over_lambda:.3f})")
    print(f"  baseline first mode (1,0) = {modes[0]['f_ghz']} GHz")
    print(f"wrote via_fence.kicad_pcb + expected_via_fence.json to {here}")


def _emit_pcb(*, board_l: float, board_w: float, vias: list[tuple]) -> str:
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

    def via(x, y, i):
        return (f'\t(via (at {x} {y}) (size {VIA_SIZE_MM}) (drill {VIA_DRILL_MM}) '
                f'(layers "F.Cu" "B.Cu") (net 2) (uuid "{_u(f"via-{i}")}"))')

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
        '\t(net 2 "GND")',
        # Grounded plate pair: GND on both layers.
        pour(2, "GND", "F.Cu", "gnd-top"),
        pour(2, "GND", "B.Cu", "gnd-bot"),
        # Perimeter via fence shorting the plates at λ/10 pitch.
        *[via(x, y, i) for i, (x, y) in enumerate(vias)],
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
