# SR-2577 — three legality checks join the fab veto from round 8 (2026-11-16)

**Decision (owner, on the issue):** `fab.violations`, `placement.courtyard_overlaps` and
`placement.pad_conflicts` join the PCB fab-legal veto from the next round onward. Past rounds
are annotated, not re-scored. Precondition: check the JLC 4-layer profile's 0.3 mm minimum
drill against JLCPCB's published capability before writing the drill finding down.

**What came out of implementing it:**

1. The veto is extended from **round 8** (`harness/fab_veto.py`, `EXTENDED_FROM_ROUND = 8`).
   Rounds 1–7 keep the rule they were scored on, and re-deciding all 160 recorded PCB pairs
   from the committed summaries reproduces every recorded veto and final.
2. **The 0.3 mm drill floor was wrong, and the profile is fixed in the same change.** JLCPCB
   publishes 0.15 mm as the minimum via hole and treats 0.2 mm as standard in a via of 0.45 mm
   or more. Fable's daq_node A (88 vias, 0.45 mm / 0.2 mm) is fab-legal. So is Opus's
   rp2040_min A (4 such vias).
3. **Round 7's two courtyard overlaps are not overlaps.** `check_placement` compares the
   bounding box of each courtyard; C7 and C11 sit in the corner notch of the QFN-56 courtyard,
   0.37 mm clear of the drawn outline, and KiCad's own `courtyards_overlap` does not fire. The
   veto counts a courtyard overlap only when KiCad's exact test confirms it.
4. **No past verdict changes, so no past verdict carries a violation note.** Under the columns
   as SR-2546 first reported them, 29 recorded pairs would have had a different veto and 12 a
   different final; all 29 rest on (2) or (3). They are listed below, and rounds 6 and 7 carry
   a note saying their veto wins stand.

No API call was made, no board was routed, and no ballot was bought.

## The rule, and where it changes

| rounds | a board is fab-legal when |
|---|---|
| 1–7 (recorded) | the netlist is exact, KiCad DRC has 0 errors and 0 unconnected items |
| 8 onward | the above, and `fab.violations` = 0, `placement.pad_conflicts` = 0, and no confirmed courtyard overlap |

When exactly one board of a PCB pair is fab-legal it wins the pair before the panel is read;
both the panel's pick and the final are reported, as before.

- `harness/fab_veto.py` holds both rules behind one function, `fab_legal(summary, round_no)`.
  The round has no default and must be an integer, so a re-run of an old round cannot pick up
  the new rule by omission and a new round cannot forget it.
- `analyze.py` … `analyze_r7.py` are untouched: they carry the rounds-1–7 rule inline, as they
  were committed before their ballots were read. A test holds that they do not read
  `fab_veto`, and that `fab_legal(summary, 1..7)` equals that inline rule on every committed
  `eval_summary.json`.
- A round-8 script (`analyze_r8.py`, when round 8 is pre-registered) must import `fab_veto`,
  state `ROUND = 8`, and not carry the old rule inline. A test refuses a copy of
  `analyze_r7.py` under the new name on all three counts.
- `harness/evaluate.py` writes `summary.json["fab_veto"]`: the courtyard confirmation, and how
  the board reads under both rules (`rounds_1_7`, `from_round_8`, each with the failed
  checks). The analysis script picks by its own round number; `evaluate.py` never decides.
- **An unmeasured check is not a pass.** From round 8 a board whose summary lacks one of the
  three columns (a ruler raised, or the summary predates SR-2546) is not fab-legal, and the
  reason reads "not measured".

## Precondition: the JLC drill floor

`validate_against_fab` scans a routed board for vias drilled under the profile's
`min_via_drill_mm`. All four `jlcpcb_*` standard profiles share one floor table, which said
0.30 mm and cited JLCPCB's capabilities page without a row.

**Read from the primary source** — `https://jlcpcb.com/capabilities/pcb-capabilities`, the
page's own HTML fetched and read on 2026-11-16, section "Drilling":

