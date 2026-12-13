# sch_gd legibility-aware PLACEMENT pass — SCOPE: the bypass-cap rail motif (2026-06-01)

**Scope doc, not a kickoff.** Defines the real fix for the cap-crowding / wire-graze
class the user reported on bq25622 (VBUS/PMID caps). Implementation is sliced below;
each slice is its own session.

## ✅ SLICE 0 DONE (2026-06-01) — gold-validated; scope NARROWED to 2 fixtures

Bank-legibility metric (uniform on any `.kicad_sch` via `build_pool_from_sch` +
`detect_wire_hygiene`): cap bodies = `Kind.BODY` with lib_id prefix `Device:C`;
ref/value text = `[Reference]`/`[Value]` `Kind.FREE_TEXT` attributed to nearest cap
body. Columns: `label_collide` (cap text over another cap's body/text), `cap_wtb`,
`cap_on_body`, `cap_graze` (wire within (0,1]mm of a cap body, neither end at a pin
tip), `min_cap_gap` (smallest both-axes body gap = crowding).

GOLD-vs-OURS (gold-validate bar: gold must be ≤ ours on every defect):

| fixture | src | label_collide | cap_wtb | cap_on_body | cap_graze | min_cap_gap | verdict |
|---|---|---|---|---|---|---|---|
| bq25622_charger | GOLD | 0 | 0 | 0 | 0 | **3.56** | |
| bq25622_charger | OURS | 0 | 0 | 0 | **1** | **1.02** | **GO** |
| dual_ldo_power_tree | GOLD | 0 | 0 | 0 | 0 | **2.29** | |
| dual_ldo_power_tree | OURS | **1** | 0 | 0 | 0 | **1.02** | **GO** |
| mcu_quad_decoupling | GOLD | 0 | 0 | 0 | 0 | 6.10 | |
| mcu_quad_decoupling | OURS | 0 | 0 | 0 | 0 | **7.37** | NO-GO (already clean, MORE spread than gold) |
| four_sided_chip | GOLD | 0 | 0 | 0 | 0 | 14.99 | |
| four_sided_chip | OURS | 0 | 0 | 0 | 0 | 13.72 | NO-GO (already clean) |
| crystal_load_caps | GOLD/OURS | 0 | 0 | 0 | 0 | 3.05 | control PASS (osc caps; motif must NOT touch) |

**Findings / scope updates:**
- **GO on bq + dual_ldo ONLY.** Both crammed to `min_cap_gap=1.02` with a real defect
  (bq: `cap_graze=1` from cc28b27; dual_ldo: `label_collide=1`); gold is cleaner and
  ~2.3–3.6 mm spread. mcu_quad_decoupling + four_sided are **already as good as / better
  than gold** (no defect) — the motif must be a **no-op** there. **Cascade blast radius =
  2 fixtures, not 4-5** — big de-risk.
- **Detection should trigger on TIGHT banks** (`min_cap_gap` below ~2 mm), not on every
  multi-cap IC — so mcu/four_sided/crystal stay byte-identical.
- **Metric caveat:** `label_collide` is UNDER-sensitive — it scored 0 on bq even though the
  render shows "10uF/1uF" visually mashed (narrow value-text bbox + diagonal offset). The
  RELIABLE crowding signals are **`min_cap_gap` and `cap_graze`**; treat `label_collide` as
  secondary until Slice 1 widens the value-text bbox / fixes attribution. Use the
  combination as the Slice-2/3 acceptance bar (target: `min_cap_gap` ≥ gold, graze=0,
  wtb=on_body=collinear=0).
- Gold-validate PASSES (gold is never worse than ours). Proceed to Slice 1.

## ✅ SLICE 1 DONE (2026-06-01) — `detect_bypass_banks` (pure structural) + 8 tests

`kicad_mcp/authoring/sch_gd/bypass_bank.py`: `BypassBank(consumer_ref, supply_net,
ic_pad, gnd_net, cap_refs)` + `detect_bypass_banks(circuit, catalog)`. A bank = a net
with EXACTLY ONE multi-pin (≥3 pad) consumer pin + ≥1 `Device:C` whose other pad is on
a GND net. `tests/test_bypass_bank_detect.py` (8 ✓, 0.18 s). Banks found:
- bq: VBUS@U1.18[C1,C2], PMID@U1.17[C3], SYS@U1.9[C4], REGN@U1.2[C5]
- dual_ldo: VIN_5V@U1.3[C1,C2], VDD_1V8@U2.1[C5,C6]
- mcu_quad_decoupling / four_sided: **0 banks** (decaps on a multi-VDD-pin net → my
  exactly-1-IC-pin rule skips them; OK — Slice 0 said both are already clean)
- crystal_load_caps: VCC@U1.1[Cvcc], **XTAL1[Cl1], XTAL2[Cl2]** ← oscillator load caps

**Three findings that shape Slice 2:**
1. **The cram is CROSS-BANK / same-edge:** bq's defect is VBUS[C1,C2]@pin18 + PMID[C3]@pin17
   — two SEPARATE banks sharing U1's right edge (adjacent pins). Slice 2 must
   **edge-cluster** banks (same IC, same side, near pins) into one layout unit, NOT lay
   each net's bank independently. (REGN/SYS are on the left edge → a different cluster,
   uncrammed.)
