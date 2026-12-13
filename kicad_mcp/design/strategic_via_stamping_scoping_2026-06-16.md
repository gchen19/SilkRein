# Scoping — strategic via stamping (under-IC / center vias): which layouts need it

**Written 2026-06-16.** Framed from the BQ25622 "center-via" question: the
datasheet layout shows vias through the center of the IC footprint; how do we
realize them, and — the scoping premise — **not all layouts require it**. This
doc decides *which* do, *which stamps* each needs, and how to gate them off the
recipe's own declared structure instead of a global flag.

## 0. What "it" is

Four entangled deterministic-copper stamps, laid as `(type fix)` BEFORE the
DSN export so Freerouting routes the signals *around* them (it never generates
them itself — they are return-path / plane-stitch features, not ratlines):

> **Purpose, corrected (user, 2026-06-16):** the under-IC GND vias are **not a
> thermal feature** here — their job is to **shorten the ground/SW commutation
> loop**: give the switching loop's return current the shortest vertical path
> into the inner ground plane right under the device, collapsing the SW/PGND
> loop *area* and so its parasitic inductance (ringing/EMI). Thermal spreading is
> incidental. This matches the recipe/code wording — "the **primary return** +
> the thermal path." The fn name `generate_thermal_via_field` is legacy; read it
> as *under-IC return-via field*. The distinction drives both the gating
> (§1) and the placement (§1a).

| Stamp | Fn (`recipes/hot_loop.py`) | Job |
|---|---|---|
| **E2 thermal_via_field** | `generate_thermal_via_field` | GND via grid under the IC — shortens the SW/PGND commutation-loop return into the **inner** ground plane(s); the datasheet "center vias" (return path first, thermal incidental) |
| **E4 return_vias** | `generate_return_vias` | per-`gnd_stitch` cap, N return vias to the ground plane |
| **SW drop / wide-net** | `generate_wide_net_vias` | bridges an `inner_layer` wide net (e.g. SW→In2) to its F.Cu copper |
| **inner_links** | `generate_inner_links` | stitches `inner_link` power nets (VBUS/PMID/SYS) to inner copper |

**Today's gating:** all four are *global* `build_project(...)` params, default
`False`, all-or-nothing (`__init__.py:714–725`). The shipped one-call recipe
build stamps **none** of them. That's the gap.

## 0.5 Where the gating facts come from — the datasheet TEXT, not just the figure

**Scope refinement (user, 2026-06-16).** §1/§3 gate the stamps off *recipe
structure* (`pours`, `wide_nets`, …). But the recipe is itself a **compiled
artifact of the datasheet's layout section** — and that source has **two
modalities that must both be spliced out**: the layout **figure** (what the
copper looks like) *and* the layout **TEXT** (the numbered §11 guidelines — the
rule, the *why*, and the *conditions*). The via decisions in particular were
"devised not only in the drawing consideration, but the text as well." A figure
shows *that* SW pours on an inner layer; only the prose states it is a **rule**,
and why.

Worked from the BQ25622 datasheet (SLUSEG2D §11, p75) — both stamps are
**text-mandated**, verbatim:

- **SW → inner copper via drop:** *"the inductor's switching node terminal must
  be via'd down with multiple via's to a second internal layer with a wide trace
  that returns to the SW pin with multiple vias. See Figure 11-3. Using multiple
  vias ensures that the via's additional resistance is negligible … series
  inductance is negligible."* The **why** (negligible R/L → efficiency) lives
  only in the text.
- **Under-IC GND return field:** *"…via'd down through multiple vias to an all
  ground internal layer that **returns to IC GND pin through multiple vias under
  the IC**. See Figure 11-2."* — note "**returns**": the loop framing is the
  datasheet's own word.

Nearly every BQ25622 recipe field traces to a numbered §11 text point — its
**provenance**:

