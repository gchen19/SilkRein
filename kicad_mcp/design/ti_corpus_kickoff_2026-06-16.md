# Kickoff — TI datasheet PCB-layout corpus expansion

**Written 2026-06-16.** Entry point for continuing the TI power-converter corpus
work started in commit `ab3efde` (branch `phase19-krt-closure-kickoff`). Six TI
parts landed (TPS61088, AMS1117, TPS56A37, TPS59124, TPS546C25, TPS7H4012-SP);
this doc is the reusable prompt + standards to add more.

## Paste-to-start prompt

```
Continue expanding the TI datasheet PCB-layout reference corpus (started in
commit ab3efde).

GOAL: add TI power-converter "problem examples" that stress layout-intent
archetypes the original 3 parts (BQ25622/TPS61235/TPS25810) over-fit on.

READ FIRST (method + state):
- design/datasheet_corpus_expansion_2026-06-16.md — gap analysis, candidate
  menu, per-part status, footprint-retrieval lessons.
- design/strategic_via_stamping_scoping_2026-06-16.md — gating model: §0.5
  provenance (splice guidelines from the datasheet TEXT + figure, NOT
  figure-generalization); §1b loop-via (gate A inner-plane × gate B
  commutation-loop) vs thermal-via (gate C exposed-pad × gate D dissipation).
- design/datasheet_intent_rubric_2026-06-16.md — grade intent, not figure-match.
- Templates: tests/datasets/hand_authored_references/{tps61088,tps56a37,
  tps546c25}/ (spec + datasheet + footprint + good_placement scaffold);
  recipes in kicad_mcp/authoring/recipes/library/.

PER PART:
1. Read the datasheet Pin Functions TABLE (trust the table, not layout prose —
   real pin-number errors exist) + the Layout section. Extract numbered
   guidelines as VERBATIM quotes with page numbers -> recipe _provenance.
2. Write library/<part>.json: pin_map, companions, hot_loop (INPUT loop for a
   BUCK, OUTPUT for a BOOST), wide_nets, pours, keepout. Capture the part's
   "traps" in _notes (EPAD-not-PGND, HotRod power-pin lands, controller
   external FETs, no-VOUT-pin sensing, multiplied power pins). _status DRAFT.
3. Footprint: hand-author the .kicad_mod from the datasheet land pattern for
   NON-standard packages (underneath lands, non-uniform pinouts) — view the
   land-pattern pages with the PDF reader, transcribe pads, keep DRC-clean
   (>=0.2mm clearances), register via parse_kicad_mod -> footprint_to_catalog_entry.
   Generic catalog QFN/SOIC for standard packages; clean an LCSC hit if exact.
4. Build the neutral-palette scaffold + RENDER the footprint (solo, zoom) and
   the placement; EYEBALL against the datasheet drawing. Verify the recipe binds
   clean (bind_recipe, 0 unresolved) and the spec parses (strict=True).
5. Mark DRAFT — the hand-authored gold board is the USER's step; topology-
   faithful (not fab-exact) footprints are fine for testing, flag the fab pass.

CANDIDATES open (datasheets in tests/datasets/ + tests/datasets/phase_11/):
LMR33630 (PowerPAD buck), LM2662 (charge pump), TLV70033 (tiny LDO), TPS65263
(triple buck), + the deferred TPS546C25 multi-phase stacking.

PARALLELIZE across parts with subagents (one per part, seeded with provenance),
then verify each yourself. Commit TI files only; leave parallel ADI work untracked.
```

## Standards (the non-negotiables, learned the hard way)
- **Provenance from the TEXT, not the figure.** A figure pattern generalized into
  a rule the text never states is over-reach (caught once: TPS61235 SW-inner).
  Every layout-driving recipe field cites a quoted §-guideline + page.
- **Trust the pin TABLE over layout prose** (TPS546C25 prose says "PVIN pin 20";
  the table says 7/18/32 — a real datasheet error).
- **Hand-author footprints for underneath-land / non-uniform packages.** The
  catalog format represents any pad list; only the generic *ring-generator* can't.
  RHL0020A (2/8/2/8 edges) and WQFN-FCRLF-33 (3 underneath lands) are the worked
  examples. DRC-clean, render-and-eyeball every footprint.
- **hot_loop = INPUT for bucks, OUTPUT for boosts** (the high-di/dt loop).
- **Capture traps, mark DRAFT, don't over-claim.** Topology-faithful is the bar
  for a test run; fab-exact dimensions + gold boards are explicit follow-ups.

## Done so far (commit ab3efde)
| Part | Topology / package | Footprint | Archetype it adds |
|---|---|---|---|
| TPS61088 | boost, RHL0020A (exposed pad) | hand-authored | exposed-pad boost; thermal-via intent; A/B vs TPS61235 |
| AMS1117 | LDO, SOT-223 | generic | isolates thermal-via from loop-via (gate C×D, no B) |
| TPS56A37 | buck, HotRod VQFN-HR-10 | cleaned LCSC | HotRod power-pin lands; first plain buck; INPUT hot loop |
| TPS59124 | dual buck controller, VQFN-24 | generic QFN-24 | dual/multi-rail; external-FET; EPAD-not-PGND |
| TPS546C25 | 35A stackable, WQFN-FCRLF-33 | hand-authored (3 underneath lands) | both via gates; PMBus; multi-phase (deferred) |
| TPS7H4012-SP | rad-hard buck, HTSSOP-44 | generic HTSSOP-44 | 3-way ground isolation; multiplied pins |

Open follow-ups: fab-exact footprint dims (RHL0020A, FCRLF-33), SW-finger merge
on the FCRLF, the rotation-blind `generate_part` overlap validator, gold boards
(user), and the multi-phase stacking phase.
