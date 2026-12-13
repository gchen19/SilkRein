# SR-2082 — blind judges through the Claude API: is it worth an API budget?

2026-10-12. Runner `harness/judge_api.py`, comparison `harness/compare_judges.py`, ballots
`judging/r4_api/`. Code under test: the committed round-4 pair images and prompts (SR-1963), unchanged.

## Answer

**Yes for judging, with one condition.** A three-judge panel over a 44-pair round costs **$2.83**
through the Batch API and repeats itself on 41 of 44 pairs. But its verdicts are **not
interchangeable with the in-session panel's** (36–37 of 44), so a comparison is only valid when
both of its sides were judged under the same protocol. Do not mix API ballots with in-session
ballots across rounds.

The round-4 conclusion survives every re-judge: the gate reads 0 or 1 of 14 (threshold 7).

**No for arms.** One arm-E cell on Opus, run headless on the key, cost **$15.78**; $200 buys about
twelve. Arms stay on the subscription (see "Headless arm").

## What was run

All 44 round-4 pairs (38 scored, 6 controls), three judges with the round-4 model assignment
(J1 `claude-opus-5-5`, J2 `claude-sonnet-5-5` on the mirrored image, J3 `claude-fable-5-1`),
effort `high`, one request per (judge, pair), structured verdict + one-line reason.

| run | stimulus | ballots | failures | cost |
|---|---|---|---|---|
| smoke | 2 pairs | 6 | 0 | $0.20 |
| `run_a` | whole pair, reduced to the vision limit | 132 | 0 | $2.78 |
| `run_b` | identical to `run_a` (test-retest) | 132 | 0 | $2.89 |
| `run_tiles` | `run_a` + full-resolution crops of each side | 132 | 0 | $5.75 |
| total | | 402 | 0 | $11.62 |

42 of the 44 pair images exceed the API vision limit (2576 px long edge, 3.75 MP) and were reduced
to 0.55–0.98 of their size in `run_a`/`run_b`.

## Agreement

Panel majority (2 of 3 after un-mirroring J2), pairs in agreement of 44:

| | in-session | `run_a` | `run_b` | `run_tiles` |
|---|---|---|---|---|
| in-session | — | 36 | 37 | 36 |
| `run_a` | | — | 41 | 39 |
| `run_b` | | | — | 38 |

Per judge, ballots in agreement of 44:

| panels | J1 Opus | J2 Sonnet | J3 Fable |
|---|---|---|---|
| in-session vs `run_a` | 34 | 33 | 36 |
| in-session vs `run_b` | 36 | 32 | 37 |
| in-session vs `run_tiles` | 33 | 29 | 38 |
| `run_a` vs `run_b` (test-retest) | 42 | 43 | 38 |
| `run_a` vs `run_tiles` | 38 | 32 | 37 |

Findings:

1. **Identical inputs repeat.** Test-retest is 41/44 on the majority; Fable is the least
   repeatable single judge (38/44), Sonnet the most (43/44).
2. **Resolution is not what separates the panels.** Full-resolution crops leave agreement with the
   in-session panel at 36/44, and move the API panel as far from its own earlier runs (38–39) as
   those are from the in-session panel. One pair sent unreduced (`b2_pair_09`) flips in every run.
3. **About a fifth of the pairs are close calls** whose winner moves with presentation. Three
   flip against the in-session panel in all three API runs (`b1_pair_20`, `b2_pair_09`,
   `b2_pair_20`); the rest move between API runs too.
4. **Sonnet is the most presentation-sensitive judge**: 43/44 on identical inputs, 31–32/44 once
   crops are added.
5. **Controls.** False preferences on the 6 control pairs (18 ballots per panel): in-session 0,
   `run_a` 3, `run_b` 3, `run_tiles` 4. A control is not two identical images: `compose_r3.py`
   shrinks one side to 97.5 % and shifts it, and an API judge's stated reason on one was that the
   right board is "marginally more compact". So some of these are the jitter being seen, not a
   bias — but the pre-registered reading of a control (TIE is correct) counts them as errors.

