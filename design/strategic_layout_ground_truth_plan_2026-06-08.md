# Datasheet-to-PCB layout: how the planner works, and a plan for strategic ground-truth copper + via stitching

**Status: strategy / planning doc (no code).** Written 2026-06-08 at the close of
Phase 17 session 9. Audience: whoever picks up the BQ25622 (and the general
datasheet-layout) arc next. Companion to
`design/bq25622_wireup_and_golden_layout.md` (what shipped) and
`design/bq25622_golden_layout_fig11_2.json` (the extracted topology).

---

## 0. The reframe (TL;DR)

The pipeline today **places parts well and then lets Freerouting connect
everything.** That is **reactive** routing — the router decides the copper by a
shortest-path/clearance heuristic, blind to the datasheet's current-flow intent.

A real datasheet layout is **proactive**: the engineer lays the **strategic
copper** — the PGND plane(s), the **via field under the IC**, the **hot-loop**
wiring, the **SW-node inner-layer drop** — as *ground truth*, and the autorouter
only **fulfils the remainder** (I²C, status, enable). The strategic copper is the
~20 % of the board that determines 100 % of the EMI / efficiency / thermal
behaviour; it must be deterministic and datasheet-shaped, not a router accident.

**We are most of the way to the placement, and we have the *mechanism* to inject
fixed copper (the D4 force path), but the strategic copper itself — especially via
stitching — is not generated, and the router is still doing the strategic work.**
Three concrete symptoms the user flagged:

1. **Routing is not strategic** — Freerouting connects pads; nothing places the
   hot loop / plane return / SW drop the way §11 prescribes.
2. **BQ25622 should be 4 layers** (its datasheet layout *is* 4-layer) but we wired
   it on 6 this round — a **detour from a measurement error**, not a real need
   (see §3.1).
3. **Via stitching was not implemented** — we drop *one* return via per cap, but
   not the datasheet's **under-IC PGND via field** or the **multi-via** plane
   stitching that is the actual return path (§3.2).

This doc: (1) how the planner works today, (2) the gap, (3) the three
deficiencies, (4) the target architecture — *ground-truth copper → router fulfils
remainder*, (5) prioritised experiments, (6) acceptance metrics.

---

## 1. How the planner works today

A pin-function recipe is compiled to placement + emitter flags, emitted as a
`.kicad_pcb`, then wired. The stages (all real, all in `kicad_mcp/authoring/`):

| stage | module | what it does | output |
|---|---|---|---|
| **Recipe** | `recipes/library/*.json` | datasheet §11 transcribed as pin-function roles: `companions` (role/budget/order/side/`gnd_stitch`/`between`), `hot_loop` nets, `wide_nets` (`inner_layer`/`min_vias`), `pours` (per-net/per-layer), `keepout` | `LayoutRecipe` |
| **Bind** | `recipes/binder.py` | resolve roles → concrete refs/nets/pins on *this* circuit (pin_map → net-name → ground-alias); fan multi-part nets | `BoundRecipe` |
| **Compile** | `recipes/compiler.py` | bound companions → relative-placement `Constraint`s (anchor to IC pin, E2 orient, between-pins) + emitter flags | `CompiledRecipes` |
| **Place** | `pcb/board_placer.py` | pin-local edge-ring packer (T1a-d); golden inductor-with-SYS; opt-in backside (§11 pt 6); legalize + snap | poses |
| **Emit** | `pcb_writer.py` | footprints/pads/nets + `pours` (zones) + **perimeter** stitch vias + Edge.Cuts | `.kicad_pcb` |
| **Wire-up** | `recipes/hot_loop.py` + `autorouter/` | `generate_return_vias` (1 GND via/cap) + `generate_wide_net_vias` (SW→inner array) → Freerouting (jdk25) → `refill_zones` | routed board |
| **Grade** | `recipes/grader.py`, `pour_grader.py`, `route_grader.py` | electrical outcomes vs the *unconstrained* build (anti-Goodhart): hot-loop inductance + **loop area**, proximity **floor**, cap **ordering**, **inductor↔SYS** adjacency, pour presence, island spreading; route-grader: reference-plane continuity + SW↔I²C clearance | `RecipeGrade` |

