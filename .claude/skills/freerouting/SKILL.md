---
name: freerouting
description: Measured do/don't guide for driving Freerouting from kicad_mcp — which knobs work, which are dead, how to steer it, and how to verify a route honestly. Use when routing boards, debugging unconnected items, or tuning autoroute behavior.
---

# Freerouting: what actually works (measured 2026-06-09, +session 13 2026-06-10)

Everything below was measured on the BQ25622 golden capstone board (4-layer,
0.4 mm / 15.75 mil pitch WQFN, strategic copper + pin escape stubs) with a
12-variant controlled matrix (`kicad_mcp/scratch/exp_fr_matrix_20260609.py`,
results `scratch/stall_diag_20260609/fr_matrix/matrix_results.json`), plus the
DSN bisection earlier the same day. Boards route via
`kicad_mcp.autorouter.autoroute()` (DSN export → augment → jar → SES import).

## Which jar (2.6.0 since #510, 2026-12-22; 2.5.0 since SR-2117)

The backend routes with the **pinned Freerouting 2.6.0** —
`kicad_mcp/.venv/bin/python .github/provision_freerouting.py` installs it at
`~/.local/opt/freerouting/` (SHA-256 checked, Java 25); `FREEROUTING_JAR` overrides; the
PCM's 2.2.4 is only the fallback. A 2.5.0 left beside it is never picked up.

