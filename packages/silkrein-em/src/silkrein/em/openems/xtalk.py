"""NEXT/FEXT calibration harness for the IPC-2141A coupling model (issue SR-91).

The analytic crosstalk proxy in :mod:`kicad_mcp.analysis.impedance` is the
IPC-2141A edge-coupled coupling coefficient ``k = A·e^(−B·s/h)`` (microstrip
A=0.48, B=0.96) — the term in ``Zdiff = 2·Z0·(1 − k)``.  This module provides
the pieces to cross-check and calibrate A, B against full-wave FDTD
(:func:`kicad_mcp.openems.run.simulate_coupled_lines`):

* :func:`emit_coupled_pair_pcb` — deterministic parametric fixture family
  (two x-propagating traces over a B.Cu ground pour, DP/DN nets, four port
  footprints) so a (width, gap, height) grid can be swept.
* :func:`next_fext_from_result` — pure-math extraction of the NEXT / FEXT
  peaks from a ``simulate_coupled_lines`` result dict.
* :func:`fit_coupling_ab` — log-linear least-squares fit of ``k = A·e^(−B·x)``
  (x = s/h) to measured couplings, with per-point residuals.
* :func:`fit_coupling_width_aware` — (SR-701) two-stage fit of the WIDTH-AWARE
  surface ``A(w/h)·e^(−B(w/h)·s/h)``, the form the shipped
  ``coupled_*_coupling_width_aware`` functions actually use.
* :func:`run_calibration_point` — one grid point end-to-end (solver).
* :func:`envelope_check` — is a geometry inside the region the terms were
  actually measured on (:data:`CALIBRATED_ENVELOPES`), or is the model
  extrapolating?
* :func:`crosstalk_calibration_report` — both fits + leave-one-out
  cross-validation + the enrollment gate, for deciding whether a refit may be
  shipped.

Issue SR-590 wired all of this onto the MCP surface (``openems_emit_coupled_pair``
/ ``openems_measure_crosstalk`` / ``openems_fit_crosstalk_model``); before that
the oracle was built but registered in no server, while the model it grades was
live and writing router clearance rules.

Issue SR-701 closed the second half of that gap. The gate could fit and grade only
the width-BLIND two-parameter form, while the models SR-590 produced — and that
anyone would enroll — are the width-aware surfaces, whose coefficients had been
fitted off-tree and transcribed into ``impedance.py``. So the gate structurally
could not certify its own candidate, and the shipped numbers were not
re-derivable from the repo. Both arms now run on the same points and the same
leave-one-out folds, and the width-aware arm must beat the width-blind one
**out of sample** to be called ready — a richer model always wins in-sample.

Theory mapping (why NEXT peak ↔ k)
----------------------------------
For a matched, symmetric TEM coupled-line pair the backward (near-end) coupled
response is ``S21(f) = j·C0·sinθ / (√(1−C0²)·cosθ + j·sinθ)`` with
``θ = βl`` and ``C0 = (Ze − Zo)/(Ze + Zo)``; its maximum over frequency is
exactly ``C0`` (at θ = π/2).  For weak coupling the IPC term is
``k = (Z0 − Zodd)/Z0 ≈ C0``, so the frequency-domain NEXT peak
``max_f |S21|`` is the natural full-wave measurement of ``k``.  Microstrip is
quasi-TEM and the FDTD ports are 50 Ω (not √(Ze·Zo)), so the equality is
approximate — that approximation error is part of what the calibration
quantifies.  FEXT (``max_f |S41|``) has **no counterpart** in the single-k IPC
form (ideal TEM lines have zero FEXT; microstrip FEXT comes from the
even/odd-mode velocity mismatch and grows with length × frequency), so it is
reported as data, not fitted.

Calibration study + verdict: ``design/openems_next_fext_calibration_2026-07-11.md``.
"""
from __future__ import annotations

import math
import uuid
from pathlib import Path
from typing import Optional, Sequence

import numpy as np
from silkrein.analysis.analysis.impedance import dielectric_layer_sexpr

# moved in SR-3088; re-exported here so existing imports keep resolving
from silkrein.analysis.analysis.xtalk_envelope import (
    CALIBRATED_ENVELOPES,
    envelope_check,
)
from silkrein.core import sexpr

__all__ = [
    "emit_coupled_pair_pcb", "emit_coupled_stripline_pcb",
    "next_fext_from_result", "fit_coupling_ab", "fit_coupling_width_aware",
    "coupling_model_errors", "width_aware_model_errors",
    "run_calibration_point", "DEFAULT_GRID",
    "MODEL_CAVEATS", "CALIBRATED_ENVELOPE", "CALIBRATED_ENVELOPES",
    "envelope_check",
    "crosstalk_calibration_report", "SHIPPED_FIT_MEAN_ABS_REL_ERR",
    "MEASURED_NEXT_FLOOR_LIN", "MEASURED_NEXT_FLOOR_STRIPLINE_LIN",
    "NEXT_FLOOR_MIN_RATIO", "EDGE_CLEARANCE_MM",
    "SHIPPED_FIT_LOO_MEAN_ABS_REL_ERR",
]

_NS = uuid.UUID("91000000-0000-0000-0000-00000000ce11")

#: Default calibration grid (width_mm, gap_mm, h_mm).  Chosen to probe the
#: model's three claims within a bounded solver budget (~7 × 4 FDTD runs):
#:   - s/h sweep at fixed (w, h): points 1-4 (s/h = 0.5, 1, 2, 3)
#:   - width-independence claim:  point 5 vs point 2 (same s/h = 1, 2× width)
#:   - s/h-collapse claim:        point 6 vs point 2 (same s/h = 1, 2× height)
#:   - joint w+h scaling:         point 7 vs point 1 (same s/h = 0.5)
DEFAULT_GRID: tuple[dict, ...] = (
    {"width_mm": 0.2, "gap_mm": 0.1, "h_mm": 0.2},   # s/h = 0.5
    {"width_mm": 0.2, "gap_mm": 0.2, "h_mm": 0.2},   # s/h = 1.0 (baseline)
    {"width_mm": 0.2, "gap_mm": 0.4, "h_mm": 0.2},   # s/h = 2.0
    {"width_mm": 0.2, "gap_mm": 0.6, "h_mm": 0.2},   # s/h = 3.0
    {"width_mm": 0.4, "gap_mm": 0.2, "h_mm": 0.2},   # s/h = 1.0, wide trace
    {"width_mm": 0.2, "gap_mm": 0.4, "h_mm": 0.4},   # s/h = 1.0, tall stack
    {"width_mm": 0.4, "gap_mm": 0.2, "h_mm": 0.4},   # s/h = 0.5, w & h scaled
)

#: What the shipped coupling model does **not** know (issue SR-590,
#: ``LIMITATIONS.md``).  Attached to every crosstalk tool result so an agent
#: reading the oracle sees the boundary at the same time as the number — the
#: model writes router clearance rules (``build_project(crosstalk_rules=True)``),
#: so an unqualified k is the dangerous output, not a missing one.
MODEL_CAVEATS: tuple[str, ...] = (
    ("the SHIPPED stripline terms (A=0.347, B=2.9 vs s/b) over-predict "
     "full-wave coupling by 24-351%, worsening with width — MEASURED by the "
     "item-2 grid, the first stripline points ever taken. Use "
     "impedance.coupled_stripline_coupling_width_aware; the router still runs "
     "the IPC terms"),
    ("the width-blind k = A·e^(−B·s/h) form carries ±25–40 % at w/h extremes; "
     "the same s/h gave a 1.6× measured-k spread in the calibration study — a "
     "width-aware alternative now exists and measures 4.6 % on held-out "
     "geometries (impedance.coupled_microstrip_coupling_width_aware), "
     "but the router still uses the width-blind terms"),
    ("FEXT has no counterpart in the single-k form (it comes from even/odd-mode "
     "velocity mismatch), and a measured grid establishes that it CANNOT have one: "
     "over the 17-point microstrip grid the excess spreads 3.3-6.1 dB at FIXED "
     "s/h (6.08 dB at s/h=0.5, 5.10 at 1.0, 3.97 at 2.0, 3.28 at 3.0), and s/h "
     "is the form's only input — so this is a structural limit, not a precision "
     "one. Stripline is flat over 15 points (0.08-0.35 dB), which confirms the "
     "mechanism. The consequence for the router: FEXT >= NEXT at 7/7 microstrip "
     "points by 10.7-19.9 dB, and the margin GROWS with spacing, so widening "
     "clearance to hit a NEXT target moves further into the regime the model "
     "does not carry"),
    ("neither form carries an eps_r term and every calibration point ever "
     "taken here is FR4 4.4. MEASURED: re-referenced to the "
     "line impedance, stripline coupling is FLAT to 6.8% over eps_r 3-10 "
     "(the homogeneous-medium result) while microstrip goes as "
     "~eps_r^-0.53, a 2.3x swing. NOT enrolled: two geometries and no "
     "held-out set is below this project's own bar, and a shared term "
     "would be wrong for stripline. eps_r <~ 3 is an open corner"),
    ("k_fdtd is max_f|S21| at 50 Ω ports on a quasi-TEM line, so its equality to "
     "the IPC k is approximate — that error is part of what is being quantified. "
     "It is not negligible and is now QUANTIFIED: "
     "run.renormalize_sparams re-references the matrix to the line's own "
     "Z0, and doing so removes most of the apparent stripline eps_r "
     "dependence (1.58x -> 1.07x). The 50-ohm number is still the right "
     "one for a 50-ohm controlled-impedance board — the two conventions "
     "answer different questions — but it injects variance wherever Z0 "
     "strays from 50 ohm, which the calibration grids do (28-58 ohm)"),
)