Not separated by these runs: one-pair-per-request versus 22 pairs in one context, and effort
(`high` here; the in-session judges' effort was never recorded). Both differ from the in-session
panel in all three API runs.

## Effect on the round-4 verdicts

Finals that differ from `judging/r4/verdicts.json` (38 scored pairs; the recorded fab-legal veto
is kept, only the judges' majority is replaced):

| run | finals changed | gate cells changed | gate (E ties or beats A, of 14) |
|---|---|---|---|
| recorded | — | — | 1 |
| `run_a` | 7 | afe4ch PCB Opus: E → A | 0 |
| `run_b` | 6 | none | 1 |
| `run_tiles` | 7 | afe4ch PCB Opus: E → A; afe4ch PCB Sonnet: A → E | 1 |

Every other changed final is in the secondary comparison (round 4 vs round 3 of the same arm) or
a Haiku cell. `analyze_r4.py` could not be re-run as is: several round-3 arm metric folders it
reads lived in a session scratchpad and are gone, so `compare_judges.py --verdicts` reuses the
veto recorded per pair.

## Cost

Per ballot, Batch API (half list price), measured:

| judge | whole pair (~4,600 input tokens) | with crops (~11,800 input tokens) |
|---|---|---|
| Sonnet 5.5 | $0.005 | $0.013 |
| Opus 5.5 | $0.013 | $0.027 |
| Fable 5.1 | $0.046 | $0.091 |
| three-judge panel, per pair | $0.064 | $0.131 |
| three-judge panel, 44 pairs | $2.83 | $5.75 |

Fable is about 70 % of a panel. The worst-case bound the runner enforces (`--max-usd`) was $16.10
for a whole-pair run and $20.53 with crops; actual spend was 18 % and 28 % of the bound.

## Recommendation

- **Put judging on the API key.** At under $3 a round it is no longer a budget item, and it
  removes the session usage limit, the mid-arm model switch and the shared sub-agent identity
  from the judging step.
- **Fix one protocol and keep it**: whole pair, one pair per request, effort `high`, no crops.
  Crops double the cost and do not improve agreement with anything.
- **Re-judge both sides of a comparison under that protocol.** Round 5 (SR-2005) should be judged
  by the runner, and its E5-vs-E4 pairs need no special handling because each pair is judged
  fresh. Do not compare a round-5 API verdict with a round-4 in-session verdict.
- **Run each round's panel three times and report the vote split per cell.** At $2.83 a run this
  costs about $8.50 and shows which cells are close calls instead of hiding them behind one 2–1
  majority.
- **Decide what a control is.** Either make controls pixel-identical (then any preference is an
  error) or keep the jitter and stop counting a noticed 2.5 % shrink as a false preference. This
  needs a pre-registration amendment, not a code change.

## Headless arm

One cell, to price an arm: rp2040_min, arm E, `claude-opus-5-5`, run as a headless `claude -p`
process on the API key by `harness/arm_headless.sh` (budget cap $20, no MCP server, no user
settings, tools `Bash,Read,Write,Edit,Glob,Grep`). Prompt and code are round 4's (`arm_E.md`
filled as for `runs_r4/rp2040_min/E_opus`, the `1963-arm-e-r4` checkout), so the reference is that
recorded in-session arm. Outputs: `runs_r4_api/rp2040_min/E_opus_api/` (the 9 MB transcript is not
committed; `headless_result.json` is its result record).

| | headless, API key | in-session, round 4 |
|---|---|---|
| cost | **$15.78** (CLI-reported) | not priced |
| wall time | 129 min (28 min of it API time) | 160 min |
| tool calls | 94 | 94 |
| ERC errors / netlist exact | 0 / yes | 0 / yes |
| DRC errors / parity items | 0 / 0 | 0 / 0 |
| unconnected | **8** | 1 |
| schematic score (lethal, hard, …) | 2, 4, 106, 98 | 2, 2, 97, 67 |
| board | 60 × 40 mm, 103 vias, 1367 mm track | 62 × 36 mm, 58 vias, 1129 mm track |

Findings:

1. **An Opus arm costs about $16, not the $2–8 estimated in the issue.** Output is small (137k
   tokens); the bill is the conversation being re-sent on each of 89 requests: 13.0M cached input
   tokens read and 2.09M written.
2. **More than half the cost is the prompt cache expiring while the agent waits on the router.**
   Nine requests re-wrote the whole 60–250k-token context instead of reading it from cache; they
   account for 1.84M of the 2.09M cache-write tokens. Each follows a wait longer than the 5-minute
   cache lifetime (a route attempt took 25–28 minutes including the box-wide Freerouting queue).
   Had those been cache reads the arm would have cost roughly $7–8. This is an estimate, not a
   measurement.
3. **The headless arm passes the same deterministic gates and routes worse.** It is one run
   against one run (round 4's capable-caller E boards had 1–5 unrouted connections), so this
   does not show that the harness changes quality. Both boards are incomplete and would take the same
   fab-legal veto. The headless agent got two route attempts in its session; its notes name the
   placement cause of each of the 8 unrouted connections.
4. **The run was not interrupted**: no usage limit, no model switch, the cap was not reached, and
   the result record gives dollars and tokens per arm, which the in-session arms never had.

Deviations from the round-4 arm, all of which could move the result: one added prompt line (do not
put `FREEROUTING_JAVA=` on the route command — the round-5 wording, to avoid round 4's route-queue
deadlock); a different tool set (no sub-agents; one `Monitor` call was denied and the agent fell
back to polling); box load average about 38 at launch.

Not reconciled: the CLI's $15.78 is about $2.60 below what the price table in `judge_api.py`
gives for the same token counts with standard cache multipliers. The Console usage page is the
billing record; the number here is the CLI's.

### What this means for $200 a month

| item | measured cost | per month at one round |
|---|---|---|
| three-judge panel, run 3× | $8.50 | $8.50 |
| one Opus arm | $15.78 | — |
| one round of arm E on Opus (3 circuits) | about $47 | — |
| one Fable arm (2.5× Opus list price, not run) | about $40 | — |

- **Judges: on the key.** Unchanged from above.
- **Arms: stay on the subscription.** $200 buys about 12 Opus arms or 5 Fable arms a month; a
  four-model round of arm E alone would take most or all of it. Use the key for an arm only when a run must not
  be interrupted or must be priced, and for Sonnet/Haiku cells, which are a half and a fortieth of
  the Opus price.
- **Before running more arms on the key, fix the cache expiry**: keep the route wait under five
  minutes per request (poll), or move routing out of the agent's turn. That is the largest single
  cost lever found here and is unmeasured.
