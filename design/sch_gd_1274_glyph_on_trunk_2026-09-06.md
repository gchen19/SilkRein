# SR-1274 — the rescue's 2 wofp are one glyph on its own trunk, and three fixes that did not hold

**2026-09-06.** SR-1274 is PARKED, not fixed. The diagnosis below is solid and
invalidates the issue's own two proposed remedies; three implementations were
measured and each traded one collateral for another. Written so the next
attempt starts from the map instead of the premise.

## 1. What the defect actually is

SR-1274 says `label_outward_justify` "buys 4 `label_over_pin_text` by paying 2
`wire_over_pin`", and proposes either re-anchoring the wires the outward label
drags, or declining per-label (SR-985 salvage). **The lever does not drag a wire
over a pin.**

`detect_wire_hygiene.foreign_pin_locs` on the candidate returns **two identical
entries** — same wire, same pin, same point:

```
{"wire": 21, "a": [90.17,109.22], "b": [95.25,109.22],
 "pin": "#PWR_VCC.1", "at": [92.71,109.22]}   x2
```

At that point sit **two co-located symbols**: `power:VCC` and `power:PWR_FLAG`,
the pairing CLAUDE.md requires for ERC's `power_pin_not_driven`. Each registers
a PIN_TIP, so **one wire crossing one anchor scores 2**.

And `(90.17 + 95.25) / 2 = 92.71` exactly — the glyph sits at the wire's
**midpoint**. With the lever on, the VCC glyph lands at `(97.79, 109.22)`,
strictly inside its own trunk `95.25 → 100.33`; the incumbent lifts the same
glyph clear at `y = 114.3`.

### Why both "Wanted" options are mis-aimed

* **Per-label salvage cannot work.** The 4 labels bought are `D0..D3` over pin
  numbers `1..4` on ONE connector at **x ≈ 206**. The pin paid at is a VCC glyph
  at **x ≈ 92**. Declining any subset of those labels does not move a glyph
  114 mm away.
* **"Re-anchor the wires the outward label drags"** describes something that is
  not happening — no label drags this wire.

### The pass that should own it returns before looking

`_relocate_pierced_glyphs` (SR-247) gates on `wire_through_own_power_body`. There
is no body pierce here: the wire runs along the glyph's box **edge**, so
`_glyph_pierce_run_pen` correctly reports pen ≈ 0. The defect is one level more
basic — the glyph's **pin** sits mid-span — and nothing looks for that.

## 2. Three attempts, and what each measured

Every attempt fixed the target. All are recorded because the *failures* are the
information.

| # | trigger | target | collateral |
|---|---|---|---|
| 1 | `sym_at` vs `geometry.wires` (a PROXY) | wofp 2→0 ✅ | 3 goldens moved: `debug_header_bdm26` + `tps61088` genuinely improved (wofp 1→0), **`timer_555_pwm` moved 19 emit lines for wofp 0→0** |
| 2 | detector-faithful: pool `Kind.PIN_TIP` + `emitted_segments` | wofp 2→0 ✅ | those 3 freed, but **`bq25622` soft/cosmetic (11,11) → (11,13)** and the same on `tps56a37` — a real tier rise against a recorded floor |
| 3 | attempt 2 + guard the COSMETIC tier in acceptance | ✗ **target's own golden fails** | 5 failures |

**Attempt 1's lesson**: a proxy that "looks equivalent" to the metric is not.
The pass optimised the proxy and relocated glyphs for no measurable gain. Only
the gate train's collateral goldens exposed it.

**Attempt 3 is the informative one.** Guarding cosmetics breaks the target,
which means **the relocation this fix depends on cannot be had without spending
a cosmetic** under the pass's acceptance model. Widening the trigger and
tightening acceptance are therefore in direct tension: `_relocate_pierced_glyphs`
was built for body pierces, where that trade is already sanctioned.

## 3. Where the fix belongs instead

Not in the relocate pass. The glyph should never have been placed on the trunk —
`(97.79, 109.22)` was chosen by the upstream **power-glyph placement**, and the
incumbent's own build puts the same glyph at `y = 114.3`. A placer that refuses
an on-wire anchor produces no relocation, no acceptance trade, and no cosmetic
spend. Filed as **SR-1503**; it is a bigger blast radius than this issue but it
is the honest home.

## 4. What holds regardless

Measured on `bus_with_third_consumer`, all reproducible from
`kicad_mcp/scratchpad/probe_1274_reproduce.py`:

* the incumbent ships **4** `label_over_pin_text` (diagnose lens) — real drawn
  text: `model_pin_numbers` is scoped to `names_hidden and not numbers_hidden`,
  so the number is the only text KiCad draws at those pins;
* `+label_outward_justify` is **clean on the floor lens** (`{}`) and better on
  every kind the floor reads (`structural_pin_label` 1→0, `sub_threshold_graze`
  5→3);
* it is declined **solely** on wofp 0→2, and those 2 are the single graze above.

⚠ The lex figures in SR-1274's own table have drifted since it was written —
**SR-1290** flipped `drop_hidden_pin_names`, so the incumbent's `(0,0,17,7)` is now
`(0,0,0,2)`. The SOFT tier that moved was phantom. The wofp column, which is
what the decision turns on, is unchanged.

## 5. Corrections to intermediate readings (so they are not repeated)

* `score_schematic` reports **no** wire-over-pin on either arm; the
  exemption-free `detect_wire_hygiene` reports 2 on **both** the guard frame and
  the ship frame. There is **no** selection-vs-ship frame mismatch here, and
  `pierce_clear=True` does not remove them — I suspected both and was wrong.
* `diagnose` did **not** miss SR-1290; it gets `drop_hidden_pin_names=True` like
  everything else.
* The pass's `relocated` counter reads 0 even when it demonstrably relocates —
  it is incremented on one acceptance branch only. Do not reason from it.

## 6. Process notes worth more than the code

* **Do not run a gate train while still iterating.** Two trains (~7 h and
  ~3.9 h) were invalidated: one because product files changed under it, one
  because the WSL checkout was swapped under a running registry group. CLAUDE.md
  says not to edit product files during a train; swapping the checkout is worse.
* **A WSL train is not a local train.** `kicad-cli` is **10.0.4** there against
  **10.0.0** here — fine for attribution (base and fix run in the same
  environment) but not a substitute for a local/CI green on a golden-touching
  change.
* The clean WSL run's non-`main` groups all passed on attempt 2: floor 66,
  legacy 220, scaffold 250, registry 109 (3 h 54 m).