2. **Oscillator load caps are over-detected** (XTAL1/XTAL2). The motif MUST exclude
   oscillator caps via `detect_oscillator_motifs` (mirror `decoupler.py:74-82` /
   `glue.py:1325-1329`). Add this to the `detect()` filter in Slice 2.
3. **Multi-VDD-pin banks not detected** (mcu/four_sided) — a known limitation; revisit
   only if such a bank ever crams (none in the corpus do).

**NEXT = Slice 2** (the slice list is the "## Slices" section below).

## ✅ SLICE 2 + 2b DONE (2026-06-01) — bq GOLD-CLEAN under `use_bypass_rail` (opt-in)

**`d6493c5`:** `emit()` rewritten to the gold horizontal-row model (each net a row of rot-0
caps off a horizontal rail above, GND below via generic pass, rows stacked, IC-pin leads
staggered off the pin-tip column, CAP_PITCH 7.62). Exclusions wired (byte-safe when the
owned set is empty): `_spread_decoupler_caps` cap_refs + `refine_for_legibility`
(`exclude_refs` param) skip motif caps. **bq with `use_bypass_rail=True`: bank metric
IDENTICAL to gold** — collide=0, wtb=0, on_body=0, graze=0, min_cap_gap=3.56, collinear=0;
render eyeballed clean (`renders/sch_gd/bq-slice2b-2026-06-01/`). Default path (flag off)
byte-identical. **dual_ldo NOT covered**: its VIN/VDD pins aren't right-edge, so the
right-edge-only V1 `_edge_clusters` skips it → Slice 4 generalization (left/other edges).

## ✅ SLICE 3 DONE (2026-06-01) — BypassCapRail DEFAULT-ON; bq gold-clean is production

**`f554a5f`:** flipped `use_bypass_rail` default → True in `_run_once`. Self-gates to a
right-edge ≥2-cap cluster ⇒ in the corpus it fires ONLY on bq (blast radius verified: other
4 fixtures byte-identical no-ops). **solar_charger unaffected** — it's on the cluster path
(`build_sch`), which never reaches `_run_once`. **NO REBASELINE NEEDED** — bq's gold-clean
geometry sits within its existing ceilings + scorecard floor (`run_on_spec(bq)` now emits the
rail: C1/C2 VBUS row + C3 PMID row, rot 0). **Full gate: 236 passed.** The `cc28b27`
orthogonalize diff-net term is now dead-for-bq (VBUS/PMID are motif-claimed, not
orthogonalized) but kept as a byte-neutral defensive guard.

NEXT = **Slice 4** (generalize `_edge_clusters` beyond right-edge → dual_ldo VIN/VDD; the
only corpus GO fixture not yet covered). Slice 5 (retire the cc28b27 term) optional.

---

### (history) NEXT was Slice 3 / Slice 4 (generalize edge handling → dual_ldo).

---

### (history) SLICE 2 WIP — motif scaffolding + first geometry (OPT-IN, default byte-safe)