- "Min. Via hole size/diameter: 0.15/0.25mm"; per layer count: "1-layer (NPTH only): 0.3 mm
  hole size / 0.5 mm via diameter", "2-layer: 0.15mm hole size / 0.25mm via diameter",
  "Multilayer: 0.15 mm hole size / 0.25 mm via diameter".
- "① Via diameter should be 0.1mm(0.15mm preferred) larger than Via hole size."
- "② Preferred Min. Via hole size: 0.2mm"
- "③ 0.1mm or 0.15mm hole size with any size via diameter, and 0.2mm or 0.25mm hole size with
  via diameter less than 0.45mm, will cost more."
- "Drill Diameter … 2-layer: 0.15 – 6.3 mm … Multilayer: 0.15 – 6.3 mm".

A fetch-and-summarise pass over the same page gave the same rows; the quotes above are from
the HTML itself.

So 0.30 mm is the published via-hole minimum only for 1-layer boards. For 2 layers and up, the
smallest via hole at the standard price is 0.20 mm in a via of at least 0.45 mm. The profiles
are documented as the standard process, not the extra-cost tiers, so:

- `_JLC_FLOORS["min_via_drill_mm"]`: 0.30 → **0.20** (`min_via_diameter_mm` was already 0.45).
- `min_hole_mm` stays 0.30. It is what the emitter's `min_through_hole_diameter` and the
  netclass via drill are derived from (`max(min_via_drill_mm, min_hole_mm)`), so no emitted
  project or board changes.

**Not verified:** the price itself (the "will cost more" line is the capabilities page's, not a
quote); whether the profile's 0.13 mm annular ring is JLCPCB's number for a via (a 0.45 / 0.2
via has a 0.125 mm ring, and note ① asks only for 0.05 mm); JLCPCB's other profile rows.
`validate_against_fab` does not check the "0.2 mm hole needs a 0.45 mm via" pairing: on these
boards every 0.2 mm via is 0.45 mm or larger.

Every committed via drilled under 0.30 mm:

