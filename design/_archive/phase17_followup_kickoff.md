# Phase 17 follow-up kickoff — finish the force path, tighten the guide

**Status: kickoff (design only).** Off `main` after **PR SR-33 merged** (`1835819`) —
Phase 17 D1–D6: datasheet layout recipes (binder → relative anchors → guide
compiler → `(type fix)` force-path infra → per-net/per-layer pours → anti-Goodhart
grader). The guide path ships end-to-end and **beats the unconstrained build**
(−12.9 % hot-loop inductance on BQ25622). This doc scopes the four threads Phase 17
left open, in priority order.

Read first: `design/phase17_scope.md` (the as-built map, slice by slice) and the
worked example `kicad_mcp/authoring/recipes/library/bq25622.json`.

> **The discipline carries over, unchanged.** Every lever is **opt-in / default-off
> byte-identical**. Nothing ships on "looks like the datasheet figure" — it ships
> when it **measurably beats the unconstrained build** on a gradeable electrical
> metric (`recipes.grade_recipe_compliance` / `compare_grades`, the D6 gate). A
> proxy that doesn't move the oracle is a dead proxy (the sch_gd R1 ρ=0.059 and
> Phase-15 RUDY lessons).

---

## What's already in place (build on, don't rebuild)

`kicad_mcp/authoring/recipes/` — `schema.py` (`LayoutRecipe`), `binder.py`
(`bind_recipe`, dual resolution), `compiler.py` (`compile_recipes` → anchors +
emitter flags + `pour_specs`), `hot_loop.py` (`generate_hot_loop_wiring`),
`grader.py` (`grade_recipe_compliance` / `compare_grades`), `library/bq25622.json`.

- **Placement:** `Constraint.relative_to/_pin/_offset/max_dist/side`;
  `board_placer._apply_relative_anchors` (clears the IC *courtyard*; hard = freeze
  cap+IC pair; rotated-frame offset); scorer `relative_anchor_violation`.
- **Pours:** `pcb_writer._emit_pour_specs` + `build_pcb(pour_specs=)` (per-net/
  per-layer, validated vs the board stack, skip+report).
- **Force path:** `dsn_si.FixedWire/FixedVia` + `augment_dsn_text(fixed_wires=)`
  → DSN `(wiring … (type fix))`; `autorouter.fixed_wiring.stamp_fixed_wiring`
  (locked tracks/vias); `orchestrator.autoroute(fixed_wires=, stamp_fixed=)`.
  **Verified live: Freerouting honours `(type fix)` copper** (Java 25). Its SES
  echoes only wires it *adds*, so the stamper lands the loop on the board.
- **Grader:** hot-loop mounting inductance (`ac_pdn.mounting_loop_inductance`) +
  companion proximity + pour presence; `compare_grades.beats_baseline`. MCP
  `grade_layout_recipe`.

Env for the live tier: `FREEROUTING_JAVA=~/.local/opt/jdk25/bin/java`,
`KICAD_BUNDLED_PYTHON=~/.local/opt/AppDir/bin/python3.11`; run with the main
checkout's venv + `PYTHONPATH=<worktree>/kicad_mcp` (the worktree has no venv).

---

## Thread E1 — DRC-clean hot-loop geometry (the force path's hard half) ⭐ · ✅ DONE (partial-pin via DRC-oracle truncation)

