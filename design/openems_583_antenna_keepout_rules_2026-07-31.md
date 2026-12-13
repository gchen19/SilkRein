# SR-583 slice C — antenna keepout rules

**Status: SHIPPED.** `analysis/antenna_rules.py`, enrolled into
`check_rf_structure_layout` (SR-95) and its MCP tool. Independent of slices A and
B — no solver, no FDTD; it branches off `main` rather than stacking.

Closes the last of SR-583's three slices. Slice A =
`design/openems_583_patch_control_closeout_2026-07-30.md`, slice B =
`design/openems_583_ifa_generator_2026-07-31.md`.

---

## 1. The inversion

Every other rule in `rf_rules.py` asks whether copper is *continuous*. A2
`reference_plane_continuity` exists because a missing reference plane is a
defect. For an antenna it is **the feature**.

That is why these could not reuse `analyze_reference_plane_continuity` with the
comparison flipped. An IFA's ground plane is not background — it is the
counterpoise, and its *edge position* is part of the resonant structure.
Copper where the radiator needs air does not degrade the antenna; it deletes
it. The asset-tag board measured **2.787 GHz against a 2.45 GHz target**, 75 %
of offered power reflected, with a ground pour drawn over the radiator.

## 2. Three rules, each pinned to a defect that shipped

| rule | what it asserts | the defect it would have caught |
|---|---|---|
| `antenna_keepout_declared` | a `copperpour not_allowed` rule area covers the radiator on **every** copper layer | SR-662 — the pour filled over and under the antenna |
| `antenna_keepout_matches_footprint` | the drawn area matches the outline the footprint ships on `Dwgs.User` | the hand-written rect deviated from TI's own hint; **nothing in the repo read that outline** |
| `antenna_keepout_clear` | no foreign copper actually inside the keepout | SR-664 — a later routing/pour pass putting copper where the antenna needs air |

## 3. Validated against the board they were written for

`experiments/asset_tag_ble_2026-07-25` (tracked). Its deviations were measured
**by hand** in `design/pcb_antenna_verification_2026-07-28.md`, before these
rules existed. The rules reproduce both:

| | hand-measured (2026-07-28) | rule output |
|---|---|---|
| +x edge | 1.45 mm **short** | `shortfall_mm["+x"] = 1.45` |
| opposite edge | 5.05 mm **too far** | `overreach_mm["+y"] = 5.05` |
| radiator vs keepout | tip left in the pour | `coverage = 93.2 %`, 92/1357 samples |

(The note says "−y" and the rule says "+y" — same 5.05 mm. KiCad's board frame
is y-down, so the note's frame and the file's frame disagree on the sign. The
magnitudes are what matter and they agree exactly.)

This is the strongest thing available short of a VNA: two numbers derived
independently, by hand and by rule, from the same board.

## 4. Three decisions worth recording

### 4.1 A footprint reference, not a net

The radiator carries **no net**. SWRA117D is one continuous `fp_poly` from the
feed pad to the shorting pad, so attributing it by pad overlap would report the
antenna as a feed-to-ground short (SR-651). Net-based selection cannot see it at
all — which is precisely how the original board's tooling "verified" a
structure that contained no antenna.

So the rules take `antenna_ref`, and without one they **skip** rather than pass.

### 4.2 Over-clearing is a defect too

The counter-intuitive half, and the one a naive rule gets wrong. "The keepout
must cover the vendor's recommendation" passes a board that clears far *more* —
but for an IFA that moves the counterpoise edge and retunes the antenna just as
surely as crowding it. C2 therefore fails in **both** directions, with distinct
messages, and `overreach_tol_mm` (default 0.5 mm) is the allowance.

Without this, the asset tag's 5.05 mm overreach would have passed silently.

### 4.3 A pour outline cannot answer any of this

A pour's outline spans the antenna whether or not a rule area stops its copper.
So "is the radiator inside a pour outline" answers **yes on a perfectly good
board** and is useless as a check. The rule area is the only record there is —
the same fact that produced SR-664's false PASS (coverage 1.000 on a trace 30 %
of which ran where copper is barred).

## 5. Shared machinery, not a second copy

Per SR-583's note that slice C and SR-516 want a shared predicate: this reuses
`pdn._point_in_poly`, `pdn._parse_pcb` (keepouts, zones, tracks, vias, pads)
and `pdn._parse_graphic_polys`. The only change to `pdn.py` is an additive
`layers=` parameter on the last of those, so `Dwgs.User` can be read through
the **same** footprint rotation + back-side mirror path as copper graphics.
A second implementation of that transform was the obvious alternative and the
wrong one — footprint rotation is the part that is easy to get wrong (see the
pad-rotation gotcha in CLAUDE.md), and a divergent copy would drift.

## 6. Enrollment is opt-in

`rf_rules.py` states its own convention: a check surface, "deliberately NOT
enrolled in default DRC/DFM output". Putting three antenna rules in `ALL_RULES`
would have added three permanently-skipped rows to every non-antenna board's
report — and it broke an existing test, which is how the wrong default got
caught. So:

* `ALL_RULES` — unchanged, the three SR-95 rules.
* `RULES_WITH_ANTENNA` — everything, for a caller that asks.
* `rules=None` (the new default) resolves to `ALL_RULES` **plus** the antenna
  rules *iff* `antenna_ref` was given.

Existing callers see byte-identical output.

## 7. Honest scope

* **A pour is still its outline, not its `filled_polygon`.** Thermal reliefs
  and unfilled islands remain invisible. This affects C3's pour term only;
  tracks/vias/pads/graphics are exact.
* **Not covered: enclosure and component clearance.** SR-583 lists it, and it
  needs mechanical data (component heights, enclosure geometry) that this
  surface does not have. Deliberately left rather than guessed.
* ~~**Not covered: the substrate a footprint was drawn for.**~~ **CLOSED by
  SR-745** — see `design/antenna_reference_substrate_745_2026-08-03.md`. The
  footprint-level field this paragraph asked for is now a property convention
  (`Antenna_Ref_*`) plus a seeded table, and the check ships here as D1
  `antenna_reference_substrate`. The X in "it was drawn for X" turned out to be
  **1.14 mm of 4-layer FR4** — sourced from the CC2511 dongle readme SWRA117D
  §4.3 defers to, not inferred from the copper.
* **These rules cannot tell you the antenna works.** They check that its
  clearance is what the vendor asked for. Whether the result resonates in band
  is slice A/B territory, or a VNA.