**What 2.6.0 changed (#510, `design/router_bench/2026-12-21-510-freerouting-2.6.0.md`):**
- **The fanout stage no longer necks** a trace to 3/4, 3/5 or 1/2 of its class width
  when automatic neck-down is off (upstream `b51633f0`). On 2.5.0 that left 0.15 mm
  `track_width` errors under a 0.2 mm minimum (twin-T 12, Howland pump 5) and 42
  off-class segments on four bench boards; 2.6.0 leaves none. It routes more
  segments at the board minimum instead (the `neck_width_um` retry): read
  `netclass_floor_check.below_floor`.
- **It optimises a board the autorouter left incomplete; 2.5.0 skipped it.** One
  optimiser pass on bga100 at 19 unrouted took 783 s, so a pass-capped run (the
  SR-2700 memo) was as long as an uncapped one. On 2.6+ a run with a deadline or a
  pass cap gets `--router.optimizer.timeout` (`fr_budget.optimizer_cap_s`: 10 % of
  the job timeout, 30–120 s; `options={"optimizer_timeout_s": 0}` switches it off).
  The capped stage restores Freerouting's best board and logs `COMPLETED
  (optimizer stage timed out)`, which is not a self-stop. A time cap is
  load-dependent at its edge: on a finished board the optimiser takes ~15 s and
  never reaches it.
- **More vias** (bench +18 %, toys `rail_ladder_2` 0→5, `rail_ladder_4` 0→4,
  `which_edge` 2→4) and **slower autorouter passes on dense boards** (rp2040_min
  hit the guard's 2400 s budget that 2.5.0 finished in ~1450 s).
- `-mt` is deprecated (it still works; `--router.max_threads` is the new name). It is
  kept because process guards match `-mt 1`.

Router bench at the 2.5.0 switch, 10 boards
(`design/router_bench/2026-10-30-2117-fr250.md`): 0 DRC errors on both, opens
**10 (2.5.0) vs 18 (2.2.4)**, half the wall time, +20 % track. It routes the
SR-2089 rip-in board 2.2.4 NPEs on, and `krt_then_fr` runs on it. 2.5.0 is
deterministic per configuration — a re-run is not a second sample (2.6.0 too, up
to the optimiser time cap above).
**But "configuration" includes the box's pass-cap memo** (SR-2700,
`fr_pass_cap.py`): a board routed before is launched capped, so its later
stages get more time (rp2040_min: 12 vs 5 unconnected, SR-2796). Anything that
compares two routes runs inside `fr_pass_cap.pinned()` (or
`SILKREIN_FR_PASS_CAPS=off`) unless every arm passes an explicit `passes`;
audit and measurement: `design/router_bench/2026-11-26-2971-pass-cap-audit.md`.
Everything below that says "2.2.4" was measured on 2.2.4 and is history unless
re-measured. What 2.4+/2.5 needs from the invocation (all in
`freerouting_cli_args` / the orchestrator):
- `-mt` only sets the autorouter pool; the optimiser needs
  `--router.optimizer.max_threads` (2.4+).
- 2.4+ places any padstack on the DSN's structure `(via …)` menu, including a
  stamped blind microvia → `drill_out_of_range`; only through padstacks stay on
  it (`dsn.restrict_dsn_routing_vias`).
- 2.5's automatic neck-down uses the PIN's width (pwm555: 0.15 mm < 0.2 mm
  `track_width`). It is off, and failed connections retry at the board's
  `min_track_width` via `--router.neck_width_um` — that is also what makes 2.5.0
  beat 2.2.4 (opens: neck-down off 26, jar neck-down 15, retry 10).
  The retry re-routes the WHOLE connection at that width, not a short neck
  at a pad: on a wide class (a 0.5 mm `+5V`) it can leave a 10 mm run at
  0.15 mm, which KiCad's DRC does not flag (#246). `autoroute` lists every
  track narrower than its net's class in `netclass_floor_check.below_floor`
  (`field: "routed_track_width"`, with `length_mm`) and warns; read it.
- The SMD fanout pre-pass stays at the jar default (ON): OFF measured 37 opens.
- **The fanout stage is told `--router.fanout.fallback_to_board_vias=false` (#292).**
  The jar's default (`true`) appends the board's first via rule (the DSN's
  structure-level `(via …)` list, in the default clearance class) to the via
  rule of the pin's net class, so a class with `(use_via "Via[0-1]_800:400_um")`
  could be fanned out through `Via[0-1]_600:300_um`. `pcbnew.ImportSpecctraSES`
  sizes a via from the padstack and drills it from the net class: rs485_node
  shipped a `+5V` via of 0.645 mm copper on a 0.4 mm drill (`annular_width`),
  spaced at the default class's clearance. The autorouter proper has no such
  fallback. `options={"fanout_fallback_to_board_vias": True}` is the control arm.
- **The API server (`options={"cycle_stop": True}`, SR-2746) loads a different
  board unless it is told the board-load settings (SR-2891).** Freerouting's
  scheduler loads a job's board with the settings the job holds at that moment
  and applies copper-to-edge / hole clearance, clearance tolerance, plane nets
  and plane-as-obstacle only then; the defaults + DSN + CLI merge happens after.
  A CLI job is queued holding the merge; an API job held a bare settings object,
  so its board lacked the jar's default 250 µm copper-to-edge clearance.
  `fr_api.load_time_settings` POSTs those keys to `/v1/jobs/{id}/settings`
  before start. Check parity by the `Fanout stage started on board '<hash>'`
  line, not by the pass-1 score: on bga100 the pass-1 score matched while the
  hashes differed.

## The one rule that explains most failures

**Freerouting connects PADS. It does not finish mid-air fixed fragments, does
not bridge zones, and does not treat injected copper as a routing target.**
Every deterministic element you emit must terminate at a pad or a via, or the
router will leave its connection "unrouted" forever (instant pass-1 refusal,
then "board state has not changed since pass #2 … stopping").

## Verification (non-negotiable)

- kicad-cli DRC puts unconnected items under a **top-level
  `unconnected_items` key** — `violations[type=="unconnected_items"]` is
  ALWAYS empty. Five merged capstones asserted the wrong key for weeks and
  passed vacuously.
- A route that "completes ok" with 0 DRC errors can still have a dozen true
  unconnected items. Always count `report["unconnected_items"]` after
  `refill_zones`.

## Routability diagnostics (run this BEFORE chasing an unconnected net)

`diagnose_routability(pcb_path)` (MCP tool + `kicad_mcp.autorouter.diagnose_routability`)
is a **read-only** ~1–2 s analysis — vs a 15–30 s FR round-trip — that tells you
*why* a net won't route instead of just that it didn't. It runs KiCadRoutingTools
(KRT) against a **discarded temp copy** (never mutates your board) and returns,
per failed net, the blocking obstacle nets and a
**placement / congestion / unknown** classification. `placement_bound` is the
list of pads physically boxed in by their neighbours — the actionable placement
signal. Shape: `{ok, available, summary, failed[], placement_bound[]}`; it
degrades to `available: false` (not an error) when KRT isn't installed. Env:
`KICAD_ROUTING_TOOLS_DIR` (default `~/.local/opt/KiCadRoutingTools`). On
ground-poured boards pass `route_nets=["*", "!GND"]` so KRT doesn't burn its
budget re-routing the plane.

Use it to **explain an FR refusal and to score a placement** — not to route.
Two hard caveats, both measured — and **re-measured 2026-09-05 (SR-1449/SR-1450)**:

- **The June verdict ("KRT 4/11 vs FR 1/0, never swap it in") was KRT 0.15.11.**
  On the same stamped pre-route boards, DRC in place, refilled, baseline-subtracted,
  **KRT 0.22.0 under `--escalation board` is at parity on 6/7 golds and beats FR 2.2.4
  on bq25622 (1u/0e vs 3u/0e, 10 s vs 21 s)**; on adp5052 it leaves 2 nets vs FR's 7 but
  with 17 `hole_clearance` grazes KRT does not model (SR-1455). The engine choice is
  re-decided by `scripts/router_bench.py` (SR-1449), never by this paragraph.
- **Freerouting 2.2.4 cannot be handed a board with locked copper.** A DSN carrying
  `(type fix)` wires (locked tracks/vias — what `krt_then_fr` and any "route around my
  copper" flow export) sends 2.2.4 into an infinite `PolylineTrace.combine` recursion
  (upstream freerouting#759; fixed in 2.3.0 by SR-764). It is not slow, it never finishes.
  `engines.fr_fit_for_locked_copper` refuses such a jar up front; measured 2026-09-11
  (`design/router_bench/2026-09-11-1527-krt-then-fr.md`): 2.4.1 finishes tps65263 in 82 s
  at 3u — the best of the three engines there.
- **KRT's own `failed` count is not a verdict.** Under its DEFAULT escalation it
  "routes everything" on bq25622 with 23 DRC errors (0.089 mm necks, 0.15 mm drills).
  The backend passes `--escalation board` for exactly this reason; grade every KRT
  output with `kicad-cli pcb drc` in place **after a zone refill** (raw KRT output has
  no fill — every stamped GND via reads as unconnected).
- It independently named the program's known residue pads (e.g. the BQ
  `placement_bound` set U1.15/17/9) at 1–2 s — so reach for it the moment a net
  refuses, before spending FR round-trips hand-bisecting the corridor geometry.

KRT is pinned as a submodule: the official `drandyhaas/KiCadRoutingTools` **v0.25.2**
plus our patch files (`silkrein/route/autorouter/krt_patches/`, #908, #980, #992), set up by
`.github/provision_krt.py`; don't bump it as a side effect. The
readings above are 0.22's; none was taken again on 0.25. A
KRT reading (which nets are `placement_bound`) is **version-dependent** — assert the
reading that belongs to the checkout in use (`_version_tuple(backend.version)`), see
`krt_gates_are_version_dependent`. Background: memory `project_autorouter_landscape_20260612`,
`design/routing_placement_strategy_2026-09-06.md`.

## Knobs that WORK (measured effect)

| lever | effect |
|---|---|
| **Net-class width/clearance in the DSN** | Honoured exactly (VPULL 0.3 / SW 0.4 / VBUS 0.5 came back at class width). If a trace is "too thin", fix OUR class assignment (a net with no `current_a` and no `wide_nets` entry falls to `kicad_default` 0.2 mm). |
| **Jar version: 1.9.0 beats 2.2.4** | Identical DSN: 1.9.0 → 7 true unconnected / 54 segments; 2.1.0 → 8; 2.2.4 → 11 / 23 segments. 1.9.0 routes connections 2.2.4 instantly refuses. 1.9.0 runs on Java 21+ (`FreeroutingJarBackend(jar_path=…)`); 2.2.4 needs jdk25 and also threw a `ConcurrentModificationException` once. |
| **`clearance_margin_um` (ours, default 5 µm)** | FR rounds copper ~2 µm inside KiCad netclass clearance; the margin makes routed ⇒ DRC-clean hold (fixed TPS25810's 4 errors). |
| **Keep-out zones** | Over-honoured: a KiCad F.Cu-only keep-out zone exports to ALL copper layers in the DSN, and FR treats it as an absolute wall for every net. Never let a keep-out cover an IC pad ring (it makes those pins unroutable; the emitter now clips the switcher quiet zone past the IC courtyard). |
| **`(type protect)` on injected fixed copper** | Round-trips: protect-typed wires/vias SURVIVE into the SES output. `(type fix)` copper acts as an obstacle during routing but is DROPPED from the SES — if you inject `fix` copper you MUST stamp it into the board pre-export (`stamp_fixed` post-import is a silent no-op on name-only net forms). |
| **Pre-stamped board copper** | Copper already in the `.kicad_pcb` before DSN export survives and constrains the route. This is the reliable "ground truth" path (build flags `hot_loop_wiring/return_vias/thermal_via_field/wide_net_vias` + `generate_pin_escape_stubs` stamped pre-route). |

## Knobs that are DEAD in 2.2.4 CLI mode (all produced byte-identical routes)

- `-inc <classes>` (ignore net classes): no effect, identical board hash.
- `freerouting.json` `router` section: `via_costs` 5 vs 500 → identical via
  counts; `automatic_neckdown: false` → identical. The config file controls
  GUI/telemetry, not the CLI router job.
- `-oit 0.0`: no effect on the refusal class.
- `-mp` (passes) beyond the stall: 25 vs 99 identical — the pass-1 refusal is
  not an effort problem.

## Steering with "guidance copper" — measured answer: NO

- A same-net mid-air fixed **trace** waypoint: ignored (route unchanged).
- A same-net fixed **via** waypoint: ignored AND dropped from the output.
- Terminal vias injected via DSN augment: dropped from output (made counts
  worse). Vias must be **stamped into the board pre-export** to exist.
- `protect`-typed stubs provoked more routing activity (FR builds around
  them) but closed zero additional connections.

What DOES steer it: placement (pin-local escapes), net classes, keep-outs,
class-class clearance injection (verified round-trip), and shrinking its job
(see below). Don't try to bait it with copper.

## Steering with a removable WAYPOINT TESTPAD — measured answer: YES (2026-06-14)

The one rule cuts both ways: FR ignores guidance *copper* but **routes to pads**.
So bait it with a **pad**, not copper. Measured (`scratch/exp_testpad_steer_20260614.py`,
2-layer, SIG = R1–R2 24 mm apart, clear board):

- Drop a small pad (a 0402 `TP` with pad 1 on SIG) at a waypoint **7 mm off** the
  straight midline → FR bends SIG's path **through the waypoint**: max deviation
  `0.65 → 7.0 mm`, nearest approach `13.25 → 0.03 mm`. A genuine **THROUGH-route**
  (R2→…→waypoint→…→R1), not a dead spur.
- **Remove the testpad post-route** (delete the footprint) → the two segments meet
  at the pad's routing vertex (coincident to 0.03 mm), so after `refill_zones`:
  **0 unconnected, 0 DRC errors** — the steered copper survives. (Renders:
  `renders/phase19/testpad-steer-2026-06-14/`.)

This is the **first lever that steers PATH GEOMETRY directly** (placement / classes
/ keep-outs only steer indirectly). Caveats, both load-bearing:

- **Through vs spur is a length race.** FR minimises total trace, so it routes
  *through* the waypoint only when that's shorter than straight + a spur to the
  pad. Here through (≈27.8 mm) beat straight+spur (≈31 mm) because the offset (7)
  was small vs the span (24). A *far*-off waypoint gets a dead spur instead;
  removing it then just deletes the spur (no steering). **Place the waypoint on/near
  the corridor you want**, not far from the natural path.
- **Removal correctness is not free.** It works because both segments terminate at
  the same pad point. ALWAYS verify after removal (refill + count top-level
  `unconnected_items`); don't assume the junction heals. A point-small pad makes
  the coincidence tighter.
- Use a **real catalog footprint** for the waypoint (a hand-injected footprint
  fails pcbnew's DSN export). The pad's net must be the target net.

Use it to force a net through a chosen channel (a pin-escape corridor, or to hold a
victim net in a lane away from an aggressor) when placement/classes aren't enough —
then drop the pad. **Productized**: MCP tool `route_through_waypoints(pcb_path,
waypoints=[{net,x,y}])` + `kicad_mcp.autorouter.waypoint_steer` (add → route →
remove → refill → verify; returns per-waypoint `steered` + `unconnected`/`drc_errors`).
Since SR-3259 it routes **only the waypoint nets**: every other net's copper is locked
for the route and comes back as the input had it (`other_nets_touched == {}`), and an
already-open net stays open unless `route_other_nets=True`. Read `drc_clean` and
`regressed` (not `ok`): the result carries the DRC delta against the input, per net —
the rf_layout_rules run read "3 unconnected" before and after while SWDIO/SWDCLK closed
and a GND stitching via was walled off its pour. A dead-end stub to the waypoint is
`spur: true, steered: false` and is removed (it used to read `steered: true`).

## Geometry it cannot do (any version) — fab-class limits

A middle-of-row pin on a 0.4 mm (15.75 mil) pitch package cannot be
track-attached at standard clearance: the corridor between neighbour pads is
0.2 mm (7.9 mil) and `width + 2·clearance` doesn't fit even at 3.5/3.5 mil
"advanced" rules (needs ~3/2 mil HDI). The datasheet attaches these pads with
POURS. Our answer: `generate_pin_escape_stubs` — a `(type fix)` stub ≤ pad
width straight out the pad's free end, stamped pre-route; the router attaches
to the stub end in open space at standard rules.

## Zone fills in kicad-cli DRC (session 13 L0 — measured, 5 conditions)

- **kicad-cli `drc` does NOT fill zones.** An as-emitted (unfilled) board is
  judged with NO zone copper (38 vs 22 unconnected on the same BQ board,
  refilled) — any DRC probe on an unfilled board is zone-blind.
- **Fills are checked AS-SAVED.** A via stamped into a board carrying a saved
  (now stale) fill fires phantom clearance + hole_clearance errors that vanish
  when the fill is recomputed with the via present. This starved session 12's
  strategic-via filters to zero — probe artefact, not geometry.
- **Honest probe = stamp candidates, then `refill_zones`, then judge** (the
  final-board order). `refill_zones` is itself a DRC run
  (`--refill-zones --save-board --severity-error`), so it's one pass; every
  strategic probe (`_probe_drc_report` in recipes/hot_loop.py) now does this.

## The inner link (session 13 — closes the WQFN-HR inner-row refusals)

A 0.4 mm-pitch inner-row power pad takes copper ONLY via the pad (down to
inner layers). `generate_inner_links` / `build_project(inner_links=True)`
(Python API only: the MCP tool refuses the argument) =
via at the IC pad + via at each companion pad + stamped wide inner track —
NO zones. Measured BQ floors: 7/7/9/5 → ≤4 everywhere, gt4 hit 2. Geometry
that generalises:
- **Opposing rows**: WQFN-HR inner rows face each other ~0.9 mm apart =
  exactly via + 2×0.15 — only the corridor MIDPOINT fits (fixed offsets
  overshoot by 0.05 into the facing pad).
- **Slot scarcity**: pad columns are 0.4 mm apart but link vias need 0.8 mm —
  the corridor + each outward side host ~2 vias each, alternating columns.
  Recipe `wide_nets` order = probe priority (earlier nets claim slots first;
  put the corner-neck/HighCurrent net first — it has the fewest live rungs).
- **Via-OK ≠ exit-OK**: a via rung can probe clean while every straight inner
  track from it crosses the return/thermal barrel forest or earlier links'
  tracks. The ladder must CONTINUE past a track failure to the next via rung.
- **Chains serve island-walled pads**: a net pad inside a foreign island's
  outline is walled for FR (it pairs with our fixed track in
  unconnected_items, e.g. `Pad 2 [SYS] of L1 ↔ Track [SYS] on In2.Cu`) —
  chain ALL companion pads with vias + inner tracks, not just the nearest.

## Zones/pours in the DSN

pcbnew exports zones as `(plane <net> (polygon …))` of the raw OUTLINE. Every
FR generation treats that as solid foreign-net obstacle — but KiCad's actual
fill voids around foreign pads/tracks. Consequences:
- A sprawling island pour walls off everything under it (the old whole-net
  bbox SW island covered the IC → every pin refused). Keep islands compact
  (clustered + side-filtered) and NEVER over an IC pad ring.
- Island fill fragments count as KiCad `unconnected_items` and no router will
  bridge them — bridge fragments deterministically (vias) or don't pour them.
- Net exemption ("the pour IS the connection") is only valid once the ground
  truth fully closes the net KiCad-side: terminal vias at stub ends,
  backside-pad vias, fragment bridges. Exempting before that WORSENS counts
  (measured 11→12 / 7→9).

## Router displacement (session 14, 2026-06-12 — BQ golden)

- **Stamp-clean copper can still LOSE post-route.** A probe-clean inner-link
  Z-thread (closed PMID 17, strictly reduced the stamp-time unconnected
  count) displaced FR into two NEW strands (a GND fill fragment + a dangling
  SW partial route): floor 2→3, jar-independent-ish (1.9.0 swaps the mix).
  The stamp-time DRC oracle structurally can't see router displacement —
  judge any new deterministic copper by the FULL build→stamp→route→refill→
  count loop, never by the stamp probe alone.
  (`generate_inner_links(dogleg_z=True)` keeps the Z-threads opt-in;
  measurements in design/phase17_session14_inner_link_dogleg_2026-06-12.md.)
- **A whole-layer pour can be a load-bearing bridge.** The In2 SW plane was
  silently bridging two strategic F.Cu SW islands through their vias —
  compacting it to a datasheet-style island split them (floor 4). Don't
  shrink a plane without first bridging what it connects.
- **1.9.0 headless needs X11**: wrap with `xvfb-run -a` via
  `FreeroutingJarBackend(java_path=<wrapper script>)` (pre-2.x GUI legacy).
- **Stamped copper markers**: some stamped vias survive with name-form nets
  (`(net "GND")`) and NO `locked` — SES-imported FR copper always carries
  id-form `(net 4)` (pcbnew canonicalises). Name-form ⇒ ours; don't rely on
  `locked` alone when post-processing routed boards.
- **DRC on a copied board needs its sidecars**: without `.kicad_pro` /
  `.kicad_dru` next to it, kicad-cli falls back to default rules (0.2 mm)
  and fires phantom clearance errors on netclass-tuned copper.

## Repairing a routed board (SR-2071, measured 2026-10-12, rp2040 `tools_3`)

- **Do NOT rip up a few nets and send the mostly-routed board back through
  Freerouting 2.2.4.** With CC1 + USB_CONN_DM ripped up (37 items, the other
  ~500 segments in place) it threw `NullPointerException … to_trace_entries is
  null` in `BasicBoard.normalize_traces` 3 s in, wrote no `.ses`, and the JVM
  sat until the timeout — 2 × 1200 s with the margin fallback. Use the KRT
  finish for a residual (`krt_finish_residual`): same board, both nets closed in
  39 s, 0 unconnected / 0 DRC errors.
- **2.2.4 can write two nets across each other in its own `.ses`** (a 0.5 mm
  edge band on that board: CC1 over USB_CONN_DM, 6 `shorting_items` + 1
  `tracks_crossing`). `autoroute` now rips those nets up and re-routes them
  with KRT when `cooperative=True` (`result["short_repair"]`), and names a
  short that still ships as `result["router_self_short"]` + the first warning.
- **A few `copper_edge_clearance` errors do not need a second route.** DRC
  names the via / track; `edge_nudge.nudge_off_edge` moves it off the edge and
  a re-grade decides (`edge_keepout.path == "unwalled+nudged"`).

## Practical recipe

1. Place pin-local; emit planes/islands compact; keep-outs off pad rings.
2. Stamp ALL strategic copper into the board BEFORE export (build flags +
   stubs); make every piece terminate at a pad or via.
3. Net classes carry real widths (`wide_nets` / `current_a`); clearance
   margin stays on.
4. Route with `{"threads": 1, "passes": 25}`; prefer jar 1.9.0 for dense
   fine-pitch boards (`FREEROUTING_JAVA` for the JRE, `jar_path` to pin).
5. `refill_zones`, then judge by top-level `unconnected_items` + severity
   errors. Expect FR to give up instantly rather than struggle — a stall at
   pass 2 means a semantic blocker (keep-out/plane/pin-attach), not a tuning
   problem.
