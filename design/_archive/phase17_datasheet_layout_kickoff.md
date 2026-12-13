# Phase 17 kickoff — datasheet-driven layout templates ("layout recipes")

**Status: kickoff (design only).** Off `main` after Phase 16 merged (PR SR-30
`8922174` — constraints / current-driven rules / pours / stitching / SI routing
rules; PR SR-31 `77b426b` — the live-verified DSN `class_class` injection). Phase 16
gave the board a constraint surface (placement anchors) and made the *analysis*
drive *rules* (ampacity widths, pours, stitching, crosstalk/keepout/skew `.kicad_dru`,
DSN injection). Phase 17 uses all of that to chase a concrete, high-value target:

> **Reproduce the manufacturer's recommended layout for a power IC** — take the
> "Layout" section every switcher/charger/PMIC datasheet ships (placement order,
> the high-di/dt loop, GND via-down, wide SW trace, keep I2C off SW, the pour
> stackup) and compile it into placement + design-rule + routing constraints, so
> the autorouter is *steered toward — or pinned to —* the recommended layout
> instead of solving a blank board.

The BQ25620/BQ25622 §11 (in `solar_charger` as `U3`/`U4`, `BQ25622RYKR`) is the
worked example throughout. The same §"Layout"/"Layout Guidelines" concept appears
in the other solar_charger power ICs — TPS61235 (boost), TPS25810 (USB-PD),
TPS2514 — so a recipe library generalises.

The Phase-15/16 discipline is **non-negotiable here too**: a recipe is only worth
shipping if it *measurably improves a gradeable electrical metric* vs the
unconstrained route (loop inductance, reference-plane continuity, the keep-out/
clearance DRC). "Looks like the datasheet picture" is the Goodhart trap (the
sch_gd "gold≈ours ⇒ no gradient" lesson, and Phase-15 RUDY). The oracle is the
live route + the B1/C5 graders, not visual resemblance.

---

## The worked example: BQ25622 §11 decomposed into a recipe

The datasheet "Layout Guidelines" are explicit, pin-function-keyed prose (8
numbered rules + Figs 11-1…11-4). Each line is already a constraint we can emit:

| BQ25622 §11 guideline | Recipe field | Phase-16 primitive it compiles to | Have it? |
|---|---|---|---|
| 1. CPMID1 (decouple) then CPMID2 (bulk) "as close as possible to PMID pin"; GND term close to GND pin | `companion{net:PMID, role:decouple/bulk, side, max_dist, order}` | **relative placement anchor** | ⛔ gap (D2) |
| 2. CSYS1/2 positive near SYS pin; GND "via'd down through multiple vias to all-GND inner layer" | `companion{net:SYS,…,gnd_stitch:true}` | relative anchor + **B′.3 return/stitch vias** | ◑ stitch ✅ / placement ⛔ |
| 3. CREGN positive near REGN; GND multi-via down | `companion{net:REGN,…,gnd_stitch}` | relative anchor + B′.3 | ◑ |
| 4. CVBUS / CBAT positive near VBUS / BAT; GND multi-via down | `companion{net:VBUS|BAT,…,gnd_stitch}` | relative anchor + B′.3 | ◑ |
| 5. Inductor input near SYS-cap positive; SW node "wide trace … multiple vias to a second inner layer" | `companion{net:SW,role:inductor}` + `wide_net{SW, inner_layer, min_vias}` | relative anchor + **B′.1 ampacity width** + B′.3 | ◑ |
| 6. BTST cap on the opposite side from the IC, vias to BTST & SW | `companion{net:BTST, role:boot, side:opposite}` | relative anchor (backside) + vias | ⛔ (needs backside relative) |
| 7. "Ensure I2C SDA/SCL are routed away from the SW node" | `keepout{aggressor:SW, victims:[SDA,SCL]}` | **C2 crosstalk clearance + C3 switcher keep-out** (SW auto-detected by name) | ✅ turnkey |
| "minimize the high-frequency current path loop" (Fig 11-1) | `hot_loop:[VBUS,PMID,PGND]` | **B1 loop-inductance grader** + **pre-routed protected wiring** | ◑ grader ✅ / force-route ⛔ (D4) |
| Figs 11-2/3/4: top power pours; In2 all-PGND plane; In3 AGND + SW pour; bottom redundant SW/SYS/BAT | `pours:[{net,layers}]` per net per layer | **B′.2 pours** | ◑ single GND/power-plane → needs per-net/per-layer (D5) |
| pads extend into package (GND/SW/PMID/SYS/BAT) | — | footprint geometry | ◻ non-goal (footprint-lib) |

**Takeaway:** ~70 % is already expressible with shipped Phase-16 emitters. The new
work is three gaps (D2 relative placement, D4 fixed-wiring DSN, D5 per-layer
pours) plus the recipe format / compiler / library / grader that ties them.