| Recipe field | BQ25622 §11 text (p75) | Figure |
|---|---|---|
| `wide_nets: SW inner_layer min_vias:2` + `pours SW In2.Cu` | "switching node … via'd … to a second internal layer with a wide trace" | 11-3 |
| `thermal_via_field` + `return_vias` + `pours PGND In1+B.Cu` | "returns to IC GND pin through multiple vias under the IC" | 11-2 |
| `BTST role:boot side:opposite` | pt 6 "Place the BTST capacitor on the opposite side … using vias" | 11-4 |
| `keepout {SW → SDA,SCL}` | pt 8 "I2C SDA and SCL lines … routed away from the SW node" | — |
| no AGND/PGND split (recipe note) | pt 7 "separate analog GND plane … not required if …" | — |

**The cautionary contrast — why text, not figure-generalization:** TPS61235
(SLVSCK4A § layout, p27) text mandates only *"The bottom layer is a large GND
plane connected by vias"* — it has **no** SW-inner-layer drop rule. Our 4-layer
`tps61235.json` `wide_nets: SW inner_layer:true` was a **figure pattern
generalized into a rule the text never states** (already self-flagged in its
`_comment` as "over-engineering beyond the datasheet"). So the SW-inner stamp is
**not** a property of "any 4-layer switcher" — it is true for BQ25622 because
*its text says so*, and false for TPS61235 because *its text doesn't*. Gate B in
§1 is the structural proxy; **the ground truth is the per-datasheet text**, and
generalizing the figure across parts is exactly how we over-built once already.

**Implication for scope:** the recipe fields that drive these stamps are
datasheet-layout-considerations that should be (a) **provenance-tagged** to their
§11 text point + figure, and (b) ideally **extracted** from the text, not just
the figure. See Slice 5/6.

## 1. Discriminators — what actually decides need

The need is a **product of two gates**, not a single axis:
`value ≈ (inner ground plane to return into) × (commutation-loop di/dt)`.

1. **Inner ground plane present** *(gate A, binary)*. The field's job is to
   return the SW/PGND loop into an **inner** ground plane by the shortest path.
   If the recipe pours GND only on `B.Cu` (a 2-layer board), there is no inner
   plane to return into — the pad reaches the one bottom plane through the
   ordinary `gnd_stitch` returns. **No inner GND plane ⇒ no field.**
2. **High-di/dt commutation loop present** *(gate B, near-binary — this is the
   corrected driver)*. A switching converter (SW node + inductor: buck / boost /
   buck-boost) has a hot loop whose return inductance scales with loop *area*;
   the under-IC vias collapse that area. A part with **no switching node** — a
   pass-switch (TPS25810), an LDO, logic — has no commutation loop, so the
   under-IC field buys little even with an inner plane; its `gnd_stitch` returns
   suffice. So gate B, not "thermal load," is what elevates a part into scope.
3. **Inner-layer wide net present** *(binary, independent)*. A `wide_net` with
   `inner_layer` or `inner_link` needs its bridging vias for **connectivity**,
   independent of A/B.
4. **Exposed pad on the package** *(drives via COUNT / value, not need)*. An
   exposed center pad → a denser via cluster is placeable. A peripheral-only
   fine-pitch package → **package-limited** to a handful in the clear interior
   band. Verified: WQFN-HR18 (BQ25622) has **no** exposed pad (largest pad
   0.2×1.0 mm, peripheral) → measured **3** vias. For loop reduction those 3 are
   worth most when placed on the return path (§1a), not merely centered.

## 1a. Placement implication of the return-path framing

Because the purpose is loop-area reduction (not even heat spreading), *where*
the vias land matters, not just how many. The ideal cluster sits on the
commutation-loop **return** — biased toward the ground pad/edge facing the input
cap + the high-side return, so the SW→inductor→…→PGND→cap loop closes vertically
with minimal enclosed area. Today `generate_thermal_via_field` lays a grid over
the IC pad-extent **centroid** (a thermal-spreading heuristic). Re-biasing it to
the hot-loop ground pad is a real (deferred) refinement — see Slice 3.

## 1b. Two intents under one pad — loop-via vs thermal-via (the LDO insight)

