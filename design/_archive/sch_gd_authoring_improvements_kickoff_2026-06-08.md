# sch_gd — schematic-authoring improvements kickoff (2026-06-08)

Continues from the A–E taste+correctness integration (`sch_gd_taste_correctness_integration_2026-06-08.md`,
branch `sch-gd-taste-correctness`, scorecard 123 + scaffold 222 green) and the gap-corpus
measurement (`sch_gd_gap_corpus_measured_2026-06-08.md`, on `phase17-session8-placement`).
(Distinct from the earlier comb kickoff `sch_gd_next_session_kickoff_2026-06-08.md`.)

These items are ranked by **leverage**, with the evidence each came from this session. Tiers 1–2
are correctness/reach; Tier 3 is the taste frontier; Tier 4 is lock-in + stretch.

## ⭐ Loop terminal state (2026-06-09)

A multi-iteration session worked every item to its safe terminal state:

- **#1 reach** — ✅ opt-in path DONE end-to-end (MCP `build_project` → `build_sch(engine="sch_gd")`
  → `run_on_spec`). Default-on is ⛔ blocked on the C1/SR-41 determinism fix (`run_on_spec` isn't
  byte-stable across regens) + edit-preservation + stock_library_root/hierarchical.
- **#2 correctness** — ✅ DONE (lethal promotion + unified faithful measure).
- **#3 bug** — ✅ DONE (no port label on internal coupled-pair nets).
- **#4 hygiene** — ✅ DONE (`_override_holds` single-sources the lazy-override guard).
- **#5 taste** — ✅ DONE (E generalizes to the 2-net diff pair: straight bus + bus-free-side decap).
- **#6 taste** — 🔶 SLICE DONE (FB-divider override clears the regulator HARD, corpus-safe), full
  multi-group **lane arbiter ⛔ BLOCKED**: empirically, composing existing levers REGRESSES
  (`pin_anchor+stat_fanout` → regulator HARD 3; the naive gate-drive fanout → mosfet HARD 3), so the
  remaining de-crowd needs a NEW coordinated-placement subsystem — a dedicated session with an
  aspirational gold (per Tier 4).
- **#7 taste** — ⛔ BLOCKED on #6's lane arbiter (the gate-drive fanout needs the same coordinated
  multi-motif relocation; detector generalizes cleanly, fanout regresses without the arbiter).

