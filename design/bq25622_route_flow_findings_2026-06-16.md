# bq25622 route-flow investigation — findings (2026-06-16)

Closes the open thread from `design/bq25622_routability_kickoff_2026-06-16.md`:
*why does bq25622 leave ~34 of 36 ratlines unconnected at any placement / gap?*

## Verdict: the active recipe's pour strategy was broken (a recipe bug, not a router/placement limit)

`library_recipe("bq25622")` loads `recipes/library/bq25622.json` — the **stale,
phase-17** recipe. Its `pours` were never migrated to the post-route-islands
pattern that phase 18 developed for `bq25622_golden.json`. Two concrete defects,
both confirmed by inspecting the emitted board (4-layer: `F.Cu / In1.Cu /
In2.Cu / B.Cu`):

1. **A full-board `SYS` plane on `F.Cu`.** `pours` had `{"net_role":"SYS",
   "layers":["F.Cu"]}` with the default `shape:"plane"` → a board-outline fill
   that floods the entire **top** copper layer with the SYS net, **including the
   IC pad ring**. Per the freerouting skill's measured rule, a pour over the IC
   pad ring walls off every pin under it — the router refuses them instantly.
   That alone leaves most of the board's pins unroutable.
2. **`SW` poured on `In3.Cu`, which does not exist** on the 4-layer board. The
   emitter silently drops a pour on an absent layer (`pour_skipped:
   layer-not-on-board`, cf. `test_pour_specs.py`), so the intended inner SW
   plane never materialised. (The SW islands seen on `F.Cu`/`In2.Cu` come from
   the `wide_nets` `inner_layer` drop, not this pour.)

The evolved `bq25622_golden.json` avoids both: `PGND` on `In1.Cu`+`B.Cu`, `SW`
on `In2.Cu` (existent), and the power nets (`VBUS/SYS/BAT/REGN`) as **post-route**
`local_power_pours` islands — never a build-time top-layer flood.

## The decisive A/B/C route experiment (FR 2.2.4 + JDK 25, `m5_routability`)

`scratch/_bq_route_ab_20260616.py`. m5 = unconnected + DRC errors (lower = better).

| variant | m5 | unconnected | drc |
|---|---|---|---|
| **A — current `bq25622.json`** (full F.Cu SYS plane + SW/In3.Cu) | **40** | 34 | 6 |
| B — A minus the build-time SYS plane only | 37 | 31 | 6 |
| **C — `bq25622_golden.json`** (post-route islands, SW→In2, PGND→In1) | **3** | 3 | 0 |

Removing *just* the SYS plane (B) barely helps (34→31): the **whole** golden pour
strategy is what collapses it. So the fix is to port golden's pour strategy into
`bq25622.json`, not a one-line deletion.

## Porting the pour strategy onto bq25622's own placement

`scratch/_bq_route_fix_20260616.py` — keep bq25622's companions (inductor=`SW`,
which is what the registered IntentRef slots are keyed to) and swap in golden's
`pours` + `local_power_pours`:

| variant | m5 | unc | drc | M1 | M2 |
|---|---|---|---|---|---|
| D — pour-fix, no intent | 10 | 4 | 6 | 2.92 | 2.64 |
| E — + intent (tight) | 10 | 7 | 3 | 1.45 | 2.24 |
| F — + intent gap 1.0 | 9 | 6 | 3 | 1.39 | 2.33 |
| G — + intent gap 1.5 | 9 | 6 | 3 | **1.23** | **2.06** |

The pour fix alone takes the **D1 baseline from 34 → 4 unconnected** (m5 40→10).
Intent does not change the route floor (m5 ≈ 9-10) but materially improves pose
(M1 2.92→1.23) and tightness (M2 2.64→2.06).

## The remaining floor is the known BQ ceiling, NOT zero