Adding the LDOs (corpus expansion, 2026-06-16) forced a split I'd collapsed: the
under-pad via field is **two distinct intents with different gates and different
placement**. The datasheets state them in *different words*:

- **Loop-reduction field** *(return path)* — gate A (inner ground plane) × gate B
  (commutation loop). Bias the cluster to the loop **return** (§1a). Datasheet
  word: BQ25622 "**returns** to IC GND pin through multiple vias under the IC."
- **Thermal-dissipation field** *(heat sink)* — gate **C** (exposed thermal pad /
  tab) × gate **D** (significant power dissipation). **Spread** the cluster under
  the pad, and it sinks into **any large copper plane — B.Cu is fine, an inner
  plane is NOT required.** Datasheet words: TPS61088 "high power density device …
  **thermal vias underneath the thermal pad**"; AMS1117 "the heat dissipation
  capability of the PC board and its copper traces is used as a **heat sink** …
  junction-to-tab 15 °C/W."

A part can have **neither, either, or both**:

| | thermal gate OFF | thermal gate ON (exposed pad × dissipation) |
|---|---|---|
| **loop gate OFF** | TPS25810 (switch, 2L) → returns only | **AMS1117 LDO** → thermal field, NO loop field |
| **loop gate ON** | BQ25622 (no exp pad) → loop field | **TPS61088** (exp pad switcher) → BOTH |

This is why the LDO is more than a negative control: it is the only part where the
thermal gate fires while the loop gate stays off — it **isolates** the two. And it
corrects gate A's scope: gate A guards the *loop* field (needs an inner plane for a
short vertical return); the *thermal* field has no such requirement (a 2-layer
TPS61088 still wants pad→B.Cu thermal vias). Same `generate_thermal_via_field`
mechanism (a GND/ground-pad via grid) can serve both; the split is in **when it
fires** and **how it's biased** (return-edge vs spread).

## 2. Decision matrix — the parts we have

| Part | Layers | A: inner GND | B: commut. loop | C×D: exp-pad × dissip. | **Verdict** |
|---|---|---|---|---|---|
| **BQ25622** | 4 | ✅ In1+B.Cu | ✅ buck-boost | ❌ no exp pad | loop field + SW-drop + returns + links |
| **TPS61235 (4-layer)** | 4 | ✅ In1+B.Cu | ✅ boost | ❌ no exp pad | loop field + SW-drop + returns |
| **TPS61235 2-layer** | 2 | ❌ B.Cu only | ✅ boost | ❌ no exp pad | returns only (loop gate A fails) |
| **TPS61088** (draft) | 2/4 | ❔ by stackup | ✅ boost | ✅ exp pad, hi-power | **thermal field** (+ loop field if 4L) + SW-drop |
| **AMS1117 LDO** (draft) | 2 | ❌ B.Cu only | ❌ no SW node | ✅ tab, 1.2 W | **thermal field only**, NO loop field |
| **TPS25810** | 2 | ❌ B.Cu only | ❌ pass-switch | ◑ pad, low-power | returns only |

The **loop** field needs A ∧ B; the **thermal** field needs C ∧ D. BQ25622 and
TPS61235-4L pass A∧B → loop in scope. TPS61088 passes C∧D (+A∧B at 4L). AMS1117
passes only C∧D — thermal, never loop.
TPS61235-2L is a switcher but has no inner plane to return into (A fails);
TPS25810 has neither an inner plane nor a commutation loop (A *and* B fail) — so
its exclusion is doubly justified, not just "it's 2-layer."

## 3. Proposed gating — derive per-recipe, don't flag globally

Compute each `wants_*` from data already in the bound recipe, at the same place
`compile_recipes` already sets `wants_keepout` / `wants_power_plane`:

- `wants_loop_via_field` = **gate A** (recipe pours a ground-aliased net on ≥1
  inner layer — not F.Cu/B.Cu — AND the IC sits on it) **AND gate B** (switching
  commutation loop: an `inductor`/SW companion, or a `hot_loop` naming SW/PGND).
  Bias the field to the loop return (§1a). Falls out of `pours` + companions —
  **no new metadata**.
