# Phase 17 session 10 — E3 (hot loop as ground truth) + E5 (wide-net-via DRC filter)

**Status: DONE + validated.** Branch `phase17-session8-placement`. Written
2026-06-09. Companion to `design/phase17_session10_kickoff.md` (the assignment),
`design/strategic_layout_ground_truth_plan_2026-06-08.md` (the strategy §5 E1-E8),
and `design/phase17_session10_e2_e4_findings_2026-06-08.md` (the prior session's
E2/E4). E3 wires the hot loop into the default build flow as deterministic
ground-truth copper; E5 closes the session-10 residual (3 pre-existing DRC errors
on the inline wide-net-via path). E5b (SW small-island) assessed + **deferred**.

---

## 0. TL;DR

- **E5 (the concrete residual, closed).** `build_project(wide_net_vias=True)` now
  routes the inner-layer wide-net **bridge vias through the DRC filter**
  (`generate_wide_net_vias(cli=…)`), so a bridge via that would land on the IC's
  fine-pitch switch pad and short it is dropped. The pre-E5 inline emit was
  geometry-only and tripped **3 DRC errors** on the genuine BQ25622 WQFN-HR-18 SW
  pad (1 `shorting_items` GND↔SW + 2 `hole_clearance` vs pads 15/17). Now **0
  errors**; a clean part (TPS61235 RWL0009A) keeps both SW vias unchanged.
- **E3 (hot loop as `(type fix)` ground truth, wired into the default flow).** New
  `build_project(hot_loop_wiring=True)` flag stamps the datasheet's commutation
  hot loop (input cap → IC power pin) as **locked `(type fix)` ground-truth
  copper**, using the DRC-oracle **escape variant** (the raw straight trace shorts
  the dense WQFN-HR-18 → 8 DRC errors; the escape truncates each to the longest
  DRC-clean prefix). Deterministic run-to-run, DRC-clean, and it **survives the
  route** — the board still wires up 0 unconnected / 0 error with the loop pinned.
