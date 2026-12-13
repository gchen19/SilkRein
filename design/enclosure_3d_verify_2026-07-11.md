# Board-in-enclosure 3D interference verify (issue SR-90, session 5)

**Status: shipped + demonstrated end-to-end 2026-07-11.** Unblocked by SR-93
(PR SR-205: real parametric STEP solids). This note records the handshake
between kicad_mcp and a mechanical-CAD MCP session (DriftPin), the
coordinate-frame convention that makes the assembly transform-free, and a
worked demo where the CAD kernel's verdict and the analytic
`check_enclosure_fit` agree in both directions — a fitting enclosure passes,
a too-low lid is caught, with matching numbers.

## The pieces

- `kicad_mcp/enclosure.py` — enclosure constraint model + analytic checker
  (SR-90 sessions 1–2, merged PR SR-144/SR-166).
- `kicad_mcp/enclosure_3d.py` (**new**) — `board_step_frame(pcb)` +
  `enclosure_to_solid_spec(enclosure, pcb)`: emits the enclosure as explicit
  box/cylinder solids in the **board-STEP frame**, plus port-window cut
  boxes, an import-alignment gate, and the expected-checks contract.
  Exposed as the `enclosure_to_solid_spec` MCP tool.
- `kicad_mcp/threed/heights.py` — two fixes shipped alongside (see
  "Measurement honesty" below).
- DriftPin MCP (FreeCAD worker) — imports the exported `board.step`,
  instantiates the solids verbatim, runs `interference_check` +
  `min_clearance`.

## Board-STEP frame — the trap, stated once

`kicad-cli pcb export step` with the **default** origin (no
`--drill-origin` / `--grid-origin` / `--user-origin`), measured on
kicad-cli 10.0.0 and pinned by
`tests/test_enclosure_3d.py::test_board_step_frame_matches_kicad_cli` and
`::test_component_seat_planes_match_kicad_cli`:

| board file | STEP |
|---|---|
| `x` | `x` (unchanged) |
| `y` (y-down) | `-y` (y-up) |
| substrate body | `z ∈ [0, Σ dielectric thicknesses]` (1.53 mm for the emitted 2-layer stackup) |
| top (F.Cu) model seat plane | `z = Σdielectric + t_cu_front + 0.05` |
| bottom (B.Cu) model seat plane | `z = -(t_cu_back + 0.05)` |

The `0.05 mm` is an unconditional KiCad exporter constant
(`KICAD_STEP_SEAT_EXTRA_MM`): it does not vary with solder-mask thickness
and is unaffected by `--no-extra-pad-thickness` (both probed empirically).
Boards without a stackup section fall back to
`substrate = (general thickness) − 2×0.035` with a warning.

**Alignment gate:** before trusting any verdict, the imported board's
largest solid (the substrate) must have exactly the AABB
`spec["board_step"]["substrate_box_mm"]`. This catches a non-default export
origin — the classic silent failure.

**Z anchoring (dual anchor):** the seat planes sit `2·(t_cu + 0.05)` apart
around the substrate, which is ≈0.1 mm more than `(general thickness)`.
Above-board solids (lid, zone ceilings) anchor to the top seat plane;
below-board solids (floor, bosses, bottom zones) to the bottom seat plane;
generic keep-outs anchor by their z-midpoint's side. The mismatch is
absorbed inside the board slab — where nothing is checked — so the air gaps
on both sides are exact and the CAD gap relates to the analytic margin by
identity: `measured gap = analytic margin + required clearance` (lid/floor/
wall), `measured gap = analytic margin` (zone/keep-out hard limits).

## Measurement honesty — two heights.py fixes