#: Back-compat alias: the microstrip envelope, which is what the singular name
#: always meant. New code should index :data:`CALIBRATED_ENVELOPES` by kind.
CALIBRATED_ENVELOPE: dict = dict(CALIBRATED_ENVELOPES["microstrip"],
                                 kind="microstrip")

#: Mean |rel err| the shipped FDTD fit achieves on the SR-91 study — **in-sample**
#: (14.0 %, the number quoted in ``impedance.py`` and ``LIMITATIONS.md``).  It is
#: measured on the same 7 points the fit was anchored on, so it flatters the
#: model and must not be used as a generalization bar.
SHIPPED_FIT_MEAN_ABS_REL_ERR = 0.14

#: The same fit scored **out-of-sample**: leave-one-out over the SR-91 points gives
#: 20.3 % mean / 51.6 % max (measured by :func:`crosstalk_calibration_report`
#: over ``design/data/openems_xtalk_calibration_2026-07-11.json`` — regression
#: test ``test_report_reproduces_the_iss91_study``).  The 6-point gap between
#: this and the 14 % headline *is* the width-blindness the form is known to
#: carry: drop one geometry and the refit moves.  This is the honest bar a
#: replacement fit has to clear, so it is the default ``loo_mean_max``.
SHIPPED_FIT_LOO_MEAN_ABS_REL_ERR = 0.2026

#: **Measured** NEXT floor of the microstrip coupled-pair rig (issue SR-590).
#: A far-separation control at s/h = 10 — where the model predicts k = 3.0e-5 —
#: reads **0.003549 (−49 dB), 118× the prediction**. That is not coupling; it is
#: the rig's own floor, presumably the radiative/box path an open MUR boundary
#: above the trace allows. The stripline rig, fully enclosed by two PEC planes,
#: has no such path and resolves to −91 dB.
#:
#: This had never been measured — the SR-91 grid carried no floor control — and it
#: matters for reading that study: its widest points (s/h = 3) sit only 6.5–7.8×
#: above this floor, so their k is inflated by somewhere between ~1 % (if the
#: floor adds in power) and ~15 % (if coherently). Points at s/h ≤ 2 are ≥10×
#: clear.
#:
#: Re-measured for issue #85 (2026-12-14), when the fixture's outline moved
#: 0.5 mm outside its pour, on the old and the new board, same code, the
#: floor control (w 0.2, s 2.0, h 0.2) twice each: old 0.003711 / 0.003468,
#: new 0.003468 / 0.003581 (−48.6 to −49.2 dB, reciprocity 1.0–1.8 dB — a
#: noise reading). The baseline anchor (w = s = h = 0.2) read 0.098969 /
#: 0.098981 old and 0.100473 / 0.098969 new (recorded: 0.100081). Identical
#: readings across the two boards; the spread is run to run (openEMS checks
#: its end criterion on a wall-clock interval, so the stopping timestep moves
#: with machine load). The constant is inside that ±3.5 % spread and is kept.
MEASURED_NEXT_FLOOR_LIN = 0.003549

#: How far above :data:`MEASURED_NEXT_FLOOR_LIN` a point must sit to be treated
#: as a measurement rather than a floor reading. 10× ≈ 20 dB of headroom.
NEXT_FLOOR_MIN_RATIO = 10.0

#: The **stripline** rig's own floor, which is a different number because it is
#: a different instrument: enclosed by two PEC planes it has no radiative box
#: path, and its far-separation control resolves to −91 dB against the
#: microstrip rig's −49 dB (the note on
#: :data:`MEASURED_NEXT_FLOOR_LIN` records both). Grading a stripline point
#: against the microstrip floor would throw away four decades of real dynamic
#: range; grading it against none at all is what SR-590 found (below).
#:
#: Issue #85 re-measured the floor control (w 0.2, s 2.4, b 0.4) when the board
#: gained an In2.Cu plane (KiCad loads only an even copper count): −113.4 dB on
#: the old board, −114.0 dB on the new, both far under this conservative
#: −91 dB (the SR-590 grid's own control read −103 dB). The anchor (w 0.2,
#: s 0.2, b 0.4) read 0.040851 on both boards — bit-identical. Kept.
MEASURED_NEXT_FLOOR_STRIPLINE_LIN = 2.818e-5   # 10 ** (-91 / 20)

#: How far outside the ground pours the board outline is drawn, mm (issue #85,
#: the SR-3330 fix copied). Both fixtures used to pour GND flush with Edge.Cuts:
#: a ``copper_edge_clearance`` error on every board under KiCad's default
#: 0.5 mm rule, and a refill pulled the pour back. The pours keep their size
#: and their place relative to the traces; the outline grows around them, and
#: everything is shifted by this much so the outline starts at the origin.
#: The solve does not move: the coupled-line extractor takes its substrate
#: extent from the pours' outlines, never from Edge.Cuts.
EDGE_CLEARANCE_MM = 0.5

#: The settings a current KiCad writes for a solid pour (the SR-3330 /
#: SR-3396 set). Without ``filled_areas_thickness no`` KiCad 10 reads the
#: stored fill as a legacy stroked one ("Legacy zone fill strategy is not
#: supported anymore") and grows it by ``min_thickness / 2``.
_ZONE_SETTINGS = (
    "\t\t(connect_pads (clearance 0.5))",
    "\t\t(min_thickness 0.25)",
    "\t\t(filled_areas_thickness no)",
    "\t\t(fill yes (thermal_gap 0.5) (thermal_bridge_width 0.5))",
)


def _u(tag: str) -> str:
    return str(uuid.uuid5(_NS, tag))


def _gnd_pour(layer: str, uuid_: str, pour_l: float, pour_w: float) -> str:
    """A GND zone on ``layer`` whose outline and stored fill are the pour
    rectangle, :data:`EDGE_CLEARANCE_MM` in from the outline on every side,
    with the zone settings KiCad itself writes (issue #85)."""
    c = EDGE_CLEARANCE_MM
    x1, y1 = round(pour_l + c, 6), round(pour_w + c, 6)
    pts = f"(xy {c} {c}) (xy {x1} {c}) (xy {x1} {y1}) (xy {c} {y1})"
    return "\n".join([
        f'\t(zone (net 3) (net_name "GND") (layer "{layer}")',
        f'\t\t(uuid "{uuid_}")',
        "\t\t(hatch edge 0.5)",
        *_ZONE_SETTINGS,
        f"\t\t(polygon (pts {pts}))",
        f'\t\t(filled_polygon (layer "{layer}") (pts {pts})))',
    ])


def _outline(pour_l: float, pour_w: float, u) -> list[str]:
    """Edge.Cuts: the pour rectangle grown by :data:`EDGE_CLEARANCE_MM` on
    every side, its low corner at the origin."""
    ol = round(pour_l + 2 * EDGE_CLEARANCE_MM, 6)
    ow = round(pour_w + 2 * EDGE_CLEARANCE_MM, 6)

    def edge(ax, ay, bx, by, tag):
        return (f'\t(gr_line (start {ax} {ay}) (end {bx} {by}) '
                f'(stroke (width 0.1) (type solid)) (layer "Edge.Cuts") '
                f'(uuid "{u(tag)}"))')

    return [edge(0, 0, ol, 0, "edge-top"), edge(ol, 0, ol, ow, "edge-right"),
            edge(ol, ow, 0, ow, "edge-bottom"), edge(0, ow, 0, 0, "edge-left")]


