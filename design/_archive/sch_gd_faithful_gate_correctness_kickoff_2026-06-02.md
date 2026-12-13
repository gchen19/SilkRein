# sch_gd faithful-gate + wire-correctness — multi-session kickoff

**Date:** 2026-06-02
**Branch:** `sch-gd-placement-wip` (worktree `~/sch-gd-review`)
**Base head:** `de927cf` (page-centering) — this kickoff builds directly on it.
**Supersedes-as-priority:** `design/sch_gd_legibility_placement_handoff_2026-06-02.md`
(its §5 cap-coordination plan is still valid — it becomes **Phase C** here, *after*
the foundation it depends on is fixed).

---

## 0. TL;DR for the next agent

The previous session optimized **within-cluster cosmetics** (`label_over_pin_text`,
`wire_over_pin_text`) and kept hitting walls it described as "the scoring infra has a
gate-vs-emit mismatch that makes incremental levers unsafe" (handoff §3/§4/§7).

A review of `renders/toy-centered-20260602/` found the *deeper* form of that same
mismatch: **the gates score `geometry.wires`, but the emitted artifact contains more
segments than that — power-symbol stubs, and post-serialize polyline splits — which the
gates never see.** Because of this blind spot, **two real correctness defects shipped in
the very renders that session was tuning**:

1. `crystal_load_caps` — connecting wires land on **no-connect-flagged pins** (U1.4, U1.7)
   → a hard **KiCad ERC error**, not a cosmetic issue.