**What already exists for proactive copper (the under-used half):**

- **The D4 force path.** `generate_hot_loop_wiring` emits the hot loop as
  `FixedWire`/`FixedVia`; `autorouter/dsn.augment_dsn_file` injects them into the
  DSN as **`(type fix)`** copper so Freerouting *routes around the fixed loop*;
  `stamp_fixed_wiring` lands them on the final board. **The mechanism to make
  copper "ground truth" the router must respect is built — it is just barely
  used** (the default wire-up only injects return + SW vias, and lets the router
  do the hot loop and everything else).
- `generate_return_vias` / `generate_wide_net_vias` with `_drc_filter_return_vias`
  (KiCad-as-obstacle-oracle: stamp candidate vias, DRC, drop offenders).

---

## 2. Strategic vs reactive — where the line sits today

```
                        STRATEGIC (datasheet ground truth)        REACTIVE (router)
  PGND plane(s)         ✅ pours emitted                          —
  Per-cap return via    ◑ ONE via/cap (datasheet: multiple)       —
  Under-IC via field    ❌ not generated                          — (router won't add it)
  Hot-loop wiring       ❌ force path exists, NOT wired in         ✅ router's shortest path
  SW inner-layer drop   ◑ via array, no wide trace/island shape   ✅ router
  I²C / status / enable  —                                        ✅ router (correct: remainder)
```

The line is in the wrong place: **the hot loop, the via field, and the SW drop —
the strategic 20 % — are on the reactive side.** Push them left.

---

## 3. The three deficiencies

### 3.1 BQ25622 is a **4-layer** design — the 6-layer detour was a measurement error

The datasheet (SLUSEG2D Fig 11-2/3/4) is a **4-layer** stack: **Top (signals) /
In1 = solid PGND plane / In2 = AGND + SW + signal routing / Bottom = PGND**. Two
solid-ish PGND references + two routing layers. We should target *exactly this*.

This session jumped to 6 layers because an intermediate measurement (`pcbnew
GetUnconnectedCount`, which does **not** credit pads tied through a *filled
plane*) reported ~18 "unrouted" on 4 layers. The **authoritative** check
(`kicad-cli pcb drc` → `unconnected_items`) showed **0 unconnected on 4 layers**
all along (`bq.routed3`). So **4 layers already wires up**; 6 was unnecessary.
The next round should drop back to 4 and make it datasheet-faithful, not lean on
extra layers as a routing crutch. (Lesson, now load-bearing: verify connectivity
with `kicad-cli pcb drc`, never a hand-rolled pcbnew/text count.)

### 3.2 Via stitching is not implemented

We drop **one** GND via at each decap's ground pad. The datasheet return path is
different and much heavier:

- **Under-IC PGND via field.** The exposed thermal/GND pad is stitched to the
  inner PGND plane(s) by a **grid of vias under the IC** (the datasheet's Fig 11-2
  via cluster). This is the *primary* return path and the thermal path. **We emit
  only *perimeter* stitch vias, never the under-IC field.**
- **Multi-via plane drops.** §11 pts 2-5 say "via'd down through **multiple**
  vias to an all-ground internal layer." Each output/SW/BAT cap ground and the SW
  node want *several* vias, not one — to drop inductance and spread current.
- **SW-node drop.** §11 pt 5: the inductor SW terminal vias to a *second inner
  layer with a wide trace* back to the SW pin, multi-via at each end, so the
  top-side SW copper stays *small*. We emit a via array but not the wide-trace +
  small-island shape.

None of this is the router's job — it is **strategic copper that must be placed**.

### 3.3 Routing is not strategic

With the strategic copper missing/fixed-but-unused, Freerouting connects pads by
shortest path. It happens to produce 0 unconnected, but the hot loop, the return
path, and the SW node are whatever the heuristic chose — not the datasheet's. The
**route grader** (`route_grader.py`: reference-plane continuity, SW↔I²C clearance)
can *measure* this but nothing *enforces* it pre-route.