def emit_coupled_pair_pcb(
    out_path: Path | str,
    *,
    width_mm: float = 0.2,
    gap_mm: float = 0.2,
    h_mm: float = 0.2,
    eps_r: float = 4.4,
    loss_tangent: float | None = None,
    material: str | None = None,
    length_mm: float = 40.0,
    margin_mm: float = 5.0,
    board_w_mm: float = 8.0,
    copper_mm: float = 0.035,
    solder_mask: dict | bool | str | None = None,
    fab_profile: str | None = None,
) -> Path:
    """Write a parametric coupled-microstrip fixture board and return its path.

    Same structure as ``examples/phase_7c_openems/coupled_lines_diff.kicad_pcb``
    (which is the fixed w=s=h=0.2 member of this family): two x-propagating
    F.Cu traces on nets DP/DN over a full B.Cu ground pour, port footprints
    P1/P2 (near, x0) and P3/P4 (far, x1), and a stackup carrying
    (``h_mm``, ``eps_r``) so ``_dielectric_gap`` resolves them.  Deterministic:
    UUIDs are uuid5-seeded from the geometry, so identical parameters produce
    identical bytes.

    The board passes KiCad's DRC as written and after a refill (issue #85,
    SR-3330's fix): the pour is ``(length_mm + 2·margin_mm) × board_w_mm``,
    Edge.Cuts is :data:`EDGE_CLEARANCE_MM` outside it on every side with its
    low corner at the origin (so the board is 1 mm longer and wider than the
    pour, and every coordinate is shifted by 0.5 mm), and the zone carries
    the settings KiCad writes. The pour keeps its size and its place relative
    to the traces, which is all the solve reads. What DRC still says is the
    ``isolated_copper`` warning (nothing on the board ties the pour to a pad)
    and ``lib_footprint_issues`` for the ``kicad_mcp:Port`` library.

    Solder mask (SR-3500): ``solder_mask``, else the published coat of
    ``fab_profile``, is declared on ``F.Mask`` / ``B.Mask`` of the stackup, so
    a board export draws it (:mod:`.mask_coat`); with neither — or
    ``solder_mask=False`` — the stackup declares no mask and the bytes are
    what they were. :func:`~silkrein.core.authoring.mask_default.choose_mask`
    is the rule; the MCP tool carries its warning.
    """
    from silkrein.core.analysis.mask_declared import stackup_mask_lines
    from silkrein.core.authoring.mask_default import choose_mask
    mask_front, mask_back = stackup_mask_lines(choose_mask(solder_mask, fab_profile).mask)
    w, gap, h = float(width_mm), float(gap_mm), float(h_mm)
    if w <= 0 or gap < 0 or h <= 0:
        raise ValueError("width_mm/h_mm must be > 0 and gap_mm >= 0")
    board_l = length_mm + 2.0 * margin_mm
    if board_w_mm < 2.0 * (w + gap) + 2.0:
        raise ValueError("board_w_mm too narrow for the trace pair + margin")

    # The pour is (c, c)..(board_l + c, board_w_mm + c); the outline is
    # EDGE_CLEARANCE_MM outside it (issue #85).
    c = EDGE_CLEARANCE_MM
    yA = round(c + board_w_mm / 2.0 - (w + gap) / 2.0, 6)
    yB = round(yA + w + gap, 6)
    x0, x1 = round(c + margin_mm, 6), round(c + margin_mm + length_mm, 6)

    seed = f"w{w:.4f}-s{gap:.4f}-h{h:.4f}-e{eps_r:.3f}-l{length_mm:.3f}"

    def u(tag: str) -> str:
        return _u(seed + "/" + tag)

    def port_fp(ref, x, y, net_id, net_name):
        # The two lines' ports are w + gap apart: each reference goes on its
        # own line's outer side, the value on F.Fab, or the four fields
        # overlap pairwise (4 ``silk_overlap`` warnings, issue #85).
        side = -1.5 if net_id == 1 else 1.5
        return (
            f'\t(footprint "kicad_mcp:Port" (layer "F.Cu") (at {x} {y})\n'
            f'\t\t(uuid "{u("fp-" + ref)}")\n'
            f'\t\t(property "Reference" "{sexpr.escape(ref)}" (at 0 {side} 0) (layer "F.SilkS"))\n'
            f'\t\t(property "Value" "PORT" (at 0 {-side} 0) (layer "F.Fab") (hide yes))\n'
            f'\t\t(pad "1" smd rect (at 0 0) (size {w} {w}) '
            f'(layers "F.Cu" "F.Mask") (net {net_id} "{sexpr.escape(net_name)}") '
            f'(uuid "{u("pad-" + ref)}")))'
        )

    lines = [
        "(kicad_pcb",
        "\t(version 20241229)",
        '\t(generator "kicad_mcp_iss91_xtalk")',
        f"\t(general (thickness {h + 2 * copper_mm:.3f}))",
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
        *mask_front,
        f'\t\t\t(layer "F.Cu" (type "copper") (thickness {copper_mm}))',
        dielectric_layer_sexpr("dielectric 1", thickness_mm=h, epsilon_r=eps_r,
                               loss_tangent=loss_tangent, material=material),
        f'\t\t\t(layer "B.Cu" (type "copper") (thickness {copper_mm}))',
        *mask_back,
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
        f'\t(segment (start {x0} {yA}) (end {x1} {yA}) (width {w}) '
        f'(layer "F.Cu") (net 1) (uuid "{u("trace-DP")}"))',
        f'\t(segment (start {x0} {yB}) (end {x1} {yB}) (width {w}) '
        f'(layer "F.Cu") (net 2) (uuid "{u("trace-DN")}"))',
        _gnd_pour("B.Cu", u("gnd-zone"), board_l, board_w_mm),
        *_outline(board_l, board_w_mm, u),
        ")",
    ]
    out = Path(out_path)
    out.write_text("\n".join(lines) + "\n")
    return out