Floor 0 (m5 = 0) is **not reachable** for bq25622 on 4 layers — consistent with
the prior finding that *floor 1 is the BQ 4-layer placement optimum* (memory
`phase19_s1_floor_one_optimal`; "floor 0 needs a topology/layer/fab change, not
placement"). With bq25622's companions the residue is `GND` pad 15 (the lone
ground pin) + the I²C pull-ups (SDA/SCL) + a PMID fragment; golden trades those
for SW-island fragments (its 3 residue). It's the same ~floor-3 whack-a-mole on a
dense fine-pitch charger. Per `feedback_datasheet_equivalence_is_the_bar`, the
honest floor is the instrument — the headline is 34→4, the bug is fixed.

## Picking the minimal recipe fix (no-intent D1 baseline, `_bq_route_h_i_20260616.py`)

| variant (all keep bq25622 companions) | m5 | unc | drc |
|---|---|---|---|
| D — golden pours + `local_power_pours` | **10** | 4 | 6 |
| H — D + `gnd_stitch_vias:2` | 10 | 4 | 6 |
| I — golden pours, **NO** `local_power_pours` | **37** | 31 | 6 |
| J — D + `gnd_stitch_vias:2` + PMID/SYS width 0.5 + BAT inner_link | 10 | 4 | 6 |

Two lessons:

- **`local_power_pours` is load-bearing for the refill, not just the islands.**
  `m5_routability` runs `refill_zones` *only* when `local_power_pours` is
  non-empty. Drop it (I) and the routed board is never refilled, so kicad-cli DRC
  judges the `PGND` planes **unfilled** (the skill's documented zone-blindness:
  "unfilled board judged with NO zone copper") → 31 phantom `Via/Track [GND]`
  unconnected fragments. So the fix MUST keep `local_power_pours`.
- **The extra golden knobs (`gnd_stitch_vias`, widths, BAT inner_link) do
  nothing for bq25622's placement** (H = J = D = 10). They only pay off with
  golden's own placement (inductor on `SYS`). `gnd_stitch_vias:2` did **not**
  close `GND` pad 15. ⇒ keep the fix minimal: golden `pours` + `local_power_pours`.

The 6 DRC errors break down as **4× `solder_mask_bridge`** (the 0.4 mm WQFN-HR
mask apertures bridging adjacent different-net pads — a *footprint/fab* property,
not routing) + **2× `shorting_items`** (`VPULL↔SW`, `SW↔SCL` — the router
crowding the I²C pull-ups against the SW node). Both are **placement-induced**:
golden's placement → 0 DRC; intent placement → 3 DRC (E/F/G). They are not
closable by pour/stitch tweaks.

## The fix (shipped)

`bq25622.json` `pours`/`local_power_pours` migrated to the golden strategy:

```json
"pours": [
  { "net_role": "PGND", "layers": ["In1.Cu", "B.Cu"] },
  { "net_role": "SW",   "layers": ["In2.Cu"] }
],
"local_power_pours": ["VBUS", "SYS", "BAT", "REGN"]
```

(was: `PGND` In2/B, `SW` In3.Cu [absent], `SYS` full F.Cu plane, no
`local_power_pours`.) Companions / `wide_nets` / `keepout` unchanged — so the
registered IntentRef (keyed to inductor=`SW`) stays compatible. **D1 baseline:
34 → 4 unconnected (m5 40 → 10).**

## Intent wiring — a quality trade, NOT a floor-0 gate (SHIPPED at gap 1.5)

The kickoff's DoD ("route to floor 0, then add bq to `_M5_WIRED`") rests on a
premise that is **false**: floor 0 is unreachable for bq on 4 layers. So bq does
NOT join `_M5_WIRED` (that gate asserts m5 = 0). Intent is still a net win on the
datasheet-fidelity axis, so (user-confirmed) `bq25622.json` now ships
`intent_ref: "bq25622"` + `intent_gap_mm: 1.5` — at that gap (G): **M1 2.92 →
1.23, M2 2.64 → 2.06, DRC 6 → 3**, route floor ~unchanged (m5 9 ≈ 10). The
residue shifts toward 2 unrouted I²C pull-ups (SDA/SCL) — same ~floor, much
better pose. Mirroring tps25810/tps61235, the side_hint/pin-local FEATURE tests
opt out of intent via an intent-stripped recipe (`_bq_d1()` /
`_d1_recipe()`), since intent overrides those anchors.

