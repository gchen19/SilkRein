# Phase 14c kickoff — placement routability: routing channels + place→route→DRC oracle

**Start here next session.** Branch `phase-14-board-bringup` (PR SR-25). Prereq
reading: `memory/project_phase14_board_bringup_20260602.md` +
`memory/reference_kicad_bundled_python_dsn.md` + the approved plan
`~/.claude/plans/floating-cooking-umbrella.md`.

## Where we are (end of session 2026-06-02)

Phase 14a (board config: BoardSpec + fab profiles + parametric 2/4-layer
stackup + mounting holes + design rules) and Phase 14b (deterministic board
placer: connectors→edges, subsystem clusters, decoupler-snap, signal-flow
order, courtyard-legalize, multi-row cluster wrap) are **shipped + pushed**, 3
commits on PR SR-25, combined gate 100✓. Both default-off / byte-identical.

**The unlock this session:** the **place → autoroute → DRC loop now works
end-to-end on this Linux box.** A placed 8-part 2-layer board routed through
Freerouting 2.2.4 to **39 segments, 0 unconnected (100% routed)**. Getting there
required fixing the Freerouting backend's config for the 2.2.x schema change
(commit `3c5829d`). Routed copper eyeballed at
`renders/phase14/autoroute-2026-06-02/`.

**The concrete problem it surfaced:** the routed board has **7 `clearance`
violations**. Root cause = the V1 placer packs courtyards too tight
(`BoardPlacerConfig.cluster_gap_mm=1.5`, `inter_cluster_gap_mm=5.0`, courtyard
clearance only `0.25mm`), leaving routing channels too thin for the router to
keep trace-to-pad/trace-to-trace clearance. (The 8 `lib_footprint_issues` are
cosmetic kicad_mcp-library noise — ignore.)

## Goal

Make the placer produce boards that route **DRC-clean (0 clearance violations)**
with good HPWL — using the now-working **place→route→DRC loop as the validation
oracle** (the board analog of the schematic side's real-emit-real-score
discipline). This is the natural maturation of the deterministic V1.

## Two tracks (do Track 1 first; it's tractable and may suffice)

### Track 1 — Routability-aware spacing (heuristic, tractable)
The placer packs for compactness; it needs to also leave routing room.
- Add a **routing-clearance margin** to the courtyard used for *placement*
  (distinct from the manufacturability courtyard): e.g. a
  `routing_channel_mm` knob on `BoardPlacerConfig` (~0.5–1.0mm) added on top of
  `footprint_geom.COURTYARD_CLEARANCE_MM` when computing inter-part gaps in the
  shelf-pack + legalize passes. Pads on adjacent parts need ≥ (2×trace +
  clearance) between them for a trace to pass.
- Widen `cluster_gap_mm` / `inter_cluster_gap_mm` defaults guided by the
  resolved design-rule `default_clearance_mm` + `default_track_width_mm` (the
  BoardSpec already carries these via `resolve_design_rules`). Tie channel
  width to the actual netclass, not a magic constant.