A concrete recipe (hand-transcribed from §11 — the realistic ingestion path):

```jsonc
// recipes/bq25622.json — keyed to the GENERIC part + pin functions, not refs
{ "part_match": {"value_regex": "BQ2562[02]"},
  "companions": [
    {"net_role":"PMID", "role":"decouple", "side":"near", "max_dist_mm":1.0, "order":0, "gnd_stitch":true},
    {"net_role":"PMID", "role":"bulk",     "side":"near", "max_dist_mm":2.0, "order":1, "gnd_stitch":true},
    {"net_role":"VBUS", "role":"decouple", "side":"near", "max_dist_mm":1.0, "gnd_stitch":true},
    {"net_role":"BAT",  "role":"decouple", "side":"near", "max_dist_mm":1.0, "gnd_stitch":true},
    {"net_role":"REGN", "role":"decouple", "side":"near", "max_dist_mm":1.0, "gnd_stitch":true},
    {"net_role":"SYS",  "role":"output",   "side":"near", "max_dist_mm":1.5, "gnd_stitch":true},
    {"net_role":"SW",   "role":"inductor", "side":"near", "max_dist_mm":2.0},
    {"net_role":"BTST", "role":"boot",     "side":"opposite"} ],
  "hot_loop":   ["VBUS","PMID","PGND"],
  "wide_nets":  [{"net_role":"SW", "inner_layer":true, "min_vias":2}],
  "keepout":    {"aggressor":"SW", "victims":["SDA","SCL"]},
  "pours":      [{"net_role":"PGND","layers":["In2.Cu","B.Cu"]},
                 {"net_role":"SW",  "layers":["In3.Cu"]},
                 {"net_role":"SYS", "layers":["F.Cu"]}] }
```

---

## Where we are (the real code to build on)

**Phase-16 primitives the compiler fans out to** (all on `main`, all opt-in /
default-off byte-identical):
- **Placement constraints** `authoring/pcb/board_placer.py` + `constraints.py`:
  `place_board(constraints=…)` honours **absolute / edge / region + lock** anchors
  from `{project}.constraints.json`, with a `constraint_violations` hard scorer
  tier. *No relative-to-pin anchor yet* (D2).
- **Ampacity widths** `analysis/layout_rules.py` + `pdn.trace_min_width_mm`:
  `NetSpec.current_a` → IPC-2221-sized net-class widths (B′.1).
- **Pours** `pcb_writer._generate_pour_zones` (`build_pcb(generate_pours=,
  pour_power_planes=)`): GND return plane + optional power plane. *Single
  net/plane, not the per-net/per-layer stack the datasheet shows* (D5).
- **Stitching / return vias** `pcb_writer._generate_stitch_vias` (grid) +
  `authoring/return_path.add_return_path_vias` (per-signal-via GND companion) —
  B′.3.
- **Loop inductance** `analysis/ac_pdn.mounting_loop_inductance(...)` +
  `analyze_ac_pdn(cap_geometry=…)` — B1, the grader for the hot loop.
- **SI routing rules** `analysis/layout_rules` + `authoring._emit_routing_dru`:
  crosstalk clearance (C2), switcher keep-out `insideArea` (C3, **SW node
  auto-detected by net name**), diff/bus skew (C4) → one project `.kicad_dru`,
  kicad-cli-enforced.
- **Ref-plane continuity** `analysis/pdn.analyze_reference_plane_continuity` —
  C5, the grader for "trace over a continuous return".
- **DSN injection (live-verified)** `autorouter/dsn_si.augment_dsn_text` +
  `orchestrator.autoroute(si_crosstalk_rules=, si_keepout_areas=)`: crosstalk
  `class_class` clearances + switcher `(keepout …)` polygons into the Specctra DSN
  the router consumes. **PR SR-31 verified the router honours these** (and fixed the
  per-class-clearance requirement).

**The enabler that makes "force the recommended layout" possible (verified this
session by decompiling `freerouting-2.2.4.jar`):** Freerouting's DSN reader
parses **fixed wiring** — `io/specctra/parser/Wiring.calc_fixed` reads
`(wire (path …) (type fix | protect | shove_fixed))` into a `board.FixedState`
(`SYSTEM_FIXED` / `USER_FIXED` / `SHOVE_FIXED`). So a pre-routed trace placed in
the DSN `(wiring …)` scope with `(type fix)` is **kept by the autorouter**, which
then solves the remaining nets around it. The `(wiring …)` scope our exporter
emits today is empty — D4 fills it with the datasheet hot loop.

**The three gaps Phase 17 builds:**
1. **Relative placement anchors** — "C within 1 mm of U1's PMID pad, on the IC
   side, GND pad toward a via." Constraints today are board-absolute.