def emit_coupled_stripline_pcb(
    out_path: Path | str,
    *,
    width_mm: float = 0.2,
    gap_mm: float = 0.2,
    b_mm: float = 0.4,
    eps_r: float = 4.4,
    loss_tangent: float | None = None,
    material: str | None = None,
    length_mm: float = 40.0,
    margin_mm: float = 5.0,
    board_w_mm: float = 8.0,
    copper_mm: float = 0.035,
) -> Path:
    """Write a parametric coupled-**stripline** fixture board (issue SR-609).

    The stripline sibling of :func:`emit_coupled_pair_pcb`: the same two
    x-propagating DP/DN traces, but buried on ``In1.Cu`` midway between two
    ground pours on F.Cu and In2.Cu, with ``b_mm`` the plane-to-plane
    separation (each dielectric half is ``b_mm/2``, so the strip is centred —
    the *symmetric* stripline the IPC-2141A form assumes).

    The board is FOUR copper layers (issue #85): KiCad loads only an even
    copper count, and the three-layer board this wrote before (planes on F.Cu
    and B.Cu) was "Failed to load board" in kicad-cli 10. The lower plane is
    on In2.Cu, with a ``b_mm/2`` backing core and an empty B.Cu below it; the
    solve reads the planes nearest the strip, so ``b`` and the strip height
    are what they were. The pours and Edge.Cuts follow
    :func:`emit_coupled_pair_pcb` (outline :data:`EDGE_CLEARANCE_MM` outside
    the pours, KiCad's zone settings).

    ``b_mm`` is the separation the coupling model takes, i.e. the ratio that
    matters is ``s/b``.  Note the trap this fixture is shaped to avoid:
    :func:`~kicad_mcp.openems.run._dielectric_gap` returns the *thinnest*
    dielectric, which here is ``b/2`` — the solver path detects stripline from
    the stackup and uses :func:`~kicad_mcp.openems.run._stripline_gap` instead.

    Deterministic like its microstrip sibling (uuid5 from the geometry), with a
    separate seed prefix so a stripline board can never collide with a
    microstrip one of the same nominal dimensions.
    """
    w, gap, b = float(width_mm), float(gap_mm), float(b_mm)
    if w <= 0 or gap < 0 or b <= 0:
        msg = "width_mm/b_mm must be > 0 and gap_mm >= 0"
        raise ValueError(msg)
    board_l = length_mm + 2.0 * margin_mm
    if board_w_mm < 2.0 * (w + gap) + 2.0:
        msg = "board_w_mm too narrow for the trace pair + margin"
        raise ValueError(msg)

    half = b / 2.0
    c = EDGE_CLEARANCE_MM
    yA = round(c + board_w_mm / 2.0 - (w + gap) / 2.0, 6)
    yB = round(yA + w + gap, 6)
    x0, x1 = round(c + margin_mm, 6), round(c + margin_mm + length_mm, 6)

    seed = f"sl/w{w:.4f}-s{gap:.4f}-b{b:.4f}-e{eps_r:.3f}-l{length_mm:.3f}"

    def u(tag: str) -> str:
        return _u(seed + "/" + tag)

    lines = [
        "(kicad_pcb",
        "\t(version 20241229)",
        '\t(generator "kicad_mcp_iss609_stripline")',
        f"\t(general (thickness {b + half + 4 * copper_mm:.3f}))",
        '\t(paper "A4")',
        "\t(layers",
        '\t\t(0 "F.Cu" signal)',
        '\t\t(1 "In1.Cu" signal)',
        '\t\t(2 "In2.Cu" signal)',
        '\t\t(31 "B.Cu" signal)',
        '\t\t(36 "B.SilkS" user "B.Silkscreen")',
        '\t\t(37 "F.SilkS" user "F.Silkscreen")',
        '\t\t(38 "F.Mask" user)',
        '\t\t(39 "B.Mask" user)',
        '\t\t(44 "Edge.Cuts" user)',
        "\t)",
        "\t(setup",
        "\t\t(stackup",
        f'\t\t\t(layer "F.Cu" (type "copper") (thickness {copper_mm}))',
        dielectric_layer_sexpr("dielectric 1", thickness_mm=half,
                               epsilon_r=eps_r, loss_tangent=loss_tangent,
                               material=material),
        f'\t\t\t(layer "In1.Cu" (type "copper") (thickness {copper_mm}))',
        dielectric_layer_sexpr("dielectric 2", thickness_mm=half,
                               epsilon_r=eps_r, loss_tangent=loss_tangent,
                               material=material),
        f'\t\t\t(layer "In2.Cu" (type "copper") (thickness {copper_mm}))',
        # Below the stripline's lower plane: no field reaches it (the solve
        # closes the box with PEC at both planes), it only makes the copper
        # count even (issue #85).
        dielectric_layer_sexpr("dielectric 3", thickness_mm=half,
                               epsilon_r=eps_r, loss_tangent=loss_tangent,
                               material=material),
        f'\t\t\t(layer "B.Cu" (type "copper") (thickness {copper_mm}))',
        "\t\t)",
        "\t)",
        '\t(net 0 "")',
        '\t(net 1 "DP")',
        '\t(net 2 "DN")',
        '\t(net 3 "GND")',
        (f'\t(segment (start {x0} {yA}) (end {x1} {yA}) (width {w}) '
         f'(layer "In1.Cu") (net 1) (uuid "{u("trace-DP")}"))'),
        (f'\t(segment (start {x0} {yB}) (end {x1} {yB}) (width {w}) '
         f'(layer "In1.Cu") (net 2) (uuid "{u("trace-DN")}"))'),
        _gnd_pour("F.Cu", u("gnd-zone-top"), board_l, board_w_mm),
        # "gnd-zone-bot" keeps its uuid seed: it is the same plane, now on
        # In2.Cu rather than B.Cu.
        _gnd_pour("In2.Cu", u("gnd-zone-bot"), board_l, board_w_mm),
        *_outline(board_l, board_w_mm, u),
        ")",
    ]
    out = Path(out_path)
    out.write_text("\n".join(lines) + "\n")
    return out


# ---------------------------------------------------------------------------
# Pure math: peak extraction + model fit
# ---------------------------------------------------------------------------


def next_fext_from_result(
    result: dict,
    *,
    f_min_hz: float = 2e8,
    f_max_hz: Optional[float] = None,
    next_floor_lin: float | None = None,
) -> dict:
    """Extract the NEXT / FEXT peaks from a ``simulate_coupled_lines`` result.

    Port convention (see :func:`~kicad_mcp.openems.run.simulate_coupled_lines`):
    drive port 1 (line A near) → **NEXT = |S21|** (line B near),
    **THRU = |S31|** (line A far), **FEXT = |S41|** (line B far).

    The peak search is restricted to ``[f_min_hz, f_max_hz]`` — below
    ~200 MHz a 40 mm line is electrically short (βl ≪ π/2) and the coupled
    response hasn't reached its first maximum, so including DC would just
    dilute the peak with the ≈0 low-frequency limit.

    Returns linear + dB peak magnitudes and the frequencies where they occur.
    Pure math — safe on synthetic result dicts (no solver).

    ``fext_excess_db`` is **None** when the NEXT peak sits below the rig's
    measured floor: there the excess is a difference of two noise-dominated
    curves and reduces by ``max``, so it returns a large confident number from
    nothing (SR-590). ``next_floor_lin`` overrides the floor; by default it is
    picked from ``result["geometry"]["kind"]`` — the microstrip and stripline
    rigs have floors four decades apart. Check ``fext_excess_floor_limited``
    before reading the value.
    """
    f = np.asarray(result["freq_hz"], dtype=float)
    hi = f_max_hz if f_max_hz is not None else float(f[-1])
    band = (f >= f_min_hz) & (f <= hi)
    if not np.any(band):
        raise ValueError(f"no frequency samples in band [{f_min_hz}, {hi}] Hz")

    out: dict = {"band_hz": [float(f_min_hz), float(hi)]}
    for label, key in (("next", "S21"), ("thru", "S31"), ("fext", "S41")):
        mag_db = np.asarray(result["s4_db"][key], dtype=float)
        sel = mag_db[band]
        idx = int(np.argmax(sel))
        peak_db = float(sel[idx])
        out[f"{label}_peak_db"] = round(peak_db, 3)
        out[f"{label}_peak_lin"] = round(10.0 ** (peak_db / 20.0), 6)
        out[f"{label}_peak_f_hz"] = float(f[band][idx])

    # FEXT EXCESS — the physically meaningful forward-crosstalk observable
    # (issue SR-609, MEASURED). Raw |S41| is NOT it: at the low-frequency end a
    # coupled pair is electrically short, so the coupled wave reaches both ends
    # of the victim at the same magnitude and |S41| = |S21| by construction.
    # Both kinds show that baseline — the validated microstrip fixture reads
    # S21-S41 = 0.002 dB at 0.1 GHz. The real forward term is what rises ABOVE
    # it with frequency, driven by even/odd-mode velocity mismatch:
    #
    #   microstrip w=s=h=0.2: excess climbs monotonically to +14.1 dB @10 GHz
    #   stripline  w=s=0.2 b=0.4: flat within +/-0.1 dB over the whole band
    #
    # which is the single-k form's validity boundary made measurable — the
    # coupling model carries NEXT only, so it is silent about exactly this.
    s21 = np.asarray(result["s4_db"]["S21"], dtype=float)[band]
    s41 = np.asarray(result["s4_db"]["S41"], dtype=float)[band]
    excess = s41 - s21
    ei = int(np.argmax(excess))

    # ⚠ The excess is a DIFFERENCE OF TWO SMALL NUMBERS, so below the rig's
    # floor it is a maximum over noise — and `max` is the worst reducer to
    # apply to noise, because it seeks out the single worst sample (SR-590).
    # MEASURED on the s/b = 6.0 stripline control (NEXT −103 dB, four decades
    # under the −91 dB stripline floor): the recorded grid reads +23.119 dB and
    # a re-run of the SAME geometry reads +11.524 dB — an 11.6 dB swing, where
    # every trustworthy quantity in that study reproduces to ≤0.01 dB. Its band
    # is ragged at 3.5 dB between adjacent samples against a healthy point's
    # 0.015 dB. Read bare, that number says wide-spaced stripline has enormous
    # forward crosstalk, which is the exact opposite of the truth.
    #
    # So it is REFUSED rather than flagged: `test_stripline_fext_is_zero_...`
    # had been excluding this point by role name, which kept the grid assertion
    # true without anything in the code knowing why.
    floor = next_floor_lin
    if floor is None:
        kind = (result.get("geometry") or {}).get("kind", "microstrip")
        floor = (MEASURED_NEXT_FLOOR_STRIPLINE_LIN if kind == "stripline"
                 else MEASURED_NEXT_FLOOR_LIN)
    # NOT out["next_peak_lin"] — that is round(..., 6), so anything under
    # about −120 dB rounds to exactly 0.0 and the ratio degenerates. The floor
    # test has to run on the unrounded magnitude.
    npk = float(10.0 ** (out["next_peak_db"] / 20.0))
    ratio = (npk / floor) if floor > 0 else float("inf")
    out["next_floor_lin"] = floor
    out["next_over_floor"] = round(ratio, 3)
    if npk < floor:
        out["fext_excess_db"] = None
        out["fext_excess_f_hz"] = None
        out["fext_excess_floor_limited"] = True
        out["fext_excess_refused_reason"] = (
            f"NEXT peak {npk:.3g} is BELOW the rig floor {floor:.3g} "
            f"({ratio:.2f}x) - the S41-S21 difference is noise, not a forward "
            f"term; widen the coupling or lower the floor before reading it")
    else:
        out["fext_excess_db"] = round(float(excess[ei]), 3)
        out["fext_excess_f_hz"] = float(f[band][ei])
        out["fext_excess_floor_limited"] = False
    return out