- `wants_thermal_via_field` = **gate C** (the IC footprint has an **exposed
  thermal pad**) **AND gate D** (the part **dissipates** — a power role: switcher
  / LDO / charger, i.e. has a power `hot_loop` or a power-rail companion set).
  Spread the field under the pad; sinks into any large plane (B.Cu ok). Gate C
  needs **footprint exposed-pad detection** (new — see Slice 7); gate D is a part
  class (derivable, or a one-bit recipe `_thermal` hint as a fallback).
- The two fields can co-fire (TPS61088); `generate_thermal_via_field` serves both
  — only the *trigger* and *bias* differ.
- `wants_wide_net_vias` = any `wide_net` has `inner_layer=True`.
- `wants_inner_links`   = any `wide_net` has `inner_link=True`.
- `wants_return_vias`   = any companion has `gnd_stitch=True`.

Gate B keeps a *non-switching* part with an inner GND plane (a 4-layer LDO/logic
board) out of the field — it would get returns only, which is correct.

`build_project`, when `layout_recipes` are present, auto-enables each stamp its
recipe asks for. **Byte-identical** for any recipe that asks for nothing and for
the no-recipe path. The existing global params become explicit overrides
(`True` forces on, `False`/`None` defers to the predicate — preserve current
behaviour for callers that pass them).

## 4. Slices

**Slice 1 — auto-enable from the recipe predicate (SHIP, tractable).**
Add the four `wants_*` to the compiled-recipe report; gate the `_stamp_recipe_*`
calls on `flag or wants_*`. Verify: BQ stamps field+returns+SW-drop+links in one
call; the two 2-layer parts stamp returns only; no-recipe build byte-identical;
`solar_charger` regression green (feedback `solar_charger_regression_check`).
Re-run both @freerouting capstones for BQ + tps61235 — stamped copper as
obstacles must not regress the route floor.

**Slice 2 — explicit recipe override (SHIP-ish).**
A recipe key `strategic_vias: { loop_field: auto|on|off, thermal_field: … }` for
the case where the auto-predicate is wrong (e.g. a 4-layer board that deliberately
wants the field suppressed). Default `auto`. Small, schema-only + a branch.

**Slice 7 — exposed-pad detection for gate C (SHIP, tractable).**
The thermal field (gate C) needs to know if the IC footprint has an **exposed
thermal pad**. Detect it from the footprint: a pad markedly larger than the
peripheral pads (and/or a non-numbered/centre pad), exposed on the copper layer.
Boolean presence only — *not* the dense on-pad array geometry (that is Slice 3).
With TPS61088 + AMS1117 now drafted, the corpus finally has exposed-pad ground
truth to test the detector against (the prior 4 parts all return false, which is
the existing-behaviour regression check).

**Slice 3 — return-path-biased placement + exposed-pad count (DEFER, research).**
Two geometry refinements that follow from the loop framing:
- *Bias the cluster to the commutation-loop return* — toward the ground pad/edge
  facing the input cap + high-side return — instead of the pad-extent centroid,
  so the vias actually minimize loop *area* (§1a). The current centroid grid is
  a thermal-spreading heuristic; for loop reduction it can put barrels on the
  wrong side of the device.
- *Exposed-pad-aware count* — when the package has a real exposed center pad,
  place the dense array over it; today the count is package-DRC-limited.
**No ground truth in the corpus** (none of our 4 parts has an exposed pad; the
loop-bias optimum needs a routed reference to score against) so defer; revisit
when an exposed-pad part or `solar_charger` U3/U4 enters scope.

**Slice 4 — loop-inductance sufficiency metric (DEFER, research-grade).**
A grader for the *delivered* commutation-loop geometry — enclosed loop area /
return-via count and placement vs a single-via return — so "3 vias here is
enough" is measured, not asserted. The relevant figure of merit is loop
inductance (∝ area), not thermal R/N. Research-grade; pairs with Slice 3.