> **Landed — the partial-pin hybrid, with KiCad DRC as the obstacle oracle.**
> The earlier heuristics failed because they recomputed pad obstacle geometry by
> hand and hit the footprint pad-rotation convention (the E2 orientation lever
> makes a rotated companion's pads non-trivial to place analytically — confirmed
> again here: a rotated 0805's two pads don't transform as a rigid body in the
> naive parse). The fix sidesteps geometry entirely:
> `recipes.generate_hot_loop_escape_wiring(bound, circuit, pcb, cli=…)` lays the
> full cap→pin loop, **stamps + DRC, and pulls each offending wire's escape
> endpoint back until the stamped hot loop is DRC-clean** (a wire that can't keep
> a clear prefix is dropped → the router routes it in full). Demonstrated on the
> TPS61235 boost (real RWL0009A footprint):
> - V1 straight wiring → **4 DRC errors** (VOUT cap traces cross C2/C4 GND pads +
>   the SW pad); the escape wiring → **0 hot-loop-track errors** (the hard-half
>   oracle, met). Two of three output caps pin **fully** to the VOUT pin; the
>   far bulk cap is **partial-pinned**, Freerouting completes its stub.
> - Routed: forced VOUT hot loop **4.15 mm vs 19.60 mm free (−79 %)** — the
>   loop-inductance win, with the loop's long run pinned.
>
> `recipes/hot_loop.py` (new `generate_hot_loop_escape_wiring`, default-off,
> additive) + `test_hot_loop_escape.py` (2 offline: V1-shorts-vs-escape-clean +
> meaningful-pin-length; 1 freerouting: forced < free). ⚠ **Honest caveat:** the
> *stamped hot-loop geometry* is DRC-clean by construction, but the **whole
> routed board is not** on this 2.6 mm-IC fixture — it carries intrinsic U1
> pad-to-pad clearance errors (the real RWL0009A under the 0.15 mm Power netclass)
> and Freerouting can drop a GND return via near the pinned wire. Whole-board
> force-path ship is therefore **footprint/netclass + fixture-routability bound**,
> not hot-loop-geometry bound — the remaining gap is a less-cramped board (or a
> footprint with relaxed pad spacing / a per-pad clearance exception), not the
> loop generator. The generator runs N DRC passes (force-path tool, not
> inner-loop).
>
> **Follow-up landed — return vias + the pad-rotation root cause.** Return vias
> were originally deferred because a fixed via needs the companion's ground-pad
> position, which the pad parser got wrong on rotated companions. That turned out
> to be a real bug: `analysis.pdn._parse_pads` rotated pads CCW, but KiCad's board
> frame is y-down (clockwise) — so rotated pads came out y-mirrored (verified
> pad-for-pad against pcbnew). Fixed (`R(-frot)`). With positions correct,
> `recipes.generate_return_vias` drops a GND via on each `gnd_stitch` companion's
> ground pad (DRC-validated) — TPS61235: 4 vias, **DRC-clean**, D6 hot-loop
> mounting inductance **23.7→14.2 nH (−40 %)** (each cap's `cap_to_via`→0).
> `test_return_vias.py` (3). ⚠ The same fix corrected two *inflated* numbers
> measured with the buggy parser: (a) the E2 orientation loop-L reduction was
> 36.6 % → ~20 % corrected (still beats baseline — orientation lifts the
> un-oriented ~13 %); (b) the E1 forced-vs-free hot-loop "−79 %" was a single buggy
> run — corrected, the DSN injection still shapes a shorter VOUT (~35 % in the
> scratch generator) **but the win is not robustly reproducible**, and with the
> *production* escape generator the pinned geometry now **over-constrains
> Freerouting** (injected as `(type fix)` it can leave no room → the forced route
> fails to complete). So the end-to-end *forced route* freerouting test was
> removed; E1's robust, deterministic result is the **DRC-clean escape geometry**
> (offline). **Two E1 force-path follow-ups remain:** (1) the generator must pin
> *less* (leave routing channels), not just stamp DRC-clean; (2) `stamp_fixed`
> doesn't re-stamp onto the SES-imported routed board (the native net table is
> gone) — works pre-route (the return-via path), needs an SES→native reserialize
> post-route. `inner_layer`/`min_vias` (drop SW to an inner copper + via array)
> also still deferred.