def fit_coupling_ab(
    s_over_h: Sequence[float],
    k_meas: Sequence[float],
) -> dict:
    """Least-squares fit of ``k = A·e^(−B·x)`` (x = s/h) in log space.

    ``ln k = ln A − B·x`` is linear in x, so the fit is an exact 1-D
    ``polyfit``.  Requires ≥ 2 distinct x values and all k > 0.  Returns
    ``{"A": ..., "B": ..., "log_residuals": [...], "rms_log_residual": ...}``
    where ``log_residuals[i] = ln(k_meas[i]) − ln(k_fit(x_i))`` (a residual of
    +0.1 ≈ the model underpredicting by ~10 %).
    """
    x = np.asarray(s_over_h, dtype=float)
    k = np.asarray(k_meas, dtype=float)
    if x.shape != k.shape or x.size < 2:
        raise ValueError("need >= 2 (s/h, k) points of equal length")
    if np.any(k <= 0.0):
        raise ValueError("all k_meas must be > 0 for a log-space fit")
    if np.allclose(x, x[0]):
        raise ValueError("need >= 2 distinct s/h values")

    slope, intercept = np.polyfit(x, np.log(k), 1)
    a_fit = float(np.exp(intercept))
    b_fit = float(-slope)
    resid = np.log(k) - (intercept + slope * x)
    return {
        "A": round(a_fit, 4),
        "B": round(b_fit, 4),
        "log_residuals": [round(float(r), 4) for r in resid],
        "rms_log_residual": round(float(np.sqrt(np.mean(resid ** 2))), 4),
    }


def coupling_model_errors(
    s_over_h: Sequence[float],
    k_meas: Sequence[float],
    *,
    a: float,
    b: float,
) -> dict:
    """Per-point error of ``k_model = a·e^(−b·x)`` against measured k.

    Reports the signed relative error ``(k_model − k_meas)/k_meas`` per point
    plus mean/max absolute relative error — the before/after comparison metric
    of the calibration study.  Pure math.
    """
    x = np.asarray(s_over_h, dtype=float)
    k = np.asarray(k_meas, dtype=float)
    model = a * np.exp(-b * x)
    rel = (model - k) / k
    return {
        "k_model": [round(float(v), 5) for v in model],
        "rel_err": [round(float(v), 4) for v in rel],
        "mean_abs_rel_err": round(float(np.mean(np.abs(rel))), 4),
        "max_abs_rel_err": round(float(np.max(np.abs(rel))), 4),
    }


def _width_aware_surface(x: np.ndarray, w: np.ndarray, *,
                         a_coeff: float, a_exp: float,
                         b_coeff: float, b_exp: float) -> np.ndarray:
    """Evaluate ``k = A(w)·e^(−B(w)·x)`` with power-law A and B. Pure math."""
    a = a_coeff * w ** a_exp
    b = b_coeff * w ** b_exp
    return a * np.exp(-b * x)


def _fit_width_aware(x: np.ndarray, w: np.ndarray, k: np.ndarray,
                     kind: str) -> dict:
    """Two-stage width-aware fit; the numeric core of
    :func:`fit_coupling_width_aware` (no input validation, arrays only)."""
    groups: list[dict] = []
    for wv in sorted(np.unique(np.round(w, 6))):
        sel = np.round(w, 6) == wv
        xi, ki = x[sel], k[sel]
        slope, intercept = np.polyfit(xi, np.log(ki), 1)
        groups.append({"w_over_h": float(wv), "n": int(xi.size),
                       "A": float(np.exp(intercept)), "B": float(-slope)})

    lw = np.log(np.array([g["w_over_h"] for g in groups]))
    la = np.log(np.array([g["A"] for g in groups]))
    bs = np.array([g["B"] for g in groups])

    a_exp, a_int = np.polyfit(lw, la, 1)
    a_coeff = float(np.exp(a_int))

    # A group whose coupling RISES with separation fits B <= 0. That is not a
    # coupled line — it is a floor reading, a broken solve, or points fed in
    # with mismatched widths. log(B) would hand back a silent nan surface, so
    # refuse instead: a coefficient set full of nan validates as cleanly as a
    # good one and would poison every downstream comparison.
    if np.any(bs <= 0.0):
        bad = [g["w_over_h"] for g, bv in zip(groups, bs, strict=True) if bv <= 0.0]
        msg = (f"w_over_h group(s) {bad} fit a non-positive decay B — coupling "
               f"must fall with separation; check for floor readings or "
               f"mislabelled widths")
        raise ValueError(msg)

    # Microstrip fits B as its own power law; stripline takes the mean, because
    # B there is width-INDEPENDENT for a physical reason (homogeneous TEM medium
    # ⇒ decay set by the geometry ratio alone). Fitting a spurious exponent to
    # 1.4 % of scatter would be fitting noise.
    if kind == "stripline":
        b_coeff, b_exp = float(np.mean(bs)), 0.0
    else:
        b_exp_f, b_int = np.polyfit(lw, np.log(bs), 1)
        b_coeff, b_exp = float(np.exp(b_int)), float(b_exp_f)

    model = _width_aware_surface(x, w, a_coeff=a_coeff, a_exp=float(a_exp),
                                 b_coeff=b_coeff, b_exp=b_exp)
    resid = np.log(k) - np.log(model)
    return {
        "kind": kind,
        "A_coeff": round(a_coeff, 4), "A_exp": round(float(a_exp), 4),
        "B_coeff": round(b_coeff, 4), "B_exp": round(b_exp, 4),
        "groups": [{"w_over_h": round(g["w_over_h"], 4), "n": g["n"],
                    "A": round(g["A"], 4), "B": round(g["B"], 4)}
                   for g in groups],
        "b_spread": round(float((bs.max() - bs.min()) / bs.mean()), 4),
        "b_width_independent": kind == "stripline",
        "log_residuals": [round(float(r), 4) for r in resid],
        "rms_log_residual": round(float(np.sqrt(np.mean(resid ** 2))), 4),
    }