- **E5b (SW small top island).** Assessed: the SW node already pours as a bounded
  `shape="island"` (hugs its pads, not a board flood) + spreads to the In2 inner
  layer via the wide-net via array (`spreading_ratio > 1`, `beats_unconstrained`).
  The datasheet intent is substantially met; the residual ("smaller top island via
  a per-layer island margin + a top-SW-island-area grader metric") is research-grade
  and marginal. **Deferred** with the precise follow-up below.

## 1. What shipped (code)

| change | file |
|---|---|
| **E5** `_stamp_recipe_wide_net_vias` (DRC-filtered post-build stamp) | `authoring/__init__.py` |
| **E5** `build_project` routes `wide_net_vias` through the filtered stamp (was the geometry-only inline `pcb_writer._emit_wide_net_vias`); `wide_net_vias_stamped` report | `authoring/__init__.py` |
| **E3** `_stamp_recipe_hot_loop` (DRC-oracle escape variant → locked `(type fix)`) | `authoring/__init__.py` |
| **E3** `build_project(hot_loop_wiring=…)` flag + `hot_loop_wiring_stamped` report | `authoring/__init__.py` |
| tests: E5 one-call DRC-clean (BQ); E3 stamp/determinism/compose/default-off + freerouting survival capstone | `tests/test_bq25622_genuine.py` |

The inline `pcb_writer._emit_wide_net_vias` and `build_pcb(wide_via_specs=)` stay
as a lower-level capability (no direct test callers depend on them); `build_project`
just no longer routes the flag through the unfiltered path.

## 2. Honest numbers (genuine BQ25622RYKR, WQFN-HR-18, golden recipe)

```
E5  wide_net_vias=True            DRC errors 3 -> 0   (SW bridge via on pad 16 dropped; 1 clean via kept)
E5  full strategic one-call build DRC errors 3 -> 0   (wide=1 + return=14 + thermal=3 stamped, all clean)
E3  hot_loop_wiring=True          3 locked (type fix) traces on PMID(x2)/VBUS, DRC-clean, deterministic
E3  routed capstone               0 unconnected / 0 error; all 3 hot-loop traces survive on the final board
```

- **E3 escape vs straight (the reason the escape variant is load-bearing).** On the
  dense WQFN-HR-18 the raw straight cap→pin hot loop (`generate_hot_loop_wiring`)
  stamps **8 DRC errors** (PMID↔SW short + clearances + solder-mask bridges);
  `generate_hot_loop_escape_wiring` truncates each trace to its DRC-clean prefix →
  **3 traces, 0 errors**. The router completes the short pin-entry stub.

## 3. ⛔ Two measurement traps (cost real time — documented so the next session doesn't repeat)

- **`stamp_fixed=True` is a no-op AFTER `import_ses`.** The autoroute orchestrator
  stamps fixed wiring onto `pcb_out_tmp` *after* SES import, but pcbnew has by then
  re-serialized the board's net table to the **name-only form** `(net "PMID")`.
  `stamp_fixed_wiring._net_name_to_id` only parses the emitter's **numeric** form
  `(net 10 "PMID")`, so it maps nothing → every fixed wire/via gets `net_id=None` →
  **silently skipped**. The existing freerouting capstones never noticed because
  they assert only 0/0 (Freerouting routes everything from the DSN-injected copper).
  ⇒ **To land the hot loop on a routed board, stamp it onto the board BEFORE the
  route** (the `hot_loop_wiring=True` build flag): the locked copper is in the input
  `.kicad_pcb`, gets copied into `pcb_out_tmp`, and rides through the SES round-trip
  untouched. Verified: built-with-flag → 3 traces present pre- and post-refill.
  (Fixing the post-SES stamp to also accept the name-only form is a clean follow-up,
  but the build-flag path is the correct E3 mechanism and didn't need it.)
- **The routed board uses the name-only net form, and PMID/VBUS carry NO tracks.**
  `analysis.pdn._parse_pcb` / `route_grader._parse_pcb` synthesize net ids only for
  nets that have copper, so `name_to_id.get("PMID")` is `None` on the routed board —
  *not* because PMID is unrouted, but because on this ultra-compact placement the
  input caps **abut the IC power pins** (pads touch → connected by same-net overlap,
  0 length, no trace). Freerouting adds no PMID/VBUS trace of its own; the pinned
  escape prefix IS the hot-loop copper. So "the hot loop survives" must be checked by
  **endpoint-proximity of the stamped geometry**, not by a per-net track count.

## 4. E3 honest finding — determinism, not a continuity win

The kickoff hypothesis was "fixed loop ≤ free loop (enclosed area / reference-plane
continuity)." On a single stochastic route the fixed-loop board's `grade_route_compliance`
mean continuity was **0.0 vs 0.5** for the free route — i.e. pinning the short escape
prefix did **not** improve sampled reference-plane continuity (the free router already
keeps this tiny hot loop tight; the escape prefix is a partial trace near the IC). This
is an **honest negative** on the comparative hypothesis. The real E3 deliverable is:
**the hot loop is deterministic strategic ground truth** (generated, not routed →
identical run-to-run, regression-guardable) **that still routes 0/0** — the strategic
20 % is pinned; the router fulfils the remainder. The capstone asserts exactly that
(survival + clean route), not a continuity improvement.

## 5. E5b — SW small top island (deferred, with the follow-up)

Already true: SW pours as `shape="island"` on F.Cu + In2.Cu (a *local* island bounded
to the SW pads + margin, not a board-wide flood — datasheet Fig "keep top SW copper
small"), and the wide-net via array stitches F.Cu↔In2 so current spreads on the inner
layer (`test_sw_inner_layer_island_spreads`: `reachable`, `over_reference_plane`,
`spreading_ratio > 1`, `beats_unconstrained`). The remaining datasheet nuance — a
*smaller* top island with the spreading pushed onto In2 — would need:
1. a **per-layer island margin** on `PourSpec` (tight F.Cu margin, roomy In2 margin),
2. a grader metric **top SW-island area (smaller = better)** in `pour_grader`, with a
   baseline, and a guard that shrinking F.Cu doesn't break SW reachability,
3. the golden recipe setting the small F.Cu margin.

Marginal electrical value (SW already spreads to the inner layer) for new schema +
emitter + grader surface ⇒ deferred per the repo's "ship tractable sub-phases, mark
research-grade DEFERRED" discipline.

## 6. Tests + evidence

- New (offline): `test_one_call_wide_net_vias_is_drc_clean`,
  `test_one_call_full_strategic_copper_is_drc_clean` (E5);
  `test_hot_loop_wiring_stamps_clean_ground_truth`,
  `test_hot_loop_wiring_is_deterministic`,
  `test_hot_loop_wiring_default_off_byte_identical`,
  `test_hot_loop_wiring_composes_with_full_strategic_stack` (E3).
- New (freerouting): `test_hot_loop_ground_truth_survives_the_route` (E3 capstone).
- Regression: 39 (wide-net/force-path/ground-truth/sw-inner/compiler/hot-loop) +
  85 (pour/wide-trace/return-via/route-grader/TPS/keepout) + the 23 genuine-BQ
  non-freerouting tests all green. The 10 `test_authoring_hierarchical.py` failures
  are **pre-existing on clean HEAD** (a multi-sheet schematic-emission issue,
  unrelated). Default-off byte-identical preserved.
- Probe scripts (gitignored `kicad_mcp/scratch/`): `e5_repro_wide_net_20260609`,
  `e3_probe_hotloop_20260609` (straight vs escape), `e3_probe_buildflag_20260609`,
  `e3_probe_route_20260609`.

## 7. Next (kickoff §2 "Then …")

E6 (ground-truth completeness grader/gate — turn §4 Phase C into a test that checks
the *emitted* strategic copper: via-field count, hot-loop wiring present, SW drop,
planes) → E8 (generalise E1-E6 to TPS25810 / TPS61235; re-check `tps25810.json` /
`tps61235p.json` rubrics for the layer-mapping bug class first). Optional cleanups:
fix `stamp_fixed_wiring._net_name_to_id` to also accept the name-only `(net "X")`
form (so the post-SES stamp path stops being a silent no-op); E5b per-layer island
margin if the SW top-island area is ever shown to matter on a routed board.
