# Phase 17 scope — datasheet-driven layout recipes

**Companion to** `design/phase17_datasheet_layout_kickoff.md` (the vision). This
doc is the *grounded scope*: every Phase-16 primitive the recipe compiler fans
out to has been checked against the code (file:line below), the BQ25622 example
has been built into reviewable boards, and each slice carries a concrete
oracle + a per-copper-layer review PDF.

Worktree: `~/SilkRoute-phase17` (branch `phase17-datasheet-layout-kickoff`,
off `main` after PR SR-30/SR-31). Review artifacts:
`renders/phase17/scope-review-20260605/` (regenerate with `build_review_pdfs.py`).

---

## 1. Goal, in one line

Compile a power-IC datasheet's "Layout Guidelines" section into placement +
design-rule + routing constraints, at two strengths — **Guide** (soft: emit
anchors/pours/widths/keep-outs; router still solves freely) and **Force** (hard:
pre-route the hot loop as `(type fix)` DSN wiring; router solves only the rest).

**Acceptance bar is anti-Goodhart:** a recipe must *beat its own unconstrained
autoroute* on graded electrical metrics (loop inductance ↓, ref-plane continuity
↑, SW↔I2C clearance ↑) — not merely resemble the datasheet figure. The oracle is
the live route + the B1/C5 graders, never visual resemblance (the sch_gd
"gold≈ours ⇒ no gradient" and Phase-15 RUDY lessons).

---

## 2. Reality check — the kickoff's "~70% already expressible" claim holds

Each primitive the compiler depends on, verified in the phase17 tree:

| Need | Exists today | Location (file:line) |
|---|---|---|
| Net-role classification (binder enabler) | `circuit_to_netgraph` + `annotate` → `NetTags.kind/signal_class/voltage` from net **names**; `graph.net_of/nodes_on/pins_of`; `identify_regulators` finds ICs by value regex | `analysis/annotate.py:551`, `authoring/circuit_to_netgraph.py:35`, `analysis/graph.py:49`, `analysis/power_tree.py:63` |
| Pad world-position w/ rotation (D2 core) | `pad_world_positions(part, at=, rot_deg=)` + `_rotate2` | `authoring/pcb/footprint_geom.py:108,27` |
| Placement anchors (abs/edge/region/lock) + violation scorer | `Constraint`, `_resolve_constraints`, `_legalize(fixed=…)`, `constraint_violations` tier | `constraints.py:49`, `authoring/pcb/board_placer.py:636,464`, `authoring/pcb/board_score.py:79` |
| Ampacity width / crosstalk / keep-out / skew → `.kicad_dru` | `trace_min_width_mm`, `derive_crosstalk_rules`, `_emit_routing_dru` | `analysis/pdn.py:1921`, `analysis/layout_rules.py:672`, `authoring/__init__.py:97` |
| DSN SI injection (live-verified PR SR-31) | `augment_dsn_text` + reusable `_inject_into_scope`; threaded via `autoroute(si_crosstalk_rules=, si_keepout_areas=)` | `autorouter/dsn_si.py:322,295`, `autorouter/orchestrator.py:18` |
| Single zone on arbitrary net/layer | `_emit_zone(net_id, net_name, layer, …)` already generic | `authoring/pcb_writer.py:1546` |
| Graders (B1, C5) | `mounting_loop_inductance` + `analyze_ac_pdn(cap_geometry=)`; `analyze_reference_plane_continuity` | `analysis/ac_pdn.py:139,449`, `analysis/pdn.py:678` |

**The three real gaps are confirmed gaps:** no relative `{to_pin}` anchor kind;
KiCad's exporter emits the DSN `(wiring …)` scope **empty** (D4); pour generation
is hardcoded to a GND plane + one optional power plane (D5).

### What the example board already proves (review these first)

Built from the in-tree `bq25622_charger` fixture as a 4-layer JLCPCB board
(`renders/phase17/scope-review-20260605/`):