def fit_coupling_width_aware(
    s_over_h: Sequence[float],
    w_over_h: Sequence[float],
    k_meas: Sequence[float],
    *,
    kind: str = "microstrip",
) -> dict:
    """Two-stage least-squares fit of the WIDTH-AWARE coupling surface (SR-701).

    The width-blind :func:`fit_coupling_ab` fits ``k = A·e^(−B·s/h)``; this fits

        k = A(w/h)·e^(−B(w/h)·s/h),   A(w/h) = A₀·(w/h)^p,  B(w/h) = B₀·(w/h)^q

    which is the form the SR-590 study measured and the one
    :func:`~kicad_mcp.analysis.impedance.coupled_microstrip_coupling_width_aware`
    /
    :func:`~kicad_mcp.analysis.impedance.coupled_stripline_coupling_width_aware`
    ship. Until this existed the shipped coefficients were fitted off-tree and
    transcribed, so they could not be re-derived from the repo when new points
    arrived — and :func:`crosstalk_calibration_report`, the enrollment gate,
    could only grade a form nobody intended to enroll.

    **Procedure** (two-stage, and deliberately not a joint 4-parameter
    optimisation): group the points by ``w/h``; fit ``(A, B)`` per group in log
    space; then fit ``A`` against ``w/h`` in log-log. For ``kind="microstrip"``
    ``B`` is fitted the same way; for ``kind="stripline"`` ``B`` is the mean of
    the per-group values, because a homogeneous TEM medium sets the decay by
    geometry ratio alone — measured at 1.4 % spread there versus 23 % for
    microstrip. Staging it this way keeps every intermediate visible in
    ``groups``, so a bad group shows up as a bad ``(A, B)`` rather than being
    absorbed into a global residual.

    ``s_over_h`` is ``s/b`` and ``w_over_h`` is ``w/b`` for stripline.

    Requires ≥ 2 distinct ``w/h``, ≥ 2 distinct ``s/h`` within **every** group,
    and all ``k > 0``. Note ≥ 2 distinct ``w/h`` only makes the fit *possible* —
    a two-point power law interpolates its anchors exactly and cannot be shown
    wrong, which is why the enrollment gate asks for ≥ 3.

    ⚠ Points sharing a ``(w/h, s/h)`` pair are **not** deduplicated — the fit
    uses what it is given, and a duplicated ratio double-weights that group. The
    shipped microstrip coefficients carry a ~1.5 % arbitrariness from exactly
    this: the study grid holds two scale-control twins at (w/h 1.0, s/h 0.5) and
    only one was used. See ``test_reproduces_the_shipped_microstrip_terms``.

    Returns ``{kind, A_coeff, A_exp, B_coeff, B_exp, groups, b_spread,
    b_width_independent, log_residuals, rms_log_residual}``.
    """
    if kind not in ("microstrip", "stripline"):
        msg = f"kind must be 'microstrip' or 'stripline', got {kind!r}"
        raise ValueError(msg)
    x = np.asarray(s_over_h, dtype=float)
    w = np.asarray(w_over_h, dtype=float)
    k = np.asarray(k_meas, dtype=float)
    if x.shape != k.shape or x.shape != w.shape:
        msg = "s_over_h, w_over_h and k_meas must be the same length"
        raise ValueError(msg)
    if np.any(k <= 0.0):
        msg = "all k_meas must be > 0 for a log-space fit"
        raise ValueError(msg)
    if np.any(w <= 0.0):
        msg = "all w_over_h must be > 0 for a log-log fit"
        raise ValueError(msg)
    uw = np.unique(np.round(w, 6))
    if uw.size < 2:
        msg = "need >= 2 distinct w_over_h to fit a width term"
        raise ValueError(msg)
    for wv in uw:
        xi = x[np.round(w, 6) == wv]
        if xi.size < 2 or np.allclose(xi, xi[0]):
            msg = (f"w_over_h group {wv:g} has < 2 distinct s_over_h — every "
                   f"group needs its own (A, B) fit")
            raise ValueError(msg)
    return _fit_width_aware(x, w, k, kind)


def width_aware_model_errors(
    s_over_h: Sequence[float],
    w_over_h: Sequence[float],
    k_meas: Sequence[float],
    *,
    a_coeff: float,
    a_exp: float,
    b_coeff: float,
    b_exp: float,
) -> dict:
    """Per-point error of the width-aware surface against measured k (SR-701).

    The width-aware counterpart of :func:`coupling_model_errors`, reported in
    the same shape so the two can be compared column-for-column. Pure math.
    """
    x = np.asarray(s_over_h, dtype=float)
    w = np.asarray(w_over_h, dtype=float)
    k = np.asarray(k_meas, dtype=float)
    if x.shape != k.shape or x.shape != w.shape:
        msg = "s_over_h, w_over_h and k_meas must be the same length"
        raise ValueError(msg)
    model = _width_aware_surface(x, w, a_coeff=a_coeff, a_exp=a_exp,
                                 b_coeff=b_coeff, b_exp=b_exp)
    rel = (model - k) / k
    return {
        "k_model": [round(float(v), 5) for v in model],
        "rel_err": [round(float(v), 4) for v in rel],
        "mean_abs_rel_err": round(float(np.mean(np.abs(rel))), 4),
        "max_abs_rel_err": round(float(np.max(np.abs(rel))), 4),
    }


def _loo_holdout(x: np.ndarray, k: np.ndarray) -> dict:
    """Leave-one-out cross-validation of the ``A·e^(−B·x)`` fit.

    For each point: fit on the *other* points, predict the held-out k, record
    the signed relative error.  This is the "reproduce points it was not
    anchored on" half of the SR-590 bar — an in-sample residual cannot show it.
    Needs ≥ 3 points with ≥ 2 distinct x remaining after each removal.
    """
    n = x.size
    if n < 3:
        return {"ran": False, "reason": "need >= 3 points for leave-one-out"}
    rel: list[float] = []
    for i in range(n):
        xi = np.delete(x, i)
        ki = np.delete(k, i)
        if np.allclose(xi, xi[0]):
            return {"ran": False,
                    "reason": f"removing point {i} leaves < 2 distinct s/h"}
        slope, intercept = np.polyfit(xi, np.log(ki), 1)
        pred = float(np.exp(intercept + slope * x[i]))
        rel.append((pred - float(k[i])) / float(k[i]))
    arr = np.abs(np.asarray(rel))
    return {
        "ran": True,
        "rel_err": [round(float(v), 4) for v in rel],
        "mean_abs_rel_err": round(float(np.mean(arr)), 4),
        "max_abs_rel_err": round(float(np.max(arr)), 4),
    }


def _loo_holdout_width_aware(x: np.ndarray, w: np.ndarray, k: np.ndarray,
                             kind: str) -> dict:
    """Leave-one-out cross-validation of the width-aware surface (SR-701).

    Same contract as :func:`_loo_holdout` — refit without each point, predict
    it, record the signed relative error — so the two models' generalization
    can be compared on identical folds. A width-aware refit needs more
    structure to survive than a width-blind one does: dropping the only point
    at some ``w/h``, or the second-to-last ``s/h`` in a group, leaves the
    surface unfittable. That is reported as ``ran: False`` rather than silently
    skipped, because a grid too sparse to cross-validate is exactly the grid
    whose fit should not be trusted.
    """
    n = x.size
    if n < 3:
        return {"ran": False, "reason": "need >= 3 points for leave-one-out"}
    rel: list[float] = []
    for i in range(n):
        xi, wi, ki = np.delete(x, i), np.delete(w, i), np.delete(k, i)
        uw = np.unique(np.round(wi, 6))
        if uw.size < 2:
            return {"ran": False,
                    "reason": f"removing point {i} leaves < 2 distinct w/h"}
        bad = next((wv for wv in uw
                    if (lambda s: s.size < 2 or np.allclose(s, s[0]))(
                        xi[np.round(wi, 6) == wv])), None)
        if bad is not None:
            return {"ran": False,
                    "reason": (f"removing point {i} leaves w/h group {bad:g} "
                               f"with < 2 distinct s/h")}
        try:
            fit = _fit_width_aware(xi, wi, ki, kind)
        except ValueError as exc:
            # A fold that cannot be fitted is a statement about the grid, not a
            # point to skip — skipping would quietly shrink the fold set and
            # flatter the score.
            return {"ran": False,
                    "reason": f"removing point {i}: {exc}"}
        pred = float(_width_aware_surface(
            x[i:i + 1], w[i:i + 1],
            a_coeff=fit["A_coeff"], a_exp=fit["A_exp"],
            b_coeff=fit["B_coeff"], b_exp=fit["B_exp"])[0])
        rel.append((pred - float(k[i])) / float(k[i]))
    arr = np.abs(np.asarray(rel))
    return {
        "ran": True,
        "rel_err": [round(float(v), 4) for v in rel],
        "mean_abs_rel_err": round(float(np.mean(arr)), 4),
        "max_abs_rel_err": round(float(np.max(arr)), 4),
    }


