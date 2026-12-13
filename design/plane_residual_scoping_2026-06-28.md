# tps546c23 cooperative residual — it's NOT plane fragmentation

**Date:** 2026-06-28 · **Branch:** pcb-pipeline-dev · Continues
`design/config_pullup_resnap_2026-06-28.md` (the cooperative 3-floor "VIN/VOUT
plane fragmentation" the R8 work flagged as next).

## TL;DR — the framing was wrong
The cooperative 3-floor is **not** plane fragmentation. The In1 (GND) and In2 (VIN)
planes are **intact single islands** spanning the board (verified by parsing the zone
fills). The residual decomposes into **two unrelated root causes**:

1. **VOUT/VIN plane-tie — a missing F.Cu local power pour.** U1 has *no exposed pad*;
   GND/VIN/VOUT are fine-pitch peripheral SMD pads (0.25 mm wide) that can't take a
   via-in-pad. They need an **F.Cu local-power-pour island** to join them — exactly what
   the sibling recipe `tps546c25.json` does (`"local_power_pours": ["VIN","VOUT"]`) but
   `tps546c23.json` lacked. **FIXED + validated:** added the field + wired post-route
   stamping into the gallery → cooperative **3 → 2** (VOUT closes).

2. **BOOT/SW — the boot cap is in the switcher keepout.** C5 (`role=boot, side_hint=S`)
   gets dragged ~4 mm S by its hint to (146.8, 106.1) — **inside the switcher keepout**
   `y[105.6,106.9]`, on the *wrong side* of it from the BOOT/SW pins (7/8 at y≈102), so
   its tracks can't cross. **DEFERRED — genuinely hard** (see below).

## What was measured
- **Zones:** 3 — In1(GND) plane, In2(VIN) plane (each 1 filled island, board-area),
  and a *tiny* switcher keepout `x[140.8,146.8] y[105.6,106.9]` (6×1.3 mm, NOT
  plane-splitting). So "fragmentation" was a wrong guess.
- **Vias:** 7, all GND, all F.Cu↔B.Cu, all at the *caps* (return_vias) — **none** under
  the IC's power-pad rows, and **zero VIN vias** (VIN's `wide_nets` entry has
  `inner_layer=False`, so `generate_wide_net_vias` skips it).
- **Residual (cooperative_route, GND excluded as a plane):** `{BOOT, SW, VOUT}` = 3.
  Per-net detail: GND U1 pads 13/19/20/26 + VIN pad 21 don't reach their inner plane
  (the plane-tie failure); BOOT/SW are C5's pads.

## Fix 1 — local power pours (SHIPPED, validated)
`local_power_pour_specs` floods a tight F.Cu island over each power net's cap+pin
cluster (priority above the GND flood, KiCad voids around existing copper so it's
DRC-safe post-route). Joining the fine-pitch VOUT pads into one island closes the VOUT
plane-tie without any via-in-pad. Validated `scratch/exp_local_power_pours.py`:
stamping VIN/VOUT F.Cu islands post-route drops the cooperative residual **3 → 2**.
- Recipe: `tps546c23.json` += `"local_power_pours": ["VIN","VOUT"]` (build-neutral —
  consumed post-route only; score 0.749 unchanged, placement byte-identical).
- Pipeline: `render_nogold_wiring._apply_local_power_pours` stamps + refills after the
  best route, recounts (mirrors the `route_floor_distance` recipe flow).

## Fix 2 — boot cap in the keepout (DEFERRED, hard)
C5 sits on the keepout's boundary (its BOOT pad at x=146.8 = keepout xmax), on the
*wrong side* of the keepout from pins 7/8 (north of it). Why it's hard:
- **Trapped-pad freeing doesn't apply.** `_free_trapped_pads` only iterates
  `ko.inductors`; extending it to `ko.loop_components` caps was a no-op here because C5
  is on the keepout *boundary*, not strictly inside — and even freeing the pad wouldn't
  open the *cross-keepout* corridor the BOOT/SW tracks need.
- **No clean re-seat.** C5 should sit at pins 7/8, but those are on the overcrowded W
  edge (8 resistors + the new pull-up stack) and there's only a ~0.9 mm gap between the
  IC south edge (y≈104.7) and the keepout (y≈105.6) — too thin. The datasheet itself
  (Fig 52) wants CBOOT *south* near L1, which is exactly where the keepout sits → a
  genuine datasheet-vs-keepout conflict.
- **Real fix = a boot-cap escape clip** (carve a corridor from C5 to the BST/SW pins
  out of the keepout, mirroring `_inductor_escape_clips`) OR a coordinated multi-part
  W-edge placement (C5 competes with the pull-ups for the same gap). Both are a focused
  session, not a quick re-snap. Closes BOOT/SW → cooperative 2 → 0.

## Lessons
- "Plane fragmentation" was an untested label; parsing the actual zone fills (single
  islands) refuted it in minutes. Diagnose the geometry before naming the bug.
- A no-exposed-pad fine-pitch power IC ties its F.Cu power pads to the plane via an
  **F.Cu local power pour**, not via-in-pad — the tps546c25 strategy, now ported.

## Harnesses (gitignored, `kicad_mcp/scratch/`)
- `diag_vin_residual.py <part>` — cooperative route + per-net unconnected pad detail.
- `exp_local_power_pours.py` — route → stamp F.Cu VIN/VOUT islands + GND flood →
  re-measure (the fix-1 validation).
