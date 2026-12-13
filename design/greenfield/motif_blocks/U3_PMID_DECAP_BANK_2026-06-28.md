# U3 C2/C3 PMID decaps — parallel BANK (2026-06-28)

**Result:** the user-flagged "decap motifs still don't work" — C2/C3 (the two PMID bypass caps, both
on `Net-(U3-Pad17)`) rendering as a staircase fan-out — is closed. They now draw as a clean parallel
**bank** (one PMID bus + one GND glyph), netlist-whole. U3 oracle now ships
`...,relocate_raked=True,decap_array=True,array_origin=outboard` → reported lex **(0,0,6,7)**.

## The gap

`_extract_decap_arrays` excluded ALL autonet decaps from the comb, so C2/C3 (a shared autonet — both
on pin17) fell back to the per-pin fan. A SHARED autonet is named after a single pad ⇒ its ≥2-decap
group is always **co-pin**: the comb ties to that one pin by a real geometric leg (no by-name binding
needed) and skips the nameless rail marker. Fix = include shared autonets in the grouping
(`motif_blocks.py`, commit `752c7f18`).

## The proximity tradeoff (user decision)

PMID (pin17) is wedged between SW/L1 and VBUS — a clean 2-cap horizontal bank can't fit within the
40 mm decoupling-proximity threshold there, so the bank sits a bus-length off the pin and trips
`critical_attach_far` ×2 (C2, C3). The oracle ranks by real lex, so it would keep the
(0,0,5,7) staircase over the (0,0,6,7) bank.

**The user chose to ship the clean bank, accepting the +1 soft** (a `critical_attach_far` on a
deliberately-banked decap is a PCB-layout-intent heuristic legitimately traded for schematic
legibility). Encoded as a **scoped, explicit exemption**, NOT a global gate weakening:

- `_oracle.score_placement` gains an optional `exempt(violation)->bool` predicate; an exempted
  violation is dropped from the RANKING lex only (the reported `diag`/lex still counts it honestly).
- `best_strategy` gains an `exempt` factory (per-strategy, from the built geom). Default `None` ⇒
  every existing path byte-identical.
- `_eval_corpus._bank_exempt` exempts `critical_attach_far` on the co-pin autonet **bank caps**
  (recomputed via the same `_extract_decap_arrays`) for `decap_array` candidates only. Lone far decaps
  (C5) and named-rail combs keep their proximity term.

So the bank's ranking lex is (0,0,4,7) (C2/C3 exempted) — beats the staircase's (0,0,5,7) — while the
cluster honestly REPORTS (0,0,6,7).

## Validation

- **U3 oracle**: winner = relocator + bank; reported **(0,0,6,7)**, netlist-whole (kicad-cli backstop
  passes). Render `kicad_mcp/renders/schematic/2026-06-28/u3-relocator-and-pmid-bank/` (0 marks).
- **Corpus eval (oracle)**: toy/U2/U5 byte-unchanged from the relocator run; `lethal=0 hard=0`. U4
  netlist gap pre-existing.
- **Byte-identity**: `decap_array` OFF and the named-rail combs (U5/U2) SHA-identical to HEAD; the
  `exempt=None` default leaves every non-bank scoring path identical.

## Follow-on (optional)

A **pin-adjacent / vertical bank origin** would let C2/C3 be both a clean bank AND within 40 mm of
PMID (no soft) — the user deferred it in favour of shipping the bank now. Until then U3 carries the
one endorsed `critical_attach_far`.
