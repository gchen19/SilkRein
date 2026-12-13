# SR-2180 — what the trace-geometry line in `judge_pcb.md` changes (re-judge under the amended prompt)

SR-2145 (PR SR-2149, 566a0375) added one line to priority 3 of `prompts/judge_pcb.md` — tracks "bend at 45° or in
curves rather than orthogonal jogs", "connectors on the board edge", "a ground pour is not a merit in itself" —
the criterion the engineer used in the SR-2139 anchor ballot and the prompt had not named. Round 5 (SR-2005) had
already been judged under the old wording, so amendment 2 never applied to a round. This re-judges every PCB
pair whose old-prompt D1 ballots are recorded, under the new prompt, with the same sealed keys and the same
images, and reads old against new. Schematic pairs are untouched (that prompt is unchanged).

- Round 4: the 22 PCB pairs of `judging/r4/key.json` (3 of them the original jittered controls) as the
  PCB-only batches `~/silkroute-eval-data/r4_pcb_pairs/batch{1,2}` (symlinks into `r4_pairs`), plus the 3
  pixel-identical PCB controls of `r4_pairs/identical/batch1`. Old prompt: `judging/r4_api/run_a` + `d1_m`
  (+ `ctrl_identical`, `ctrl_identical2`). New prompt: `judging/r4_api/p2_std` + `p2_mir` (+ `p2_ctrl_std`,
  `p2_ctrl_mir`).
- Round 5: `judging/r5/pairs/{primary_pcb,secondary_pcb}` (13 pairs each, 4 identical controls each; the
  composed images survive in the round-5 session's scratchpad and match the committed keys and manifests
  byte for byte; copied to `~/silkroute-eval-data/r5_pairs`). Old prompt: `judging/r5/ballots/<root>/{std,mir}`.
  New prompt: `judging/r5_api_p2/<root>/{std,mir}`.
