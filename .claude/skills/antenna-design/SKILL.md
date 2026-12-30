---
name: antenna-design
description: How to design, verify and ship a PCB or chip antenna with kicad_mcp's openEMS tools — which structure the tools can synthesize, the synthesize → render → gate → fab loop with measured wall times, how to read the result, the sharp edges, and the solver etiquette on this box. Use whenever a brief asks for an antenna, RF band coverage, an IFA, a chip antenna, a flex or u.FL antenna, antenna matching from a VNA file, an antenna inside an enclosure, RF coexistence, or an openEMS antenna verdict.
---

# Antenna design

Read `kicad_mcp/docs/antenna_workflow.md` before the first call. The short form:

0. Match the brief to a tool chain in §0 of that page: u.FL and a VNA file,
   trace, flex, NFC, metal frame, ceramic beside a BLE chip, housing, two
   radios, clocks near a receiver. When all you have is an outline and the bands,
   `plan_antenna` first: at once, it says whether bands so wide have been held on small
   boards, and which calls to make (§2d). It cannot rank two outlines. For a draft
   board, `antenna_estimate` first: about a minute,
   and it says how wrong it has been.
   After the gate, `antenna_cross_check` gives a second solver's opinion of its
   rig in a few minutes; it is advice and never changes the verdict.
1. For an inverted-F: `openems_synthesize_ifa` makes a straight or meandered
   one at one band. Dipole, monopole and slot are `openems_synthesize_antenna`;
   one antenna for 2.4 + 5 GHz is `synthesize_dual_band_antenna` (§2b);
   any other shape you can draw is `construct_antenna` (§2d): named lengths in,
   tuned board and what each length does out. A patch over ground is not covered.
   To compare a solve with a measurement, draw the port where the measurement was
   taken; on a ground far under a quarter wave expect the frequency to a few %, not the match (§2d).
   Between ceramics, `compare_ceramic_antennas` solves them on your ground (§2e).
2. `openems_status` → `openems_antenna_setup_check` →
   `openems_synthesize_ifa(…, loss_tangent=0.02, copper_conductivity_s_per_m=5.8e7,
   out_pcb=…, sim_dir=…)` → `render_pcb` and look →
   `openems_antenna_gate(antenna_ref="AE1", band_hz=[lo, hi])` — the board
   carries its port (SR-2442); pass `board.port` or nothing, never a guess →
   `export_fab_package(antennas=[{"ref": "AE1", "f0_hz": …}])`.
3. Read `best.control.checks`, `best_pick`, `coverage`, `resonance.bw_10db_hz`
   against the brief's band, `mesh_bias`, `resolution`, `tap_law.r_ceiling_ohm`,
   `loss_model`; on the gate `rules_skipped`, `subject.found` and
   `port_source` before `passed`. With `corners=True` a tolerance corner that
   fails is a warning, and `passed` stays the nominal laminate's: read
   `corners.passed` and `warnings` before you call a PASS good for an order.
   Boards within the fab's tolerance would miss the bar, so retune for margin or
   tell the user. For a production order put `enforce_antenna_corners: true` in the
   spec's `board` block (or pass `enforce_corners=True`): a corner that fails or was
   not run then refuses the board, in the fab package too. The synthesizer's result is the compact
   view; `full_record` (its first key) is the whole record on disk — read
   that file for sweeps, pattern cuts and the step ledgers, not the result.
4. One openEMS solve at a time on the box, under
   `/tmp/silkroute-openems.lock`, never 13:00Z–17:30Z (the nightly solver
   lane). Declare the counterpoise the product has; it is not widened for you.
   The result's `arm_max_fit_mm` is the longest arm that edge holds for your
   fold (#116), known before any solve: a fold whose limit is below the
   bracket is refused at zero solves, and a refusal names the limit and the
   `n_limbs × amplitude` the edge would need — read it before re-calling.
