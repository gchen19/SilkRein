# sch_gd SR-1548 step 2 — the ruler flip, measured: it is NOT shippable as-is (2026-09-19)

Step 1 (PR SR-1627) recorded what the selector's picks look like to two blind judges.
This is the flip itself, measured against that baseline. **Result: the naive flip
trades real HARD/LETHAL wins for label loss and text piles, and the judges split 3–2
with 2 contested. It stays OFF.** What ships here is the switch, the probes, the
adjudication lane and this record.

## The switch

`scoring.SELECTOR_INK_RULER` (default `False`) feeds `scoring.selection_lens_kwargs()`,
which now backs **seven** scorer calls in the selection / in-pipeline emission frame
(`scoring` ×5, `registry` ×1, `glue` ×2 — the seventh was found by the guard test, not
by reading). OFF reproduces the pinned pre-SR-1534 pricing exactly, so emission is
byte-identical; ON turns on `detect_ink_overlaps`, `detect_text_eclipse` and
`detect_overlay_short` together.

⚠ **The trap this cost.** The first cut edited `glue.py`'s call without adding the
import. The `except Exception` around that scorer call swallowed the `NameError`, the
gate returned a different lex, and **16 emit goldens moved** — which reads exactly like
"the refactor changed emission". Control on clean `main` was green, the merge base was
green, and a per-file bisect found it. `tests/test_selector_ink_ruler_1548.py` now fails
on a missing import and on any site that re-hardcodes the flags.

## Probe: what the flip does to the pick

`scripts/probe_1548_flip.py`, one process per fixture, 20 fixtures — SR-126's eleven, the
ten where step 1's judges prefer `{}`, and the three SR-1548's body names. The OFF pick is
the recorded combo; the ON pick is a full `select_combo` under the switch.

**7 of 20 moved.** By the adopted ruler: 5 better, 1 equal, 1 worse.

| fixture | ruler lex off → on | pinned lex off → on | select |
|---|---|---|---|
| lm2662 | (0,2,1,4) → **(0,0,0,2)** | (0,0,0,6) → (0,0,0,2) | 10 s |
| tps7h4012 | (0,4,5,23) → **(0,0,5,17)** | (0,1,4,27) → (0,0,3,19) | 19 min |
| regulator_with_fb_and_indicator | (1,1,4,2) → **(0,1,2,8)** | (0,0,3,3) → (0,0,1,9) | 4 min |
| max38641 | (0,0,2,6) → (0,0,1,5) | (0,0,1,6) → (0,0,0,6) | 45 s |
| mcu_decoupling_congestion | (0,0,12,18) → (0,0,12,17) | same | **2 h 1 m** |
| i2c_bidir_ports | (0,0,0,6) → (0,0,0,6) | unchanged | 11 s |
| same_net_doubled_wire | (0,0,1,4) → **(0,0,1,5)** worse | (0,0,1,4) → (0,0,1,5) | 14 s |

`tps59124` did **not** move, at a cost of 2 h 17 m of selection.

## The judges disagree with the lex

`scripts/adjudicate_1548_movers.py` renders each moved pick old-vs-new and runs the
SR-1554 instrument: blind, key-named views, two judges, the second seeing the pair
mirrored.

| fixture | consensus | why |
|---|---|---|
| lm2662 | **new** (medium) | old prints N_CAPM across C1 and VIN over a pin |
| max38641 | **new** (medium) | old strands L1/C2 and prints VOUT over U1's pin column |
| tps7h4012 | **new** (medium) | old clumps C6/100uF/1uF and R2/C8 into unreadable piles |
| **i2c_bidir_ports** | **old** (medium) | the new pick **loses the SCL net label** and stacks +3V3 on R3 |
| **regulator_with_fb_and_indicator** | **old** (medium) | the new pick collides VOUT onto Rfb1 and piles Rpg/10k/100nF |
| mcu_decoupling_congestion | contested | near-identical sheets |
| same_net_doubled_wire | contested | new runs the R1 net wire unlabelled past the sheet frame |