- Instrument: D1 as the skill says — Opus / Sonnet-mirrored / Fable and the mirror set, effort high, one pair
  per request, `--max-usd` on every run. Every new run's `api_run.json` carries `system_sha256.pcb =
  b46e20ac…` (old: `ec030c4d…`). 306 ballots, 0 failures, **$6.36** (cap $15).
- Analyses: `judging/r4_api/p2_analysis.md`, `judging/r5_api_p2/analysis.md` (verbatim `analyze_designs.py`,
  `judge_report.py`, `analyze_r5.py` output; the pair labels `analyze_designs.py` prints for the round-5 roots
  are round-4 names and are wrong there — read the round-5 roots through `judge_report.py`).

## Headline

**The line is read, and it moves close calls, not verdicts.** The judges' reasons mention trace geometry
(45°, orthogonal, diagonal, right-angle) in 47 % of round-4 reasons under the new prompt against 16 % under the
old, and 37 % against 22 % on round 5. The panel's verdict changes on 4 of 22 round-4 PCB pairs (2 opposite
sides, 2 TIEs resolved) and on 4 of 18 round-5 PCB pairs (0 opposite sides, 4 TIE moves). No gate changes
state: the round-4 gate goes from 1 to 2 of 14 (threshold 7), the round-5 gate stays at 2 of 14 with a
different second cell. The engineer's anchor is matched exactly as often as before (7 of 13 PCB pairs). The
controls stay clean: 0 false preferences on 11 identical controls and the 3 jittered ones, every judge, both
orders.

## Round 4 — 22 PCB pairs (19 real + 3 jittered controls), old prompt vs new

| | agree (of 22) | opposite side | position consistency old → new | TIEs old → new |
|---|---|---|---|---|
| panel | 18 | 2 | — | 4 → 2 |
| Opus both orders | 19 | 2 | 18/22 → 20/22 | 3 → 1 |
| Sonnet both orders | 16 | 2 | 12/22 → 14/22 | 7 → 5 |
| Fable both orders | 16 | 0 | 18/22 → 18/22 | 3 → 3 |

The four panel changes (frame = the drawing as composed):

| pair | cell | old | new | what moved |
|---|---|---|---|---|
| b2_pair_14 | afe4ch pcb E4_opus vs A_opus | A_opus | **E4_opus** | Opus flips to E4, Sonnet stays E4, Fable A → TIE. A gate cell: E4 ≥ A goes from 0 to 1 here. |
| b2_pair_11 | rp2040_min pcb E vs E4 | E4 | **E** | Sonnet flips to E, Fable already E, Opus stays E4. |
| b1_pair_10 | afe4ch pcb E4_sonnet vs A_sonnet | TIE | **E4_sonnet** | Sonnet and Fable to E4_sonnet, Opus to A_sonnet. The engineer's call (SR-2139: "vertical/horizontal wiring is nonconventional instead of shortest path"). |
| b2_pair_12 | afe4ch pcb E4_sonnet vs E_sonnet | TIE | **E_sonnet** | Fable TIE → E_sonnet joins Opus. The engineer said TIE. |

Round-4 gate (E4 ties or beats A, 14 cells, schematic 7 unchanged at 0): **1 → 2 of 14**. Still not met,
and the two cells are the two Sonnet/Opus afe4ch PCBs where the old panel was already even.

## Round 5 — 18 real PCB pairs + 8 identical controls, old prompt vs new

Panel agreement 10 of 13 on the primary set and 12 of 13 on the secondary, 0 opposite sides. Per judge: Opus
12/13 and 12/13, Sonnet 9/13 and 11/13, Fable 9/13 and 12/13; opposite-side changes: Opus 0, Sonnet 1 (b1_pair_04,
Fable rp2040_min, panel A either way), Fable 1 (b1_pair_07, the Opus afe4ch pair below). Position consistency: Fable 9/13 → 13/13 on the primary set; Opus and Sonnet up by one each.

| set | pair | cell | old | new |
|---|---|---|---|---|
| primary (E5 vs A) | b1_pair_05 | Fable afe4ch pcb | TIE | **A** (Opus, Fable both orders; Sonnet E5) |
| primary | b1_pair_07 | Opus afe4ch pcb | A | **TIE** (Opus, Sonnet split by orientation; Fable A) — the new reason: "RIGHT has the more orderly placement, readable silkscreen and 45° tracks" |
| primary | b1_pair_11 | Opus daq_node pcb (cross-caller, not in the gate) | TIE | **E5** by the judges; the fab-legal veto keeps A either way (the E5 board has unconnected items) |
| secondary (E5 vs E4) | b1_pair_03 | Fable afe4ch pcb | TIE | **E5** (Opus, Sonnet both orders; Fable split) |

Q1 under the new prompt (`analyze_r5.py` with the old schematic ballots and the new PCB ballots): E5 beats A
1, ties or beats 2 of 14 — **the same count as pre-registered**, but the TIE moves from Fable afe4ch (now A)
to Opus afe4ch. Q2 PCB: E5 wins 2, ties 2, E4 wins 5 (pre-registered: 1 / 3 / 5); all 18: E5 4, ties 3, E4
11 (pre-registered 3 / 4 / 11). Direction unchanged: E4 beats E5.

## The anchor — does the new prompt agree with the engineer more?

On the 13 anchor PCB pairs (SR-2139) the panel matches the engineer on 7 under either prompt, with the same single
opposite-side call (`b2_pair_03`, where the engineer prizes E4_sonnet's 45° traces and every judge but Sonnet
prefers A_sonnet's completeness). The new prompt resolves one of the two engineer-decided panel TIEs in the
engineer's direction (`b1_pair_10`) and leaves the other a TIE (`b2_pair_13`, "USB port is clearly misplaced
on left"); it also resolves one pair the engineer tied (`b2_pair_12`) to E_sonnet. Net zero. Opus alone under
the new prompt matches the engineer on 7 with 2 opposite-side calls (it goes to A_sonnet on `b1_pair_10`).

## Reading

- **Keep the line.** It costs nothing (per-pair price unchanged), the judges act on it, it does not disturb
  the controls, and it moved both round-4 opposite-side calls toward the arm with the better trace work
  without changing any gate's state. It does not make the judges agree with the engineer more often, because
  the engineer's remaining disagreements are TIEs on pairs the judges rank, not the geometry criterion.
- **Rounds 1–5 stay on the old-prompt instrument; round 6 onward is the new one.** The two are 18/22 and
  22/26 consistent on these sets; a cross-round PCB claim that rests on one or two pairs should check the pair
  against `p2_*`. The round-4 D1 re-judge row quoted in `PREREGISTRATION_R5.md` is 1 of 14 under the old prompt
  and 2 of 14 under the new.
- **Sonnet is still the position-biased judge** (12–14 of 22 position-consistent either way); never use
  it in one order.
- Limits: one pass per prompt, so a 2-of-22 disagreement is within D1's own test–retest band (39–40/44, 0–1
  flips in SR-2108); the judges' reasons, not the counts, are the evidence that the line is read.
