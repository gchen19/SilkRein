# Placement ↔ Routing handoff contract (proposed 2026-06-22)

**From:** the placement lane (`pcb-route-feedback` / `route_feedback.py` + the
intent placement objective). **To:** the routing lane (`wide_net_escapes` + the
via-stamp / FR-remediation thread, scope `design/pcb_pipeline_next_session_scope_
2026-06-21.md`). This is a *proposal* — the routing thread should accept / amend
the two decisions below before either side codes across the seam.

Grounded in the current `pcb-placement-cleanup` tree (all line refs verified).
Two seams need a contract: (1) the **VPULL escape handoff** (kickoff §P3) and
(2) the **hot-loop return-via lever** (new — `[[hot_loop_lever_p2_2026-06-22]]`).

---

## Shared surface (today)
All are **off-by-default `build_project` flags** — additive, low-collision; the
standing practice is *rebase before editing `build_project`, keep flags
independent*. Current map:

| flag (`build_project`) | owner | what it does |
|---|---|---|
| `route_feedback` | placement | the P0 loop: KRT `placement_bound` → move → re-probe accept gate (`route_feedback.py`) |
| `wide_net_escapes` | routing | stamps a full-width escape per recipe **`wide_nets`** role (`_stamp_recipe_wide_net_escapes`, `__init__.py:416`) |
| `return_vias` | routing/via | stamps per-cap GND return vias at each **`gnd_stitch`** companion (`_stamp_recipe_return_vias`, `:179`) |
| `hot_loop_wiring` | routing/via | DRC-oracle cap→pin hot-loop prefix (`_stamp_recipe_hot_loop`, `:344`) |
| `pin_escape_stubs`, `wide_net_vias`, `pgnd_vias`, `inner_links` | routing/via | the fine-pitch escape / inner-drop family |

KRT submodule advances **only** via the routing thread's pointer-bump. Congestion
fixture is canonical at `tests/datasets/hand_authored_references/mcu_decoupling_
congestion/`.

---

## Decision 1 — the VPULL escape handoff

**Fact.** The P0 loop closes the inductor-class residual (bq `SYS`, via the L1
move) and deliberately leaves the **fine-pitch IC-pad escape** `VPULL`
placement-bound — "a fanout/dogbone job, not placement." But:

- bq's recipe `wide_nets` = `[VBUS, PMID, SW, BAT, SYS]`. **`VPULL` is not a
  `wide_net` — it is not in the recipe at all.**
- So `wide_net_escapes` (recipe-`wide_nets`-driven) does **not** address `VPULL`
  today. `SYS` overlaps both mechanisms; `VPULL` falls through the gap.

**The question.** What drives the escape for a loop-residual net that no recipe
declares — recipe data (theirs) or the loop's KRT residual (the handoff)?

- **Option A (recommended) — declare it in the recipe.** Add `VPULL`-class
  fine-pitch escapes to recipes as an explicit `escape_nets` list (or reuse
  `wide_nets` with an `escape`-only role). Deterministic, golden-stable, testable;
  the recipe is the curated source of truth. The loop's KRT residual becomes a
  *diagnostic that suggests which nets to declare*, not a silent auto-stamp.
- **Option B — dynamic handoff.** `route_feedback` emits its `placement_bound`
  residual (already in `RouteFeedbackResult.placement_bound_after`) and the escape
  generator consumes it directly. Closes un-declared residuals automatically, but
  is board-specific, FR-unseeded-noisy, and not golden-stable.

**Proposal:** adopt **A** as the contract (recipe `escape_nets`, owned by the
routing/recipe thread), and expose the loop residual as a **named, reported list**
(placement thread already has it) that A's authoring can consume as a checklist.
Keep B on the shelf as an opt-in fallback flag if a board needs un-declared
coverage. **Interface:** `route_feedback` guarantees `placement_bound_after` is a
stable net-name list; the escape generator owns turning declared nets into copper.
Flags stay independent (`route_feedback` ⟂ `wide_net_escapes`).

---

## Decision 2 — the hot-loop return-via lever (new)

**Fact / why this lands here.** P2 showed the `loop` archetype's residual on
bq25622 (3.48 nH vs 1.95) is **not closable by placement** — the caps are
courtyard-packed, and tightening them either overlaps (DRC) or breaks routability
(`[[hot_loop_lever_p2_2026-06-22]]`). The real lever is the **return path**: for
every bq hot-loop cap the `cap→return` run is the larger term because the loop
metric models the return as lateral copper to the IC ground pin. On a 4-layer
board the physically-correct loop drops a **return via at the cap ground pad**
straight to the GND plane (`cap→via ≈ 0`).

The mechanism **already exists** and the recipes **already ask for it**:
`gnd_stitch` is set on bq's `PMID`/`VBUS` hot-loop caps; `_stamp_recipe_return_vias`
stamps them. But it is gated behind `return_vias=False`, and — critically — the
**loop metric does not credit a stamped return via** (it measures `cap-gnd-pad →
IC-gnd-pin`, `datasheet_intent.py:356`), so the metric can't see the fix even when
the via is stamped. This is also the `via_stitch=0` gap from
`[[placement_levers_p2_2026-06-22]]`.

**The ask — two halves that must compose:**

- **(a) Stamping — routing/via thread owns.** Decide whether `return_vias` (and
  `hot_loop_wiring`) should be **default-on for recipe builds that pour planes**
  (so the hot loop physically closes through the plane), gated by the FR signal-
  unconnected gate + golden review. Today it's opt-in only.
- **(b) Metric — placement thread owns.** Change the `loop` archetype so the
  return run measures `cap-gnd-pad → nearest GND **return via**` (fall back to the
  IC-gnd-pin when none is stamped). Then the metric reflects the real 4-layer loop
  and rewards (a). This is a scoring-semantics change ⇒ needs the discrimination
  gate + `derived_reference.json` re-validation (same care as the isolation-metric
  question in `[[placement_levers_p2_2026-06-22]]`).

**Compose rule:** the metric (b) only credits a via that the stamp (a) actually
places on the emitted board — so the score never claims a return path the copper
doesn't have. Sequencing: (a) lands + is FR-verified first; (b) is recalibrated
against boards that actually carry the vias.

---

## What each side commits to verify
- **Placement:** KRT `placement_bound` non-regression + hard-DRC clean +
  golden-safe (byte-identical when flags off). The Goodhart guard
  (`preview_wiring.py --route`) on any change that moves copper.
- **Routing:** the `@freerouting` gate (signal-unconnected, poured) + the full
  freerouting suite; no new DRC.
- **Joint capstone:** one board taken end-to-end — place → (escape + return-via
  stamp) → route — showing the loop residual (`VPULL`) closes and the hot loop
  drops through the plane, with no new unconnected/DRC. bq25622 is the natural
  subject (it carries both seams).

## Non-clobber
Both threads keep adding off-by-default flags to `build_project`; rebase before
editing it and keep flags independent (the practice that's held so far). No
product code changed by this proposal — it is the agreement to reach before either
side extends across the seam.
```