- **`baseline-layers.pdf`** — `build_pcb(place_board=True)`. F.Cu shows the
  QFN-20 (U1) + decaps placed by the *generic* placer (caps scattered, not
  pinned to pins). Inner layers empty. This is the **D1 binder substrate** and
  the **D2 "before."**
- **`guide-layers.pdf`** — `+ generate_pours, pour_power_planes,
  switcher_keepouts`. In1.Cu = solid **GND return plane**, In2.Cu = **+3V3 power
  plane** — the datasheet's "GND inner plane" partial, emitted today. This is the
  **D3 guide path** (place + pours + keep-out) at ~70%.
- **`stitched-layers.pdf`** — `+ generate_stitching`. Inner planes now carry the
  **GND stitch-via grid** (visible as the dotted array punching the plane) — the
  `gnd_stitch` companion / B′.3 return vias.

> ⚠ Fixture limitation, useful to know now: the simplified `bq25622_charger`
> fixture has **no SW / inductor / BTST net** (nets: VBUS, PMID, SYS, REGN, GND,
> +3V3, SCL, SDA, STAT_DRV). It exercises the **decouple companions** but not the
> SW hot-loop / BTST-backside part of the recipe. `solar_charger`'s U3/U4
> (`BQ25622RYKR`) carry the full netlist — bind D1/D4 against U3 for SW/BTST.

---

## 3. Slices — scope, risk, oracle, review artifact

Each slice is opt-in / default-off byte-identical, reuses `constraints.json` +
the `placer_config` seam, and adds no new constraint format. "Review PDF" names
the per-copper-layer artifact that lets you eyeball the slice.

### D1 — recipe schema + binder · ✅ **DONE** · *low risk · no oracle*
**What:** the recipe JSON (per part type, keyed to pin functions) +
`bind_recipe(circuit, recipe) → list[BoundRecipe]` reusing `circuit_to_netgraph`
/ `annotate` / `net_of` / `nodes_on`. Pure deterministic graph matching.
**Landed:** `authoring/recipes/` — `schema.py` (LayoutRecipe + PartMatch /
Companion / WideNet / Keepout / PourSpec + `load_recipe`/`library_recipe`),
`binder.py` (`BoundRecipe` / `BoundCompanion` / `Unresolved` + `bind_recipe`),
`library/bq25622.json` (transcribed from §11). Test `test_layout_recipe_binder.py`
(15 cases). Nothing else touched ⇒ tree still byte-identical for non-recipe paths.
**Decision the kickoff glossed — resolved here as *dual resolution*:** role→net is
resolved by **pin_map (authoritative)** *and* **net-name (fallback)**; a role in
`{GND,PGND,AGND,…}` falls back to the IC's ground net. When pin_map and net-name
both resolve and **disagree**, the binder keeps pin_map and emits a `warning`
(that conflict is exactly a mis-transcribed pin number — the kickoff's cautionary
tale). Roles that resolve by neither land in `unresolved` with a reason, so
binding **degrades gracefully** instead of raising. This works on the fixture
*and* on a board that names nets arbitrarily (pin_map) *and* on one that follows
the naming convention but renumbers pins (net-name).
**Oracle (met):** binds the `bq25622_charger` fixture → U1; VBUS→{C1,C2},
PMID→C3, SYS→C4, REGN→C5, each carrying its IC anchor pin (D2 input);
hot-loop PGND→GND via ground-alias; SW/BAT/BTST report unresolved (the fixture
omits them) with no exception and no false warnings. `solar_charger` U3 (full
netlist: L1/CBTST/SW) is the follow-up bind once D2 needs it.
**Review artifact:** D1 changes no copper, so the faithful artifact is the
**binding report**, not a layer plot — `renders/phase17/d1-binding-20260605/`
(`binding-report.pdf` table + `binding.json`, regenerate with `dump_binding.py`).
`baseline-layers.pdf` remains the board substrate the binding annotates.