---

## 4. Target architecture: **ground-truth copper → router fulfils the remainder**

Three phases. The shift is: **grow Phase A (strategic) until Phase B (router) is
trivial.**

### Phase A — emit the strategic copper as ground truth (deterministic, fixed)

From the bound recipe, generate and **lock** the datasheet copper:

1. **Planes** — `pours` on the 4-layer stack (In1/B = PGND, In2 = signal+SW). ✅ exists.
2. **Under-IC PGND via field** — a via grid under the IC's GND/thermal pad tying
   it to In1/B. ❌ new (`generate_thermal_via_field(bound, circuit, pcb)`), DRC-
   filtered, on a pitch the pad/package allows.
3. **Per-cap return stitching** — *N* vias per `gnd_stitch` cap (not one), packed
   at the ground pad. Extend `generate_return_vias` with a count/pitch.
4. **Hot-loop wiring** — `generate_hot_loop_wiring` (already emits cap→pin
   `FixedWire` + return vias) wired into the default flow as `(type fix)`. ◑ exists, not wired.
5. **SW-node drop** — small top island + `generate_wide_net_vias` (multi-via) +
   a **wide fixed inner trace** SW-via-field → SW-pin-via-field. ◑ partial.

All of the above become **`FixedWire`/`FixedVia`** and are injected into the DSN
via `augment_dsn_file(... fixed_wires=, fixed_vias=)` **and** stamped onto the
board (`stamp_fixed=True`). The router now sees them as existing copper.

### Phase B — the router fulfils only the remainder

Freerouting routes the **non-strategic** nets (I²C SDA/SCL, status, enable,
REGN/BAT short stubs) **around** the fixed strategic copper. Its job is now small
and unambiguous — exactly what an autorouter is good at. The SW↔I²C keep-out
(already recipe-threaded) constrains the remainder.

### Phase C — grade against the ground truth

Extend grading from "is it connected + low loop area" to **"is the datasheet
copper present and correct"**:
- via-field present (count ≥ target under the IC),
- hot-loop wiring present + its enclosed area ≤ budget,
- SW top-island area ≤ budget + multi-via drop present,
- reference-plane continuity (route_grader) over the *fixed* return path,
- and the existing connectivity/DRC gate via `kicad-cli`.

This makes the strategic copper a **regression-guarded contract**, not an
emergent property of the router.

---

## 5. Suggested experiments (prioritised)

Each is a bounded, measurable step; most build on existing infra. Order = value × tractability.

**E1 — Re-establish the 4-layer datasheet stack as the target. ✅ DONE (2026-06-08).**
Fixed `bq25622_golden.json`'s pours to the datasheet's actual 4-layer stack —
**PGND on In1.Cu + B.Cu** (KiCad's name for the datasheet's "Internal Layer 2" +
"Bottom"), **SW on In2.Cu** ("Inner Layer 3"), and **dropped the SYS F.Cu flood**
(the datasheet routes SYS as wide top traces, not a plane — flooding F.Cu blocked
top routing and forced the strip hack). The golden board (inductor-with-SYS +
BTST-backside) now wires up **0 unconnected / 0 DRC errors on 4 layers** with **no
6-layer crutch and no F.Cu-strip hack**. `test_fidelity_board_wires_up` retargeted
to the genuine 4-layer spec (asserts PGND on In1.Cu+B.Cu + the route); the
inductor/loop/adjacency metrics still hold. Render:
`renders/.../bq_e1_4layer_stack_20260608.png` (the four layers map 1:1 to Fig
11-2/3/4). *Was: low risk; confirmed.*

**E2 — ⭐ Under-IC PGND via field.** Implement `generate_thermal_via_field`: a via
grid under the IC GND/thermal pad → In1/B PGND, DRC-filtered. Measure how many
land on the WQFN-HR-18, and the DC return resistance / thermal-via count vs the
single-pad baseline. *Outcome:* the datasheet's primary return path becomes
ground truth. *Risk:* tiny-pad pitch may limit count (report honestly).
*Effort: M.*