Landed (opt-in `use_bypass_rail`, default OFF → **default path verified byte-identical**:
bq default caps still (212.09,133.35)/(201.93,138.43)/(207.01,135.89); Slice-1 tests 8✓):
- `layer2_templates/bypass_rail.py` — `BypassCapRailPrimitive` (registered after decoupler):
  `detect()` builds RIGHT-edge clusters from `detect_bypass_banks` (excludes osc caps, gated
  on the flag, only fires when ≥2 caps tap the right edge); `emit()` places the cluster's caps
  in per-bank vertical columns off a vertical supply rail offset +6.35 mm past the pin tips,
  draws the rail + IC-pin lead, claims the supply nets (`handled_nets`). `bypass_rail_caps(ctx)`
  exposes the owned set for the generic-pass exclusion guards.
- Plumbing: `use_bypass_rail` on `TemplateContext` + `_run_once` + ctx construction (glue.py);
  `bypass_owned` computed in glue (empty when flag off).

**Render result (bq, flag on, refine/hygiene off):** the caps DO spread — C1/C2/C3 move out
of the pin band to the right of U1, value labels separated (vs the 1.02 mm cram). BUT the
first-draft geometry is NOT clean yet: caps emitted at **rot 90** (value labels read
vertical, not gold-horizontal); `wtb=2`/`collinear=1` from rail leads grazing cap bodies;
degenerate zero-length tap wires. Render: `renders/sch_gd/bq-slice2-2026-06-01/`.

**Remaining Slice 2 work (→ Slice 2b, fresh context recommended — iterative geometry):**
1. Rewrite `emit()` to the GOLD horizontal-row model: rot-0 caps in a row, a horizontal rail
   ABOVE them, pin1(top)→rail, pin2(bottom)→GND (generic), so value labels read horizontal and
   the rail clears the body. Stack nets vertically (VBUS row, PMID row below) so leads don't
   cross. Drop degenerate wires.
2. Wire the **exclusions** (use `bypass_owned`, byte-safe when empty): `_spread_decoupler_caps`
   `cap_refs` (`and r not in bypass_owned`); `refine_for_legibility` (add `exclude_refs` param);
   decoupler primitive snap (mirror osc-cap filter). Without these the flag-on path lets
   `_spread`/refine fight the motif.
3. Iterate against the Slice-0 bank metric on bq + dual_ldo (target: `min_cap_gap` ≥ gold,
   `cap_graze`=0, wtb=on_body=collinear=0) + render-eyeball. Then Slice 3 (default-on for the
   bq/dual_ldo shape + rebaseline; retires the cc28b27 graze).

## The problem (measured this session, all deterministic)

bq25622's bypass caps C1/C2 (VBUS) + C3 (PMID) end up **crammed in a 5.08×2.54 mm
diagonal staircase** (body gaps 1.02 mm), value labels "10uF"/"1uF" overlapping, and
the VBUS trunk **grazes/weaves the cap bodies**. Confirmed reproducible (4/4 runs).

**Root cause is the cap PLACEMENT STRATEGY, not routing or spacing:**
- `decoupler_snap._snap_pin_aware` places every bypass cap at its consumer IC power
  pin, **fanned along U1's right pin band** (outward +X). All of C1/C2/C3 land in that
  band.
- The VBUS/PMID trunks route through the **same band** → the trunk weaves through caps.
- `_spread_decoupler_caps` (glue.py:613) spreads them, but still **within the band**.
- `legibility_refine` then **re-crams** them (area-cost rewards tight packing; its guards
  are blind to value-label overlap and to sub-0.3 mm grazes) → the 1.02 mm staircase.