### D2 — relative placement anchor · ✅ **DONE** · *medium risk · the biggest gap, now closed*
**What:** new `Constraint` fields `relative_to` / `relative_pin` /
`relative_offset_mm` / `max_dist_mm` / `side` + `load_constraints` parsing
(`constraints.py`). A post-cascade pass `_apply_relative_anchors`
(`board_placer.py`) places each companion *after* the anchor IC has a position:
auto mode puts it just beyond the **IC courtyard** along the pad radial (clears
the body, near pad ~gap from the pin); explicit-offset mode lands it in the IC's
**rotated frame** (the SOIC 90/270 pad-rotation lesson — verified by test at
0/90/270°). The scorer (`board_score.py`) gained a `relative_anchors` param that
measures the companion's **nearest-pad → IC-pin** distance and flags a
`relative_anchor_violation` (constraint tier) past `max_dist_mm`; threaded
through `_refine`/`_refine_once` so refine respects it.
**Crux decision — resolved:** a *hard* anchor **freezes the companion–IC pair
together** (both into the legalizer `fixed` set + grid-snap-exempt), so the tight
pose survives the channel-aware legalizer (which would otherwise push them apart
to a routing-channel gap) — neighbours are shoved off the pair instead. *Soft*
(`lock:false`) seeds tight and lets the legalizer resolve (overlap-free, a bit
looser). Default-off byte-identical: no relative entries ⇒ placement identical to
the unconstrained placer (test-asserted).
**Oracle (met):** single hard anchor pulls C1 from **7.7 mm → 1.8 mm** of U1.18,
**0 courtyard overlaps, 0 constraint violations**; all four decaps 7–12 mm →
1.8–2.6 mm. `test_relative_anchor.py` (9 cases): pull-to-pin, the violation when
the budget is unsatisfiable, soft-mode overlap-free, rotated-frame offset at
0/90/270°, `side:"opposite"` deferred (skipped), and byte-identical default-off.
**Known follow-ups (documented, not blocking):** (1) the cap isn't *oriented*
toward the pin, so the floor is ~1.2–1.6 mm not <1 mm — the connection-aware
orientation lever (rotate so a pad faces the pin) tightens it further; (2) several
hard anchors on *adjacent* pins can collide (packing) — soft mode or orientation
avoids it.
**Review PDF:** `renders/phase17/d2-relative-anchor-20260605/` —
`d2-compare.pdf` (baseline vs anchored F.Cu, captioned with measured distances)
+ `anchored-layers.pdf` (per copper layer); regenerate with `build_d2_review.py`.
The render shows the four decaps migrate from a scattered left-column to hugging
U1 on all four sides.

