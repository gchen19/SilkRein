# SR-1662 — the text-eclipse half of the selector ruler, measured over the whole corpus

**Verdict: do not adopt it alone.** The "free to adopt" premise came from a
four-fixture sample; widened to all 101 corpus fixtures the arm moves one pick,
and both blind judges prefer the sheet that ships today.

The flag exists (`scoring.SELECTOR_TEXT_ECLIPSE`, default `False`) so the next
lane can re-measure after SR-1661 without re-deriving any of this.

## What SR-1548 step 2 measured, and why it was not enough

Step 2 (PR SR-1660) decomposed the flip per detector over the **four** fixtures the
full flip moves: `detect_ink_overlaps` moved all four, `detect_overlay_short`
moved two (both worse), `detect_text_eclipse` moved **none**. SR-1662 read that as
"free to adopt" — the detector has been the production default since SR-1559, so
the selector was the one frame still blind to a label printed over a label.

A detector that moves none of the four sheets *another* detector moves is not
thereby quiet: those four were selected by the ink half's behaviour.

## Widened arm: 101 fixtures

```
python scripts/probe_1548_flip.py --fixture <fx> --arm eclipse --out rows.jsonl
```
(one process per fixture, 5-6 in parallel; ~25 min wall for the corpus, the two
expensive selections dominate).

| | |
|---|---|
| fixtures probed | 101 |
| picks moved | **2** — and one is not this arm's doing |
| errors | 0 |

* **lmr33630** — moves with the arm **off** too (`{connection_aware_orient,
  pin_anchor}` → `+bootstrap_cap`). That is the pre-existing known-red SR-1572, not
  this flag. Controlled by re-running the fixture with every detector pinned off.
* **tps56a37** — genuine: `{decap_anchor, label_outward_justify, pin_anchor}` →
  `{decap_anchor}`. Reproduced twice (365 s, 380 s).

## The mover, adjudicated

```
python scripts/adjudicate_1548_movers.py sheet --rows rows.jsonl --out <dir>
python scripts/adjudicate_1548_movers.py judge <dir>/movers.jsonl --export [--slot vlm_b]
```

| lex of tps56a37 | off (ships today) | on (eclipse arm) |
|---|---|---|
| pinned selector frame | (0, 0, 9, 12) | (0, 1, 10, 9) |
| production / adopted ruler | (2, 0, 9, 13) | **(1, 2, 11, 8)** |

By the production lex the new sheet looks like a win: one of the two
`power_glyph_on_label` LETHALs (SR-1547) is gone. **Both blind judges prefer the
old sheet** — the second judging the pair mirrored, and both naming the same
defect on the new one: a GND triangle drawn over U1 pin 8's VIN label, with the
FB label and pin numbers 2-4 buried.

## Why this matters beyond one fixture

The selector under this arm prices a text eclipse but still prices **no ink**, so
the cheapest way to satisfy it is to trade an eclipse for a glyph drawn over a
label — precisely the `power_glyph_on_label` ink (SR-1547) it cannot see. Half a
ruler can move a pick **into the other half's blind spot**, and the lex it is
optimising will not show it, because the reader lens that would show it is the
one the selector is not using.

This is the same shape as SR-1548's own finding (the full flip drops `port_labels`
because a label is ink and ink costs), one level down: adopting detectors
piecemeal changes which defect is cheapest, not how much defect there is.

## What to do next

1. SR-1661 — price a net-name label's VALUE, the blocker the ink half needs.
2. Then flip **both** halves together and re-run `--arm eclipse` plus the full
   arm. tps56a37 is the whole known cost of this half and is already adjudicated;
   if the ink half is on, the trade it makes here is visible to the selector and
   should not be chosen in the first place.
3. Keep the two flags separate until then, so the next A/B can still say which
   half moved a sheet.

Evidence: `scratchpad` rows are reproducible from the commands above; the
adjudication pair is `tps56a37__off_vs_on__b0ca1503b0d08244.png` (key
`b0ca1503b0d08244`).