**Two quick fixes were tried and REJECTED this session (don't repeat):**
1. `cc28b27` orthogonal-dogleg "avoid diff-net collinear" (SHIPPED, on `sch-gd-flow-order`):
   removes the VBUS/PMID collinear overlap, but with crammed caps the only collinear-free
   dogleg **grazes C1/C3 at 0.51 mm** (under the detector's 0.3 mm inset, so gate-green but
   visually touching). A band-aid; the rail motif obviates it.
2. A monotonic "annotation-overlap" guard in `legibility_refine` (REVERTED): un-crams the
   caps a little but **regresses `wtb` 0→2** — it trades cap-cram for VBUS-through-C2,
   because spacing within the band just relocates the weave. **Spacing within the band can
   never win** — proves the strategy must change.

## The gold target (`hand_authored_references/bq25622_charger/hand_wired.png`)

The VBUS caps C1/C2 are a **clean horizontal ROW above U1's right edge**, hanging
**downward** off a horizontal VBUS rail that runs straight across the top — the rail is
**offset clear of U1's body and pin band**. GND symbols at the cap bottoms, value labels
below. C3 (PMID, 10uF) hangs off its **own rail** just below. The trunk never touches a
cap body; caps tap the rail with short vertical stubs. This is the pattern to emit.

## The fix: a `BypassCapRail` Layer-2 motif

Model it on the **oscillator template** (the existing rigid-motif precedent), reusing the
`handled_nets` claim so Layer-1 never re-routes the rail. Map of the machinery to reuse
(from the 2026-06-01 architecture sweep):
- Primitive protocol + auto-register: `layer2_templates/primitive.py:62-90`,
  `layer2_templates/__init__.py:27-29` (import side-effect registers).
- Dispatch: `glue.run_on_spec` Step 5 `apply_templates(ctx)` ~line 1310 (runs AFTER FR
  placement, BEFORE wire/label classify + routing).
- Claim → skip: a motif's `LocalLayout.handled_nets` → `net_render[net]="template"`
  (glue.py:1419) → routing Step 7 skips it (glue.py:1479).
- `TemplateContext` (input: circuit, catalog, part_at, pin_world, symbol_of) and
  `LocalLayout` (output: placed_parts, wires, labels, power_symbols, handled_nets):
  `primitive.py:27-48`, `ir.py:188-197`.
- Reference for "claim a net + emit its wires verbatim": `oscillator_template.emit_*`
  (`sch/oscillator_template.py:286-374`, `handled_nets` at 365-374) and its wrapper
  `layer2_templates/oscillator.py`.

### detect(ctx) — what is a bypass bank
A bank = **a supply net** (`VBUS`/`PMID`/`SYS`/`REGN`/`VCC`/…; the multi-pin IC's power
input/output rails) **bypassed by ≥1 cap whose other pin is GND**, all tapping the **same
IC**. Group by (consumer IC, supply net). bq → two banks: `{VBUS: [C1,C2] @U1.18}` and
`{PMID: [C3] @U1.17}`. Reuse the decoupler detection signal (`_looks_like_decoupler`,
role=="decoupling") + net membership. Emit one `Match` per bank (anchor = the IC supply
pin; member_refs = the caps). **Single-cap banks count** (gold rails C3 alone) — the win is
the rail OFFSET from the band, not multi-cap.

### emit(match, ctx) — the rigid arrangement
1. Pick a **rail axis** offset from the IC pin: the supply pin's outward direction gives the
   side; lay the rail PERPENDICULAR to the pin's outward axis, **pushed out past the pin
   tips + clearance** (so it clears the band). For a right-edge pin (outward +X) the gold
   uses a horizontal rail ABOVE, caps hanging down — i.e. lift the bank to a row above the
   pin row. Validate the exact axis against gold per fixture (Slice 0).
2. Place the caps in a **row along the rail**, pitch = max(body, value-label width) +
   margin (so value labels never overlap — this is the real "label-aware spacing").
   Grid-snapped, deterministic, stable order.
3. Emit: the **rail wire** (trunk) + one **short tap stub** per cap pin + **GND power
   symbols** on the return pins + **value/ref label** positions below each cap.
4. `handled_nets = {supply_net}` (and the bank's GND taps as `handled_pins` so the GND
   bank isn't re-railed). Return `LocalLayout` with placed_parts + wires + power_symbols +
   handled_nets.

### Exclusions (critical — the bank OWNS these caps)
The motif's caps must be removed from EVERY generic cap pass, exactly as oscillator load
caps already are (`glue.py:1325-1329`, `decoupler.py:74-82`):
- `snap_decouplers_to_consumers` / decoupler primitive,
- `_spread_decoupler_caps` + `_evict_decaps_from_pin_field` (glue.py:1338-1351),
- `legibility_refine` `cap_refs` (legibility_refine.py:176),
- the lever-selector decap levers (`decap_anchor`/`align_decaps`) for owned caps.
If any generic pass still moves an owned cap, the rail wire (emitted at fixed coords)
desyncs from the cap pin → broken connection. Add an assert/guard.

## Validation strategy (per the project's gold-validate rule)
1. **Slice 0 gold-validate FIRST** (before any emitter code): parse each gold
   `hand_wired.kicad_sch` for its bypass-bank arrangement; define a **bank-legibility
   metric** = (value-label overlaps + wire_through_cap + wire_on_cap + trunk-graze count)
   over the bank. Confirm gold scores 0 and OURS scores >0 on bq (and measure dual_ldo,
   mcu_quad_decoupling, four_sided). This is the bar; gold must be ≤ ours before coding.
2. Per slice: `detect_wire_hygiene` (target wtb=0, on_body=0, collinear=0, **no <1 mm
   cap graze**) + cap value-label-overlap=0 + **render+eyeball** (CLAUDE.md step 3) against
   the gold. Date-stamp renders `renders/sch_gd/bypass-rail-<slice>-YYYY-MM-DD/`.
3. Full scaffold+scorecard gate (~29 min; run in background, single completion ping — no
   sleep-polling). Expect to **rebaseline** bq + every multi-cap fixture (dual_ldo, mcu,
   four_sided) `_GD_FLOOR` and the `_WIRE_OVER_PIN_STUB_CEIL`/`_COLLINEAR_CEIL` entries —
   these are EXPECTED改善 (improvements), not regressions; rebaseline downward only.

## Slices (each its own session)
- **Slice 0 — gold-validate + bank metric** (no emitter change). Deliver: the metric, a
  table current-vs-gold for the 4 multi-cap fixtures, GO/NO-GO per fixture.
- **Slice 1 — `detect_bypass_banks`** (+ unit test on the corpus). No placement change yet.
- **Slice 2 — `BypassCapRail` emit on bq ONLY, opt-in flag** (`use_bypass_rail=True`).
  Measure bq against gold + render. Iterate the rail-axis/pitch until the bank metric = 0.
- **Slice 3 — wire it in + exclusions + gate**, default-ON for bq-shaped banks only;
  rebaseline bq. This is where `cc28b27`'s graze disappears (clean column).
- **Slice 4 — generalize** to dual_ldo / mcu_quad_decoupling / four_sided; rebaseline; full
  gate green; eyeball each.
- **Slice 5 — retire the band-aid**: with the rail motif, revisit `cc28b27`
  orthogonalize diff-net term (keep as defensive, or simplify) once bq routes clean.

## Risks / gotchas (carried from this + prior sessions)
- **Cascade** (the recurring sch_gd warning): a new motif changes placement on ≥4 fixtures
  → large rebaseline. Mitigate: opt-in flag through Slice 2, default-on per-fixture-shape in
  Slice 3-4, gate after each.
- **Compose with band-seed / merged-support** (bq's LED→charger merge, `7daaf5e`) and the
  **lever selector** (`bff7323`) — the motif runs at Step 5 (apply_templates) which is after
  band-seed/FR and runs in every lever candidate; owned caps must be lever-immune.
- **Non-power supply nets**: VBUS/PMID are `net_render="wire"`, NOT "power" — there is NO
  existing "rail with taps" for them (`_rail_power_net` is power-only, glue.py:998). The
  motif must draw the rail ITSELF (via `LocalLayout.wires`), like the oscillator does.
- **Nondeterminism**: opamp/bq pre-existing soft/cosmetic nondeterminism — compare hash-SETS;
  the bank geometry must be deterministic (grid-snapped, stable order).
- **Env**: `PYTHONHASHSEED=0 PYTHONPATH=~/sch-gd-review/kicad_mcp` +
  `kicad_mcp/.venv/bin/python`. Gate ~29 min, background. AVOID `git stash` (pollution);
  use temp files / a throwaway `git worktree` for A/B compares.

## Status / branch
- Base: `cc28b27` on `sch-gd-placement-wip` (== `sch-gd-flow-order`, pushed to origin).
- This doc only; no emitter code changed. Working tree clean at `cc28b27`.
- Related: [[the 2026-06-01 placement kickoff `sch_gd_placement_pass_kickoff`]] (collinear
  RESOLVED banner), and the cap-crowding archaeology (decap-pin-level default `142628b`
  first crammed; `f8a6dce` wtb-guard locked today's cram; `cc28b27` added the graze).