### D3 — recipe→constraints compiler + `build_project(layout_recipes=)` · ✅ **DONE** · *the guide path, end to end*
**What:** `compile_recipes(circuit, recipes, hard_anchors=) → CompiledRecipes`
(`authoring/recipes/compiler.py`) binds each recipe (D1) and fans it out:
companions → **relative placement anchors** (D2 `Constraint`s); keepout / pours /
`gnd_stitch` → **emitter flags** (`wants_keepout` / `wants_pours` /
`wants_power_plane` / `wants_stitch`). `build_pcb` gained an `extra_constraints`
merge (sidecar `.constraints.json` wins on conflict); `build_project` gained
`layout_recipes=` + `layout_recipes_hard=` that compiles, merges the anchors into
placement, and OR-s the flags onto the existing `switcher_keepouts` /
`crosstalk_rules` / `generate_pours` / `pour_power_planes` / `generate_stitching`
args. Recipe sources: `LayoutRecipe` / dict / bundled name (`"bq25622"`) / path.
**Anchors are SOFT by default** (overlap-free; hard collides on adjacent pins —
the D2 caveat); `layout_recipes_hard=True` for the tight single-pin pin-down.
**Decision:** `wide_nets` (SW ampacity widening) is **deferred** (needs a per-net
width override the current-driven path doesn't expose) — surfaced as a `warning`,
not silently dropped. The full per-net/per-layer pour stack is **D5**; D3 maps
`pours` onto the shipped GND-return + power-plane emitter.
**Oracle (met):** `build_project(layout_recipes=["bq25622"])` on the fixture →
C1–C5 anchored to U1 pins (C1 7.7→3.2, C4 6.9→1.7, C5 12.5→2.6 mm; C3 the loose
0603 case), pours + stitch enabled, **DRC error-clean** (`kicad-cli pcb drc`: 0
error violations; unconnected-net + dangling-stitch-via warnings are expected
pre-route). Default-off byte-identical (no `layout_recipes` ⇒ identical PCB
bytes). `test_layout_recipe_compiler.py` (9 cases): anchors+flags, source
resolution, switcher keepout→`.kicad_dru`, wide-net deferral warning, byte-identical,
recipe-changes-board, and the DRC integration check.
**Review PDF:** `renders/phase17/d3-guide-path-20260605/d3-guide-layers.pdf`
(per copper layer — F.Cu decaps hugging U1 + GND/power pours + stitch vias) +
`d3-fab-layers.pdf`; regenerate with `build_d3_review.py`. One flag → the whole
guide board.
**MCP surface:** the `build_project` tool (`server.py`) forwards `layout_recipes`
+ `layout_recipes_hard` to the Python API, so the guide path is reachable from
the JSON tool surface too.

### D4 — pre-routed `(type fix)` hot-loop wiring ⭐ · ◑ **INFRA DONE + ENABLER VERIFIED · geometry is the open hard part**
**Built (the "easy half", the scope doc was right):**
- **DSN injection** — `dsn_si.FixedWire` / `FixedVia` + `_wiring_blocks()` inject
  `(wire (path …) (type fix))` / `(via … (type fix))` into the (previously empty)
  `(wiring …)` scope; threaded through `dsn.augment_dsn_file` and
  `orchestrator.autoroute(fixed_wires=, fixed_vias=)`. Same mm→unit + y-negation
  as the live-verified keep-out injection. Default-off byte-identical.
- **Hot-loop geometry generator** — `recipes.generate_hot_loop_wiring(bound,
  circuit, pcb)` reads pad coords from the *emitted* board (`analysis.pdn._parse_pads`,
  coordinate-consistent with the DSN) and lays one fixed trace per companion on a
  hot-loop net (cap pad → IC pin) + a return via per `gnd_stitch` companion;
  deduped.
- **Board stamper** — `autorouter.fixed_wiring.stamp_fixed_wiring` lands the fixed
  geometry on the board as **locked** tracks/vias (`autoroute(stamp_fixed=True)`).
**Enabler VERIFIED live** (`test_hot_loop_fixed_wiring.py`, `freerouting` marker,
Java 25): the augmented route succeeds and Freerouting **honours the `(type fix)`
copper** — the pinned net is not re-routed (plain N wires → 0). **Key finding:**
Freerouting's SES echoes only the wires it *adds*, not the fixed input wiring — so
the stamper (not the SES) is what lands the loop on the final board.
**The open hard part — DRC-clean geometry:** the V1 straight pad-to-pad traces
**short on dense parts** (e.g. the loose-anchored PMID trace crosses foreign
copper → 4 `shorting_items`). Making the hot loop DRC-legal is the *mini-router*
the scope doc flagged as possibly research-grade — that, plus the B1-improvement
oracle and `fix` vs `shove_fixed`, is the remaining D4 work.
**Tests:** 8 offline (injection structure, geometry generation + endpoint match,
stamper, default-off) + 1 live `freerouting`. **Review PDF:** deferred until the
geometry is DRC-clean — do not fake it.

### D5 — per-net / per-layer pour spec · ✅ **DONE** · *low-med risk*
**Built:** new `_emit_pour_specs` (`pcb_writer.py`) + `build_pcb(pour_specs=[{net,
layers, style}])` — emits an explicit per-net/per-layer zone list (reusing the
net/layer-generic `_emit_zone`), validating each against the board's actual
copper stack: an unknown net or a layer not on the board (e.g. `In3.Cu` on a
4-layer board) is **skipped + reported** in the result's `pour_skipped` (so a
6-layer recipe degrades cleanly on a 4-layer board). `pour_specs` takes
precedence over the generic `generate_pours`/`pour_power_planes` strategy; absent
⇒ byte-identical. `style` is `"thermal"` (default) / `"solid"`.
**Wired into the recipe path:** `compile_recipes` resolves `bound.pours`
(net_role → net + layers, deduped by net+layer) into `CompiledRecipes.pour_specs`;
`build_project` passes them to `build_pcb` (superseding the D3 flag mapping). So
`build_project(layout_recipes=["bq25622"])` now realises the **datasheet plane
stack** — PGND on In2 + B.Cu, SYS on F.Cu — not "GND on In1 + power on In2". SW
(In3, and no SW net on the fixture) is dropped cleanly.
**Oracle (met):** zones land on exactly the requested net+layer; skip+report for
absent net/layer; DRC error-clean; default-off byte-identical.
`test_pour_specs.py` (7 cases): per-net/per-layer emit, skip unknown-net +
missing-layer, solid/thermal, precedence over `generate_pours`, default-off
byte-identical, recipe→pour_specs resolution, and the datasheet stack end-to-end.
**Review PDF:** `renders/phase17/d5-pour-stack-20260606/d5-pour-stack-layers.pdf`
(per copper layer — F.Cu SYS pour + anchored decaps, In2 + B.Cu PGND plane +
stitch grid) + `d5-fab-layers.pdf`; regenerate with `build_d5_review.py`.
**Deferred:** keep-out-aware pour outlines + openEMS cavity-resonance grading
(openEMS not installed) — the pours are full-rectangle insets for now.

