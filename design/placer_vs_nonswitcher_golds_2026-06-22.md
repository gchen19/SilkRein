# Validating the placer against the non-switcher golds (2026-06-22)

Ran the current placer (`build_project(place_board=True, place_intent=True)`, the
pipeline default) against the three user-placed flexible golds and scored each
output with the placement suite. Tool: `scripts/validate_placer_vs_golds.py`
(re-runnable; prints M1–M4 + per-decap→IC distance). KRT not needed (geometry
only).

Design intent for these boards (from the corpus memo): **keep each decap close to
the pin it bypasses** — flexible arrangement, NOT datasheet-figure-faithful. So
the metric that matters is decap→pin proximity, not pose replay (M1).

## Results

| board | companions | gold M2 | placer M2 | gold mean d→IC | placer mean d→IC | M4 |
|---|---|---|---|---|---|---|
| ams1117 | 2 | 3.838 | **1.319** | 3.68 mm | **5.41 mm** | 1.0 |
| lm2662  | 3 | 4.438 | 6.001 | 5.11 mm | 5.21 mm | 1.0 |
| lmr33630 | 9 | 3.017 | 4.839 | 5.12 mm | **5.80 mm** | **0.5** |

M1 pose displacement is large (ams1117 7.1, lmr33630 5.2 mm) and *expected* — these
boards ship no `intent_ref`, so the placer doesn't replay the gold arrangement.
That's by design (flexible). M3 (facing) = 1.0 everywhere: the placer orients every
companion toward its pin. The actionable signals are M2, M4, and per-decap distance.

## Finding 1 — M2 (cluster bbox ÷ courtyard) is a MISLEADING proxy for "decaps close to their pins"

ams1117 is the clean counterexample. The gold brackets the IC — C2 below
(−1.07, −3.35), C1 above (+1.23, +3.65) — each cap hugging *its own* pin at
3.5–3.85 mm. Opposite faces ⇒ tall cluster bbox ⇒ **high** M2 (3.838). The placer
huddles both caps on one side — C1 (5.0, −1.5), C2 (5.5, 1.0) — small bbox ⇒
**low** M2 (1.319), but each cap is now 5.2–5.6 mm from the IC, ~+1.5 mm *farther*
from its pin.

So M2 rewards cap-to-cap cohesion, which for a bracket layout actively pulls each
cap *away* from the pin it decouples. **M2 "tighter" can mean "worse" for this
intent.** The corpus memo's guidance to "weight M2 as the primary signal" is only
right when the gold clusters companions on one side; it inverts for bracketed
layouts (which is most simple LDO/charge-pump parts). The faithful objective is
**per-decap distance to its bypassed pin**, which the suite does not currently
measure (M3 checks *facing*, not *distance*).

## Finding 2 — the placer leaves a consistent decap→pin proximity gap, worst on the richest board

Every board: the placer parks companions ~0.1–0.7 mm farther on average than the
hand. Worst single cases (gold → placer):

- **lmr33630 C6** (VOUT output cap): 4.97 → **9.50 mm** (+4.53) — flung well past
  the gold's 6.3 mm max, breaking the "keep decaps close" intent outright.
- **lmr33630 L1** (inductor): 4.98 → 6.58 mm (+1.60).
- **ams1117 C2/C1**: +2.07 / +1.37 mm (the bracket→huddle move above).

## Finding 3 — lmr33630 M4 = 0.5: the placer breaks the VOUT output-cap column

The gold has two structures: a horizontal VOUT column **[C5, C6]** and the FB
divider chain **[R1, R2]**. M4 = 0.5 ⇒ one satisfied, one broken. The FB chain
holds (R1 4.27, R2 5.00 mm, both tucked); the **VOUT column breaks** — C6 is the
9.50 mm outlier while C5 stays at 6.50 mm, so the two output caps are neither
co-located nor collinear. The placer doesn't recognise the output-cap column on a
SOIC-8-EP buck and scatters it.

## Finding 4 — `place_intent` ON vs OFF barely moves these boards