**3 new / 2 old / 2 contested.** Note `regulator_with_fb_and_indicator`: the flip clears
its LETHAL (1 → 0) and the judges still prefer the old sheet, because the new one pays
6 cosmetics of text pile. A lex-only reading would have shipped that.

## The mechanism: the ink ruler prices a NET NAME as ink

`port_labels` is dropped in **5 of the 7** movers (`i2c_bidir_ports`,
`max38641`, `same_net_doubled_wire`, `tps7h4012`, `mcu_decoupling_congestion`). A port
label is text, text is ink, ink overlaps cost — so the cheapest way for the selector to
satisfy the new ruler is to stop naming nets. On i2c_bidir_ports the judges caught
exactly that: the SCL label is gone.

That is the opposite direction from SR-1001 / SR-1465 (a wire-rendered net should keep the
name the caller declared), and it is a ruler defect, not a selector defect: the ruler
counts the label's cost and nothing counts its VALUE.

### Which detector does it — decomposed

`probe_1548_flip.py --arm {ink,eclipse,overlay}` on four light movers:

| fixture | `ink` alone | `eclipse` alone | `overlay` alone |
|---|---|---|---|
| i2c_bidir_ports | **moves, −port_labels** | no move | no move |
| lm2662 | **moves, −comb_planner −port_labels** | no move | moves, −comb_planner +orient/derake |
| max38641 | **moves, −port_labels −joint_power_annotation** | no move | no move |
| same_net_doubled_wire | **moves, −port_labels −power_avoid_wires** | no move | moves (worse: (0,0,1,4)→(0,0,2,6)) |

* `detect_ink_overlaps` is the whole label-dropping effect: it reproduces every
  `port_labels` drop on its own.
* `detect_text_eclipse` moves **nothing** — SR-1559's production default is free to adopt
  in the selector.
* `detect_overlay_short` moves two fixtures and makes both worse.

⚠ Method caveat: in the single-detector arms the patched kwargs were still active while
the two emits were built, so those rows' lex numbers are not comparable with the full
arm's (max38641 reads cosmetic 9 there vs 6 in the full row). Their **pick movement** is
what they measure, and that is what the table reports.

## What SR-1548 should do next

1. **Adopt `detect_text_eclipse` in the selector now** — it is measured to move no pick
   on this subset and it is already the production default (SR-1559). Cheap, safe, and it
   closes a third of the split `test_cross_consumer_lethal` records.
2. **Do not adopt `detect_ink_overlaps` until a label's value is priced.** Options, in
   the order I'd try them: exempt a net-name label from ink pricing when it is the only
   thing naming that net; or give the selection objective a naming term so dropping
   `port_labels` costs something; or hold `port_labels` fixed across the sweep and let
   ink pricing choose everything else. Each needs the same probe + adjudication.
3. **`detect_overlay_short` needs its own lane** — two movers, both worse.
4. Re-run the 20-fixture probe after any of the above; a full 101-fixture sweep costs
   roughly a day of box time (tps59124 alone is 2 h 17 m, mcu_decoupling_congestion 2 h),
   so it belongs in a nightly, not an interactive session.

## Re-run

```bash
cd kicad_mcp
python scripts/probe_1548_flip.py --list judge_empty          # the fixture sets
python scripts/probe_1548_flip.py --fixture lm2662 --arm full --out rows.jsonl
python scripts/adjudicate_1548_movers.py sheet --rows rows.jsonl --out <dir>
python scripts/adjudicate_1548_movers.py judge <dir>/movers.jsonl --export [--slot vlm_b]
python scripts/adjudicate_1548_movers.py judge <dir>/movers.jsonl --ingest <answers>
python scripts/adjudicate_1548_movers.py report <dir>/movers.jsonl
```