**Slice 5 — provenance-tag the existing recipe layout fields (SHIP, tractable).**
For each recipe, attach to every layout-driving field (`wide_nets`, `pours`,
`keepout`, `hot_loop`, the via-stamp triggers) the datasheet **source**: the §
text point (quoted) + figure ref it derives from (the §0.5 table, completed for
all parts). Mechanically a structured `_provenance` block per field, or a
side-table. Two payoffs: (a) it makes the gating *auditable* against the
datasheet rather than asserted; (b) it **surfaces over-reach** — running the
audit immediately flags `tps61235.json`'s SW-inner-layer as having no text
source (it would carry only a figure ref, no quote), which is the signal to
demote it. Pure metadata; no emit change; byte-identical.

**Slice 6 — extract layout considerations from the datasheet TEXT (DEFER,
research-grade).** Lift the numbered §-layout guidelines from the datasheet PDF
(text) — and cross-reference the figure — into candidate recipe fields, so a new
part's recipe is *derived* (and provenance-tagged) instead of hand-transcribed.
This is the §11-text analogue of the existing figure-driven `datasheet_ref`
extraction; the text carries rules/why/conditions the figure can't. Needs PDF
text segmentation + a considerations schema + (likely) an LLM/VLM extractor with
the prose as ground truth. Research-grade; the §0.5 provenance table is the
hand-built seed corpus it would learn to reproduce.

## 5. Out of scope / non-goals

- **Baiting Freerouting into placing the array.** Rejected: FR via placement is
  cost-driven, non-deterministic, optimizes *connectivity* — never loop area /
  return inductance — and can't drop a via on a clear-less fine-pitch pad. The
  deterministic stamp wins on count/pitch/placement control, DRC-vetting, and
  reproducibility. The only "deterministic bait" we keep is the pin-escape stub /
  island spine — pre-laid copper that gives FR a *legal attach point*, not
  coaxing its optimizer.
- **Under-IC field on a non-switcher or a 2-layer board.** No commutation loop
  (gate B) or no inner plane to return into (gate A) ⇒ the `gnd_stitch` returns
  already tie the pad down; a field buys nothing. Excluded by the predicate.

## 6. Definition of done (Slice 1)

`build_project(layout_recipes=["bq25622"])` — no extra flags — emits the BQ
board with the 3 under-IC GND vias + return + SW-drop + inner-link copper, and
`build_project(layout_recipes=["tps25810"])` emits returns only, both verified by
the per-recipe stamp-count assertions, with `solar_charger` + both @freerouting
capstones still green. The center vias stop being opt-in for the layouts that
need them, and stay absent for the layouts that don't.

## Pointers
- Stamps: `kicad_mcp/authoring/recipes/hot_loop.py` (`generate_thermal_via_field`
  :616, `generate_return_vias` :379, `generate_wide_net_vias` :553,
  `generate_inner_links`); integration `kicad_mcp/authoring/__init__.py`
  (`_stamp_recipe_*` 173–306, flag consumption 714–725).
- Predicate source: `recipes/compiler.py` (`compile_recipes`, where
  `wants_keepout`/`wants_power_plane` are already derived) + `recipes/schema.py`.
- **Companion — intent rubric:** `design/datasheet_intent_rubric_2026-06-16.md`
  (how the §0.5 guidelines become a per-datasheet *scoring* rubric that grades
  intent, not matchup to the example figure).
- **Datasheet TEXT (the §0.5 ground truth):** `tests/datasets/bq25622.pdf` p75
  (§11 numbered guidelines: SW-inner via drop, under-IC GND return, BTST
  opposite, I2C-away-from-SW, no-AGND-split), figs 11-2/11-3/11-4 p76-77;
  `tests/datasets/slvsck4a.pdf` p27 (TPS61235 — "bottom layer is a large GND
  plane connected by vias", NO SW-inner rule); `tests/datasets/tps25810.pdf`.
- Evidence renders: `renders/phase19/bq25622-centervias-2026-06-16/` (In1.Cu
  shows the 3-via center cluster), `renders/phase19/tps25810-placed-2026-06-16/`.