def _width_aware_arm(x: np.ndarray, w: np.ndarray | None, k: np.ndarray,
                     kind: str, loo_mean_max: float,
                     blind_holdout: dict) -> dict:
    """The width-aware half of :func:`crosstalk_calibration_report` (SR-701).

    Fits the width-aware surface, scores it and the shipped width-aware terms
    on the same points, cross-validates leave-one-out, and grades it against
    its own enrollment bar. Returns ``{"ran": False, "reason": ...}`` when the
    data cannot support a width-aware fit at all — an absent width term is
    reported, never assumed harmless.
    """
    from silkrein.analysis.analysis.impedance import (
        _MS_XTALK_W_A,
        _MS_XTALK_W_B,
        _MS_XTALK_W_PA,
        _MS_XTALK_W_QB,
        _SL_XTALK_W_A,
        _SL_XTALK_W_B,
        _SL_XTALK_W_PA,
    )

    if w is None:
        return {"ran": False,
                "reason": ("w_over_h not supplied — a width-aware fit needs "
                           "the width of every point")}
    try:
        fit = fit_coupling_width_aware(x, w, k, kind=kind)
    except ValueError as exc:
        return {"ran": False, "reason": str(exc)}

    if kind == "stripline":
        shipped = {"a_coeff": _SL_XTALK_W_A, "a_exp": _SL_XTALK_W_PA,
                   "b_coeff": _SL_XTALK_W_B, "b_exp": 0.0}
    else:
        shipped = {"a_coeff": _MS_XTALK_W_A, "a_exp": _MS_XTALK_W_PA,
                   "b_coeff": _MS_XTALK_W_B, "b_exp": _MS_XTALK_W_QB}

    holdout = _loo_holdout_width_aware(x, w, k, kind)
    n_wh = int(np.unique(np.round(w, 6)).size)
    n_sh = int(np.unique(np.round(x, 6)).size)

    # "Beats the incumbent OUT of sample" is the check that earns the extra two
    # parameters. A richer model always wins in-sample; only the held-out
    # comparison distinguishes a real width term from absorbed noise.
    blind_ok = bool(blind_holdout.get("ran"))
    wa_ok = bool(holdout.get("ran"))
    beats = bool(wa_ok and blind_ok
                 and holdout["mean_abs_rel_err"]
                 < blind_holdout["mean_abs_rel_err"])
    checks = [
        {
            "name": "geometry_span",
            "pass": n_sh >= 3,
            "detail": f"{n_sh} distinct s/h (need >= 3)",
        },
        {
            "name": "width_span",
            "pass": n_wh >= 3,
            "detail": (f"{n_wh} distinct w/h (need >= 3 — a 2-point power law "
                       f"interpolates its anchors and cannot be refuted)"),
        },
        {
            "name": "holdout_generalizes",
            "pass": bool(wa_ok
                         and holdout["mean_abs_rel_err"] <= loo_mean_max),
            "detail": (
                f"leave-one-out mean |rel err| "
                f"{holdout['mean_abs_rel_err']:.4f} vs limit {loo_mean_max}"
                if wa_ok else f"not run: {holdout.get('reason')}"),
        },
        {
            "name": "beats_width_blind_out_of_sample",
            "pass": beats,
            "detail": (
                f"width-aware LOO {holdout['mean_abs_rel_err']:.4f} vs "
                f"width-blind {blind_holdout['mean_abs_rel_err']:.4f}"
                if wa_ok and blind_ok else
                "not comparable: one of the two leave-one-out runs did not run"),
        },
    ]
    return {
        "ran": True,
        "kind": kind,
        "fit": fit,
        "errors": {
            "fitted": width_aware_model_errors(
                x, w, k, a_coeff=fit["A_coeff"], a_exp=fit["A_exp"],
                b_coeff=fit["B_coeff"], b_exp=fit["B_exp"]),
            "shipped_width_aware": width_aware_model_errors(x, w, k, **shipped),
        },
        "holdout": holdout,
        "enrollment": {
            "ready": all(c["pass"] for c in checks),
            "checks": checks,
        },
    }


def crosstalk_calibration_report(
    s_over_h: Sequence[float],
    k_meas: Sequence[float],
    *,
    w_over_h: Optional[Sequence[float]] = None,
    kind: str = "microstrip",
    loo_mean_max: float = SHIPPED_FIT_LOO_MEAN_ABS_REL_ERR,
) -> dict:
    """Fit the coupling terms to measured couplings and grade them against the
    SR-590 bar — **both** the width-blind and the width-aware form (SR-701).

    Pure math (no solver). Two arms, scored on the same points and the same
    leave-one-out folds so they are directly comparable:

    * the **width-blind** arm re-fits ``k = A·e^(−B·s/h)`` and scores it, the
      shipped IPC-2141A terms and (microstrip only) the shipped FDTD-calibrated
      terms. This is the historical body of this function and its output shape
      is unchanged.
    * the **width-aware** arm (``width_aware``, present when ``w_over_h`` is
      supplied) fits ``A(w/h)·e^(−B(w/h)·s/h)`` via
      :func:`fit_coupling_width_aware` and scores it against the shipped
      width-aware terms. Until SR-701 this arm did not exist, so the gate could
      only certify a form nobody intended to enroll while the two models that
      are 3–70× more accurate went ungraded.

    ``kind`` selects the reference models: ``"stripline"`` scores against the
    IPC stripline terms (0.347/2.9) and reports ``shipped_calibrated: None``,
    since no width-blind stripline calibration exists — grading stripline
    points against the microstrip terms would be a category error.

    The ``enrollment`` blocks are the deliberate gate. SR-375 was fit to a single
    geometry, shipped, and later proven an artifact (SR-477/SR-479), so a
    width-blind fit is only "ready" when it (1) spans ≥ 3 distinct s/h, (2)
    generalizes on held-out points at least as well as the model it would
    replace (``loo_mean_max``), and (3) spans ≥ 2 distinct w/h — a single-width
    anchor structurally *cannot* see the width-blindness that is this form's
    known ±25–40 % residual. Check 3 is reported as **not** passing when
    ``w_over_h`` is omitted: unknown coverage is not coverage.

    ``width_aware.enrollment`` asks for more, because two extra parameters have
    to earn their place: ≥ 3 distinct w/h (a 2-point power law interpolates its
    anchors exactly and cannot be refuted), and a leave-one-out error strictly
    **below the width-blind arm's** on the same folds. A richer model always
    wins in-sample; only the held-out comparison separates a real width term
    from absorbed noise.

    ``ready=True`` is a necessary condition for changing a shipped coefficient,
    never a sufficient one — a default-ON flip still gates on the full floor
    set (``validate_levers_over_full_floor_set``).
    """
    from silkrein.analysis.analysis.impedance import (
        _MS_COUPLING_A,
        _MS_COUPLING_B,
        _MS_XTALK_A,
        _MS_XTALK_B,
        _SL_COUPLING_A,
        _SL_COUPLING_B,
    )

    if kind not in ("microstrip", "stripline"):
        msg = f"kind must be 'microstrip' or 'stripline', got {kind!r}"
        raise ValueError(msg)
    x = np.asarray(s_over_h, dtype=float)
    k = np.asarray(k_meas, dtype=float)
    fit = fit_coupling_ab(x, k)          # validates shape / positivity / spread

    n_distinct_sh = int(np.unique(np.round(x, 6)).size)
    wh: np.ndarray | None
    if w_over_h is None:
        wh = None
        n_distinct_wh: Optional[int] = None
    else:
        wh = np.asarray(w_over_h, dtype=float)
        if wh.shape != x.shape:
            raise ValueError("w_over_h must be the same length as s_over_h")
        n_distinct_wh = int(np.unique(np.round(wh, 6)).size)

    holdout = _loo_holdout(x, k)
    checks = [
        {
            "name": "geometry_span",
            "pass": n_distinct_sh >= 3,
            "detail": f"{n_distinct_sh} distinct s/h (need >= 3)",
        },
        {
            "name": "holdout_generalizes",
            "pass": bool(holdout.get("ran")
                         and holdout["mean_abs_rel_err"] <= loo_mean_max),
            "detail": (
                f"leave-one-out mean |rel err| "
                f"{holdout['mean_abs_rel_err']:.4f} vs limit {loo_mean_max}"
                if holdout.get("ran") else
                f"not run: {holdout.get('reason')}"),
        },
        {
            "name": "width_span",
            "pass": bool(n_distinct_wh is not None and n_distinct_wh >= 2),
            "detail": ("w/h coverage unknown — pass w_over_h= to check it"
                       if n_distinct_wh is None else
                       f"{n_distinct_wh} distinct w/h (need >= 2)"),
        },
    ]
    ipc_a, ipc_b = ((_SL_COUPLING_A, _SL_COUPLING_B) if kind == "stripline"
                    else (_MS_COUPLING_A, _MS_COUPLING_B))
    return {
        "n_points": int(x.size),
        "kind": kind,
        "fit": fit,
        "errors": {
            "fitted": coupling_model_errors(x, k, a=fit["A"], b=fit["B"]),
            "shipped_ipc": coupling_model_errors(x, k, a=ipc_a, b=ipc_b),
            # No width-blind stripline calibration was ever fitted (SR-590 item 2
            # measured the points but the fitted replacement is width-aware).
            "shipped_calibrated": (
                None if kind == "stripline" else
                coupling_model_errors(x, k, a=_MS_XTALK_A, b=_MS_XTALK_B)),
        },
        "holdout": holdout,
        "enrollment": {
            "ready": all(c["pass"] for c in checks),
            "checks": checks,
        },
        "width_aware": _width_aware_arm(x, wh, k, kind, loo_mean_max, holdout),
        "caveats": list(MODEL_CAVEATS),
    }