**Net:** 5 complete; #6 (slice done) + #7 are blocked on the single shared dedicated-session piece —
the multi-group lane arbiter — which is out of scope for safe single-iteration loop work (it would
ship regressions if rushed, violating the anti-Goodhart discipline). Every item is now terminal
(complete or blocked). Tier 4: decoy specificity tests ✅ DONE; the rest (golds / hierarchical
solar_charger / D global-label shapes / star-ground / VLM arbiter) are manual / externally-gated /
research. Commits `780337f` (#2) → HEAD on `sch-gd-taste-correctness`.

**Full corpus validation (whole-session, both slow gates green):** scorecard corpus **95–111
passed** (per run, incl. port_labels) AND the wire-hygiene **scaffold 222 passed (32 min)** — the
multi-lever session (#3/#4/#5/#6 + decoy locks) introduces ZERO regression across both corpus gates
(the discipline's "full gate run before declaring a multi-lever change done"). Plus the broader
authoring surface is green — **authoring emit-block + visual-short emit-block + corpus ERC 18
passed**, so the #1 build_sch/build_project `engine` wiring doesn't disturb the legacy path. Every
shipped win is also unit-test-locked (`test_build_sch_engine`, `_override_holds` truth-table,
port-label specificity, `test_e_generalizes_to_diff_pair_mirror`, `test_fb_divider_*`,
`test_gap_corpus_decoys`).

## Priority + sequencing

| # | item | class | effort | why now | status |
|---|---|---|---|---|---|
| **1** | Wire sch_gd into production `build_project`/`build_sch` | reach ⭐ | high | levers are test-path-only; users get none of it | ✅ opt-in path DONE (MCP→build_project→build_sch→run_on_spec); default-on ⛔ blocked on determinism (C1/SR-41) |
| **2** | Finish A's lethal promotion + unify the faithful "lethal" measure | correctness ⛔ | medium | scorecard misses wire-on-body; two paths disagree on lethal | ✅ DONE (`780337f`) |
| **3** | D×E port-label specificity | bug | low | labels internal pair nets (diff_pair) | ✅ DONE (this session) |
| **4** | Normalize override-gate exemptions | hygiene | low | coupled-mirror gate lacks comb's lethal-clear exemption | ✅ DONE (this session — `_override_holds` shared guard) |
| **5** | E generalization (real coupled-pair) | taste 🎨 | med-high | diff_pair mirror tangles | ✅ DONE (this session — straight bus + bus-free-side decap) |
| **6** | Composition de-crowd (multi-group IC) | taste 🎨 | high | regulator B/C don't compose | 🔶 SLICE DONE (FB-divider HARD cleared, corpus-safe); full lane arbiter ⛔ BLOCKED (levers regress when composed) |
| **7** | B generalization (functional motif) | taste 🎨 | medium | mosfet gate-drive unfanned | ⛔ BLOCKED on #6 (detector generalizes cleanly; fanout needs #6's multi-motif lane arbiter — evidence below) |

**Recommended start:** #2 (quick correctness win that de-risks everything), then a dedicated
session on #1 (until it lands, #5–7 keep improving a path users never hit). For a pure-taste
session instead, #5 is the most self-contained (seed + root-caused failure already in hand).

---

## Tier 1 — highest leverage

### 1. Wire sch_gd into the production authoring path ⭐ — 🔶 IN PROGRESS (slice 1 landed 2026-06-09)
**Slice 1 result — `build_sch(engine="sch_gd")` (this session).** Added an opt-in `engine`
parameter to `authoring/sch_writer.build_sch` (default `"legacy"` → every existing caller
byte-identical). `engine="sch_gd"` emits a single-sheet `.kicad_sch` through the judgment pipeline
(`run_on_spec` auto-selects the comb / port_labels / coupled_mirror / stat_fanout / de-crowd combo)
+ `serialize_to_file`, via the new `_build_sch_via_sch_gd` helper, returning the full `build_sch`
contract (path / part_count / net_count / sheet_uuid / bytes / lock_path / preserved_refs /
placed_refs) and refreshing the lock. Gate: new `tests/test_build_sch_engine.py` (13 green) —
every part lands once, the ERC ground-truth gate (`no_connect_connected` / `endpoint_off_grid` == 0)
holds on the emitted artifact, and the unsupported cases reject loudly. Legacy build_sch tests green.

**First-slice scope (documented on the param), deliberately narrow:**
- dict spec only (`run_on_spec` reads `_lib_symbols` from the spec; a `CircuitSpec` is rejected);
- no `stock_library_root` (the sch_gd catalog is preloaded-only) — rejected loudly;
- single-sheet only (build_project still routes multi-sheet through `build_multi_sheet_project`);
- **edit-preservation pins are NOT honoured** — the sch_gd placer re-places every part each run
  (`preserved_refs == []`); the lock is still written so positions round-trip.

**⚠ KEY BLOCKER for making this the default — determinism.** Measured this session:
`run_on_spec` is NOT byte-stable across two calls even under `PYTHONHASHSEED=0` (id-based set
ordering reroutes wires; mcu/opamp both drift). The sch_gd engine INHERITS this. A production build
path must be byte-stable across regens (the lock/edit-preservation contract assumes it), so the
**C1/SR-41 determinism work is a hard prerequisite** before `engine="sch_gd"` can be a default or
before edit-preservation can be wired. The ERC correctness gate is invariant to the routing
nondeterminism, which is why it's the lock here.

**Slice 2 result — `build_project(engine="sch_gd")` (2026-06-09).** Threaded `engine` through
`build_project`'s SINGLE-SHEET path: it emits the `.kicad_sch` via `build_sch(engine="sch_gd")`
(passing the original dict spec — the partition / sheet-planning passes are single-sheet no-ops),
leaving the `.kicad_pro` / `.kicad_pcb` sides and the post-emit lethal scans unchanged. A
hierarchical design raises `NotImplementedError` (sch_gd is single-sheet here); a `CircuitSpec`
input / unknown engine raise `ValueError`. Default `"legacy"` byte-identical. Gate: 4 new
`build_project` tests (linked .pro/.sch bundle + clean post-emit scans on opamp, the 3 rejects);
legacy build_project + build_sch tests green. Now the **main MCP authoring tool** can emit through
the sch_gd levers (opt-in).

**Render-confirmed (CLAUDE.md step 3).** `build_project(opamp, engine="sch_gd")` renders LEGIBLE,
not just ERC-clean: `V_IN`→Rin enters left, `OUT`→Rf exits right as a Scope-D *port* label, boundary
labels read outward, decaps sit at the power pins, unused pins carry no-connects, no body-crossing
wires / overlapping labels. The production sch_gd path produces good schematics (the aesthetic loop).

**Slice 3 result — MCP `build_project` tool exposes `engine` (2026-06-09).** Added `engine="legacy"`
to the `server.py` `build_project` MCP tool + forwarded it, so an agent can opt into the sch_gd
engine. (`build_sch` is internal — not a separate MCP tool — so `build_project` is the complete
agent-facing surface.) **The opt-in sch_gd schematic path is now wired end-to-end: MCP tool →
build_project → build_sch → run_on_spec.**

**Remaining for #1 (follow-on iterations):** ~~(a) thread `engine=` through `build_project`~~ ✅
(slice 2); ~~(b) expose `engine` on the MCP tool~~ ✅ (slice 3); **(c) the determinism fix (C1/SR-41)
so it can ship as a trustworthy DEFAULT + honour edit-preservation — the GATING BLOCKER for the rest
of #1**; (d) corpus scorecard/scaffold confirmation of the full path; (e) `stock_library_root` +
hierarchical (multi-sheet) support. The opt-in reach goal of #1 is MET; default-on is blocked on (c).

**Evidence (verified this session):** `authoring/__init__.py:344 build_project` emits the schematic
via `from .sch_writer import build_sch` (line 29) — the **legacy MST-pair `sch_writer`**. The only
sch_gd touchpoints in `build_project` are the *post-emit lethal scans* (`_scan_*` →
`detect_wire_hygiene`, visual-short). The placement/legibility levers (comb, `port_labels`,
`coupled_mirror`, `stat_fanout`, `cap_caption_decrowd`, pin_anchor, de-crowd) live **only** on
`run_on_spec` (`sch_gd/glue.py`). So every taste/correctness win from the decrowd line of work is
invisible to users calling the MCP authoring tool.

**Approach.** Add a path in `build_project`/`build_sch` to emit through `run_on_spec` +
`serialize_to_file` instead of `sch_writer.build_sch`, behind a flag (e.g. `engine="sch_gd"`),
with the legacy path as fallback. Preserve the Phase-4b edit-preservation lock contract and the
existing post-emit scans. **Gate:** the corpus scorecard/scaffold are already the regression net;
add a `build_project`-level test that the emitted sheet matches `run_on_spec`'s for a corpus spec.
⚠ Watch the determinism/decoupler-snap divergence between `sch_writer` and sch_gd (the C1
nearest-consumer fix was on `build_sch`, gated on `not stable_order`).

**Risk.** High blast radius — this is the linchpin, so scope it carefully: verify the emit path
(done), then migrate one tool (`build_sch`) first, corpus-gate, then `build_project`.

### 2. Finish A's lethal promotion + unify the faithful "lethal" measure ⛔ — ✅ DONE (`780337f`)
**Result (2026-06-09).** Shipped: `boundary_score.detect_wire_body_lethal` (opt-in, default off →
every legacy caller byte-identical) re-tiers `WIRE_THROUGH_BODY` (HARD→LETHAL) and
`INTER_NET_WIRE_CROSSING` (SOFT→LETHAL) without changing counts; `_serialized_lex` (the selector's
faithful measure) opts in so a body-cut / diff-net crossing is a lethal the picker minimises first
and never trades for area; `faithful_lethal_wire_counts()` single-sources the build-time emit-block
and the new scorecard ratchet (`test_wire_body_ratchet` (0,0) corpus-wide, gold (0,0)). Gates:
scorecard 95, scaffold 222, lever/override 45. Selector picks byte-unchanged.

**Evidence.** The gap corpus showed `i2c_bidir_ports` (`wire_on_body=1, wire_through_body=1`) and
`regulator` (`wob=2, wtb=2`) with **scorecard `lethal=0`** — A shipped wire-on-body/crossing as a
*separate* `wire_body_counts` measure + scaffold ratchet + default-off emit-block, **not** folded
into the production scorer (`boundary_score`) lethal tier. Worse, two paths disagree on "lethal":
`_serialized_lex` (with `detect_wire_over_pin_stub=True`) scored `diff_pair` non-mirror at
**lethal=3**, while `score_schematic(detect_overlay_short=True)` showed **lethal=0** — the gap-probe
and the selector measured different things.

**Approach.** (a) Promote `wire_through_body`/`wire_on_body`/different-net crossing into the
production `boundary_score` LETHAL tier (the `_serialized_lex` faithful measure), so the scorecard
catches them — driving the corpus floors down monotonically (A3's "flip to 0" extended to the new
kinds). (b) Reconcile the two lethal counters into one faithful function so `_serialized_lex`,
`score_schematic`, and the gap-probe agree. **Gate:** lex-monotone; the corpus stays green at its
current residuals, gold stays 0. Pure correctness, no VLM.

---

## Tier 2 — cheap real bugs

### 3. D×E port-label specificity (bug) — ✅ DONE (this session, 2026-06-09)
**Evidence.** On `diff_pair_mirror`, `port_labels` labels `INP_T`/`INN_T` — *internal*
point-to-point nets (driver→R→receiver) that E is meant to wire directly with no label.
**Original fix sketch.** `_dropped_port_nets` (glue.py) should exclude nets internal to a would-be
merged pair (reuse `_coupled_pair_for_mirror`'s merged-ref set).

**Result.** Fixed at the SOURCE (`detect_port_nets`) rather than only the gate, so emission AND the
override-gate detector agree:
- New `glue._coupled_pair_internal_nets(circuit, parts)` → the non-power nets all of whose nodes sit
  on the coupled pair's two ICs or its bridging series-R column (from `_coupled_pair_for_mirror`).
  Empty when there is no coupled pair (every other fixture → byte-identical).
- `detect_port_nets(..., internal_nets=…)` skips those nets; wired into BOTH the `_run_once`
  emission path and `_dropped_port_nets`.
- **Probe-measured (oracle):** the *naive* detector labelled all four signal nets (`INP`/`INN`/
  `INP_T`/`INN_T`) as ports on `diff_pair_mirror`; after the fix `port_labels` is a no-op there
  (zero `is_port` labels for any internal net), and the auto-selected output drops the wrong
  `INP_T`/`INN_T` port labels (4→2 emitted labels — the residual `INN`/`INP` are *base*
  wire-vs-label local labels, the #5 mirror-tangle story, NOT port labels). `signal_bus_crossing`
  is byte-identical (it already emitted no labels for its internal bus); opamp (no pair) unchanged.
- **Gate:** `test_no_port_label_on_internal_coupled_pair_net` +
  `test_coupled_pair_internal_nets_empty_without_pair` added; full `test_sch_gd_port_labels.py`
  16/16 green (14 prior + 2 new). Scoped to coupled-pair fixtures only.

### 4. Normalize the override-gate exemptions (hygiene) — ✅ DONE (this session, 2026-06-09)
**Evidence.** The comb override has a "cleared a lethal → exempt the rest" clause
(`t[3][0] < bl or (...)`); the **coupled-mirror override does not** — it requires every dimension
non-regressing. (This is *not* the fix for diff_pair — see #5 — but the inconsistency is a latent
trap.) **Fix.** Extract one shared gate helper for all lazy overrides so the acceptance logic is
single-sourced.

**Result.** Found that **five** lazy overrides (`pin_anchor`, `stat_fanout`, `cap_caption_decrowd`,
`port_labels`, `coupled_mirror`) open-coded the **identical** non-regression guard — `<=` on
lethal / HARD / overlay-short / faithful-crossing / geometry-crossing / the exemption-free
wire-on-pin/-body family — with `port_labels` additionally guarding SOFT + COSMETIC. Extracted one
`glue._override_holds(cand, chosen, circuit, *, soft=False, cosmetic=False)` and routed all five
through it (`port_labels` passes `soft=True, cosmetic=True`). **Pure, behaviour-preserving
extraction** — the predicate is byte-identical to each inline check; each override keeps its own
bespoke TRIGGER (scattered bus / dropped port / coupled pair / overlapping caption).

The **comb** override (iterative loop, improvement = strictly-fewer-visual-shorts) and the
**overlay-orient** override keep bespoke acceptance — they don't fit the simple-guard shape, and
**deliberately did NOT fold the comb's lethal-clear exemption into the others** (that would hand
`coupled_mirror` the exemption that ships the diff_pair tangle, exactly what #5/§4-evidence warns
against). So the inconsistency is now *intentional + documented* rather than an accidental drift
trap. Net: ~55 lines of duplicated predicate → one helper + a unit test (`_override_holds` truth
table). **Gate (all green):** override suites — comb / coupled_mirror / pin_anchor / between_pins
38; `_override_holds` unit 4; **scorecard corpus + port_labels 111 passed (17 min)** — the selector
picks unchanged across the corpus (byte-identity confirmed, as expected for a pure extraction).

---

## Tier 3 — taste frontier

### 5. E generalization — real coupled-pair handling 🎨 — ✅ DONE (this session, 2026-06-09)
**Result.** `diff_pair_mirror` now mirrors **cleanly and auto-selects** (combo = `align_decaps +
decap_anchor + coupled_mirror`): lethal **3 → 0**, inter-net crossing **1 → 0**, exposed internal
labels **0**, HARD 0. Two root causes, both fixed in `_apply_coupled_mirror`:
1. **Straight bus.** The R column was centred on the bus midline and spread at a fixed
   `_COUPLED_R_PITCH_MM` (7.62 mm). For a 2-net pair on 2.54 mm-apart mid-pins that put R1 *above*
   and R2 *below* both pins → forced cross. Fix: when `n_r == 2` and the spread would straddle the
   pins, place each series-R **on its own net's downstream pin-y** so the bus runs perfectly straight
   (U1.pin.y == R.y == U2.pin.y). A wider bus (signal_bus, 4 nets) keeps the monotonic spread (it is
   already crossing-free) → **byte-identical**.
2. **Decap on the bus-free side.** With U1 mirrored, its power pins (1-2) face the gap *above* the
   3-4 bus; the driver decap was dropped *below* the power band → its VCC stub crossed the bus (the
   residual crossing, the "Cdrv jams against U1"). Fix: place the upstream decap on the side of the
   power band **away from the bus** (above it when power is above the bus — diff_pair; below when
   power is below — signal_bus, unchanged), and **orient it to match** (rot 90 when above so the pad
   faces *down* toward the pins and the power glyph lands clear of the subsystem-box title; rot 270
   when below, as before). Without the orient fix the moved-up decap's VCC glyph hit the "driver"
   title (HARD 1); with it, HARD 0.

**Anti-Goodhart:** signal_bus stays byte-identical (power-below-bus → decap-below + rot 270 + 4-net
spread are all the legacy path), every non-pair fixture is untouched (E is a no-op there). The
override gate was NOT loosened (the kickoff's warning) — the mirror now passes the *existing* strict
guard because it's genuinely clean. One receiver-side net still detours (soft, not lethal) — the bus
isn't pixel-perfect gold but meets the gate (0 crossing + 0 exposed labels) and beats the 3-rake
fallback decisively. **Gate (all green):** `test_e_generalizes_to_diff_pair_mirror` +
`test_diff_pair_straight_bus_keeps_signal_bus_spread`; coupled_mirror + between_pins 27;
**scorecard corpus + port_labels 111 passed (17.7 min)** — no corpus regression (signal_bus
byte-identical, diff_pair isn't in the scorecard corpus).

**Evidence (root-caused this session).** On `diff_pair_mirror`, E's trigger fires (same side-by-side
topology as signal_bus — NOT a different mirror axis), but the mirror is rejected (crossing 0→2)
AND genuinely tangles when forced: **E3's internal-label-drop doesn't fire** for a separated-cluster
2-net pair on mid-pins (3/4), so the 4 bus labels stay exposed and the wires cross; `Cdrv` jams
against U1. The non-mirror fallback ships **3 lethal pin-stub rakes**.
**Approach.** Make E3 drop labels for a separated-cluster merged pair (the cluster boxes stay
distinct but the bus is internal → wire directly), and tighten the 2-net mid-pin placement so the
bus doesn't cross. Hand-author the `diff_pair_mirror` gold as target. **Do NOT** loosen the override
gate (that ships the tangle). **Gate:** mirror output must reach 0 crossing + 0 exposed internal
labels before it's selectable. *Med-high effort; high payoff.*

### 6. Composition de-crowd for a multi-group IC 🎨 — 🔶 PARTIAL (FB-divider slice landed 2026-06-09)
**Evidence.** `regulator_with_fb_and_indicator` (densest seed): B's trigger fires but `stat_fanout`
isn't selected; the 4-group IC de-crowds poorly (`wob=2`, cosmetic 11). The FB-divider (Rfb1/Rfb2 at
the FB pin) is a motif nothing owns. This is the lex-monotone gate under real load — the class of
bug the A–E integration caught (orient×mirror).
**Approach.** A divider-stack motif (2-R at one pin, like pin_anchor for a divider) + a lane
arbiter so input-caps / output-caps / divider / indicator claim distinct sides of U1 without
re-colliding at the shared edge. The hand-authored gold is the interaction oracle: a single-scope
fix that regresses another group here is an unsafe composition. *High effort; the "does it
generalize" question.*

**Slice 1 result — the FB-divider override (this session).** Measured: the regulator's *worst*
defect is a HARD (the `VOUT` label overlaps `Rfb1`'s `100k` value) plus `wtb=2`/`wob=2` from the
un-owned divider's wires riding neighbouring bodies. Found that the **existing `pin_anchor` lever
already fixes it** (anchors the series resistors flush at `U1.FB` → HARD **1→0**, wob **2→1**, wtb
**2→1**, lethal/crossing stay 0; only soft 9→11, which the override doesn't guard) — it was simply
never *triggered* (pin_anchor's trigger is bus-scatter-specific, and a divider is not a parallel
bus). Added `glue._has_fb_divider` (a net on exactly one ≥3-pin NON-transistor IC carrying ≥2 2-pin
series-R, ≥1 of which bleeds to a rail) + an **FB-divider override** that lazily tries `pin_anchor`
when that motif exists, gated by the shared `_override_holds`. **STRICT trigger** — fires on ONLY
`regulator` across all 15 corpus fixtures (op-amp feedback has no R-to-rail; a transistor gate-drive
is excluded), so every scorecard fixture is byte-identical. The regulator now auto-selects
`{decap_anchor, pin_anchor}`, render-confirmed (Rfb1/Rfb2 stack cleanly at the FB pin, VOUT label
clear). **Gate (all green):** `test_fb_divider_trigger_fires_only_on_regulator` (4) +
`test_fb_divider_override_clears_hard_on_regulator`; pin_anchor suite 9; **scorecard corpus 95
passed (14.7 min)** — every scorecard fixture byte-identical (the trigger fires only on regulator).

**What remains (the FULL lane arbiter — the hard core of #6).** → **Dedicated-session design + the
four failed-attempt learnings are written up in `sch_gd_lane_arbiter_handoff_2026-06-09.md`** (start
there). The divider slice clears the HARD and halves wob, but `wtb=1`/`wob=1`/soft=11 persist: the VIN/VOUT caps + the PG indicator still crowd
`U1`'s single pin column (a `Conn_01x06` — all pins one side, so "distinct sides" is impossible; the
groups must claim distinct *lanes along* the column). A clean result needs the multi-group lane
arbiter (cap lanes + indicator fanout + divider, arbitrated to not re-collide) — still the
dedicated-session "does it generalize" work, with an aspirational gold. **This also unblocks #7**
(whose gate-drive fanout needs the same coordinated relocation — see #7).

**Why it's genuinely BLOCKED (every safe avenue exhausted this session, not a punt):**
1. The lone residual `wtb=1`/`wob=1` is a SINGLE wire — the VOUT net spanning left-side output caps
   (C3/C4) → the right-side anchored divider, straight through U1's body. The pipeline's
   `wire_cleanup` pass ALREADY tries alternate orthogonal shapes for body-crossing wires and CANNOT
   fix it — the net legitimately needs both sides of U1, so no rerouting helps; only coordinated
   *placement* (a VOUT lane) does.
2. Composing existing placement levers REGRESSES: `pin_anchor+stat_fanout` → regulator HARD 3; the
   naive gate-drive fanout (#7) → mosfet HARD 3. The groups fight at the shared edge (the
   integration's orient×mirror bug class) — exactly the "unsafe composition" the §6 approach warns
   about. So the arbiter must be NEW coordinated-placement architecture, not a lever combo.
3. `run_on_spec` routing is non-deterministic (the C1/SR-41 item), so the residual wire's exact
   coordinates shift run-to-run → a targeted post-route nudge is unstable; the fix must be at
   placement, deterministically.
4. A targeted VOUT-cap co-placement (pull C3/C4 onto the rail-pin side) was prototyped at BOTH an
   early hook (`if pin_anchor`) and a late hook (after the fanout, excluded from the decap
   de-collision): the early one is overwritten by block-pack/decap passes; the late one survives but
   does NOT clear the crossing (the residual body-cut isn't the cap wire — VOUT genuinely needs both
   sides) and pushes soft 11→13. Reverted.
Net (FOUR distinct attempts — compose-levers, gate-drive fanout, early + late cap co-placement —
all hit the placement-cascade / structural-routing wall): the remaining de-crowd is a well-scoped
dedicated-session subsystem (a real lane arbiter that reasons about the whole cascade, not a
last-actor nudge); rushing it in a loop iteration ships regressions, violating the anti-Goodhart
discipline. Blocked, with the slice (HARD cleared) banked.

### 7. B generalization — functional motif, not just series-R+LED 🎨 — ⛔ BLOCKED on #6 (investigated 2026-06-09)
**Evidence.** `mosfet_gate_drive`: `_detect_indicator_motif` is LED/diode-specific, so a transistor
gate-drive off one GPIO pin isn't fanned (B trigger = False, correctly per the current narrow rule).
**Approach.** Generalize "indicator motif" → "functional motif anchored to one IC signal pin" (a
2–3-part chain off a single pin: series-R → active part → rail), keeping the strict pin-anchor +
no-stranding gate. Reuse the comb lane machinery. *Medium effort.*

**Investigation result (prototyped + reverted).** Two findings:
1. **The detector generalizes cleanly — the over-firing risk is RETIRED.** A `_detect_gate_drive_motif`
   (a 2-pin R whose one net has exactly one ≥3-pin non-transistor IC and whose other net carries
   exactly one 3-pin transistor) fires on **only** `mosfet_gate_drive` (`Rg, U1, Q1`) across all 15
   corpus fixtures — it never mistakes a pull-up (R→2-pin rail, no transistor) for a gate-drive. The
   LED-specificity was the *deliberate* guard; the transistor-presence test is the safe replacement.
2. **The naive fanout REGRESSES — it's blocked on #6's lane arbiter.** Anchoring `Rg` + `Q1` flush
   beside `U1.GPIO` (a transistor-aware `_fanout_gate_drive_motif`, gate pin toward R) and measuring
   the *routed* result: hard **0 → 3**, wtb **0 → 1**, wob **0 → 1**, cosmetic **6 → 11**, soft
   unchanged at 10. Root cause (render-confirmed): **`Q1` is SHARED** between the gate-drive motif
   (gate side: GPIO→Rg→Q1.gate) and the **load-LED chain** (drain side: Q1.drain→D1→Rs→+12V).
   Relocating the gate-drive strands the load across the sheet and **the "drive" subsystem box grows
   to overlap the "mcu" box** (the 3 HARDs). The `_override_holds` gate correctly *rejects* this
   regression (so a wired-up lever self-gates to a no-op), but it is not a win.

   **This is the SAME composition problem as #6** — a clean gate-drive fanout must relocate the
   transistor's load chain (D1/Rs) in lockstep and respect subsystem-box boundaries, i.e. it needs
   the **multi-motif lane arbiter that #6 is about**. So #7 ⊆ #6: the detector is ready (safe,
   over-firing retired), the fanout is gated on the #6 lane arbiter. `mosfet_gate_drive` is
   electrically clean today (lethal 0, crossing 0); the gap is pure legibility (soft 10). Implementation
   reverted (not shipped as dead/regressing code); the detector + evidence are captured here and in
   `scratch/probe_gate_drive_fanout` reasoning. **Unblocks when #6 lands.**

---

## Tier 4 — lock-in & stretch

- **Author the 8 gap-corpus golds + wire the decoy specificity tests.** 🔶 PARTIAL —
  **decoy specificity tests DONE** (this session, `tests/test_gap_corpus_decoys.py`, 5 green): the
  three decoys (`bus_with_third_consumer` → E withholds; `indicator_not_anchored` → B withholds;
  `same_net_doubled_wire`) are locked as specificity tests (trigger-decision, NOT floor ratchets,
  per gap-corpus doc §2), and the lock also covers the newer **#6 `_has_fb_divider`** trigger so it
  can't drift. The 8 hand-authored golds remain TODO. ⚠ `diff_pair`/`regulator`/`mosfet`/
  `star_ground` golds are aspirational (auto-output defective) — mark xfail, don't ratchet.
- **D global-label shapes + direction-from-electrical-type** (`i2c_bidir_ports`): emit KiCad
  global-label shapes (input/output/bidir/power) and derive direction from pin electrical type —
  needs the fixture's U1 swapped to a real typed-pin symbol (it's a passive `Conn_01x05` today).
- **Star-ground glyph routing** (`dual_ic_star_ground`): the deferred `comb_centralized_gnd` — one
  central GND meeting-point, precursor to the AGND/PGND split.
- **Real-design validation on solar_charger** (115-part hierarchical): everything is toy-fixture-
  tuned; prove it survives a real board before #1 ships it to users.
- **Encode the VLM D/E taste arbiter once** (opt-in, ~$4): confirm the port-intent + mirror
  heuristics read as intended, then lock the deterministic proxy. Never in the shipped pipeline.

## Shared discipline (carry forward)

- **Anti-Goodhart:** every proxy measures the real defect/legibility, not "the lever is on." Gate
  lex-monotone; keep non-target fixtures byte-identical unless a change is *meant* to move them
  (then re-baseline `_GD_FLOOR` explicitly, with before/after counts documented).
- **Measure on the SERIALIZED artifact** (stubs included) — the geometry-only blind spot is how
  defects escaped.
- **Oracle-first:** iterate on `scratch/*` against `_run_once`/`run_on_spec` (seconds). Run the slow
  scorecard (~26 min) / scaffold (~50 min) SEQUENTIALLY only to confirm (they OOM in parallel).
- **Co-selected levers can fight** (the integration's orient×mirror bug) — the slow gates are where
  that surfaces; budget a full gate run before declaring a multi-lever change done.
- **Env:** levers resolve via `run_on_spec`; venv at `SilkRoute/kicad_mcp/.venv`, run with
  `PYTHONPATH=<worktree>/kicad_mcp` to override the editable install.
