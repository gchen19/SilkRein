# sch_gd — placement-track scout: can a targeted cap clearance drive pin-text crowd → 0?

**2026-05-30, session 3 (after the pin-text-crowd metric fix `0d27c64`).** The
honest metric now measures foreign-glyph-over-pin-text crowd (gold = 0 on all 8;
ours 4–14 mm²). User chose "scout the placement track first." This is the scout
result — MEASURED. FOUR levers were tried; ALL killed. Verdict at the bottom.

## The crowd is HETEROGENEOUS (per-fixture crowding glyph)
From `pintext_crowd_probe` (new metric term counts body/power/free_text;
label-over-pin-text is already counted by the scorer as LABEL_OVER_PIN_TEXT):

| fixture | dominant crowd glyph | new-term crowd mm² |
|---|---|---|
| four_sided | **power_symbol** (VCC glyphs) | 9.79 |
| mcu | **power_symbol** | 3.69 |
| bq25622 | **free_text** (value annotations) | 4.49 |
| crystal_rotated | **free_text** | 6.05 |
| dual_ldo | label (already counted) | 0 |
| signal_bus | label (already counted) | 0 |
| opamp | label (already counted) | — |

Three different placement mechanisms own the three crowd kinds:
- **power_symbol** → the power-symbol placer (places a VCC glyph at the cap's
  power pin; if the cap is near the IC, the glyph lands on the IC pin band).
- **free_text** → the cap's own Value text; moves with the cap body.
- **label** → net labels; handled by label placement, already scored.

## Sweep result (`scripts/clearance_sweep_20260530.py`)
Two existing levers: `refine_cap_clearance_mm` (legibility_refine push, default
3.81) and `DECOUPLER_PROXIMITY_MM` (placement constant, default 6.0). Lex
lethal/HARD must hold vs default.

- **bq free_text crowd → 0 CLEANLY** at clear=11.4 (lex held [0,0,10,7], cost
  53→44). The one clean win in the sweep.
- **proximity↑ is a NO-GO**: prox=9/12 cascades — HARD on four_sided
  ([0,0,…]→[0,1,…]), SOFT 10→22 on bq, SOFT 0→3 on signal_bus.
- **power_symbol crowd (four_sided 9.79, mcu 3.69) is NOT cap-push-addressable**
  — clear=7.6/11.4 leave it unchanged. Only `power_glyph_refine` (opt-in)
  reduces it (four_sided 9.79→5.47).
- **crystal free_text crowd is stuck at 6.05** under every lever, AND a bigger
  clearance REGRESSES its SOFT 7→8.

## Lever 1 ⛔ — power_avoid_pin_text (SOFT band in the power placer): NO-OP
Built it (SOFT "pintext" band in the power-placer occupancy, mirroring
power_avoid_wires). A/B across all 8: **byte-identical OFF vs ON — zero effect.**
Instrumented the placer (`PWR_DEBUG`); two confirmed blockers:
1. **Forced fallback-to-pin.** On a dense 4-sided chip many glyphs find NO
   hard-clear stub in any tier → `chosen_sym is None` → placed AT the bare pin
   (`sym_at == at`, e.g. four_sided GND at (142.24,104.14)). The SOFT tiebreak
   only ranks candidates WITHIN a clear tier, so it never runs for these — and
   these are the crowd.
2. **Footprint-model blindness.** The placer models a glyph as `_pwr_footprint`
   = glyph_half + Value-text extending ALONG OUTWARD (deliberately, to keep the
   dense GND banks byte-stable). So for a bottom pin the modeled box sits BELOW
   the pin (outward) while pin-text extends UP into the body (inward) — they
   don't overlap in the placer's model even though the real scored
   `power_symbol_bbox` does. Hence `pintext_hits=0` everywhere.
Reverted; glue.py byte-clean.

## Lever 2 ⛔ — cap clearance (gate guard + reach on legibility_refine): CASCADES
Implemented (a) a total-SOFT-not-rising guard on `legibility_refine`'s accept
gate and (b) a mult=3.0 clearance candidate (~11.4 mm reach). Measured all 8: bq
crowd DID clear (4.49→0) but its **total SOFT regressed 10→16** — even WITH the
guard. Root cause: `legibility_refine` (glue.py:1723) runs BEFORE `wire_hygiene`
(glue.py:1768); when the pass displaces a cap 11.4 mm, its `_score` sees soft
held, but wire_hygiene THEN re-routes the displaced cap's longer wire and adds
soft the pass's gate never saw. **The gate can't guard a cascade downstream of
the pass.** mult=3.0 also conflicts globally (helped dual_ldo, cascaded bq).
Reverted.

## Lever 3 ⛔ — annotation-avoid-pin-text (serializer): win-one-regress-one / no-op
The cascade-free idea: move JUST the cap's VALUE text off the IC pin column
(serializer `_annotation_overrides`), not the cap → no wire change. Two variants:
- **v1 (pin-text in the annotation occupancy):** bq free_text crowd **4.49→0,
  lex held** (clean win!) BUT crystal_rotated **SOFT 7→10** — adding pin-text to
  `occ` perturbs the side-search for parts that relocate due to a REAL (body/
  power) collision, landing them on a wire/label SOFT (the placer has no
  score-gate).
- **v2 (surgical: occ kept pin-text-free; intercept ONLY a default that's occ-
  clear-but-pin-text-dirty, relocate ONLY to a fully-clear side, else keep
  default):** crystal regression GONE — but bq win ALSO gone (NO-OP). bq's cap
  has NO fully-clear annotation side (it's boxed in); v1's win came only from
  BROAD annotation churn that happened to open space — the same churn that
  regressed crystal.
So v1 wins bq but regresses crystal; v2 is safe but does nothing. Reverted;
serialize.py clean.

## FINAL VERDICT — placement track (4 levers measured, all killed)
power_avoid_pin_text (no-op), cap-clearance (downstream cascade), annotation v1
(regresses crystal) / v2 (no-op). EVERY local serializer/placer lever fails the
same way: the dominant crowd (power_symbol, four_sided/mcu) is forced-position;
cap displacement cascades downstream of the pass's gate; annotation relocation
has no score gate. **Pin-text crowd is conclusively JOINT-PLACEMENT-BOUND** — it
needs the placer to position cap + its wire + its glyph + its annotation together
with pin-band-aware spacing and a global score gate, not a post-hoc local nudge.
The honest metric (shipped, 0d27c64) correctly MEASURES the gap (gold 0 vs ours
4–10 mm²); closing it is a solve_layout-scale investment, not a quick win.

Scripts: `scripts/{clearance_sweep,pintext_crowd_probe,density_probe,
breakdown_probe,pintext_geom_probe,power_pintext_ab,render_triples,
render_all8_session3}_20260530.py`.