#: #102: beside a point solved under a declared mask.
MASKED_CAVEAT = (
    "this pair was solved under the board's solder mask; the three k models and every point "
    "they were fitted to are bare copper. solder_mask.coupling_over_bare, where the "
    "mask covers the pair, is what a 2-D solve says it does to k. Do not fit masked and bare "
    "points together")


# ---------------------------------------------------------------------------
# Solver-side: one grid point end-to-end
# ---------------------------------------------------------------------------


def run_calibration_point(
    pcb_path: Path | str,
    *,
    f_max_hz: float = 10e9,
    lambda_frac: int = 40,
    nr_timesteps: int = 40000,
    end_criteria: float = 1e-4,
    n_freq: int = 401,
    peak_f_min_hz: float = 2e8,
    sim_dir: Optional[str] = None,
    verbose: int = 0,
) -> dict:
    """Run one calibration point: 4-port FDTD → NEXT/FEXT peaks → analytic k.

    Wraps :func:`~kicad_mcp.openems.run.simulate_coupled_lines` (solver — do
    not call from the default test tier) and attaches the analytic coupling
    coefficient for the extracted geometry plus the measured peaks.  Default
    solver knobs mirror ``test_coupled_lines_fdtd_invariants`` (the passing
    D4 configuration, ~30–90 s per point).
    """
    from silkrein.analysis.analysis.impedance import (
        coupled_microstrip_coupling,
        coupled_microstrip_coupling_width_aware,
        coupled_stripline_coupling,
        coupled_stripline_coupling_width_aware,
    )

    from .run import simulate_coupled_lines

    result = simulate_coupled_lines(
        pcb_path,
        f_max_hz=f_max_hz,
        lambda_frac=lambda_frac,
        nr_timesteps=nr_timesteps,
        end_criteria=end_criteria,
        n_freq=n_freq,
        sim_dir=sim_dir,
        verbose=verbose,
    )
    if not result.get("ok"):
        from .workdir import refusal_of
        return {"ok": False, "error": result.get("error", "unknown"),
                **refusal_of(result)}

    geom = result["geometry"]
    peaks = next_fext_from_result(result, f_min_hz=peak_f_min_hz)
    # The reference dimension follows the kind (issue SR-609): microstrip h,
    # stripline b. Grading a stripline point against the microstrip form would
    # be a category error, and the ratio itself would be wrong.
    kind = geom.get("kind", "microstrip")
    ref_sep = geom.get("ref_sep_mm") or geom["h_mm"]
    s_over_h = geom["gap_mm"] / ref_sep
    if kind == "stripline":
        k_analytic = coupled_stripline_coupling(ref_sep, geom["gap_mm"])
        # No width-BLIND stripline calibration was ever fitted; the SR-590 item-2
        # replacement is width-aware, and it is reported below.
        k_calibrated = None
        k_width_aware = coupled_stripline_coupling_width_aware(
            ref_sep, geom["gap_mm"], geom["width_mm"])
    else:
        k_analytic = coupled_microstrip_coupling(ref_sep, geom["gap_mm"])
        k_calibrated = coupled_microstrip_coupling(ref_sep, geom["gap_mm"],
                                                   calibrated=True)
        k_width_aware = coupled_microstrip_coupling_width_aware(
            ref_sep, geom["gap_mm"], geom["width_mm"])
    k_fdtd = peaks["next_peak_lin"]
    masked = bool((result.get("solder_mask") or {}).get("modelled"))

    def _rel(model) -> float | None:
        if model is None or k_fdtd <= 0:
            return None
        return round((model - k_fdtd) / k_fdtd, 4)

    return {
        "ok": True,
        "geometry": geom,
        "kind": kind,
        "s_over_h": round(s_over_h, 4),
        "k_analytic": round(k_analytic, 5),
        "k_analytic_calibrated": (round(k_calibrated, 5)
                                  if k_calibrated is not None else None),
        # The width-aware surface (SR-590) — the most accurate model we have for
        # either kind, and the one the router does NOT yet use. Reported per
        # point so a measurement immediately shows all three side by side.
        "k_analytic_width_aware": round(k_width_aware, 5),
        "k_fdtd": k_fdtd,
        "rel_err_vs_fdtd": {"shipped_ipc": _rel(k_analytic),
                            "shipped_calibrated": _rel(k_calibrated),
                            "shipped_width_aware": _rel(k_width_aware)},
        "envelope": envelope_check(geom["width_mm"], geom["gap_mm"], ref_sep,
                                   kind=kind),
        # Is this a measurement or a floor reading? MEASURED: the microstrip rig
        # bottoms out at k = 0.0035 (SR-590), so a weakly-coupled point can look
        # like real coupling while being 100x the true value. Only meaningful
        # for microstrip — the enclosed stripline rig resolves ~40 dB deeper.
        "floor": {
            "floor_lin": MEASURED_NEXT_FLOOR_LIN,
            "ratio": (round(k_fdtd / MEASURED_NEXT_FLOOR_LIN, 2)
                      if kind == "microstrip" and k_fdtd > 0 else None),
            "above_floor": (bool(k_fdtd >= NEXT_FLOOR_MIN_RATIO
                                 * MEASURED_NEXT_FLOOR_LIN)
                            if kind == "microstrip" else True),
            "note": ("microstrip floor measured at s/h=10; stripline is "
                     "enclosed by two PEC planes and has no radiative path"),
        },
        "peaks": peaks,
        "validation": result["validation"],
        # #102: the coat the pair was solved under. The three models are bare copper.
        "solder_mask": result.get("solder_mask"),
        # #257: the run's energy trace, so a caller can grade the run before
        # reading k off it (`run_health.run_misses(point)`).
        "engine_health": result.get("engine_health"),
        # Line metrics + the per-point known-answer control. A stripline is a
        # homogeneous medium, so eps_eff IS eps_r exactly — not a fitted
        # formula. Every stripline point therefore carries its own verdict on
        # whether the geometry, mesh and port were right, rather than relying on
        # one acceptance test having passed once. Microstrip gets no such check:
        # its eps_eff is a fit, so a bad mesh can hide inside it.
        "line": result.get("line"),
        "eps_eff_check": _eps_eff_check(kind, result),
        # Line-referenced coupling (SR-648): the same measurement with the 50 Ω
        # port mismatch renormalised away, i.e. what a matched system sees.
        # `recip_max_db` is the gate — a valid renormalisation preserves
        # reciprocity, and the shortcut that did not was caught by exactly this.
        "line_referenced": _line_referenced(result, peak_f_min_hz),
        "sim_path": result["sim_path"],
        "caveats": [*MODEL_CAVEATS, *([MASKED_CAVEAT] if masked else [])],
    }


def _line_referenced(result: dict, peak_f_min_hz: float) -> dict | None:
    """NEXT/FEXT peaks from the line-referenced S-matrix (issue SR-648).

    ``k_fdtd`` is measured with 50 Ω ports, but ``max_f|S21| = C0`` holds only
    for matched terminations, so it carries a mismatch term whenever the line's
    Z0 differs from 50 Ω. Because ``Z0 ∝ 1/√εr`` at fixed geometry, that term
    moves with εr — which is why the SR-590 εr arm could not be attributed.

    Returns the renormalised peaks plus ``recip_max_db``: a genuine
    renormalisation preserves reciprocity, and reporting it keeps the check that
    caught the invalid shortcut visible at the point of use.
    """
    s4_line = result.get("s4_line_db")
    if not s4_line:
        return None
    peaks = next_fext_from_result(
        {"freq_hz": result["freq_hz"], "s4_db": s4_line},
        f_min_hz=peak_f_min_hz)
    recip = result.get("line_recip_max_db")
    return {
        "reference_ohm": result.get("line_reference_ohm"),
        "k_fdtd": peaks["next_peak_lin"],
        "peaks": peaks,
        "recip_max_db": recip,
        "trusted": bool(recip is not None and recip < 1.0),
    }


def _eps_eff_check(kind: str, result: dict) -> dict | None:
    """Known-answer verdict for a stripline point: measured εeff vs εr."""
    if kind != "stripline":
        return None
    line = result.get("line") or {}
    measured = line.get("eps_eff")
    expected = (result.get("analytic") or {}).get("eps_eff_exact")
    if measured is None or not expected:
        return {"ok": None, "reason": "no line metrics extracted"}
    rel = (measured - expected) / expected
    return {
        "expected": expected,
        "measured": measured,
        "rel_err": round(rel, 5),
        "ok": bool(abs(rel) <= 0.05),
        "note": ("homogeneous medium ⇒ eps_eff is eps_r exactly; a miss here "
                 "invalidates the point regardless of how clean S21 looks"),
    }
