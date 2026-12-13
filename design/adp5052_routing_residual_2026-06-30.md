# adp5052 routing residual — characterization + targeted levers (2026-06-30)

**Branch:** pcb-pipeline-dev. **Pivot from tps65263** (which went 13→2). Tests which of
the tps65263 levers transfer to the next multi-rail board.

## Board + baseline

adp5052 = Analog Devices quad sync buck (CH1/2 4 A, CH3/4 1.2 A) + LDO, 48-lead LFCSP
(exposed pad #49 = GND). Recipe is COLD no-gold. Gallery FR baseline (`_fr_board.py`,
×3, stable): **12 unrouted, DRC clean, viaSpec=none.** Residual = a mix of:
- **companion→pin** congestion: SW3/SW4, BST1/BST2 (boot), PVIN4/PVIN5 (input cap), RT, FB3
  — the four channels + LDO crowd the **W half** of the package, shoving the large CH3/CH4
  inductors out of budget;
- **plane-island gaps**: PVIN1/PVIN2 F.Cu↔In2.Cu zones not via-joined (a `wide_net_vias`
  coverage issue, NOT addressed here).

## Levers tested (FR ground truth, ×3 each)

| config | unrouted | notes |
|---|---|---|
| baseline | 12 / 12 / 12 | — |
| `thermal_via_field` alone | **12 / 12 / 12** | count-NEUTRAL (171 clean std vias stamped, but the EPAD isolation doesn't surface on the `!GND` route) |
| `thermal_via_field` + `rank_wrap_overflow` | **8 / 8 / 8** | DRC clean, viaSpec=none, **reqHDI=None** (standard vias) |

**Attribution: `rank_wrap_overflow` does all the routing work (12→8).** Wrapping the
overflowing W-edge companion rows into deeper radial ranks relieves the CH3/CH4/CH5 cram
→ closes SW3/SW4/BST1/BST2/RT/FB3/PVIN5 (it also shuffles a few residuals — FB1/FB5/VDD
appear; the non-local legalizer reflow, net −4). `thermal_via_field` is datasheet-correct
(EPAD SR-49 is GND-only and isolated from the In1/B.Cu GND planes without an under-IC via
field — datasheet p31) but count-neutral on the GND-excluded route; shipped for the real
EPAD ground/thermal tie, not a routing win.

## Why NOT the wide-vip microvia escape (the key non-transfer)

tps65263's biggest structural lever — `via_in_pad_fanout="wide"` — is **mis-targeted for
adp5052 and deliberately excluded.** It stamps a microvia **F.Cu↔In1.Cu**, which works on
tps65263 because that recipe pours GND only on **B.Cu** (In1 free). adp5052 pours its **GND
plane on In1.Cu** (power planes on In2) — a F↔In1 microvia would land in the GND plane (a
short/no-op into foreign copper). So adp5052 must NOT get `_multi_rail_note` (which bundles
wide-vip); instead it opts into the safe levers individually.

Follow-up (not blocking): give the wide-vip "wide" mode the same In1-free guard the
gate-escape already has (`_poured_layers`), so In1-plane stackups fall back instead of
stamping into the plane.

## Gating (per-lever, not `_multi_rail_note`)

`_route_plan` now honors per-recipe opt-ins independently:
`_multi_rail_note` ⇒ rank-wrap + wide-vip + thermal (tps65263); `_rank_wrap_overflow` ⇒
rank-wrap only; `_thermal_via_field` ⇒ thermal only. adp5052.json sets
`_rank_wrap_overflow` + `_thermal_via_field` (NOT `_multi_rail_note`). tps65263 + every
non-flagged buck are byte-identical (verified: per-recipe flag dump + 7 unit tests).

## Result: adp5052 FR residual 12 → 8, DRC clean, standard-via manufacturable (no HDI).

Remaining 8 ≈ plane-island PVIN stitch gaps (wide_net_vias coverage) + the rank-wrap
reflow residuals (FB1/FB5/VDD) + BST1 fine-pitch escape. The plane-stitch gaps are the next
tractable angle (a `wide_net_vias` coverage fix), distinct from the companion congestion.