- **Validate via the autoroute oracle**: place → autoroute → assert
  `0 unconnected` AND `0 clearance` on the smoke fixture. Iterate the channel
  width until clearance hits 0, then confirm board area didn't balloon
  unreasonably (there's a compactness↔routability trade — find the knee).

### Track 2 — Pass G hill-climb refine (research; the deeper lever)
Port `authoring/sch/cluster_autoplacer.py::{optimize_cluster,
optimize_cluster_multirestart, _generate_move, constructive_initial_placement}`
to the board, scoring with `board_score.BoardScore` + HPWL.
- **Key advantage over the schematic placer**: the board emitter is *linear*
  (`_emit_footprint` writes `pcb_at_mm` verbatim — no give-up-to-label
  nonlinearity), so the in-process `BoardScore` is *faithful* to the emitted
  board. ⇒ score in-process every iteration (fast); run a real
  `kicad-cli pcb drc` (and optionally autoroute) only on the FINAL candidate.
  This is explicitly why the board hill-climb can be cheaper than the schematic
  one (Seam E2 lesson does NOT bite here — see cluster_autoplacer docstring).
- Move set: `shift_toward` a connected pad (HPWL), `rotate` 0/90/180/270 (board
  footprints rotate freely, unlike polarity-sensitive symbols), `swap`,
  `teleport`-decoupler-to-pin. Acceptance: `BoardScore.acceptance_key()`
  strictly decreases (lex tuple then HPWL).
- Wire as opt-in `BoardPlacerConfig.refine=True` / `place_board(refine=True)`,
  default off. Keep the deterministic cascade as the seed.

## Environment setup (CRITICAL — re-establish each session)

The place→route→DRC loop needs three env vars (none persisted):
```
export KICAD_BUNDLED_PYTHON=~/.local/opt/AppDir/bin/python3.11
export FREEROUTING_JAR=~/.local/share/kicad/10.0/3rdparty/plugins/app_freerouting_kicad-plugin/jar/freerouting-2.2.4.jar
export FREEROUTING_JAVA=/tmp/freerouting/jre/jdk-25.0.3+9-jre/bin/java
```
- `KICAD_BUNDLED_PYTHON` → DSN export (system py3.12 has no `pcbnew`; KiCad's
  bundled 3.11 does). Without it, autoroute fails at stage 1.
- **⚠ `FREEROUTING_JAVA` is in `/tmp`** — the plugin auto-downloaded Java 25
  there; `/tmp` may be cleared on reboot. If autoroute dies with a
  class-version error, the JRE is gone: re-run Freerouting once from KiCad's
  GUI (Tools → External Plugins → Freerouting) to re-fetch it, or copy the JRE
  somewhere durable and repoint `FREEROUTING_JAVA`.
- Consider persisting `KICAD_BUNDLED_PYTHON` via settings.json (the
  `update-config` skill) so DSN/autoroute work without per-session export.

Smoke harness to copy: `/tmp/autoroute_smoke.py` (this session) — places an
8-part board, `build_project(..., place_board=True)`, `autoroute(pcb, backend)`,
prints the DRC delta. `backend = FreeroutingJarBackend()` (default ctor) now
resolves jar+JRE automatically once the env vars are set.

## Gotchas

- **place→route→DRC is SLOW** (~30s route + SES writeback + DRC). NEVER put it
  inside a hill-climb inner loop — use in-process `BoardScore`, DRC/route only
  the final candidate. Run autoroute in the background (it auto-backgrounds on
  long timeouts; you'll be notified).
- **Existing `test_phase_6b_autoroute.py -m freerouting` SKIPS here** — it
  hardcodes a macOS solar_charger path (`~/...`). To get CI
  coverage of the placer→route loop, write a NEW Linux-portable fixture test
  (place the 8-part synthetic fixture → autoroute → assert 0 unconnected +
  0 clearance). Gate it on `backend.available()` so it skips without the jar.
- **The 7 clearance violations are the target metric.** The 8
  `lib_footprint_issues` are cosmetic (kicad_mcp inline footprints, no library)
  — filter them out of the assertion.
- **Compactness↔routability trade is real**: wider channels = bigger board.
  Don't blindly maximize spacing; use the autoroute oracle to find the minimum
  channel that routes clean.
- **Determinism**: keep the cascade (and any seeded hill-climb) deterministic —
  the existing `test_deterministic` + `test_many_clusters_wrap_to_bounded_aspect`
  + byte-identical canary must stay green. Vary hill-climb moves by index, not
  `random` without a fixed seed (and note `Math.random`/`Date.now` are fine in
  Python here — that constraint is workflow-script-only).

## Files

- `kicad_mcp/authoring/pcb/board_placer.py` — `BoardPlacerConfig`
  (routing_channel_mm, refine), `_pack_cluster`/`_arrange_clusters`/`_legalize`
  gap math, new Pass G.
- `kicad_mcp/authoring/pcb/footprint_geom.py` — courtyard vs routing-clearance
  separation if you go that route.
- `kicad_mcp/authoring/pcb/board_score.py` — Pass G consumes it (already done).
- `kicad_mcp/autorouter/freerouting.py` — already fixed for 2.2.x (`3c5829d`);
  no change expected.
- NEW `kicad_mcp/tests/test_board_autoroute.py` — Linux-portable place→route
  regression (skip-guarded on `backend.available()`).

## Alternative threads (if routability isn't the priority)

- **6-layer + custom outline shapes** (config breadth) — `board_spec.py`
  `_V1_SUPPORTED_LAYERS`, `_emit_layers` for 6-layer ordinals (check a real
  KiCad 6-layer board for In3/In4 numbering), polygon Edge.Cuts.
- **Controlled-impedance auto-stackup** — back-solve dielectric height for a Z0
  target via `analysis/impedance.py`.
- **Full `derive_layout_rules` net-class integration** into build_project
  (needs a CircuitSpec→NetGraph bridge).

See the plan's "V1 vs research extension" section for the full deferred list.