2. `crystal_rotated` / `mcu_quad_decoupling` — **different-net** wire×power-stub crossings
   (the project memory's "same-net, harmless" label is **measured wrong**).

**The single highest-leverage move is to make the gate faithful to the emitted artifact**
(score the same segment set, with exact net identity, that KiCad renders). That one fix:
- catches both correctness defects above,
- dissolves the `destack=False`/`True` mismatch that made the prior session's Attempt B
  backfire and forced the load-bearing strict-`soft<` conservatism,
- lets the lever picker gate on cosmetic honestly, which is the *exact* reason
  `bypass_rail_all_edges` is stuck lever-only.

So: **fix the foundation (Phase A), land the correctness wins it unlocks (Phase B), then
resume the aesthetic track on a trustworthy gate (Phase C).** Phase D is the long-horizon
legibility-aware placement work.

`run_on_spec` (the path everything below touches) is the **research / gold-gap path**; it is
NOT wired into `build_project`/MCP, and `solar_charger`/`build_sch` production is unaffected.
This is "fix the foundation before building the next floor," not "production is on fire."

---

## 1. The system, in one screen

`run_on_spec(spec)` → `_run_once` (`glue.py:1194`) is a pipeline of geometry-mutating passes,
each **score-gated**:

1. **group** (`layer3_judgment/grouping.py`) — cluster + flow constraints + block packing.
2. **place** (`layer1_geometry/placement.py::solve_layout`, line 48) — force-directed
   (springs + non-overlap, `overlap_pad_mm=2.54` at line 56) + decap-anchor springs.
3. **templates** (`layer2_templates/`) — oscillator wires crystals; `bypass_rail.py` lays
   oriented *wired* cap rows but self-gates to right-edge ≥2-cap banks (bq only).
4. **wire-vs-label** (`wire_label.py::classify_net`, line 84) — **rule #2: any power/ground
   net → POWER glyph at every consumer pin** (line 120); fanout>3 → LABEL.
5. **route** (`routing.py`) — `BendMinRouter` orthogonal hops; can't-clear → label fallback.
6. **power symbols** (`_place_power_keepout` in `glue.py`) — stubs stored in
   `geometry.power_symbols[].stub`, **separate from `geometry.wires`**.
7. **refine** (all score-gated, late): label-slide, R2-3 reroute, legibility-refine (cap
   nudging), wire-hygiene cleanup block (`glue.py` ~2006–2336).

**Control signal:** the lex tuple `(lethal, hard, soft, cosmetic)` from `score_schematic`,
plus an exemption-free hygiene vector from `detect_wire_hygiene`. Each pass
**snapshot → mutate → serialize → score → revert if worse**.

### The two scoring surfaces (this is the crux)

- **Light in-memory pool** `_to_pool` (`glue.py:2839`) → `score_pool`. Builds wire obstacles
  from `geometry.wires` ONLY (line 2857). **No power stubs. No net↔pin membership check.**
- **Serialized gate** — passes serialize to a temp `.kicad_sch` and call
  `score_schematic` / `detect_wire_hygiene` (`build_pool_from_sch`). This DOES re-parse power
  stubs as wire segments — but `detect_wire_hygiene.wire_cross` is **net-blind** (counts all
  interior crossings, can't tell same vs different net), and `score_schematic`'s
  `_infer_wire_nets` is **flaky on emitted segments** (mis-labels same-net as inter-net — the
  documented reason the different-net hard-0 was reverted). Plus `legibility_refine._score`
  (`legibility_refine.py:145`) serializes with `destack_annotations=False` while the shipped
  artifact uses `True` — so the gate optimizes a different SOFT baseline than ships.

Net effect: **no surface simultaneously (a) sees the full emitted segment set AND
(b) knows the exact net of each segment.** That is the disease.

---

## 2. Verified findings (evidence + how to reproduce)

All measured on `de927cf`, files in `renders/toy-centered-20260602/`, venv at
`~/sch-gd-review/kicad_mcp/.venv`.

### F1 — `crystal_load_caps`: connecting wires land on no-connect pins (ERC error)

Spec nets: `XTAL1 = {U1.5, Y1.1, Cl1.1}`, `XTAL2 = {U1.6, Y1.2, Cl2.1}`; U1 pins 2,3,4,7 are
no-connects. Emitted geometry:
- The XTAL1 approach leg was routed at **y=109.22 (pin-4 row)**, lands on **U1.4's tip
  (154.94, 109.22)**, then a vertical jog **down the pin-tip column x=154.94** to U1.5
  (154.94, 111.76). Symmetric: XTAL2 lands on **U1.7** (NC) and jogs up to U1.6.
- The emitted file has `(no_connect (at 154.94 109.22))` and `(at 154.94 116.84)` **AND wire
  corners on those exact points** → KiCad ERC "pin connected but marked no-connect".

`detect_wire_hygiene` reports `pin_stub=0` here — it **misses it** because:
- `wire_hygiene.py:375-376` blanket-exempts any wire endpoint coincident with a pin tip
  ("own endpoint — the wire legitimately connects here"), **regardless of net membership**;
- the vertical jog rides x=154.94 = the tip x = a stub *endpoint*, and `_seg_crosses_stub`
  (line 214) requires a **strictly interior** crossing of a **non-endpoint** stub → returns 0.

### F2 — `crystal_rotated` / `mcu`: different-net crossings (memory was wrong)

`detect_wire_hygiene` on the emitted files: `crystal_rotated wire_cross=1`, `mcu wire_cross=3`,
all others 0. Flood-fill net assignment on the emitted files + junction check:
- `crystal_rotated`: **GND-stub × XTAL2-wire** at (161.29, 97.79), **no junction** → a true
  non-connecting **different-net** cross. (GND stub from U1.8; XTAL2 wire from U1.6 wrapping
  to Y1.2/Cl2.1.)
- `mcu`: **VDD×nRESET, GND×nRESET, GND×VDD** — all different-net.

Why the geometry gate misses them: the crossing partner is a **power-symbol stub**, which is
in `geometry.power_symbols[].stub`, **not** `geometry.wires`. Confirmed:
- crossing-count on in-memory `geometry.wires` = **0** for both fixtures;
- serialize center-ON vs center-OFF give **identical** counts (1/1, 3/3) → NOT a centering
  artifact; the crossings are inherent wire×stub geometry, invisible until serialization.

### Reproduction (drop-in scripts)

```bash
cd ~/sch-gd-review/kicad_mcp && source .venv/bin/activate
# F1/F2 detector sweep over the shipped artifacts:
python3 - <<'PY'
import sys; sys.path.insert(0,'kicad_mcp')
from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_hygiene import detect_wire_hygiene
import glob, os
for f in sorted(glob.glob('renders/toy-centered-20260602/*.kicad_sch')):
    r=detect_wire_hygiene(f)
    print(f"{os.path.basename(f):30s} cross={r.wire_cross} pin_stub={r.wire_over_pin_stub}")
PY
```
F1 NC-touch check: parse `(no_connect (at X Y))` from `crystal_load_caps.kicad_sch` and assert
no wire endpoint/corner equals any NC coord (U1.4=154.94,109.22; U1.7=154.94,116.84 do today).
F2 net-of-crossing: build_pool_from_sch + union-find over wire endpoints seeded by PIN_TIP→net
(from spec) → the two crossing segments land in different components. (Full scripts were used
in the review; re-create from the patterns above — they run in <5 s each, no `run_on_spec`.)

---

## 3. North Star (acceptance for the whole effort)

On the **serialized, centered, destacked** artifact (i.e. what `serialize_to_file` ships) for
all 8 toy fixtures:

1. `kicad-cli sch erc` → **0 errors** (`isolated_pin_label` warnings on interface pins are OK).
2. `detect_wire_hygiene` → `wire_cross == 0` **for different-net pairs**, `wire_over_pin_stub == 0`,
   and **no wire endpoint on a foreign/NC pin**.
3. **Faithfulness invariant:** the gate's internally-measured lex tuple equals a fresh
   `score_schematic` of the final serialized+centered+destacked file (±0). A unit test pins this.
4. No regression of lethal/HARD on any fixture; `scaffold`+`scorecard` gate green (rebaseline
   only where intended and documented).

---

## 4. Phases (each is one session-sized increment)

### Phase A — Faithful, unified, net-tagged gate  ⟵ **START HERE**

**Goal.** One scoring surface that sees the *full emitted segment set with exact nets*, used
as both the in-process gate and the hard invariant.

**Plan.**
1. **Unified net-tagged segment list.** Add a helper (e.g. `emitted_segments(geometry)` near
   `_to_pool`, `glue.py:2839`) that returns every drawn segment with its net:
   - all `geometry.wires` (already `.net`-tagged), split into single segments;
   - every `geometry.power_symbols[].stub` consecutive pair, tagged `ps.net`;
   - (later) flag stubs too.
   Feed these into the light pool (`_to_pool` line 2857 currently adds wires only) AND into a
   net-exact crossing/touch detector.
2. **Net-exact crossing detector.** Replace the net-blind `wire_cross` (`wire_hygiene.py:425`)
   *for gating purposes* with one that takes the net-tagged segments and counts **different-net
   interior crossings without a junction**. Keep the geometry-only detector for the
   exemption-free audit, but gate on the net-exact one. This removes the dependency on the
   flaky `score_schematic._infer_wire_nets` that forced the earlier revert.
3. **Net-aware endpoint check.** Add a detector: a wire endpoint/corner that coincides with a
   pin tip whose `(ref,pad)` is **not a member of that wire's net** → flag
   `wire_touches_foreign_pin` (LETHAL if the pin has a net = bridge; HARD/ERC if it's an NC
   pin). This is the F1 hole at `wire_hygiene.py:375-376`. Net membership comes from the spec
   (`circuit.nets`) which `_run_once` already has.
4. **Faithful serialization in the gate.** Make every score-gated `serialize(...)` call use the
   **same flags as `serialize_to_file`** — `destack_annotations=True`. Fix
   `legibility_refine._score` (`legibility_refine.py:155`) to either serialize with
   `destack=True` or re-score the final artifact. With the SOFT baseline now matching what
   ships, you can drop the load-bearing strict-`soft<` workaround (handoff §3 Attempt B) — but
   re-measure, don't assume.

**Files.** `glue.py` (`_to_pool` 2839, wire-hygiene block 2006-2336, `_hyg_of` 2044,
`_hyg_rose` 2086, `_lex_of` 2023, `_serialized_lex` 2633); `layer1_geometry/wire_hygiene.py`
(detector 318, endpoint exemption 375, `_seg_crosses_stub` 214, `wire_cross` 425);
`layer1_geometry/legibility_refine.py` (`_score` 145-155, gate 514); `serialize.py`
(`_translate_geometry` 67-89 shows the canonical "wires + stubs + flag_stubs" enumeration to
mirror).

**Acceptance.** North-Star #3 (faithfulness invariant test) passes. `detect_wire_hygiene`
different-net `wire_cross` now reports F2 as nonzero through the **gate** path (proving the gate
can finally see it). No behavior change yet to the *outputs* beyond what the now-faithful gate
reverts — keep this phase measurement-only where possible; if it flips any fixture, document.

**Risk.** `run_on_spec` is nondeterministic on bq/opamp across processes — compare lex, set
`PYTHONHASHSEED=0`. The faithful gate may expose pre-existing SOFT that the unfaithful gate hid;
that's the point, but it can churn baselines — rebaseline deliberately and note it.

---

### Phase B — Land the correctness fixes the faithful gate unlocks

**Goal.** F1 and F2 → 0 on all 8 fixtures, and promote them to **hard** invariants.

**Plan.**
1. **F2 hard-0 (different-net crossings).** With Phase A's net-exact detector, turn the
   previously-deferred hard-0 back on: a pass/emit that leaves a different-net crossing is
   rejected. Make `_place_power_keepout` (`glue.py`) and `restub_dirty_power` (`serialize.py`
   ~229) add **existing wires + other stubs as crossing obstacles** when choosing a stub route,
   so stubs avoid crossing foreign-net wires *at placement time* (cheaper than rerouting later).
   EXP-F `resolve_wire_crossings` then becomes the cleanup backstop, now gating on the reliable
   net-exact count instead of `_infer_wire_nets`.
2. **F1 routing fix.** In `routing.py` / the per-net hop builder (`glue.py` ~1605-1656): land the
   terminal leg on the **target pin's own row** and forbid any segment collinear with a ≥3-pin
   part's pin-tip column (x=tip / y=tip). For a net touching a single pin of an IC there must be
   **no** pin-column jog. Add a guard: never route a wire endpoint/corner onto a pin carrying a
   `no_connect` flag (free ERC pre-check) — this is also the Phase-A `wire_touches_foreign_pin`
   detector used as an emit-block.
3. **Wire up `kicad-cli sch erc`** into the corpus harness (CLAUDE.md authoring loop step 2) so
   ERC errors gate, not just `boundary_score`. F1 is an ERC error the geometric scorer can't see.

**Acceptance.** North-Star #1+#2 on all 8. `crystal_load_caps` ERC-clean; `crystal_rotated`/`mcu`
different-net `wire_cross=0`. Render + eyeball every fixture (`feedback_dont_trust_lex_tuple_alone`).

**Risk.** The F1 row-landing fix interacts with the label-fallback: forcing a clean pin-row
approach may make a hop "unroutable" and fall back to a label — verify the crystal nets still
draw as **wires** (the oscillator-template bar). The hard-0 may force some nets to labels;
acceptable only if it doesn't regress the gold-gap — measure.

---

### Phase C — Unblock & resume the aesthetic track (the prior handoff's §5)

**Goal.** The within-cluster de-crowding work, now on a trustworthy gate. This is the previous
handoff §5 "multi-consumer cap coordination," plus promoting levers off "lever-only."

**Plan.**
1. **Local-power-hop → wire** (`wire_label.py` rule #2, line 120). A power/ground net keeps
   POWER for the *global rail*, but the immediate **cap→consumer-pin hop** (local, short,
   in-cluster) draws as a WIRE with a single feeder glyph. This is what makes dual_ldo's C3 wire
   to U1.1 and what the four_sided/mcu decaps need to be wired at all.
2. **Multi-consumer cap coordination** (handoff §5, verbatim-valid): in `bypass_rail.py`
   `_edge_clusters`, when `all_edges` is set, pull in the consumer's adjacent un-owned 2-pin
   bypass caps whose rail is multi-consumer (C3 on VDD_3V3@U1, C4@U2) as synthetic single-cap
   bank entries laid in their own stacked rows — **without** adding their net to `handled_nets`
   (leave VDD_3V3 U1→U2 to the generic router). `bypass_bank.py:91` is why they're skipped today
   (rail needs exactly one consumer).
3. **Promote `bypass_rail_all_edges`** from lever-only into `_AUTO_LEVER_CANDIDATES`
   (`glue.py:2606`) once the faithful gate lets `_pick_best_lever_run` (line 2660) gate on
   cosmetic honestly (the opamp COSMETIC 2→6 regression that forced lever-only is now visible to
   the picker).
4. **Connection-aware cap orientation** (four_sided/mcu): rotate/flip each decap so its supply
   pin faces the IC pin it bypasses, then draw the short wire (depends on C.1). Generalize the
   `bypass_rail` emit beyond x-mirror to TOP/BOTTOM edges (currently x-mirror only).

**Acceptance.** dual_ldo gold horizontal rows + C3/C4 wired; four_sided/mcu decaps oriented &
wired; LETHAL gone; cosmetic doesn't regress (now gated). Render + eyeball.

**Risk.** §5's own risk: the generic router may still graze the repositioned C3/C4 — measure.
The selector can't cascade lethal/HARD (it gates them) but CAN trade cosmetic — validate cosmetic.

---

### Phase D — Legibility-aware placement idioms (long-horizon, stretch)

**Goal.** Canonical analog-block arrangements the force solver can't synthesize (opamp_inverter:
Rf horizontal above the inverting input, Rin inline with the (−) pin, rail decouplers placed).

**Plan.** A small library of recognized sub-circuit motif templates (mirroring the existing
oscillator template) that emit *placement + orientation*, not just wiring. Recognize by topology
(e.g. R from OUT→(−) + R from input→(−) = inverting amp). This is the "legibility-aware
placement" frontier flagged across the memory; gate it the same emit-and-score way (predicting
positions died at Spearman 0.059 — do NOT build a position predictor).

**Acceptance.** opamp_inverter approaches its gold layout; no regression elsewhere.
**Risk.** Largest scope; keep each idiom its own opt-in lever first, promote only when gated.

---

## 5. How to measure / verify (harness)

- **Fast correctness sweep (no `run_on_spec`):** `detect_wire_hygiene` over
  `renders/toy-centered-20260602/*.kicad_sch` (script in §2). Add the F1 NC-touch and F2
  net-of-crossing checks as the regression oracle for Phases A/B.
- **ERC:** add `kicad-cli sch erc <file>` to the corpus loop; assert 0 errors (Phase B.3).
- **Per-fixture lex + crowding kinds:** `_run_once(spec, **lever)` → `serialize_to_file` →
  `score_schematic`, count `v.kind.value` over `sc.soft`/`sc.lethal`/`sc.hard`. Key kinds:
  `label_over_pin_text`, `wire_over_pin_text`, `wire_through_foreign_pin`.
- **Selector pick:** `_select_lever_combo(spec)` (`glue.py:2728`); `_AUTO_LEVER_MAX_PARTS=30`.
- **Faithfulness invariant test (Phase A deliverable):** assert gate-lex == re-score of the final
  serialized+centered+destacked file, for all 8.
- **Render + eyeball ALWAYS** (`feedback_dont_trust_lex_tuple_alone`); date-stamp the folder
  under `renders/` (e.g. `renders/faithful-gate-20260603/`).
- **Gate before commit:** `pytest tests/test_sch_gd_scaffold.py tests/test_sch_gd_scorecard.py`
  (~29 min, 236 green now) — run backgrounded, from `~/sch-gd-review/kicad_mcp` with
  `PYTHONPATH=~/sch-gd-review/kicad_mcp`.

---

## 6. Operational notes / gotchas

- Worktree `~/sch-gd-review`, branch `sch-gd-placement-wip`; use its `.venv`.
- `run_on_spec` builds are slow (~20-40 s each); the full gate ~29 min — background it.
- `run_on_spec` is nondeterministic on bq/opamp across processes — compare **lex, not byte
  hashes**; pin `PYTHONHASHSEED=0`.
- The light pool `_to_pool` (`glue.py:2857`) and `detect_wire_hygiene` BOTH omit power stubs
  today — Phase A must fix both surfaces, not one.
- `Box2.merge` mutates in place / returns None; `Pad` has no parent pointer (project gotchas).
- Don't relax the `legibility_refine` strict `soft<` gate before making `_score()` faithful
  (handoff §7) — Phase A.4 is exactly that prerequisite.
- The `run_on_spec` path is NOT production (`build_sch`/solar_charger is). Don't conflate; the
  cluster-path rake fix (`7f9b7ae`) is a separate lineage.

## 7. Related memory / docs

- Review findings: `project_sch_gd_review_findings_20260602.md` (the F1/F2 evidence + correction).
- Prior handoff (becomes Phase C): `design/sch_gd_legibility_placement_handoff_2026-06-02.md`.
- De-crowd NO-GOs (Attempts A/B): `project_sch_gd_decrowd_nogo_20260602.md`.
- Blind-gate root cause (earlier instance): `project_sch_gd_blind_gate_rootcause_20260530.md`.
- Wire invariants lineage (the deferred hard-0): `project_sch_gd_lethal_wire_invariants_20260601.md`.
- Page-centering: `project_sch_gd_page_centering_20260602.md`.
- Don't build a position predictor: `project_sch_gd_R1_nogo_20260530.md` (Spearman 0.059).