2. **Pre-routed + `(type fix)` critical wiring in the DSN** — the literal "pin the
   recommended hot loop, route the rest" lever.
3. **Per-net / per-layer pour spec** — the multi-plane stack (PGND on In2, SW on
   In3, …) the datasheet figures show.

---

## The core idea: a pin-function recipe, *bound* to a design instance, compiled
## to existing emitters, at two strengths

**Recipe = generic + pin-function-keyed.** One JSON per *part type*, authored once
from the datasheet prose (above). Keyed to **net roles / pin functions** (PMID,
SW, BTST, SDA…), never to refs/nets of a particular board.

**Binder = recipe → this design's refs/nets.** Given a circuit, find each IC whose
part matches (`part_match`), then resolve each `companion`/`net_role` to the
actual ref + net via the connectivity graph: the cap on the `PMID` net adjacent to
the matched IC is `CPMID`; `annotate()`/`circuit_to_netgraph` already classify net
roles (power/ground/clock/switch-node), so the binder reuses that classifier
rather than re-deriving. Output: concrete `(ref, net, target_offset, role)` tuples.

**Compiler = bound recipe → Phase-16 inputs.** Fan the bound tuples out to the
emitters that already exist: relative anchors → `place_board`; `wide_nets` →
ampacity class width; `keepout` → switcher keep-out + crosstalk clearance;
`pours` → per-layer pour zones; `gnd_stitch` → stitch/return vias; `hot_loop` →
(D4) pre-routed protected wiring.

**Two strengths — the user's question, made precise:**
- **Guide (soft).** Emit placement + pours + widths + keep-out/clearance (incl.
  DSN injection). Freerouting *tends* toward the layout but routes freely. Closes
  ~70 % with shipped primitives + D2/D3/D5.
- **Force (hard).** Pre-route the hot loop + SW wide trace + thermal/return via
  array exactly per §11, emit as `(type fix)` DSN wiring, autoroute only the rest.
  Pins the recommended critical section. This is D4 and is what "constrain the
  autorouter to resolve the recommended layout" means literally.

---

## Threads / slices

### D1 — recipe schema + binder (no board change)
The JSON schema above + a `bind_recipe(circuit, recipe) → BoundRecipe` that
resolves part matches and `net_role`→ref/net via the existing classifier. Pure
data; unit-tested against `solar_charger`'s BQ25622 instance (does it find
CPMID/CVBUS/CBAT/CSYS/L1/CBTST correctly?). **No oracle** — deterministic graph
matching. Ships first; everything else consumes `BoundRecipe`.

### D2 — relative placement anchors (extends Phase-16 A)
A new anchor kind: `relative{ref, to_ref, to_pin|to_net, offset_mm|max_dist_mm,
side, rotation}`. Resolve at place-time **after** the anchor IC is placed (the
companion's target = IC pin world-position + offset, in the IC's rotated frame —
reuse the pad-rotation transform; remember the Phase-16 SOIC 90/270 lesson, pad
offsets are footprint-local and KiCad rotates them). Hard ⇒ add to the legalizer
`fixed` set at the resolved point; soft ⇒ a strong pull (the schematic-side
`near`/`adjacent_to` concept). Gate: the cap lands within `max_dist_mm` of its pin
and doesn't overlap (the `constraint_violations` tier already exists). Default-off
byte-identical. **This is the biggest placement gap and unblocks the recipe.**

### D3 — recipe → constraints compiler (the "guide" path)
`compile_recipe(bound, board) → {constraints, dru_rules, pour_specs, via_specs,
width_overrides}` and a `build_project(layout_recipes=[…])` flag that runs binder
→ compiler → existing emitters. Each piece already has an emitter; D3 is the
orchestration + a single opt-in surface. Gate: the emitted board's DRC is clean
and the keep-out/clearance/width rules appear in the `.kicad_dru`.

### D4 — pre-routed + protected critical wiring in the DSN (the "force" path) ⭐
The crux. Generate the hot-loop geometry (VBUS→PMID→PGND commutation loop + SW
wide trace + thermal/return via array) from the placed cluster, emit it into the
DSN `(wiring …)` scope as `(wire (path …) (type fix))` + fixed vias, then
`autoroute` the remaining nets. **Validate live (like PR SR-31):** route, assert the
protected wires are byte-identical in the SES, the rest routes DRC-clean, and the
B1 loop inductance of the pinned loop is below the free-route's. Two sub-levers:
`fix` (immovable) vs `shove_fixed` (router may shove but not delete) — measure
which routes the rest better. `freerouting`-marked test (Java 25).