**Original finding (kept for history — the heuristics that didn't reach DRC-clean):**

> **Heuristic approaches measured on BQ25622 + reverted — they do not reach
> DRC-clean.** With E2 orientation in place I tried, in order: (a) straight
> pad→pin (the D4 V1) → 7–8 DRC errors (tracks cross adjacent QFN pins); (b)
> **perpendicular escape routing** (`comp_pad → escape → pin`, approach normal to
> the IC edge) + **outboard return vias** → still **10 errors** (residual
> `shorting_items` on the angled run, `solder_mask_bridge` slivers between the
> 0.25 mm track and fine-pitch pads, via `clearance`/`hole_clearance` near 0402
> pads); (c) shrinking the via to fit a 0402 pad → **fab-floor violations**
> (`drill_out_of_range`/`via_diameter`: jlcpcb min drill 0.3 / via 0.45). **Net:
> simple geometry heuristics shuffle the error mix but don't clear it** on a dense
> 0402/QFN board — confirming the scope doc's "possibly research-grade" call.
> **What a real E1 needs** (concrete, from the evidence): a per-segment
> obstacle-aware router (check each leg against *all* pads, detour), via placement
> that searches for a clear spot (not a fixed outboard offset) with fab-compliant
> geometry, and width/clearance management between fine-pitch pads.
> **Recommended next approach — the partial-pin hybrid:** pin only the
> *cap → escape* run as `(type fix)` (it's in free space outside the IC, trivially
> DRC-clean) and let **Freerouting** complete the short *escape → pin* stub it
> routes cleanly. That keeps the loop's long run pinned (the loop-inductance win)
> while handing the dense pin-entry to the actual router. Needs the live
> round-trip (D4 harness) to verify the stub completes + the rest routes.

**Original scoping (still valid):**



**Why it's the priority.** D4 built and verified the *plumbing* — inject `(type
fix)` wiring, Freerouting routes around it, stamp it onto the board. The one
thing missing is **DRC-legal geometry**: the V1 `generate_hot_loop_wiring` lays a
straight pad-to-pad trace per companion, which **shorts on dense parts** (the
loose-anchored PMID trace crosses foreign QFN pins → `shorting_items`). Until the
hot-loop geometry is DRC-clean, the force path can't actually ship a board.

**The crux: this is a *constrained* router for a handful of nets, not a general
one.** It must route the commutation loop (VBUS→PMID→PGND + SW) avoiding the
IC's other pads and the sibling decaps, on F.Cu (+ a via drop to a plane where
the datasheet says so). Approaches, cheapest first:

1. **Escape + Manhattan with obstacle avoidance.** Treat the other pads/courtyards
   as rectangular obstacles; route each companion→pin as an L/Z path that detours
   around them (a few candidate elbows, pick the first DRC-clean one). Cheap,
   deterministic, covers the common "cap just outside the IC edge" case.
2. **Tight-anchor first.** Much of the shorting is the *loose* anchor (C3 at
   5 mm). Pair E1 with E2 (orientation) and/or `layout_recipes_hard=True` so the
   trace is short + radial and rarely needs to detour. Measure how far hard+oriented
   anchors alone get before any router is needed.
3. **A\* on a fine grid** over the cluster bbox with pad/courtyard obstacles, only
   if (1)+(2) leave residual shorts. Keep it scoped to the hot-loop nets — never
   a board-wide router (that's Freerouting's job).

**Oracle (the only one that counts):** stamp the generated geometry, run
`kicad-cli pcb drc` — **zero `shorting_items`/`clearance` errors on the hot-loop
tracks**; then `autoroute(fixed_wires=, stamp_fixed=True)` and confirm the rest
routes DRC-clean *around* the pinned loop, and the D6 hot-loop inductance is below
the free route's. Measure `fix` vs `shove_fixed` (over-pinning can strand a dense
route — the Phase-15 over-constrain failure). `freerouting`-marked; the
DRC-on-stamped-board check is offline + cheap, do that in the inner loop.

**Risk: high** (genuinely a small router). De-risk by leaning on E2 first and
keeping the geometry minimal (pin↔cap + one via), not a full loop reconstruction.

---

## Thread E2 — connection-aware orientation (close the 1 mm budget) · ✅ DONE

> **Landed.** `Constraint.orient/face_pad` → `board_placer._apply_relative_anchors`
> rotates the companion (via `_orient_toward`) so its `face_pad` (the pad on the
> anchor net) points at the IC pin; `half[ref]` recomputed at the new angle (the
> deferred-in-D2 trap). The D3 compiler sets `orient=True` + `face_pad` =
> companion's net pad. **Result: hot-loop inductance reduction 12.9 % → −36.6 %
> (DRC-clean, beats-baseline), ~3× the win.** `test_orientation.py` (4). Default-off
> byte-identical. ⚠ Still does **not** reach the literal 1 mm `within_budget`
> (0/N) — a *tighter* placement (ray-exit instead of AABB-projection clearance)
> was tried and **reverted: it shorted (12 DRC errors) without reaching the
> budget**. The 1 mm budget is below what DRC-clean placement of these footprints
> allows; closing it needs smaller parts or sub-courtyard routing, not a placement
> tweak. The electrical metric (loop L) is the real win and improved decisively.



**Why.** Anchored decaps hit a **~1.2–1.7 mm floor** because the cap isn't
*rotated* so a pad faces the IC pin — `grade_recipe_compliance` reports
`within_budget = 0/N` against the datasheet's 1 mm. The electrical metric (loop L)
still improves, but orientation is the lever that both closes the budget *and*
shortens the E1 trace (so the two threads compound).

**The approach is known** — the schematic side already has a verified
"connection-aware orientation" experiment (rotate a decap so its supply pad faces
the consumer). Port the idea to the board placer: in/after `_apply_relative_anchors`,
set the companion's rotation so its pad-to-pad axis aligns with the radial to the
IC pin, *then* place its near pad `gap` from the pin. **Gotchas the code already
knows:** `courtyard_half_extents` keys off `part.rotation_deg` (not the placer's
`rotations` dict) — recompute `half[ref]` after you rotate, or the legalizer uses
stale extents (D2 deliberately skipped orientation to avoid exactly this). Mind
the SOIC 90/270 pad-rotation convention (pad offsets are footprint-local; KiCad
rotates them).

**Oracle:** `grade_recipe_compliance` `within_budget` climbs toward N/N and the
hot-loop inductance drops further vs the un-oriented recipe board — a *strictly
better* D6 grade. Default-off byte-identical (only fires for relative anchors).

**Risk: medium** (the rotation/half-extent desync is the one real trap; the
transform helpers exist and are tested).

---

## Thread E3 — route-level grading (C5 continuity + SW↔victim clearance) · ✅ DONE (unblocked on the TPS61235 fixture)

> **Landed.** The E4 TPS61235 boost recipe is exactly the unblocking fixture the
> finding below called for: it's a boost so it has a real **SW** net, and its
> recipe pours **GND on In1** (adjacent to the F.Cu signal layer — the 4-layer
> continuity-correct realization). Built it into a routable board from the
> **real `RWL0009A` VQFN-9 footprint** (vendored from `solar_charger`), routed
> recipe + unconstrained baseline live (Freerouting, Java 25), and the recipe
> **beats the free route on both route-level dimensions**:
> - **Reference-plane continuity** (C5 over VOUT/SW): recipe **1.0** vs baseline
>   **0.0** — the adjacent-layer GND plane gives the high-di/dt nets a continuous
>   return the unconstrained build has none of (the BQ25622 0.0 is now the recipe's
>   0.0-baseline, reproduced and beaten).
> - **SW→CC clearance**: recipe **2.01 mm** vs baseline **1.13 mm** — the SW
>   keep-out, injected into the DSN (PR SR-31 path) so Freerouting honours it,
>   separates the sensitive CC control net from the switch node.
>
> New `recipes/route_grader.py`: `grade_route_compliance(routed_pcb, bound)` →
> `RouteGrade` (continuity per hot/wide net + SW→victim same-layer clearance,
> reading nets off the `BoundRecipe`); `compare_route_grades` is the gate
> (continuity strictly ↑ **and** clearance not regressed). `keepout_crosstalk_rules`
> turns the recipe keep-out into the `CrosstalkRule` list for the guide route —
> and **filters power-net victims** (the fixed-variant FB→VOUT collapse: forcing
> SW↔VOUT separation strands the route — the Phase-15 over-constrain failure —
> so only the genuine sensitive victim CC is steered). `test_route_grader.py`:
> 8 offline (grade committed routed fixtures + gate logic) + 1 `freerouting`
> end-to-end. Default-off byte-identical (additive module). ⚠ **Honest residual:**
> the recipe's GND-plane stack *crowds* signals onto 2 layers, which would worsen
> SW↔CC clearance (0.36 mm un-steered) — the keep-out injection is what restores
> + exceeds it; the gate rejects a recipe that trades continuity for a clearance
> regression. MCP exposure of the route grader is a thin follow-up (mirrors the
> placement `grade_layout_recipe` tool).

**Original finding (kept for history — the blocker the TPS61235 fixture removed):**

> **Live-probed and found undemonstrable on the BQ25622 fixture.** Routed the
> recipe board with Freerouting (Java 25) and ran C5
> (`analyze_reference_plane_continuity`) over VBUS/PMID/SYS: **coverage 0.0**.
> Root cause: C5 references the *immediately adjacent* copper layer, the recipe
> pours **PGND on In2 + B.Cu** (the datasheet's **6-layer** stack), but the build
> is **4-layer** and the signals route on **F.Cu** whose adjacent In1 is empty —
> so no GND is adjacent to the signals. And the fixture has **no SW net**, so the
> SW↔I2C-clearance dimension is N/A too. **Both route-level dimensions are
> non-demonstrable on this fixture**, so shipping the grader here would be
> untested-against-its-oracle (the repo's cardinal sin). **To unblock E3:** build
> the recipe on a **6-layer** board (so In2 PGND sits under an In1/In3 signal
> layer as the datasheet intends), *or* a 4-layer-appropriate recipe variant
> (GND on In1, adjacent to F.Cu signals), *and* use a fixture **with an SW net**
> (solar_charger's full U3, not the simplified `bq25622_charger`) for the
> SW↔I2C-clearance dimension. The grader itself (wrap C5 + a SW↔victim min-clearance
> measure into a `RouteGrade`/`compare_route_grades`, freerouting-tier) is then a
> small, demonstrable addition.

**Original scoping (still valid):**



**Why.** D6 grades the *placement* electrical proxy (loop L, pour presence) with
no routing — the cheap inner-loop gate. The datasheet also cares about
**reference-plane continuity** under the switching/PMID traces and the realised
**SW↔I2C clearance**, which only exist after a route. These close the anti-Goodhart
loop on the *routed* board.

**Approach:** extend the grader with a route-level tier that runs on a *routed*
board: wrap `analysis.pdn.analyze_reference_plane_continuity` (C5) over the
hot/switch nets and measure the achieved SW↔I2C pad/trace clearance; fold both
into `GradeComparison` (recipe-routed vs free-routed). Needs two live routes →
`freerouting`-marked; keep it out of the inner loop. Reuse the PR SR-31 / D4
round-trip harness (`test_dsn_si_roundtrip.py`, `test_hot_loop_fixed_wiring.py`).

**Oracle:** recipe-routed board has higher plane-continuity coverage and ≥ the
required SW↔I2C clearance vs the free route. **Risk: low-medium** (graders exist;
cost is the live routes + their flakiness).

---

## Thread E4 — recipe library (generalise beyond BQ25622) · ✅ DONE (TPS61235)

> **Landed.** `library/tps61235.json` transcribed from the **TPS61235P/TPS61236P
> datasheet (SLVSCK4A) §11 + Figure 39** (PDF in hand). It's a *boost*, so it
> stresses the format differently than the BQ25622 buck-boost charger:
> - **hot loop = the OUTPUT caps between VOUT and PGND** (the datasheet's stated
>   critical path: switching FET → sync FET → output caps → FET ground), not an
>   input loop;
> - the **inductor** is a companion (`role: inductor` → binds L1 on SW);
> - **VQFN-9 pinout** (`pin_map` VIN=3/SW=2/VOUT=9/PGND=1/…);
> - FB/CC control nets kept off the SW node; **GND pour on In1 + B.Cu** (In1 is
>   the continuity-correct 4-layer realization of the datasheet's bottom GND plane
>   — and exactly the fix the E3 finding called for).
>
> Bound against the in-tree phase-11 TPS61235P ground truth (U1 by VQFN number):
> **everything resolves, zero unresolved** — VOUT→{C2,C3,C4}, VIN→C1, SW→L1,
> CC→C5; hot-loop VOUT↔GND; keepout SW→[VOUT(FB),CC]; PGND pour. The binder /
> compiler / dual-resolution all generalised with **no code changes** — only a new
> JSON. `test_tps61235_recipe.py` (6 cases). Confirms the recipe *format* holds
> across topologies.

**Original scoping (still valid):**



**Why.** One recipe doesn't prove the *format* generalises. Add **TPS61235**
(boost — a different hot loop: VIN/SW/PGND, not VBUS/PMID) and one more class
(e.g. TPS25810 USB-PD), each a hand-transcribed JSON + a binder test against
`solar_charger`. This stress-tests the schema (does `pin_map` + `companions` +
`hot_loop` + `pours` express a boost as cleanly as a buck-boost?) and the binder's
graceful-degradation on parts the fixture only partially populates.

**Approach:** transcribe the datasheet "Layout" section (~30 min/part, the curated
path the kickoff assumed); bind against `solar_charger`'s instance; grade. No new
machinery — if a recipe needs a field the schema lacks, that's the signal to
extend D1, not to special-case.

**Oracle:** each new recipe binds correctly (companions resolve to the right
refs/nets) and its guide board beats baseline on D6. **Risk: low** (data entry +
binder coverage); the value is *confidence the format holds*.

---

## Suggested sequencing

1. **E2 (orientation)** first — it's medium-risk, self-contained, *and* it shrinks
   E1's problem (short radial traces short far less often). Land the D6 grade
   improvement (`within_budget` ↑, loop L ↓) on its own.
2. **E1 (hot-loop router)** — with E2 in place, try approach (1)+(2) and only
   escalate to A\* if shorts remain. This is the headline: the force path becomes
   shippable (DRC-clean forced layout that beats the free route).
3. **E3 (route-level grading)** — closes the anti-Goodhart loop on the routed
   board; also the acceptance evidence for E1.
4. **E4 (library)** — opportunistic; do TPS61235 once E1/E2 are solid so a second
   part exercises the whole pipeline.

Cross-cutting: opt-in / default-off byte-identical; reuse `constraints.json` +
`pour_specs` + `fixed_wires` seams; **promote a recipe only when `beats_baseline`
holds on the *routed* board** (E3), not just placement.

## Wishlist / deferred (don't block on these)
- **`wide_nets` (wide SW / VOUT trace)** — ✅ DONE. `WideNet.width_mm` →
  `compile_recipes.width_overrides` → a dedicated `Wide_<NET>` net class (the
  pattern replaces the net's prior class so the wide width wins); FR honours
  net-class width (verified), so SW/VOUT route wide. TPS61235: SW 0.2→0.4 mm,
  VOUT 0.3→0.6 mm, DC resistance −56 %/−65 % vs the narrow build. ⚠ `inner_layer`
  / `min_vias` (drop the SW node to an inner copper + via array) still deferred —
  needs layer-transition via placement (the hot-loop return-via gap). And the
  width must stay routable: 3× (0.6 mm) strands SW's fine-pitch escape on the
  2.6 mm RWL0009A, so the unspecified default is a conservative 2× and the recipe
  sets explicit widths. `test_wide_traces.py` (5 offline + 1 freerouting).
- **Keep-out-aware pour outlines** — D5 pours are full-rectangle insets; cut them
  back around the switcher keep-out for a cleaner SW island.
- **openEMS field calibration** — validate the B1 loop-L + C5 proxies against a
  field solve on a handful of cases (openEMS not installed here).
- **MCP `build_pcb(pour_specs=)`** — the recipe path drives pours via the MCP
  `build_project` tool; exposing raw `pour_specs` on the `build_pcb` tool is a thin
  follow-up.
