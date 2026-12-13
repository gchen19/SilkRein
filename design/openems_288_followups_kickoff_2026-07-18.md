# openEMS post-SR-288 follow-ups — next-session kickoff

2026-07-18. SR-288 closed (PR SR-298 merged `49445e0a`): the solar thin-trace
through-line is a passing hard gate (`-m openems`, cavity + solar = 2/2 in
~30 min). This doc ranks what that unblocks. Read
`design/openems_thin_trace_launch_2026-07-17.md` first — the five measured
traps and the recipe are the context for everything below.

## State you can rely on

* **The general-board recipe works end-to-end** on a real 0.2 mm routed net:
  `plan_region_mesh(resolve_traces=True, corridor_net=…, draw_pads=True)` →
  `simulate_net(anchor="pads", region_mm=…, resolution_mm=plan[…],
  mesh_override=plan["mesh_lines"], mesh_keep=plan["mesh_keep"],
  min_gap_mm=plan["min_gap_mm"], stitch_crop_nets=["GND"],
  nr_timesteps=120000)` → trust nothing unless `engine_health` is not-False
  AND S-params are passive.
* `engine_health` is three-valued (`under_integrated` = discard; `rising` =
  check passivity; else clean) and the engine log survives at
  `<sim>/openems_engine.log` (tail -f-able during long runs).
* Diagnostics in `kicad_mcp/scripts/openems_diag/` (hardcoded to the solar
  gate net): setup-only PEC probe (~40 s), PEC-graph connectivity/bridge
  localizer, time-domain port-pulse probe (~4 min). ~100× cheaper than a
  full solve — reach for these BEFORE burning a 30-min iteration.
* Solver runs: quiet box, `-m openems`; the solar leg is ~30 min at 1.7M
  cells / 120k timesteps.

## Ranked lanes

### Lane A — productize the recipe for SR-95 (highest value, tractable)

SR-95's remaining scope ("solver-sourced S-params") was gated on SR-288 and is
now unblocked for arbitrary routed boards. Ship a one-call
`rf_net_sparams(pcb, net, …)` (name TBD) that runs plan → solve →
health-gate and returns S-params + the health verdict + the plan echo, plus
an MCP tool. The recipe currently lives only inside the gate test — that's
the gap. Acceptance: the solar gate net reproduced through the wrapper
byte-comparable to the test path; one fixture-grade coupon (stub notch or
microstrip) reproduced against its existing oracle through the same wrapper.
Then SR-95 can wire RF-check enrichment on top. (Comment with the recipe
posted on SR-95, 2026-07-18.)

### Lane B — pre-solve rasterized-connectivity gate (SR-301, cheap insurance)

Four ~30-min solves were spent discovering a short a 40-s setup-only PEC
check would have caught. Productize `pec_connectivity` as an opt-in
`preflight` on `simulate_ports`/`simulate_net`: signal net port-to-port
connected, signal-to-reference NOT connected, bridge localization on fail;
plus stitch-coverage assertions (0 sites / pitch > λ/10 → loud). Known
answers both ways are specified in the issue (the pre-end-cap iteration-3
model must FAIL it; every validated fixture must PASS). Also parameterize
the three diag scripts while touching them.

### Lane C — launch de-embed with a differential standard (SR-302, research)

The +19.4 % τ margin is the un-de-embedded vertical-port discontinuity.
Two-length calibration coupon (same launches, L1 ≠ L2): Δτ/ΔL cancels the
launches and measures τ_launch directly → reference-plane shift or a
validated replacement for the shipped Z₀·C_pad/2 closed form. Success:
solar τ error ≤ ±10 %; the coupon's Δτ/ΔL must independently match
closed-form εeff (the de-embed's own known-answer control). Research-grade:
timebox and DEFER with notes if the coupon emitter fights back.

### Lane D — small hardening (fold into whichever lane touches the file)

* Thread per-net netclass **assignments** (not just the Default class) into
  the carve fallback — measured moot on solar, real on boards that use
  classes.
* Carve containment is endpoint+midpoint sampled; a segment clipping a pour
  corner between samples stays uncarved (documented v1 bound).
* `_ensure_port_mesh_lines` is now near-redundant behind the keep channel —
  candidate simplification, only with the solver gates green before/after.

## Gotchas that WILL bite again (measured this lane)

* `FDTD.Run(cleanup=True)` rmtree's the sim dir — anything you opened in it
  (the engine log) dies; do cleanup yourself first.
* openEMS prints energy as `(- 0.00dB)` (sign, space, digits) and the dB is
  peak-relative-so-far — divergence detection must use RAW energy.
* "Unused primitive" warnings on abutting same-property polys are
  cell-attribution noise, not missing copper — verify electrically (TD
  probe) before believing them.
* openEMS `.vtp` dumps: base64 + zlib appended, header and data as SEPARATE
  b64 chunks.
* Transitive merges (any `merge_close_lines`-shaped code) destroy forced
  structure on dense inputs — protect load-bearing lines, and re-grid any
  union of overlapping lattice bands before handing it to a dedupe.
* Check `pgrep -af 'pytest|freerouting'` + loadavg before solver runs; a
  gate train at load 100 ran concurrently this session and the wall-clock
  numbers were garbage until it drained.