### D5 — per-net / per-layer pour spec (extends B′.2)
Generalise pour generation from "GND plane + optional power plane" to an explicit
`pours:[{net, layers:[…], style}]` list so the datasheet stack (PGND on In2 +
B.Cu, SW island on In3, SYS on F.Cu) is expressible. Reuse `_emit_zone`; add
per-net layer targeting + keep-out-aware outline. Graded by the existing
`pdn.py` plane mesh + `ac_pdn` plane capacitance (no new solver); openEMS for
cavity resonance (still uninstalled — defer the field check).

### D6 — the reproduction grader
`grade_recipe_compliance(routed_board, bound_recipe) → report`: per companion,
the achieved pin-distance vs `max_dist_mm`; hot-loop area + B1 inductance; C5
reference-plane continuity over SW/PMID; the SW↔I2C clearance; pour presence per
layer. The **acceptance test for the whole phase**: a recipe-driven board must
beat its own unconstrained autoroute on these metrics (loop inductance ↓,
clearance ↑, continuity ↑) — not merely look similar. This is the anti-Goodhart
gate.

### Recipe library
Start with BQ25622 (worked above) + TPS61235 (boost — different hot loop:
VIN/SW/PGND). Each is a hand-transcribed JSON + a binder test against
solar_charger. Grows opportunistically.

---

## Validation discipline (the non-negotiable)

The oracle stack, cheapest → most expensive:
1. **Binder/compiler determinism** (unit) — recipe resolves to the right refs;
   emitted DRU/pours/widths are correct.
2. **Live Freerouting route** (`freerouting` marker, Java 25) — protected wiring
   survives (D4), the rest routes, DRC is clean. This is the PR SR-31 pattern.
3. **B1 loop-inductance + C5 ref-plane graders** (analytic, fast) — the recipe
   board must improve these vs its unconstrained autoroute (D6).
4. **openEMS field** (expensive, *not installed here*) — calibrate the loop /
   cavity models on a handful of cases; never in any inner loop. Deferred.

**The trap to avoid:** shipping a recipe because the render resembles the
datasheet figure. Resemblance is not the objective; the gradeable electrical
improvement is. If a "recommended" placement doesn't lower modeled loop
inductance vs the free route, either the proxy is wrong or the recipe is
mis-transcribed — find out before shipping (the sch_gd / RUDY lesson).

---

## Proposed sequencing

1. **D1** — recipe schema + binder; bind BQ25622 in solar_charger (tests only).
2. **D2** — relative placement anchors (hard + soft); the largest gap.
3. **D3** — recipe→constraints compiler + `build_project(layout_recipes=)`; the
   "guide" path end-to-end (place + pours + widths + keep-out), DRC-clean.
4. **D4** — pre-routed `(type fix)` hot-loop wiring + live round-trip verify; the
   "force" path. ⭐ directly answers "constrain the autorouter".
5. **D5** — per-net/per-layer pours (the datasheet plane stack).
6. **D6** — reproduction grader + the anti-Goodhart acceptance test; promote the
   BQ25622 recipe only once it beats the free route on the graders.

Cross-cutting: every slice opt-in / default-off byte-identical; reuse
`constraints.json` + the `placer_config` seam; no new constraint format.

## Open questions
- **Ingestion.** Hand-transcribe each datasheet's "Layout" prose into a recipe
  (realistic, ~30 min/part, what D1 assumes) vs. any structured extraction? The
  *figures* are images (no OCR planned); the *prose* is the source of truth and is
  explicit. Lean: hand-transcribe, curated library.
- **Binder ambiguity.** A net role can have several caps (CPMID1 *and* CPMID2 on
  PMID). Disambiguate by value (HF vs bulk) / package / count? (Reuse the B-thread
  HF-vs-bulk tiering intuition; the recipe's `order` field encodes intent.)
- **Force strength.** `fix` vs `shove_fixed` for the hot loop — does fully
  pinning it strand the rest of the route on a dense board (the Phase-15
  "over-constrain → unroutable" failure)? D4 measures both.
- **Relative-anchor frame under rotation/backside.** `side:"opposite"` (BTST cap
  on the bottom) needs layer-flip + the rotated-pad frame — get the transform
  right once (the SOIC pad-rotation bug is the cautionary tale).
- **Coupling to Thread B (decap PDN).** Phase-16 B2 (decap tiering as a placement
  objective) was a NO-GO as a *generic* optimiser; a datasheet recipe is the
  *specific* prescription that sidesteps it (the datasheet already did the
  optimisation). Does the recipe make B2 unnecessary for recipe'd parts?

## Non-goals
- Footprint pad-extension / thermal-pad geometry (a footprint-library concern).
- OCR / vision extraction of datasheet layout *drawings*.
- Full thermal simulation (the via-array thermal budget stays rule-of-thumb until
  openEMS/thermal is installed).
- Auto-discovering which parts *have* a recommended layout — the library is
  curated; unmatched ICs fall back to the generic Phase-16 path (byte-identical).
