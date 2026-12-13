# Production integration scoping — motif-blocks → sch_gd

**Status:** SCOPING / design only (NEXT ITEM C). No product files touched, gate train NOT run.
**Branch/worktree:** `greenfield-sch-motifs` @ `~/SilkRoute-greenfield` (HEAD `ecfb856c`).
**Scope:** fold the sandbox `experiments/greenfield_sch/` winning placers (oracle strategies, banks,
relocator, divider cohesion) into the production `kicad_mcp/kicad_mcp/authoring/sch_gd/` emitter.

---

## 0. The headline finding (changes the framing)

`sch_gd` is **not a scaffold any more — it is the production schematic engine**, reachable through
`build_sch(engine="sch_gd")` / `build_project(engine="sch_gd")` → `sch_gd.glue.run_on_spec`
(`kicad_mcp/authoring/sch_writer.py:1515` `_build_sch_via_sch_gd`, `kicad_mcp/authoring/__init__.py:1014`).
The README's "parallel additive scaffold" header is stale prose; the code path is live and gated.

Crucially, **production already has the exact same architecture the sandbox grew independently**:

| Sandbox concept | Production equivalent (already shipped) |
|---|---|
| `STRATEGIES` list + `_oracle.best_strategy` (build each candidate, score on production lex, keep best) | `selection._auto_select_levers` → `registry.select_lever_combo_registry` (build each lever combo, serialize+score, monotone-pick) |
| `score_placement` = in-memory `diagnose` lex `(lethal,hard,soft,cosmetic)` + clutter | `selection._build_candidate` → `scoring._serialized_lex` / `_honest_lex_area` + `_serialized_visual` |
| `fanout_place(strategy=…)` knobs (`divider_lane`, `lane_order`, `route_vconf`, `decap_array`, …) | `glue._run_once(spec, **combo)` lever flags (`decap_anchor`, `align_decaps`, `pin_anchor`, `stat_fanout`, `comb_planner`, `pullup_column`, …) |
| `synth_decap_array` / the co-pin + named-rail BANK | `layer2_templates/comb.py` (`_comb_replace_decaps`, `_emit_comb_teeth`) |
| `synth_decap` / `synth_pull` (decoupler, pull-up) | `layer2_templates/decoupler.py` (`DecouplerPrimitive`) + `bypass_rail.py` (`BypassCapRailPrimitive`) |
| `_bank_exempt` (drop endorsed `critical_attach_far` from RANKING) | `registry.GuardPolicy` declinable dimensions (`overlay=False`, `xnet=False`, …) per `Lever` |
| netlist-aware oracle backstop (`_netlist_broken` + kicad-cli fallback) | `verification/netlist.py` `emitted_netlist_inprocess`/`compare`; floor gate `test_sch_gd_corpus_lethal_floor.py` |

So integration is **not "build a placement system in production" — it is "merge a second, per-IC
placement engine (motif-block fanout) into an existing lever/auto-select/template framework that
shares the same IR, serializer, and detector."** That sharply lowers the architecture risk and
sharply raises the byte-identity/regression risk (production already ships a tuned corpus).

The shared substrate is real and already imported by the sandbox:
`sch_gd.ir.Geometry/WireSeg/PowerSym/LabelGlyph`, `sch_gd.serialize.serialize`,
`sch_gd._util._catalog_for/_lib_id`, `sch_gd.verification.corpus_render.diagnose`,
`sch_gd.verification.netlist.emitted_netlist_inprocess`, `sch.geometry.pin_world_position/…`,
`sch_gd.occupancy.rotation_for_outward`. The sandbox is a **different placer writing into the same
Geometry IR**, then graded by the **same** `diagnose`. That is why the oracle's lex is directly
comparable to production's.

---

## 1. The "winning placers" — concrete inventory (what would move)

All in `experiments/greenfield_sch/`. Oracle-selected winners per cluster from
`NEXT_SESSION_2026-06-29.md`: toy `(0,0,18,4)`, U2 `(0,0,1,5)`, U3 `(0,0,6,7)`, U4 `(0,0,2,9)`,
U5 `(0,0,10,17)` — corpus lethal 0 / hard 0, all netlist-whole.

