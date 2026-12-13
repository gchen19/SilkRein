# Next-session kickoff — clearance guard + R8 + plane diag shipped; boot-cap escape clip is next

**Branch:** pcb-pipeline-dev (PUSHED, HEAD `1119990e`). **Read first:** this doc +
`design/plane_residual_scoping_2026-06-28.md` (the plane dig) +
`design/config_pullup_resnap_2026-06-28.md` (R8). Supersedes
`design/placer_clearance_kickoff_2026-06-29.md`.

## What shipped this session (git-verified, all PUSHED)
| commit | what |
|---|---|
| `40551b69` | **input-cap clearance guard** — closed the GOODHART short (C1 on exposed pad, C2 on BP cap). Edge-normal direction + courtyard back-off/revert. tps546c23 placed DRC shorting 5→2 / clearance 4→2 (residual = intra-U1 synthetic footprint). |
| `026ae62c` | **placed-board DRC triage guardrail** — `drc_triage.triage_placement_drc` splits placement-actionable vs intra-IC synthetic shorts; gallery flags placement shorts loudly (the routing metric is short-blind). +8 tests. |
| `db056f3a` | **R8/SMB_ALERT config-pull-up re-snap** — `_place_config_pullups` tucks pull-ups adjacent to their IC pin (thin, tangentially-slid stack). R8 6.5→2.6 mm, score 0.71→0.749, FR-alone 15→11. ⚠ cooperative count flat 3→3 (residual shifted SMB_ALERT→BOOT). Gated single-rail no-gold. |
| `1119990e` | **tps546c23 F.Cu local power pours** — recipe `local_power_pours:["VIN","VOUT"]` + `render_nogold_wiring._apply_local_power_pours` post-route stamp. Gallery **52→2** (VOUT plane-tie closes). |

**Key reframe:** the cooperative 3-floor was NOT plane fragmentation (planes are intact
single islands). It was (a) missing F.Cu local power pours [FIXED] and (b) the boot cap
in the switcher keepout [next].

## ▶ START HERE — boot-cap escape clip (closes BOOT/SW, cooperative 2→0)
The last 2 cooperative-residual nets are **BOOT/SW**: the boot cap **C5**
(`role=boot, side_hint=S`, datasheet Fig 52 wants CBOOT south near L1) gets dragged
~4 mm S to (146.8, 106.1) — on the switcher keepout boundary, **wrong side of it from
pins 7/8** (y≈102) — so its tracks can't cross the keepout. Measured:
`scratch/diag_vin_residual.py tps546c23` → BOOT/SW each `missing=1`.

**The fix (mirror the inductor):** `_inductor_escape_clips`
(`pcb_writer.py:2962`) carves a corridor out of the switcher keepout for the
inductor's non-switch pads. Add the analogous **boot-cap escape clip** — clip the
keepout so a corridor opens from C5's pads to the IC BST/SW pins (7/8). `ko.loop_components`
already includes C5; `ko.bootstrap_nets`/`switch_nets` name its nets. Watch:
- C5 is on the keepout *boundary*, not strictly inside — the clip must open a
  *cross-keepout* corridor, not just free the pad (a naive `_free_trapped_pads`
  extension was a no-op; reverted).
- **Gold-safety:** any switcher-keepout change risks the calibrated switcher golds
  (max38641, bq25622, tps61235…). Verify those keepout zones stay byte-identical —
  the clip should be a no-op when the boot cap is already outside the keepout.
- Validate on the REAL route (cooperative) — `scratch/exp_local_power_pours.py` /
  `eval_pipeline_coop.py` — not just geometry. Target cooperative 2→0.

Alternative if the clip is intractable: coordinated multi-part W-edge placement (C5
competes with the pull-up stack + 8 resistors for the same crowded gap) — bigger.

## Deferred (priority order)
- **local_power_pours into the MAIN `orchestrator.autoroute`** — it's gallery-only
  today (`render_nogold_wiring._apply_local_power_pours`). The fab path
  (`orchestrator.autoroute(cooperative=True)`) doesn't apply recipe local power pours.
  Architectural: the orchestrator doesn't know recipes — needs the roles/nets passed in.
- **tps65263 L2-inductor-on-U1 placement shorts** — 4 *pre-existing* placement-class
  shorts (L2 LX2 pad shorting U1 BST2/GND/VIN + C12/C2), surfaced by the new
  `drc_triage` guardrail. A separate multi-rail placement bug (NOT from any lever this
  session — verified byte-identical baseline). `scratch/diag_resnap_drc.py tps65263`.
- **tps59124 trailing decaps** (cosmetic) — `_place_output_cap_row` wide east pitch.

## Standing lessons (reinforced this session)
- Validate placement/pour levers against **DRC + the REAL cooperative route**, not the
  scorer or the short-blind unconnected metric (the input-cap GOODHART; R8 closed a net
  but didn't move the routed count).
- Don't name a bug before measuring the geometry ("plane fragmentation" was wrong —
  parsing the zone fills refuted it in minutes).

## Harnesses (gitignored, `kicad_mcp/scratch/`)
- `diag_vin_residual.py <part>` — cooperative route + per-net unconnected pad detail.
- `exp_local_power_pours.py` — route → stamp F.Cu islands → re-measure.
- `diag_resnap_drc.py <part>` — placed-board DRC, triaged shorting/clearance.
- `score_nogold.py <parts…>` — intent/considerations score + short count.
- `eval_pipeline_coop.py <part>` — `autoroute(cooperative=False vs True)` unrouted.