**E3 — ⭐ Hot loop as fixed ground truth (wire the D4 force path in).** Route
BQ25622 with `generate_hot_loop_wiring` injected as `(type fix)` + stamped, then
let Freerouting do only the remainder. Compare **hot-loop enclosed area** (the T2b
metric) and **route-grader reference-plane continuity** of the fixed-loop board vs
the free-routed board. *Hypothesis:* fixed loop ≤ free loop and is deterministic.
*Effort: M; infra mostly exists.*

**E4 — Multi-via plane drops.** Parameterise `generate_return_vias` with a per-cap
via *count*/pitch (datasheet "multiple vias"). Measure the mounting-loop
inductance (`mounting_loop_inductance`, `n_return_vias`) drop vs one via.
*Effort: S.*

**E5 — SW-node small-island + wide inner drop.** Emit a *small* top SW island +
multi-via to In2 + a wide fixed inner trace back to the SW-pin via field. Grade:
top SW-island area (smaller = better) + In2 spreading (`grade_pour_compliance`).
*Effort: M.*

**E6 — Ground-truth completeness grader + gate.** A grader that checks the
*emitted strategic copper* against the recipe (via-field count, hot-loop wiring
present + area, SW drop present, plane presence) and gates the build. Turns §4
Phase C into a test. *Effort: M.*

**E7 — "Router-fulfils-remainder" discipline.** After Phase A, route ONLY the
non-strategic net class; assert the strategic copper is byte-preserved through the
DSN round-trip and the remainder is 0-unconnected/DRC-clean. *Effort: S once E1-E5 land.*

**E8 — Generalise to TPS25810 / TPS61235.** Re-run E1-E6 on the other genuine
recipes to prove the ground-truth approach is recipe-driven, not BQ-specific.
*Effort: M.*

**Deferred / research:** under-IC *backside* legalization (so the BTST cap sits
under the IC, not beside it — the §3 residual); an obstacle-aware hot-loop
mini-router (the E1/E3 tail) if `(type fix)` injection proves insufficient on the
densest boards.

---

## 6. Acceptance metrics (how we know the line moved)

A board is "datasheet-routed" (not just "connected") when, **measured on the
emitted/routed file**:

- `kicad-cli pcb drc`: **0 unconnected, 0 errors** (the only connectivity oracle).
- **Strategic copper present:** under-IC via field count ≥ target; hot-loop
  `FixedWire` present; SW multi-via drop present; planes present.
- **Electrical:** hot-loop **enclosed area** ≤ budget (T2b); mounting-loop
  inductance ≤ free-route; reference-plane continuity ≥ target (route_grader);
  SW↔I²C clearance enforced.
- **Determinism:** the strategic copper is identical run-to-run (it is generated,
  not routed) and survives the DSN `(type fix)` round-trip.
- **Layer count = 4** for BQ25622 (datasheet-faithful), not 6.

When those hold, the router is genuinely only doing the remainder, and the
strategic copper is the datasheet's — the goal of this whole arc.

---

## 7. Honest carry-over from session 9

- **Measurement discipline** (cost two wrong conclusions this session): connectivity
  ⇒ `kicad-cli pcb drc` `unconnected_items`; *never* pcbnew `GetUnconnectedCount`
  (plane-blind) or `(segment ` regex (KiCad writes `(segment\n`). Count board
  objects with pcbnew `GetTracks()`, connectivity with kicad-cli.
- **What's already true:** BQ25622 wires up 0-unconnected/0-error on 4L *and* 6L;
  golden recipe places the inductor with the SYS caps (§11 pt 5, 9.17→2.50 mm);
  BTST cap emits on the back (§11 pt 6); all three compose
  (`test_fidelity_board_wires_up`). The placement + connectivity are solved — this
  plan is about making the **copper strategic**, not about making it connect.
- **Anti-Goodhart, still:** grade the *electrical* ground truth (loop area,
  via-field count, continuity), never pixel similarity to the datasheet figure.