### D6 — reproduction grader + anti-Goodhart gate · ✅ **DONE** · *the acceptance bar*
**Built:** `recipes/grader.py` — `grade_recipe_compliance(pcb, bound, circuit) →
RecipeGrade` measures, on the *placed* board (no routing, deterministic, inner-loop
cheap): per companion the achieved pin→cap distance + its closed-form **hot-loop
mounting inductance** (B1 `mounting_loop_inductance`, the dominant placement term)
+ the `max_dist_mm` budget check; and pour presence per (net, layer). `compare_grades(recipe,
baseline) → GradeComparison` is the **anti-Goodhart gate**: `beats_baseline` is true
only when the recipe board has a *strictly lower hot-loop inductance* and no fewer
pours — resemblance is never the test. Exposed on the MCP surface as
`grade_layout_recipe(pcb, spec, recipe, baseline_pcb_path=)`.
**Oracle (met) — the whole-phase acceptance test:** the BQ25622 recipe board
**beats its own unconstrained build**: hot-loop mounting inductance **19.97 nH vs
22.92 nH (−12.9 %)**, pours 3/3 vs 0/3, `beats_baseline=True`. `test_recipe_grader.py`
(5 cases) incl. the gate. ⚠ Honest residual: companion `within_budget` is 0/N —
the datasheet's tight 1 mm budget is below what DRC-clean placement allows, yet
the *electrical* metric (loop L, the real objective) improves; the gate rewards
that, not the budget. **Follow-up E2 (connection-aware orientation, see
`phase17_followup_kickoff.md`) landed and ~tripled the win — −36.6 % loop L,
DRC-clean** — though it still doesn't reach the literal 1 mm budget (sub-courtyard
placement shorts).
**Route-level tier ✅ DONE** (Phase 17 E3, `recipes/route_grader.py`) — C5
reference-plane continuity + SW→victim clearance on a *routed* board, with
`compare_route_grades` as the route-level anti-Goodhart gate. Demonstrated on the
TPS61235 boost (real `RWL0009A` footprint): recipe beats free route on continuity
(1.0 vs 0.0) **and** SW↔CC clearance (2.01 vs 1.13 mm). Freerouting-marked
end-to-end test; the placement-level loop-L + pour grade remains the cheap
deterministic gate that runs every build. See `phase17_followup_kickoff.md` §E3.
**Review artifact:** the numeric grade report (a table / JSON), not a copper plot —
the grader *is* the gate.