1. **Trailing-dot reals.** KiCad's own STEP writer emits `125.`, `0.` —
   the old `_CARTESIAN_RE` required digits after the dot and silently
   skipped every such point (a kicad-cli-exported board read as "no
   CARTESIAN_POINT data").
2. **Placement-lifted bodies.** OCC-authored STEPs (including SR-93's
   generated solids) can write the body in a local frame lifted by an
   `AXIS2_PLACEMENT_3D`: a 0603 with 0.1 mm seating standoff is written as
   `z ∈ [0, 0.55]` + placement `(0,0,0.1)`. The point-scan under-read the
   height by exactly the standoff (0.65 → 0.55 — anti-conservative for fit
   checking). New `step_bbox_mm_exact()` prefers a kernel-measured bbox
   (via the optional `[solids]` build123d backend, cached per path+mtime,
   graceful fallback to the point-scan) and is now what
   `part_heights` uses for STEP models. Vendor UL STEPs bake their
   coordinates, so their pinned values are unchanged.

## Worked demo (DriftPin session, 2026-07-11)

Fixture: the `test_enclosure_fit` board — 30×20 mm outline at (95,45),
1.6 mm / core 1.53 mm — with **real SR-93 STEP solids attached**: U1 top 0603
(h = 0.65 mm incl. 0.1 standoff), C2 bottom 0603 (h = 0.65), J1 a
deliberately tall 5.1 mm body at the east edge. Exported via
`kicad-cli pcb export step` (default origin). Enclosure: 40×30 cavity,
board offset (5,5), standoff 3 mm, clearances 0.5 mm, one top zone
("display", ceiling 1.0 mm, over U1), one bottom rib keep-out, one boss
post (d 5), one east port window (center 15, width 8) for J1.

Scratch artifacts: `scratchpad/iss90/frameprobe/` (board, models,
`board_models.step`, `solid_spec_Z{11,8}.json`, `analytic_Z{11,8}.json`).

### Case A — cavity Z = 11 mm (fits)

Alignment gate: imported substrate AABB `[95,-65,0,125,-45,1.53]` ==
`substrate_box_mm` exactly. `interference_check` over board + 9 enclosure
solids: **empty**. Clearances:

| pair | DriftPin gap (mm) | analytic margin (mm) | identity |
|---|---|---|---|
| board ↔ lid | **1.300** (at J1 top, z 6.715→8.015) | J1 envelope +0.8 | 0.8 + 0.5 ✓ |
| board ↔ zone ceiling | **0.350** (at U1 top, 2.265→2.615) | zone +0.35 | exact ✓ |
| board ↔ floor | **2.350** (at C2 bottom, −0.735→−3.085) | C2 envelope +1.85 | 1.85 + 0.5 ✓ |
| board ↔ east wall (window cut) | 3.896 (J1 corner → window jamb) | setback margin +0.45 | different measures, both clear |
| board ↔ west wall | 5.000 (board edge → wall) | west edge margin +4.5 | 4.5 + 0.5 ✓ |
| board ↔ rib keep-out | 0.585 (substrate bottom → rib top) | no part hit | clear ✓ |
| board ↔ boss post | 0.085 (substrate bottom → post top) | — (post supports board) | contact-by-design gap |

Analytic `check_enclosure_fit`: `fits=True, 0 errors, 0 unverifiable`.
**Agreement: PASS / PASS.**

### Case B — cavity Z = 8 mm (too-low lid, caught)

Lid underside drops to z = 5.015; J1 top is 6.715.

- DriftPin `min_clearance(board, lid)`: `status="interference",
  overlap_volume_mm3 = 32.351`. Formal `interference_check` flags exactly
  the `board ↔ lid` pair, 32.351 mm³ (≈ J1's 4.9×3.9 body × 1.7 mm
  interpenetration; the analytic raw overlap 6.715 − 5.015 = 1.7 mm ✓).
- Zone ceiling stays clear at 0.350 (its underside doesn't move with Z).
- Analytic: `fits=False`, single finding `part_height_envelope` J1
  `margin −2.2` (= −(1.7 interpenetration + 0.5 required clearance) ✓).

**Agreement: FAIL / FAIL, same offender, numerically consistent.**

## Handshake recipe (for the next session)

1. Attach real solids (`generate_and_attach(..., emit_step=True)` or vendor
   STEPs) — WRL-only parts are invisible to the mechanical check and are
   reported `unverifiable` by the analytic checker.
2. `kicad-cli pcb export step -o board.step <pcb>` — default origin.
3. `enclosure_to_solid_spec(enclosure, pcb)` (MCP tool or import).
4. DriftPin: import `board.step` (`Part.Shape().read` via `run_script`);
   **check the alignment gate**; `add_primitive` each `solids[]` entry
   (boxes are min-corner + w/d/h; cylinders base-center + r/h),
   `boolean_op cut` each `cuts[]` entry from its `apply_to` wall;
   `make_assembly` + link; `interference_check` + per-pair `min_clearance`
   against `expected_checks`.
5. Cross-check with `check_enclosure_fit` — disagreements mean a frame bug
   (check the gate first) or a height-measurement gap (check
   `height_source`).

## Residuals / not covered here

- Optimal cross-side height-splitting (research, stays open on SR-90).
- THT pin protrusion below the board is still a documented analytic
  residual; the CAD check sees it *if the model carries it* — the solid
  path is strictly more honest there.
- The point-scan vs kernel bbox duality: without the `[solids]` extra the
  analytic heights of generated solids revert to the 0.1 mm-low point-scan
  values. `height_source` stays `"step"` either way; the kernel path is
  preferred automatically when available.
- `interference_check` volumes below OCC tolerance (~1e-7) and pure face
  contact report as no interference; contact-by-design (boss posts) shows
  up as the 0.085 mm seat-extra gap, not contact.