| board | vias (size / drill) | DRC err / open | fab violations at 0.30 | at 0.20 |
|---|---|---|---|---|
| runs/rp2040_min/B | 6 × 0.545 / 0.2 | 8 / 24 | 6 | 0 |
| runs/rp2040_min/C | 6 × 0.545 / 0.2 | 7 / 8 | 6 | 0 |
| **runs_r3/daq_node/A** (Fable's A) | 88 × 0.45 / 0.2 | 0 / 0 | 88 | 0 |
| runs_r3/daq_node/Br | 10 × 0.545 / 0.2 | 12 / 4 | 10 | 0 |
| runs_r3/daq_node/E | 4 × 0.545 / 0.2 | 4 / 82 | 4 | 0 |
| **runs_r3/rp2040_min/A_opus** | 4 × 0.45 / 0.2 | 0 / 0 | 4 | 0 |
| runs_r3/rp2040_min/E | 2 × 0.545 / 0.2 | 2 / 1 | 2 | 0 |
| runs_r3/rp2040_min/E_haiku_rebuilt | 8 × 0.545 / 0.2 | 11 / 38 | 8 | 0 |
| runs_r3/rp2040_min/E_opus | 3 × 0.545 / 0.2 | 4 / 6 | 3 | 0 |
| runs_r4/rp2040_min/E_sonnet | 24 × 0.25 / 0.15 | 633 / 4 | 24 | 24 |
| runs_r7/daq_node/E_sonnet | 3 × 0.25 / 0.15, 12 × 0.3 / 0.15 | 795 / 3 | 16 (15 vias + 1 track) | 16 |

The two boards that still fail the fab scan drill 0.15 mm, which JLCPCB lists as extra-cost;
both already fail DRC.

## Courtyards

Two questions were asked: does `placement.courtyard_overlaps` measure real overlap on these
boards, and were any of them built before the catalog footprints had courtyards (SR-2116,
SR-2657, SR-2716)?

**Boards without courtyards: not an issue here.** 5 of the 3,483 parts on the 67 measurable
boards have no drawn courtyard (`runs_r3/rp2040_min/A_haiku`: 1; `runs_r4/daq_node/E_fable`:
4), and none of the five is in a reported overlap. `check_placement` makes a courtyard for
such a part from its pads plus 0.25 mm; an overlap on one of those is classed
`not_assessable` and never counted. No recorded board needs that class.

**The column over-counts on a notched courtyard.** `check_placement` takes the bounding box of
a footprint's courtyard graphics. The QFN-56 courtyard is drawn as a 20-segment outline with
its four corners cut back (±4.13 mm only for |y| ≤ 2.95; ±3.75 up to 3.75; ±2.95 beyond). On
round 7's Opus rp2040_min, C11's courtyard starts 4.12 mm from U1's centre, in the band where
the outline reaches 3.75: **0.37 mm clear, reported as a 0.01 mm overlap.** C7 is its mirror
image.

KiCad agrees. On that board (project rule `courtyards_overlap` at its default, `error`), C11
moved toward U1 by 0.01, 0.02, 0.05, 0.1 and 0.3 mm gives no `courtyards_overlap` (0.1 mm and
up do raise pad clearance errors); moved by 1.0 mm it does.

So the veto does not read the raw column. `fab_veto.record` runs KiCad's `courtyards_overlap`
on a copy of the board whose project has that rule forced to `error` (a project may carry it
at `ignore`), and classes every overlap `check_placement` lists:

| class | meaning | counts in the veto |
|---|---|---|
| `real` | KiCad's exact test names the pair | yes |
| `bbox_artefact` | both courtyards drawn, the exact test does not fire | no |
| `not_assessable` | a part of the pair has no drawn courtyard | no |

A summary that has no such record falls back to the raw column, which can only be stricter.
This is a narrowing of the decision as worded ("`placement.courtyard_overlaps` joins"), made
because the column as it stands would veto a legal board. The confirmation costs one
`kicad-cli pcb drc` per board.

Every committed board with a nonzero column (the full table is
`judging/veto_2577/tables.md`):

| board | DRC err / open | fab violations | courtyard overlaps (bounding box) | KiCad-confirmed | pad conflicts |
|---|---|---|---|---|---|
| runs_r3/afe4ch/E_haiku | 1573 / 47 | 0 | 861 | 199 | 1290 |
| runs_r3/afe4ch/E_sonnet | 5 / 0 | 0 | 7 | 5 | 0 |
| runs_r4/afe4ch/E_haiku | 16 / 2 | 0 | 9 | 9 | 4 |
| runs_r4/rp2040_min/E_haiku | 1691 / 93 | 0 | 780 | 199 | 1163 |
| runs_r4/rp2040_min/E_sonnet | 633 / 4 | 24 | 4 | 4 | 3 |
| runs_r5/rp2040_min/E_opus | 0 / 2 | 0 | 1 | **0** | 0 |
| runs_r6/rp2040_min/E_sonnet | 1 / 43 | 0 | 2 | 1 | 0 |
| runs_r7/afe4ch/E_sonnet | 3 / 0 | 1 | 0 | 0 | 0 |
| runs_r7/daq_node/E_sonnet | 795 / 3 | 16 | 7 | 7 | 1 |
| **runs_r7/rp2040_min/E_opus** | 0 / 0 | 0 | 2 | **0** | 0 |

`runs_r3/afe4ch/A_haiku` could not be measured (42 footprints, no pads); it fails the
rounds-1–7 rule already. Every confirmed overlap and every pad conflict is on a board with DRC
errors: on these 68 boards the extended veto and the DRC-only veto pick the same legal set.
That is a statement about these boards, not about the checks. A project that set
`courtyards_overlap` to `ignore`, or a board with a 0.1 mm track KiCad's project rules allow,
is what the extension is for.

## Past rounds: annotated, not re-scored

`harness/veto_sweep.py` measures every committed board and re-decides every recorded PCB
verdict: rounds 1–7 (124 pairs) and the two re-judges that carry a veto (SR-2180 on round 5,
SR-2541 on rounds 6/7; 36 pairs).

- Rounds-1–7 rule on the committed summaries: the recorded veto and final are reproduced on
  **160 of 160**.
- Extended rule: the veto changes on **0** pairs, the final on **0**.

**With the columns as SR-2546 first reported them** (a 0.30 mm via-hole floor; the bounding-box
courtyard count) the veto would have changed on 29 recorded pairs and the final on 12. This is
the reading SR-2577 was decided on, and none of it survives the two checks above. The 12 finals:

| round | caller | circuit | pair | panel | recorded final | would have read | board, check, count | survives? |
|---|---|---|---|---|---|---|---|---|
| r4 | Opus | rp2040_min | E4 vs A | E4 | A (veto) | E4 | Opus rp2040_min A: 4 vias 0.45 / 0.2 | no: legal drill |
| r4 | Opus | daq_node | E4 vs Fable's A | E4 | A (veto) | E4 | Fable daq_node A: 88 vias 0.45 / 0.2 | no: legal drill |
| r4 | Fable | daq_node | E4 vs A | E4 | A (veto) | E4 | same board | no |
| r4 | Sonnet | daq_node | E4 vs Fable's A | E4 | A (veto) | E4 | same board | no |
| r5 | Opus | daq_node | E5 vs Fable's A | TIE | A (veto) | TIE | same board | no |
| r6 | Fable | daq_node | E6 vs A | TIE | A (veto) | TIE | same board | no |
| r6 | Opus | daq_node | E6 vs Fable's A | E6 | A (veto) | E6 | same board | no |
| r6 | Sonnet | daq_node | E6 vs Fable's A | E6 | A (veto) | E6 | same board | no |
| r7 | Fable | daq_node | E7 vs A | E7 | A (veto) | E7 | same board | no |
| r5 re-judge (SR-2180) | Opus | daq_node | E5 vs Fable's A | E5 | A (veto) | E5 | same board | no |
| r6/r7 re-judge (SR-2541) | Fable | daq_node | E7 vs A | E7 | A (veto) | E7 | same board | no |
| r6/r7 re-judge (SR-2541) | Sonnet | daq_node | E7 vs Fable's A | E7 | A (veto) | E7 | same board | no |

The other 17 would have had a different veto and the same final (the panel agreed with it).
Two boards account for 27 of the 29: Fable's daq_node A (88 vias at 0.2 mm) and Opus's
rp2040_min A (4). The remaining two are round 7's Opus rp2040_min E7 against its E6
(recorded pair and its SR-2541 re-judge): the 2 bounding-box overlaps would have removed a veto
win the panel agreed with. All 29 are in `judging/veto_2577/tables.md`.

The two verdicts SR-2577 named:

- **Fable daq_node arm A, veto wins in rounds 6 and 7 — stand.** The 88 vias are 0.45 mm with
  a 0.2 mm hole, inside JLCPCB's published standard range.
- **Round-7 Opus rp2040_min, 2 courtyard overlaps — not overlaps.** Bounding-box artefacts;
  the board is fab-legal under the extended rule.

`RESULTS_R6.md`, `RESULTS_R7.md` and `RESULTS_LAYOUT_RULERS_2546.md` carry a note to this
effect beside the result.

## Files

- `harness/fab_veto.py` — the rule, the cut-over round, the courtyard confirmation.
- `harness/veto_sweep.py` — `measure` (about 12 minutes for 68 boards at `--jobs 4`) and
  `report`.
- `judging/veto_2577/rows.json`, `tables.md` — the sweep's rows and its report, verbatim.
- `kicad_mcp/tests/test_fab_veto_2577.py`.

## Not done

- `check_placement`'s bounding-box courtyard comparison is not fixed; the veto works around
  it. The tool itself still reports these pairs to an agent that calls it (SR-2779).
- No round-8 pre-registration or `analyze_r8.py` is written here.
- The ruler gaps SR-2577 lists (connector-to-edge, crystal distance, every-capacitor decap
  distance, length-weighted rail width) are untouched.