### Recipe library
Start BQ25622 (worked) + TPS61235 (boost — different hot loop: VIN/SW/PGND). Each
= hand-transcribed JSON + a binder test against solar_charger. Grows
opportunistically. Unmatched ICs fall back to the generic Phase-16 path
(byte-identical).

---

## 4. Critical path & sequencing

```
D1 ─┬─> D2 ──> D3 ──┐
    │               ├─> D6 (anti-Goodhart gate)
    └─> D5 ─────────┘
              D4 (force) ─────> D6
```

1. **D1** — schema + binder; bind BQ25622 (tests only). Clean win, zero infra risk.
2. **D2** — relative anchors; the load-bearing gap (everything Guide flows through it).
3. **D3** — compiler + `build_project(layout_recipes=)`; Guide end-to-end, DRC-clean.
4. **D4** — `(type fix)` hot-loop + live verify; the Force path. ⭐ highest risk.
5. **D5** — per-net/per-layer pours (the datasheet plane stack).
6. **D6** — grader + acceptance test; promote the recipe only once it beats free route.

**Recommended first slice: D1 + a thin D2 spike** — D1 is fully testable with the
fixture in hand; pair it with a one-IC D2 proof (resolve one `relative` anchor for
CPMID, eyeball the F.Cu migration) to de-risk the rotation-frame transform before
committing to the full anchor kind.

---

## 5. Top risks / open decisions

1. **Binder needs a `pin_map`** (D1) — role→net by net-name alone is brittle; add
   pin-function→pin-number. *Decide before writing the schema.*
2. **Relative-anchor frame when the IC isn't locked** (D2) — resolve-once-soft
   (cheap default) vs re-resolve-per-sweep (strict).
3. **Hot-loop geometry generation** (D4) — the genuinely hard, possibly
   research-grade piece; `(type fix)` plumbing is the easy half.
4. **Force strength** (D4) — `fix` vs `shove_fixed`; over-pinning may strand a
   dense route. D4 measures both.
5. **Fixture coverage** — `bq25622_charger` lacks SW/BTST/inductor; D1/D4's SW
   work must bind against `solar_charger` U3, not the simplified fixture.

---

## 6. Review-artifact harness

`renders/phase17/scope-review-20260605/build_review_pdfs.py` builds the BQ25622
example in each achievable-today configuration, **refills zones**
(`_refill_zones.py`, run under KiCad's bundled python — the emitter writes zone
outlines only), renders one cropped image per copper layer, and composes a
labeled **one-page-per-copper-layer PDF** per variant.

Run:
```
PYTHONPATH=~/SilkRoute-phase17/kicad_mcp \
  ~/SilkRoute/kicad_mcp/.venv/bin/python \
  renders/phase17/scope-review-20260605/build_review_pdfs.py
```
Env notes: the worktree has no venv — use the **main** checkout's venv
(`~/SilkRoute/kicad_mcp/.venv`) with `PYTHONPATH` at the worktree.
KiCad bundled python (pcbnew + ZONE_FILLER) is the extracted AppImage at
`~/.local/opt/AppDir/bin/python3.11`. kicad-cli is 10.0.0.

As each slice lands, add its variant to `VARIANTS` so the same command
regenerates the slice's "after" PDF — the durable review loop.
```
baseline-layers.pdf   D1 substrate / D2 before     (place only)
guide-layers.pdf      D3 guide / D5 partial         (+ pours + power plane + keep-out)
stitched-layers.pdf   gnd_stitch / B'.3             (+ stitch via grid)
relative-layers.pdf   D2 after        (pending)
pours-stack-layers.pdf D5 full stack  (pending)
force-layers.pdf      D4 hot loop     (pending — needs live route)
```