### 1a. The placer core — `motif_blocks.py` (~1500 lines)
- **`fanout_place(geom, parts, cat, ic_ref, items, *, strategy=None)`** (line 1211) — THE entry. Per-IC
  pin-edge fanout: group by edge, pin-half split L/R, side-fan T/B, gravity-lock, one L-wire per port.
  This is the structural placer with no production analogue (production uses IPSep-CoLa springs +
  grouping; fanout is a *deterministic per-IC appendage packer*).
- **Motif synthesizers** (the `_SYNTH` table, line 301): `synth_decap`, `synth_pull`,
  `synth_fb_divider`, `synth_indicator`, **`synth_decap_array`** (line 126, the comb/bank).
- **`_extract_decap_arrays`** (line 1101) — group ≥2 same-rail caps into a bank. Feeds the `decap_array`
  strategy and `_bank_refs`.
- **`_bond_edge_pins`** (line 98) — the single-edge-bus vs N-glyph fix (U5 dense_anchor_cluster).
- **`_clear_array_origin`** (line 1159) + `array_origin` variants `{outboard, near, far, band}` —
  where the comb sits. `band` = band-local origin (clears just the comb's pin-row obstacles).

### 1b. The leg router + relocator (the netlist-correctness machinery)
- **`_route_leg_2d`** (line 889) + `_seg_hits_box/_point/_wire`, `_route_obstacles`, `_emit_path` — the
  2-D obstacle-dodging leg router (matches the three lethal wire detectors).
- **`_relocate_vconf_legs_global`** (line 572) = the **`route_vconf="relocate"`** lever — joint
  per-edge vertical-lane assignment minimizing shorts + crossings + pierces (the big LETHAL win,
  U3 7→4, U5 6→3). Includes lane-snap-to-grid (`_snap` in candidate loop — the model↔artifact fix).
- **`route_deferred_legs`** (line 750) + `_geo_foreign_wires` (line 461) + `_leg_net_pins` (line 450) —
  geometric net-ID (coincidence union-find) for same-net exclusion (replaces unreliable `wire.net`).
- **`_relocate_raked_build`** (in `_eval_corpus.py:50`) = the **block-RELOCATOR** + `_raked_block_refs`
  (`motif_blocks.py:839`) + the `block_offsets` actuator inside `fanout_place` — lifts a single-body
  block a FOREIGN wire rakes (U3 R1 ILIM pull) clear of the corridor. Strategy key `relocate_raked`.
- **`_reorient_pierced_glyphs`** (line 704) — turn a pierced power glyph perpendicular to the offending
  wire (U5 `wire_through_own_power_body` 3→0), relocate-path only.
- **`_lane_sort_key`** / `lane_order` ∈ `{pin, reach_desc, net_priority, conflict_outer}` (line 1086) —
  within-half lane ordering; `_net_priority` (line 1072).

### 1c. The oracle / search — `_oracle.py` + `_eval_corpus.py`
- **`_oracle.score_placement`** — `(netlist_broken, production-lex, clutter)` triple, in-memory
  `diagnose`. **`_oracle.best_strategy`** — the search (ties→default = improvement-or-no-op).
  **`_netlist_broken`** — in-process union-find netlist gate (the dominant term).
- **`_eval_corpus.STRATEGIES`** (line 112) — the 20-candidate grid the oracle searches. The
  **oracle-selected winning combo corpus-wide** is the relocator stack:
  `{divider_lane:"deepest", route_vconf:"relocate", lane_order:"conflict_outer", route_legs:True,
  relocate_raked:True}` (+ `decap_array`/`array_origin` for the banked clusters U3 `outboard`, U5 `band`).
  The default (first) `{divider_lane:"deepest"}` is the byte-identical no-op baseline.
- **`_bank_exempt` / `_bank_refs`** (`_eval_corpus.py:175`) — drop the endorsed banked-cap
  `critical_attach_far` from the RANKING lex (reported honestly). The **one user-endorsed soft-trade**.
- **Backstop** (`build_cluster`, `_eval_corpus.py:206`) — verify the WINNER with the kicad-cli netlist;
  fall back to default if broken (the in-process gate's blind spot).
- **Floors:** `erc_floor.py`, `oracle_floor.py`, `clutter_floor.py` (sandbox regression gates).

### 1d. The plan/coverage glue — `auto.py` (142KB) + `build_u3_blocks.py`
- `auto.analyze(spec, parts, cat)` — the recognizer producing the per-IC plan (decap/pull/divider/
  indicator/pin_bridge/control_cap/buck/bootstrap). **This is a sandbox FORK**, large and self-contained.
- `build_u3_blocks._items` / `place_deferred` / `_place_loose_connectors` / `bind_rail_remnants` — the
  plan→fanout adapter + deferred-motif handling + remnant binding (netlist-whole coverage).
- `motifs.py` (139KB) — the legacy motif library (buck/bootstrap/connector_2pin/ic_power_glyphs);
  also a sandbox fork.

**Sandbox-only (no production equivalent, must be ported or replaced):** `fanout_place` and its
pin-half/gravity/vconf machinery, `_relocate_vconf_legs_global`, `_relocate_raked_build`,
`_reorient_pierced_glyphs`, `_route_leg_2d`, `auto.analyze` (the recognizer), `build_u3_blocks._items`
adapter. **Already shared (no port needed):** the IR, serializer, `diagnose`, the in-process netlist
gate, the geometry pin helpers.

---

## 2. Where they land in production — the integration seams

Production placement flows: `build_sch(engine="sch_gd")` → `glue.run_on_spec(spec)` →
`_auto_select_levers(spec)` → `registry.select_lever_combo_registry(spec)` builds each
`registry.LEVERS` combo via `_cached_build`/`selection._build_candidate` → `glue._run_once(spec, **combo)`
→ `placement.solve_layout` + `apply_templates` + Layer-1 routing → `Geometry` → `serialize`.

The seams, smallest to largest:

1. **A new lever flag on `_run_once`** is the natural home for each motif-block win. The `combo` dict
   threads straight through `glue._run_once(spec, **combo)` exactly like the sandbox `strategy` dict
   threads through `fanout_place(strategy=…)`. The relocator/reorient/lane-order knobs are all
   **post-placement geometry passes** — they map onto the lever model with no architectural change.
   - `route_vconf="relocate"` → a `relocate_vconf_legs` lever (a Layer-1 post-pass in
     `layer1_geometry/routing.py` or a new module, operating on `Geometry.wires`).
   - `relocate_raked` → a `relocate_raked` lever (a placement post-pass in
     `layer1_geometry/placement.py`, mirrors `_snap_signal_resistors`/`_fanout_indicator_motif`).
   - `_reorient_pierced_glyphs` → folds into the existing `power_glyph_refine.py` /
     `glyph_pierce_refine` lever (production already has a glyph-pierce refiner).
   - `lane_order` → folds into `layer2_templates/lane_arbiter.py` (production already has a lane arbiter
     lever, `pullup_column` precedent).

2. **`registry.LEVERS` + `GuardPolicy`** is the home for the selection wiring. Each new lever gets a
   `Lever(name, rank, trigger, flags, improves, guard)`. The `_bank_exempt` endorsed-soft-trade maps
   onto `GuardPolicy(...)` declinable dimensions (the comb lever already declines `overlay`+`xnet`).
   The sandbox `best_strategy` ties→default rule == production `_pick_best_lever_run` monotone guard;
   no new selector needed — just new candidates/levers.

3. **`layer2_templates/comb.py`** is where the bank work lands. Production *already has* a comb planner
   (`_comb_replace_decaps`, `_emit_comb_teeth`, `comb_planner` lever, rank 2). The sandbox's
   `synth_decap_array` + `array_origin` variants + `_bond_edge_pins` + the segmented-bus /
   tie-leg-autonet fixes are **refinements to compare against the existing comb**, not a greenfield add.
   The named-rail vs co-pin distinction and `array_origin="band"` are candidate improvements to the
   existing planner.

4. **`auto.analyze` (the recognizer)** is the deepest seam and the real fork risk. Production's
   recognizer-then-draw lives in `layer2_templates/*.detect()` (the `Primitive` protocol) +
   `layer3_judgment/grouping.py`. The sandbox `auto.analyze` is an independent per-IC recognizer.
   **`fanout_place` itself has no production seam** — production does NOT have a per-IC pin-edge
   appendage placer; it springs + groups. Folding `fanout_place` wholesale would mean a new Layer-1
   placement *mode* (e.g. a `fanout_place` alternative to `solve_layout`, selected per-block), OR
   cherry-picking only the post-placement passes (relocator/reorient/lane/bank) that operate on
   whatever `solve_layout` produced. **The latter is far lower risk** (see §4).

**Recommended seam strategy:** do NOT port `fanout_place` as a whole-cluster placer first. Port the
**post-placement, geometry-level wins** (relocator, glyph-reorient, lane-order, bank refinements) as
new `registry.LEVERS` that operate on the production-placed `Geometry` and are auto-selected by the
existing monotone picker. They are self-contained, the IR is shared, and they are exactly the
"improvement-or-no-op" shape the production selector already enforces.

---

## 3. What the gate train covers + the RED analysis

`kicad_mcp/scripts/sch_gd_gate_train.sh` runs 5 parallel suite groups (full mode), ~55 min:

| group | suites |
|---|---|
| `scorecard_floor_harness` | `test_sch_gd_scorecard.py`, `test_sch_gd_corpus_lethal_floor.py`, `test_golden_harness.py` |
| `port_labels` | `test_sch_gd_port_labels.py` |
| `lever_invariants` | `test_pin_anchor_bus_override.py`, `test_coupled_mirror.py`, `test_connection_aware_orient.py`, `test_sch_gd_lane_arbiter.py`, `test_gap_corpus_decoys.py`, `test_sch_gd_input_order.py`, `test_sch_gd_determinism.py`, `test_netlist_equivalence.py`, `test_sch_gd_foreign_wire.py` |
| `registry` (full only) | `test_sch_gd_registry.py -m "slow or not slow"` |
| `scaffold` (full only) | `test_sch_gd_scaffold.py` |

`fast` mode drops `registry` + `scaffold`.

### Why it is "permanently RED in this worktree" — CONFIRMED, env gap not regression
The gate iterates **all** corpus fixtures via `golden.list_fixtures()` (38 fixtures under
`tests/datasets/hand_authored_references/`). **Only 17 of 38 have a committed golden** in
`tests/goldens/sch_gd_emit/`. The 21 missing goldens (verified):

  adp5052, ams1117, bq25622, lm2662, lmr33630, lt3045, lt8640, lt8640s, ltm4644, max38641,
  mcu_decoupling_congestion, tlv70033, tps25810, tps546c23, tps546c25, tps56a37, tps59124,
  tps61088, tps61235, tps65263, tps7h4012

These specs were added on a *different* line (`pcb-pipeline-dev`, e.g. `9c28c16` "adp5052/tps546c23
corpus specs added") that is NOT in this worktree's base (merge-base with `main` = `49f515c7`). So:
- `test_golden_harness` / `test_sch_gd_corpus_lethal_floor` / `test_sch_gd_scorecard` FAIL on the 21
  golden-less / vendor-symbol-less fixtures (the "uncommitted spec-fixture goldens absent on main +
  missing vendor symbol libs" gap), and `_HAND_GOLD` in `test_sch_gd_scorecard.py` references targets
  that drift against this tree (the "stale `_HAND_GOLD`" gap).
- A **real regression** would be: one of the **17 fixtures WITH a committed golden** flips its
  `.canon.sch` (byte mismatch), or a `lever_invariants` / `port_labels` / `registry` / `scaffold` suite
  that does NOT depend on the missing fixtures flips RED.

### How to validate integration against a RED train
1. **Innocence proof = the 17 committed goldens stay byte-identical.** Diff the 17 `.canon.sch`
   present in `tests/goldens/sch_gd_emit/` before/after. Any motif-block lever MUST default-OFF for
   the fixtures it doesn't trigger on (exactly the sandbox's "default = first strategy, byte-identical"
   discipline), so the 17 goldens are the ratchet.
2. **Separate env-RED from real-RED by name**, not by count: capture the failing-test set on a clean
   checkout of this worktree FIRST (baseline RED set), then re-run after the change; the diff of failing
   tests is the signal. Any NEW failure outside the 21-missing-golden set is a real regression.
3. **Run the targeted suites that don't need the missing fixtures** as the inner loop:
   `lever_invariants`, `port_labels`, plus `test_netlist_equivalence` and `test_sch_gd_foreign_wire`
   (the netlist/foreign-wire correctness gates the relocator most stresses). These should be GREEN now
   and stay GREEN.
4. Do NOT re-baseline goldens off the RED train (kickoff gotcha). Goldens only get regenerated
   (`SCH_GD_UPDATE_GOLDENS=1`) for fixtures whose layout a lever *intentionally* changes, after eyeball.

---

## 4. Dependency / risk order — phased plan

Risk axis = byte-identity to the 17 committed production goldens, and ERC/netlist correctness on the
production corpus. The sandbox already proved each lever "improvement-or-no-op vs the production lex"
— but on the *solar-cluster* corpus, NOT the *hand_authored* corpus. The new risk is cross-corpus.

**Phase 0 — shared-substrate audit (no behavior change).** Confirm the sandbox and production agree on
the shared modules (they should — sandbox imports them): `diagnose`, `emitted_netlist_inprocess`,
`serialize`, the pin helpers. Byte-identity risk: ZERO. Output: a guarantee the oracle lex == gate lex.

**Phase 1 — port the netlist gate + the relocator as a default-OFF lever (smallest safe win).**
`route_vconf="relocate"` (`_relocate_vconf_legs_global` + lane-snap) is the biggest LETHAL reducer and
is a **pure post-pass on `Geometry.wires`** — it never moves a body, only re-lanes leg verticals. Wire
it as `Lever("relocate_vconf_legs", trigger=has-vconf-legs, GuardPolicy())`. Default GuardPolicy
(no declines) → it can only be picked when it strictly improves and regresses nothing. Byte-identity
risk: LOW (triggers only on clusters with vconf legs; the 17 golden fixtures are mostly single-rail /
templated and likely don't trigger — VERIFY each of the 17 stays byte-identical). Gate: `lever_invariants`
+ `test_netlist_equivalence` green; 17 goldens unchanged.

**Phase 2 — glyph-reorient + lane-order, folding into existing levers.**
`_reorient_pierced_glyphs` → extend `power_glyph_refine` / `glyph_pierce_refine` (production already
owns this concern; merge, don't add). `lane_order` → extend `lane_arbiter`. Byte-identity risk: MEDIUM
— these touch existing levers the 17 goldens DO exercise, so a careless merge re-faces a glyph in a
golden. Mitigation: gate behind the same monotone guard; eyeball any golden that moves and regenerate
deliberately.

**Phase 3 — the block-relocator (`relocate_raked`).** Moves a BODY (not just a wire), so it competes
with production's `solve_layout` + `_snap_signal_resistors` placement. Risk: MEDIUM-HIGH — body moves
can cascade. Wire as a placement post-pass lever with the `_raked_block_refs` trigger; keep it strictly
improvement-gated.

**Phase 4 — the bank (`decap_array` + `array_origin` + `_bank_exempt`).** This is a *comparison/merge*
with the existing `comb_planner`, not a new add. Decide: does the sandbox comb beat production's comb on
the hand_authored corpus? Risk: HIGH for byte-identity (production already ships comb goldens). The
endorsed `critical_attach_far` exemption needs a product-level decision (it weakens the gate scoped to
banked caps). Treat as its own project.

**Phase 5 — `fanout_place` as a whole-cluster placement mode (deferred / research).** Only if the
post-pass levers (1–4) leave residual wins on the cluster corpus that need the pin-edge fanout
structure. This is the deep fork merge (`auto.analyze` recognizer + the fanout placer vs
`solve_layout` + `grouping`). Highest risk; likely never needed if 1–4 capture the wins.

**Cross-cutting prerequisite:** the production corpus does NOT contain the solar U2/U3/U4/U5 clusters
the sandbox tuned against — it has *analogous* multi-rail bucks (tps546c23, tps59124, tps65263, adp5052,
lmr33630), but those are exactly the **21 fixtures missing goldens** in this worktree. So before any
fold-in can be validated end-to-end, this worktree (or the integration branch) needs the
pcb-pipeline-dev corpus specs + goldens merged in (or to integrate ON a base that has them). Integrating
on `main`/`pcb-pipeline-dev` where the goldens exist is the cleaner path than fighting the RED here.

---

## 5. Open questions / blockers for the user

1. **Which base branch does integration target?** This worktree (`greenfield-sch-motifs`) is RED from
   21 missing goldens. The production corpus + goldens for the analogous bucks live on
   `pcb-pipeline-dev`. Integrating there (or after merging those specs/goldens in) gives a GREEN-able
   gate to validate against. **Recommend: rebase the motif-block levers onto the branch that has the
   buck goldens.** Decide before any code moves.

2. **Port the post-passes, or port `fanout_place`?** The post-pass levers (relocator, reorient,
   lane-order) fold cleanly into the existing lever/registry framework and operate on production-placed
   geometry. `fanout_place` is a whole new placement *mode* with no production seam. Recommend
   post-passes first (Phases 1–4); defer `fanout_place` (Phase 5) unless wins demand it. Confirm.

3. **The `auto.analyze` recognizer fork.** The sandbox has a 142KB independent recognizer. Production's
   recognize-then-draw is the `Primitive.detect` protocol + `layer3_judgment/grouping`. Folding the
   motif coverage means either (a) re-expressing the sandbox motifs as production `Primitive`s, or (b)
   importing `auto.analyze` as a per-IC plan source. (a) is the architecturally-right but larger path.
   Which?

4. **The endorsed soft-trade (`critical_attach_far` bank exemption).** Shipping the comb relies on
   dropping banked-cap `critical_attach_far` from the RANKING lex (`_bank_exempt`). In production this
   means a scoped `GuardPolicy` decline that *weakens the gate for banked caps*. Is that acceptable in
   the production corpus, or should the bank only win when it's lex-clean without the exemption?

5. **Cross-corpus validation gap.** Every sandbox "improvement-or-no-op" proof is against the
   solar-cluster corpus. The production gate is the hand_authored corpus. A lever that's a no-op on
   solar clusters could still perturb a hand_authored golden. The 17-golden byte-identity check is the
   only current cross-check; is that sufficient, or should the integration add the solar clusters as
   first-class corpus fixtures (with goldens) so the sandbox wins become permanent production gates?

6. **Determinism / ordering.** `test_sch_gd_determinism` + `test_sch_gd_input_order` gate hash-seed
   stability. The relocator's exhaustive/ICM lane search and the bank extraction must be order-stable
   (the sandbox runs single-threaded; production memoises per spec-key). Confirm the search is
   deterministic before it enters `registry` (the gate will catch it, but design it in).

---

## Appendix — file map

| Sandbox file | Role | Production target |
|---|---|---|
| `motif_blocks.py` `fanout_place` | per-IC pin-edge placer | (Phase 5) new Layer-1 placement mode |
| `motif_blocks.py` `_relocate_vconf_legs_global` | vconf leg re-lane | (Phase 1) `layer1_geometry/routing.py` lever |
| `motif_blocks.py` `_reorient_pierced_glyphs` | glyph perpendicular flip | (Phase 2) `layer1_geometry/power_glyph_refine.py` |
| `motif_blocks.py` `_lane_sort_key`/`lane_order` | within-half ordering | (Phase 2) `layer2_templates/lane_arbiter.py` |
| `motif_blocks.py` `synth_decap_array`/`_extract_decap_arrays`/`array_origin`/`_bond_edge_pins` | comb/bank | (Phase 4) `layer2_templates/comb.py` |
| `motif_blocks.py` `_route_leg_2d`/`_geo_foreign_wires` | obstacle leg router + geo net-id | (Phase 1) routing helper |
| `_eval_corpus.py` `_relocate_raked_build`/`_raked_block_refs` | block relocator | (Phase 3) `layer1_geometry/placement.py` lever |
| `_eval_corpus.py` `STRATEGIES` | candidate grid | `registry.LEVERS` |
| `_eval_corpus.py` `_bank_exempt`/`_bank_refs` | endorsed soft-trade | `registry.GuardPolicy` declines |
| `_oracle.py` `best_strategy`/`score_placement` | search + scorer | `selection._auto_select_levers` / `_build_candidate` (already exist) |
| `_oracle.py` `_netlist_broken` | in-process netlist gate | already shared (`verification/netlist.py`) |
| `auto.py` `analyze` | per-IC recognizer | (Phase 5/Q3) `Primitive.detect` re-expression |
| `build_u3_blocks.py` `_items`/`place_deferred`/`bind_rail_remnants` | plan→fanout adapter | (Phase 5) glue adapter |
| `erc_floor.py`/`oracle_floor.py`/`clutter_floor.py` | sandbox regression floors | fold into corpus floor tests |
