# Next-session kickoff — boot-cap escape clip shipped (SW closed, coop 2→1); BOOT GND-pad-row congestion is next

**Branch:** pcb-pipeline-dev (committed, **NOT pushed**, HEAD `5f723162`).
**Read first:** this doc + `design/placer_next_session_kickoff_2026-06-29b.md`
(the prior kickoff — local-power-pours + clearance-guard + R8 context).

## What shipped this session (git-verified, committed `5f723162`, NOT pushed)
| commit | what |
|---|---|
| `5f723162` | **boot-cap escape clip** — `_bootcap_escape_clips` (`pcb_writer.py`) carves the switcher keep-out's east edge back **past the IC BST/SW pins** so the dragged-south CBOOT (tps546c23 C5) corridor opens. Cooperative **SW closes, residual 2→1** (the local-power-pour path). +1 regression test. |

### The mechanism (what worked, what's different from the inductor clip)
- C5 (`role=boot`, `side_hint=S`) lands at the keep-out's **east boundary**
  (pad x≈146.8 = zone max-x), on the wrong side of it from U1's BST/SW pins
  (x≈145.7, north). FR walls the BOOT/SW corridor.
- Unlike `_inductor_escape_clips` (frees ONE pad's radial corridor), the boot
  cap's corridor must reach a pin on the **far** side of the zone — so the clip
  is pushed **past the IC pin** (`lo = min(cap_pad, ic_pin)` − 0.4 mm), not just
  the cap pad. Freeing the cap pad alone is a no-op (the IC pin stays walled —
  same dead end as the reverted `_free_trapped_pads` extension).
- Result: zone east edge 146.8 → **145.3**; SW routes straight through the
  freed region (`(146.0,105.73)→(145.39,105.11)→(143.8,105.11)`).

### Gold-safety (the hard part — three gates, verified byte-identical)
The first cut fired on **adp5052** (C3/C7/C10/C13, genuine boot caps) and
**lt3045** (C1, an LDO VIN/GND input cap — a false positive). Three gates now
isolate the dragged-boot-cap signature, leaving every other corpus keep-out
**byte-identical** (proven by `scratch/diag_gold_keepout_safety.py` diff across
all 8 parts — only tps546c23 changes):
1. `ko.inductors` non-empty — real switcher, not an LDO/recipe-synth keep-out
   (kills lt3045).
2. cap bridges the switch node — a pad on `ko.switch_nets` (a true BST↔SW cap).
3. cap pad sits **just outside** the zone (`inside=False`, within 0.6 mm) — the
   dragged-onto-boundary signature. Boot caps placed **inside** their zone
   (adp5052's, `inside=True`) are left alone — they route via the
   inductor-escape corridors and must not have their golds perturbed.

**Lesson:** the first scan (`diag_bootcap_scan.py`) under-reported because it
gated distance against the *unclipped* circle; the real gate runs on the
inductor-clipped polygon. Always measure the gate against the geometry the
emitter actually uses. The inside/outside flag was the clean separator.

## ▶ START HERE — BOOT residual = U1's GND pad row (footprint congestion, NOT keep-out)
After the clip, cooperative residual is **1 = BOOT** (was 2 = BOOT/SW). BOOT is
now a **different blocker**, not the keep-out (which is a thin sliver far away):
- BOOT pad **C5.1** (146.8, 106.08) → IC pin **U1.7** (145.7, 101.86). The
  straight corridor crosses **U1's GND pad row** — U1.13 (146.05, 104.71) /
  U1.14 (146.55, 104.71), 0.5 mm pitch — at x≈146.44, y=104.71. No room for a
  track+clearance between those GND pads, and GND F.Cu tracks stitch them.
- SW got through on the **west** lane (threading U1's west pin column ↔ the
  freed keep-out region down to L1). BOOT needs U1.7 at the **top** of that
  column, above the SW pins — and the GND row blocks the east approach.
- Measure: `scratch/diag_boot_corridor.py` lists every pad/track in the corridor
  bbox; `scratch/exp_local_power_pours.py` is the cooperative-with-pours metric
  (AFTER pours: residual=1 {BOOT}).

**Candidate fixes (pick after measuring):**
- **Route BOOT around the GND row** — east side (x>148, past U1.17) then north
  then west to U1.7 (north of the GND row). FR didn't find it; check whether a
  via-to-B.Cu hop under the GND row is viable (is B.Cu GND-flooded there?).
- **Nudge C5** so its BOOT pad clears the GND row (e.g. slightly north/east) —
  but this competes with the SW closure and is the "bigger" coordinated
  W-edge placement (C5 vs the pull-up stack + 8 resistors for the crowded gap).
- **Accept 2→1** as the shipped win and treat BOOT as a known placement-class
  residual (it's not a keep-out problem).

## Deferred (priority order, carried from 2026-06-29b)
- **local_power_pours into the MAIN `orchestrator.autoroute`** — still
  gallery-only (`render_nogold_wiring._apply_local_power_pours`). The fab path
  doesn't apply recipe local power pours. Architectural: orchestrator doesn't
  know recipes — needs roles/nets passed in.
- **tps65263 L2-inductor-on-U1 placement shorts** — 4 pre-existing
  placement-class shorts surfaced by `drc_triage`. `scratch/diag_resnap_drc.py
  tps65263`.
- **tps59124 trailing decaps** (cosmetic) — `_place_output_cap_row` wide pitch.

## Standing lessons (reinforced)
- Validate keep-out/placement levers against **DRC + the REAL cooperative
  route**, not the scorer or the short-blind unconnected metric.
- **Gate keep-out changes to byte-identical golds.** A keep-out lever that helps
  one part can silently reshape another's calibrated zone — diff the emitted
  zones across the whole corpus (`diag_gold_keepout_safety.py`) before trusting
  "it only touches X". The first cut here touched 3 parts; gating fixed it.
- Don't name a bug before measuring the geometry — "BOOT is a keep-out problem"
  was half-right (SW was); BOOT is the GND pad row, found by dumping the corridor.

## Harnesses (gitignored, `kicad_mcp/scratch/`)
- `diag_vin_residual.py <part>` — cooperative route + per-net unconnected detail.
- `exp_local_power_pours.py` — route → stamp F.Cu islands → re-measure (THE metric).
- `diag_boot_corridor.py` — every pad/track/via in tps546c23's BOOT corridor bbox.
- `diag_gold_keepout_safety.py` — emit every corpus part's keep-out zone polygon
  (stash my change → run → pop → diff for byte-identical-gold proof).
- `diag_bootcap_geom.py` / `diag_bootcap_clip.py` — keep-out vs C5-pad geometry.
- `diag_seed0_clip.py` — confirms the clip is deterministic across seeds.