intent=ON vs OFF differs by <0.16 on M1 and is identical on M2/M4 for all three.
These golds ship no `intent_ref`, so the datasheet-intent refine has nothing
board-specific to anchor to — the intent machinery is a no-op here. Improvements
for non-switcher boards must come from the base placer (binder + side-hint pack),
not the intent layer.

## Recommendations for the placement agent

1. **Add a per-decap→pin proximity metric** — ✅ **DONE**: `m6_pin_gap` in
   `placement_suite.py`. Mean of `max(0, cand_gap − gold_gap)` over the companions
   that bypass an IC pin (gold-relative excess looseness; 0 = at-or-tighter than the
   hand). Wired into `SuiteScore`/`score_suite`/`DIRECTION` and gated: GOOD scores 0,
   `loose` targets it, and `test_m6_catches_bracket_huddle_that_m2_blesses` proves it
   catches the ams1117 case M2+M3 bless. Measured placer excess: ams1117 1.30 mm,
   lm2662 0.27 mm, lmr33630 0.47 mm. (Output caps with no IC pin — the VOUT stack —
   carry no gap and stay M4's job.)
2. **Don't optimise M2 alone on bracketed layouts** — pair it with M6, or it'll pull
   caps off their pins to shrink the cluster bbox (ams1117: M2 1.319 "tighter" while
   M6 flags 1.30 mm of real looseness).
3. **Teach the binder/packer the output-cap column** on EP buck packages
   (lmr33630 [C5,C6]) — ✅ **DONE**: `_place_output_cap_row` (board_placer). The VOUT
   caps connect to the inductor output, not an IC pin, so the IC-relative binder
   couldn't place them and they fell to the orphan seeder, which COLUMNED them
   vertically (M4=0.5). The pass now lays them as a horizontal row beside the
   inductor (gold's axis) and freezes it → lmr33630 **M4 0.5→1.0**, DRC-clean. Gated
   on a tight side-hint anchor (tight_decaps, offset-less) so intent boards (bq/tps,
   whose tight anchors carry an offset) and all others stay byte-identical. Guarded
   by `test_tight_decaps_builds_lmr33630_output_cap_column`.
4. The base placer is the lever for non-switcher parts, not `place_intent`.

## Placer fix — `tight_decaps` (drive M6 down)

Recipe flag `tight_decaps` (schema + compiler + `board_placer`) makes the side_hint
decap anchors:
1. **legalize at the bare courtyard** (no routing-channel inflation) — removes the
   channel-margin component of looseness; and
2. **clear only the bypassed pin's own pad edge**, not the whole courtyard, in
   `_pin_local_target`. The cap's active pad is on the SAME net as the pin it
   bypasses, so it may tuck against that pad — the full-courtyard floor was flinging
   it a body-length past a big centred pad (a SOT-223 tab, an SO EP). This is the
   dominant fix.

Enabled on ams1117/lm2662/lmr33630 (byte-identical everywhere else — the flag
defaults off and the `_pin_local_target` tight path is gated on it). Result (placer
M6, lower better):

| board | M6 before | M6 after | DRC |
|---|---|---|---|
| ams1117 | 1.300 | **0.244** | clean |
| lm2662 | 0.273 | **0.106** | clean |
| lmr33630 | 0.467 | 0.506 | clean |

ams1117/lm2662 drop sharply; lmr33630 is ~flat (its M6 residual and the M4=0.5
output-cap column are the dense-board's separate problem). Suite + board_placer +
compiler/anchor/datasheet tests all green.

**Why not exactly 0 (the residual):** freezing the tucked pair (so legalize can't
re-open it) drove M6→0 (ams1117) but introduced **DRC shorts** — the cap tucked so
tight it overlapped an *adjacent different-net* pad (ams1117 VOUT-cap↔VIN-pin,
lmr33630 VCC↔FB). The hand avoids this by offsetting the cap *laterally* (perp to the
escape) to clear the neighbouring pin. So the chosen shippable version does NOT
freeze — it tucks tighter and lets the legalizer settle to a DRC-clean pose. Full
M6→0 needs **DRC-aware same-net tucking**: tuck against the same-net pad while
perp-avoiding adjacent different-net pins. That's the next placer capability; the M6
metric (and the shorts it exposed) defines it precisely.

The other open item — the EP-buck output-cap column (lmr33630 M4=0.5) — is unchanged.

## Landed (final) — perp-avoidance + output-cap column + FB-divider

The section above is the interim (no-freeze) state. Three follow-ups landed:

1. **DRC-aware perp-avoidance + freeze** (`_perp_avoid`): after the same-net tuck,
   slide the cap along the IC edge to clear adjacent different-net pins, then freeze
   the cleared pair so the legalizer keeps the tuck. ams1117 **M6 → 0.000**.
2. **Output-cap row** (`_place_output_cap_row`): the buck VOUT caps (no IC pin) are
   laid as a horizontal row by the inductor + frozen → lmr33630 **M4 0.5 → 1.0**.
3. **FB-divider side_hint fix**: the DRAFT recipe crammed FB+VCC caps onto the S edge,
   but pins 5/6 are on the E edge → R2 laned ~1.9 mm off the FB pin. Hinting them to
   their real edge (C4→E, R1→E; R2 stays S) → lmr33630 **M6 0.306 → 0.133** (R2 0.75 mm
   vs gold 0.58), M4 stays 1.0.

**Final M6 (all DRC-clean):** ams1117 **0.000**, lm2662 **0.109**, lmr33630 **0.133**
(M4=1.0). The remaining ~0.1 on lm2662/lmr33630 is the 0.5 mm rel-anchor gap floor vs
the hand's ~0.55 mm — at the floor, not worth chasing. All gated on the tight
side-hint signal ⇒ byte-identical for intent switchers + every non-tight_decaps board.

## M7 — the decoupling LOOP metric (and a correction)

M6 is the **power leg only** (active pad → bypassed pin). The real decap objective is
the **loop**: power leg + the **GND-return leg** (cap's GND pad → its nearest GND
return). Neither HPWL (per-net bbox/(n−1) — no cross-net term, and GND is a big
diluted net) nor the autorouter (connectivity/DRC) measures it.

`m7_loop` (placement_suite, reported like M5) computes it **GND-return-aware**: the
return is the nearer of an IC GND pin **or** a same-net GND **stitch via** the build
stamped — so on a poured/plane board it's the via to the plane (short), on a bare
2-layer board it's the IC GND pin (a real trace).

**⚠ GOODHART CORRECTION (user-flagged).** I first let the GND leg use the nearest
GND **stitch via to the plane**, which made the placer look *tighter than the hand*
(ams1117 2.78, lm2662 4.48, lmr33630 3.79). That was gaming the proxy: a via to the
plane lets a cap sit far from the device's GND pin while the number looks short, and
the plane is not a free zero-impedance return (via L, finite plane Z at decoupling
frequencies). The decoupling loop closes **through the device** (power pin → cap →
device GND pin), so M7 now measures the GND leg to the **device's own GND pin**, not
a plane via. With that honest definition:

| board | GOLD loop | PLACER loop | |
|---|---|---|---|
| ams1117 | **5.26 mm** | 8.25 mm | hand tighter |
| lm2662 | **3.93 mm** | 6.20 mm | hand tighter |
| lmr33630 | **4.69 mm** | 5.35 mm | hand tighter |

**The hand is tighter on all three** — the placer's decaps sit looser from the
device pins; the plane-via "win" was an artifact. M6 (power leg) is satisfied (≈0),
but the GND leg to the device pin is loose, so the loop is loose.

**Routability is a confounded proxy too (the same Goodhart).** With a GND plane the
router connects GND with a via-to-plane, so "routes to floor 0" barely reflects decap
placement: head-to-head WITH the plane gave lm2662 algo 19 — but that was the plane
failing to FILL under the spread placement, and routing the SAME placement with the
plane stripped (traces only) routes to **0**. So neither with- nor without-plane
routability cleanly measures decap quality. The clean, conceptually-correct signal is
**decap proximity to the device's power AND ground pins** (corrected M7), which the
golds embody and the placer does not yet hit.

**So GND-return-aware placement IS needed after all** (I wrongly dismissed it as a
no-op — that conclusion rode on the plane-via masking). The placer must tuck each
decap tight to BOTH the device power pin (M6) and the device GND pin (the loop).

## Device-pin tightening — DONE

A tight decap now BRIDGES its power pin and the nearest device GND pin (between-pins
pose) so both loop legs are short. Guards: EP exclusion (a central thermal pad isn't
a bridge target), span limit, per-cap-pad short safety (a power pad over the GND EP
shorts) + companion-collision fallback (not frozen — the legalizer separates residual
overlaps), and a **layer gate** — bridge only with NO inner GND plane (≤2 layers);
with a dedicated inner plane (≥4 layer) the via-to-plane return is already excellent,
so bridging is inert. Result (M7 loop to device pins, all DRC-clean):

| board | before | after | gold |
|---|---|---|---|
| ams1117 (2L) | 8.25 | **6.70** | 5.26 |
| lm2662 (2L) | 6.20 | **5.02** | 3.93 |
| lmr33630 (4L) | 5.35 | 5.35 (inert) | 4.69 |

The 2-layer boards tighten toward the hand's loop; the 4-layer board is correctly
left alone (its inner plane is the return). M6 stays tight, M4=1.0. The bridge
deliberately spreads the caps to balance the loop, so M2 (cluster bbox) rises —
cluster-tightness is not the objective, the device-pin loop is.

Numbers regenerate with `scripts/validate_placer_vs_golds.py [name ...]`.

## Lateral perp tuck (SR-84) — the 2L residual, closed BELOW the hand

The between-pins bridge anchored at the pin midpoint pushed clear of the WHOLE
IC courtyard, and a second cap converging on the same GND pin slid to the
FIRST clear offset (`_separate_along_axis`) then drifted under legalize + grid
snap — nobody scored the loop, so ams1117 C1 overshot (7.0 mm vs the hand's
6.4). `_lateral_tuck_bridge` (board_placer) replaces first-clear with a
LOOP-MINIMAL search over a discrete grid: lateral offsets along the pin-pair
axis × same-net tuck depths along the escape normal (the depth floor clears
only the two bridged pins' OWN pads + gap — `_pin_local_target`'s tight
allowance, extended to the bridge). Feasibility per candidate: every cap pad
clears every DIFFERENT-net pad (IC pins + already-placed companions) by the
conservative pair-wise-by-net AABB margin (`_resolve_pad_shorts` conventions,
0.25 mm ≥ the 0.15 mm rule), same-net pads may abut, no courtyard overlap with
placed companions. The score is M7-faithful (active-pad EDGE gap + GND-pad
centre → device GND pin). The winning pose is FROZEN (via `tight_clean`) so
legalize + snap can't drift it — safe because every accepted candidate already
cleared. Scoped to AUTO-bridged caps only (`auto_bridged`), which the ≤2-layer
gate already bounds ⇒ lmr33630 (4L) and every other board byte-identical
(verified byte-for-byte + a never-invoked monkeypatch test).

Result (M7 loop, all DRC-clean, seeds 0/1/2 identical):

| board | bridge (before) | tuck (after) | gold |
|---|---|---|---|
| ams1117 (2L) | 5.703 | **4.665** | 5.264 |
| lm2662 (2L) | 3.432 | **3.279** | 3.932 |
| lmr33630 (4L) | 5.303 | 5.303 (byte-identical) | 4.688 |

Per-cap: ams1117 C1 7.003→5.229 (hand 6.417), C2 4.403→4.100 (hand 4.111);
lm2662 C3 3.689→3.584, C2 3.175→2.975. M6: ams1117 0.075→0.000, lm2662
0.168→0.116. M4=1.0 and M3=1.0 hold everywhere; KRT `diagnose_routability` on
both 2L boards: all probed nets route before AND after (0 failed). The placer
is now TIGHTER than the hand on both 2-layer loops — the issue's targets
(≤5.8 / ≤4.4) are passed with margin; what remains vs the hand is arrangement
style (the hand brackets ams1117), not loop length.
