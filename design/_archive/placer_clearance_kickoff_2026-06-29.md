# Next-session kickoff — cooperative pipeline shipped; cluster-re-snap DRC bug found

**Branch:** pcb-pipeline-dev (PUSHED, HEAD `3d276cb5`). **Read first:** this doc +
`design/cooperative_main_pipeline_2026-06-28.md` (the cooperative-into-pipeline work +
the VIN/R8 diagnosis). Supersedes `design/placer_next_session_kickoff_2026-06-29.md`.

## What shipped last session (git-verified, PUSHED `3d276cb5`)

**Cooperative router (FR bulk + KRT 0.16.2 finish) wired into the MAIN `autoroute`
path** (was gallery-only). `cooperative.krt_finish_residual` (augments an existing FR
route, no re-route) + `cooperative.poured_plane_nets` (auto-exclude planes);
`orchestrator.autoroute(cooperative=False default → callers byte-id)`; MCP `autoroute`
tool `cooperative=True` default (fab on, degrades FR-only without KRT). Strict best-of.
Renders in `renders/pcb/2026-06-28/cooperative-{tps546c23,tps59124,tps65263,adp5052}/`.

| part | FR-alone | cooperative (main pipeline) |
|---|---|---|
| tps546c23 | 16 | **3** |
| tps59124 | 11 | **2** |
| tps65263 | 15 | **8** |
| adp5052 | 8 | **7** |

Dead-end (reverted, `scratch/vin_escape_deadend.patch`): the VIN via-in-pad escape —
VIN is already a poured plane (In2.Cu), so the gate-escape analogue doesn't transfer
(count 4→4).

## ▶ START HERE — the cluster re-snap creates DRC SHORTS (user-caught, eyeball)

Rendering the cooperative boards surfaced a real legality bug the route metric hid:
**the unconnected-items count says "routed to 3" but the placed tps546c23 board has 5
`shorting_items` + 4 `clearance` ERRORS.** Two causes (measured on the placed board,
`scratch/diag_*` pattern — build placed, `cli.drc`, parse pads):

### (a) Placement bug — `_place_input_cap_cluster` has NO clearance guard (FIX THIS)
The input-cap re-snap (`board_placer._place_input_cap_cluster`, shipped `d985ad65`)
seats caps "one `cluster_gap` outboard of the VIN pin along the `side_hint` octant",
but it never checks pad clearance, so on tps546c23:
- **C1 lands ON U1's exposed center pad** (C1 at (149.2,102.9)/(149.2,101.0); U1 pad 41
  exposed at (148.8,101.6)) → 2 clearance errors. The VIN pin (pad 21) is on the IC's
  **SE corner**; the recipe `side_hint` is **N**, so "N-outboard from a corner pin"
  points *into the IC body / exposed pad*, not away from it. The octant outboard
  direction must be reconciled with which IC EDGE the pin sits on (push along the
  outward EDGE NORMAL, not the raw hint, when the hint points inward).
- **C2 shorts the BP cap C7** (C2 GND (152.6,101.0) vs C7 BP3 (152.3,100.1), different
  nets, ~0.95 mm) → the cluster ignores other already-placed caps.
- The GND-stitch vias on those caps inherit the collision (2 more shorts).

**The fix (the standing lesson, applied):** add a clearance/DRC guard to the cluster
re-snaps — after computing a snapped position, REJECT it (fall back to the legalizer's
spot, or back off along the outward normal) if its pads violate clearance against the
IC (incl. the exposed pad) or any already-placed neighbour. Validate against **DRC**
(`shorting_items`/`clearance` count on the placed board), NOT just the proximity score
— the re-snap is a textbook GOODHART (scorer up, DRC broken). Audit the sibling
re-snaps for the same gap: `_place_output_cap_row`, `_place_input_cap_cluster`, the BP
decap placement, and the `_place_fb_trip_dividers` freeze.

### (b) Synthetic-footprint shorts — NOT placement-fixable (data issue, separate)
The remaining ~5 errors are intra-U1: adjacent IC pads ~0.49 mm apart short (U1.12 SW ↔
U1.13 GND; U1.20 GND ↔ U1.21 VIN), the exposed pad too close to edge pads (U1.1↔U1.40,
U1.32↔U1.33). These are present on **every** build of this part — the no-gold catalog
land pattern is wrong/oversized. No arrangement fixes them; they need real footprints.
**Implication:** the no-gold gallery "routing wins" are genuine on the *unconnected*
metric, but these synthetic-footprint boards were never DRC-clean. The build does NOT
hard-fail on DRC errors, so this slipped through. Consider a DRC-error gate (or at
least a loud warning) on the no-gold gallery so a clustering regression can't hide.

## Deferred (unchanged priority order)
- **R8 / SMB_ALERT placement** — the genuine `needs_placement` residual: the
  SMB_ALERT↔VIN pull-up R8 stranded in the overcrowded 8-deep W-edge resistor column
  ~6 mm from pin 6. Closes SMB_ALERT + 1 VIN connection (cooperative 4→3 at best).
- **VIN In2-plane fragmentation** — C1 + the PVIN-side islands don't merge (likely the
  all-layer switcher keep-out splitting In2); a pour/keep-out fix, not placement.
- **tps59124 trailing decaps** (user-flagged image #2) — `_place_output_cap_row` chains
  the output caps east at a fixed pitch with wide gaps; a compactness tidy-up, cosmetic.
- **Gallery → orchestrator cooperative** — route `render_nogold_wiring._route_best`
  through the new `orchestrator.autoroute(cooperative=True)` to drop its bespoke
  cooperative best-of.

## Standing lesson (reinforced HARD this session)
A placement lever validated against the SCORER but not DRC/legality is a GOODHART trap.
The input-cap re-snap scored 0.728 and "routed to 3" while shorting caps onto the
exposed pad. **ALWAYS run DRC (`shorting_items`/`clearance`) on the placed board after
a placement lever — the unconnected-items routing metric does NOT catch shorts.**

## Harnesses (gitignored, `kicad_mcp/scratch/`)
- `render_cooperative.py <part>` — build placed → `autoroute(cooperative=True)` →
  render into `renders/pcb/<date>/cooperative-<part>/`.
- `eval_pipeline_coop.py <part>` — `autoroute(cooperative=False vs True)` → unrouted.
- DRC-on-placed check: build placed, `KiCadCli().drc(pcb, schematic_parity=False)`,
  group `report["violations"]` by `type`, filter `shorting_items`/`clearance` and print
  the two `items` descriptions + `pos` (that's how (a)/(b) were separated).
