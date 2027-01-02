# #645: who should lay out the sheet? Pre-registration

Status: **written before any paid run. No arm has been run and no pair has been judged.** Paid runs need the user's
approval; the open choices are in the last section. Changes after the first paid run go in `DEVIATIONS.md`.

## Question

The note behind #645 says: let the agent control the layout, keep SilkRein as the guardrail, make the loop fast. If that
still loses to an agent that writes the file itself, stop investing in drawing. This test can show the note wrong in two ways:
the new arm can lose to the bare agent, and a tool that lays the sheet out alone can match both.

## Arms

| arm | who lays out | how | pinned by |
|---|---|---|---|
| **P** | agent | `arms/sheet_tool.py`: the agent writes one sheet file, the tool draws, checks and renders in seconds (prompt `prompts/arm_P.md`) | commit of this file |
| **A** | agent | writes `.kicad_sch` itself (prompt `prompts/arm_A.md`) | same |
| **S** | tool | `build_project` on main, netlist only | full SHA |
| **R** | tool | `build_project` on `claude/zealous-clarke-q70fb7`, netlist only | full SHA |
| **K** | tool | Copper 1.1.1, one `sch_apply`, netlist only (`arms/copper_oneshot.py`) | `0c1b033c7b00eb4962af7b4404d2fb2b78671edf` |

S, R and K are deterministic programs: one drawing per circuit, shared by every pair that uses it. Every arm gets the
same spec with all drawing hints removed (`run_free.py: netlist_only`), and draws one page.

## Circuits and callers

| stage | circuits | callers of P and A | P–A cells |
|---|---|---|---|
| 1 | 2 small (9 and 14 parts, sealed DEV, taken by the fixed hash order), afe4ch 42, rp2040_min 40, rs485_node 45, daq_node 89 | Opus 5.5, Sonnet 5.5; Haiku 5.5 on the 4 smallest | 12 (+4 Haiku, not in the primary) |
| 2 | the last 6 of the sealed TEST half in the same order | Opus 5.5, Sonnet 5.5 | 12 |

One run per cell. The rp2040, op-amp and RS-485 circuits exist in Copper's own benchmark in another form, so K may be tuned
to their kind in stage 1; stage 2 has no such overlap that we know of.

## The hard gate, apart from appearance

A sheet passes when KiCad's netlist equals the spec (pin partition), ERC has 0 errors and there is a picture. `run_free.py`
decides this with one pinned checker for all arms. A sheet that fails loses its pair; if both fail, the pair is dropped and
counted. No judge sees either case. Gate results are reported on their own for every arm, before any verdict.

## Judging

The `judge-schematic` skill's round protocol, unchanged: Opus 5.5, Sonnet 5.5 and Fable 5.1, both image orders, the
round-7 schematic prompt, 2 of 3 to win a pair, else TIE. At least 4 pixel-identical controls per batch. More than 1 false
preference in the panel's control verdicts voids the batch. The sides are sealed in `key.json`.

## Decisions, fixed now

**Primary: P against A, same caller, over the cells.** A tie counts as half a win, rounded down.

| after stage 1 (12 cells) | |
|---|---|
| P wins 2 or fewer | **stop**: the note's stopping rule applies |
| P wins 11 or more | P is better; stage 2 is not needed |
| otherwise | run stage 2 and decide on 24 |

| after stage 2 (24 cells) | conclusion | what we do |
|---|---|---|
| P wins 17 or more | P is better | build the sheet-file interface into the product |
| P wins 8 to 16 | not separated | build it only if P's gate passes are at least A's **and** P's median tokens are at most A's; else as below |
| P wins 7 or fewer | P is worse | **stop investing in drawing for capable agents; put the time into checking** (netlist, ERC, overlap report on a file the agent wrote) |

Chance of a false "better" when P and A are equal: 3.3 %; of a false "worse": 4.3 %. Power to call P better: 36 % if it truly
wins 65 % of cells, 57 % at 70 %, 77 % at 75 %, 91 % at 80 %. If P is as weak as round 7's arm E (0 of 7), stage 1 stops with
near certainty. So this test finds a clear difference and cannot tell a small one from none. Cells that share a circuit are
not independent; the result is also reported per circuit, and no claim is made from callers pooled on one circuit.

**Tool layout against agent layout.** K, and R, each against P and against A (Opus caller), per circuit, 12 circuits after
stage 2. If K or R wins or ties at least 6 of 12 against A, "layout has to be the agent's job" is **not supported**, and the
recommendation changes to: the tool drafts, the agent corrects. If it wins 2 or fewer, the note's view stands. After stage 1
alone (6 circuits) this is a direction, not a finding.

**Weaker model.** Haiku's P passes the gate on at least 3 of 4: the interface is usable by weak models. Otherwise the one-shot path
stays their default. Its appearance is described, not tested (4 cells decide nothing).

**R against S** is the repeated test below, not part of this one.

## What differs from round 7

Schematic only: no board, no routing, no fab veto. P replaces E: the agent gives absolute positions, wire or name per net, text
and power-symbol positions, and no recogniser runs. A is drawn fresh by the same callers at the same time with the same time
limit; round 7 compared with hand arms from rounds 2 and 3. Haiku 5.5 instead of 4.5. Two tool-only arms are new. One page per circuit.
Six circuits are new.

## The rule layout as its branch changes

`run_free.py WORK SHA [SHA2]` reruns everything that costs nothing. How repeated looks are kept honest:

| set | circuits | who has seen it | when it may run |
|---|---|---|---|
| `seen` | 6 | the branch's own development fixtures | every commit; a trend line, never a quality claim |
| `open` | afe4ch, rp2040_min, rs485_node, daq_node | not named in the rule-layout work up to `387b44e2`, but public here | every commit; not proof of generalisation |
| `held_small` | locked `test` half of `open_schematics_366`, 25 per look | locked by that set's own rules | registered looks only |
| `held_large` | sealed TEST half of `sealed_large_1777`, 9 per look | not named in the branch; used once by `arm_e_1814` on the September engine | registered looks only |

Also seen by that branch, so never held out for it: its 14 development fixtures, its first 20 "held-out" and 36 "fresh" circuits,
the 150 `dev` circuits and the 39 in `excluded.json`. If a later commit names one of our held-out circuits, that circuit is dropped.

- At `387b44e2` the rule layout draws sheets of at most 15 parts; larger ones go to the old search plus its new caption pass. Every score row says
  which engine drew the sheet, and results are split by it: a win on a sheet the search drew is not a win for the rule layout. In stage 1 only the
  two small circuits test R as a rule layout, unless its limit has been raised by then.
- **Two looks**, each with its own 34 circuits, each tested at 0.025: at least **24 of 34** pairs (ties as above). Power 55 % at a true
  70 %, 79 % at 75 %, 94 % at 80 %. After a look its circuits are development circuits. `looks.jsonl` records every look with its SHAs, and the
  script refuses a third look or a second use of one.
- **Look 1** waits until the work on the branch is finished, and compares its final commit with the main commit it forked from or merges into.
- Free runs on `seen` and `open` may guide the work and are never quoted as evidence that the layout is good.
- The published 32–3 is for an earlier commit and is not carried over to a later one.
- The checker and owner rules are pinned at `387b44e20bf0db362e3df374b8f3c3530675dbf7`. A new instrument means regrading all arms.
- The owner's rules O1–O14 outrank the judges for this owner. A commit that wins the panel but breaks more rules than its base is reported
  as a conflict for the owner to decide, not as a win.

## Expected cost

| | runs | estimate | hard cap |
|---|---|---|---|
| Opus arms, stage 1 | 12 | $72 (48–120) | $168 |
| Sonnet arms, stage 1 | 12 | $36 (24–60) | $96 |
| Haiku arms, stage 1 | 8 | $1 | $8 |
| judging, stage 1 | about 46 pairs + 24 controls | $9 | $20 |
| **stage 1** | | **about $120** | **$292** |
| stage 2, if reached | 24 arms + judging | about $115 | $284 |
| one look at the rule layout | 34 pairs + 8 controls | $5.50 | $12 |

Basis: the one arm ever priced (Opus, round 4, schematic and board) cost $15.78, or $7–8 without cache expiry while it waited for the
router. A drawing-only arm has no router; `arm_e_1814` measured a median of 173k tokens for one. So about $6 per Opus arm, half that for
Sonnet, one fortieth for Haiku by list price. This is an estimate from one priced arm. On the subscription the arms cost no money and about
5.5 M tokens for stage 1; only the judging is then billed. Judging: $0.131 per pair, measured. S, R and K cost nothing.

## Choices for the user before anything runs

1. Approve stage 1 at a cap, and say whether arms run on the subscription or the key. A cheaper start: afe4ch, Opus, P and A only (about $12);
   its numbers would price the rest and the two sheets would count as that stage-1 cell.
2. Copper's sheets match the netlist on all six stage-1 circuits and fail the ERC part of the gate, only for missing no-connect marks and power
   flags (and `pin_not_driven` on two pins). Its report names the calls that add them. Either allow that fixed second call, or let K be judged on
   appearance with its ERC result stated beside it. Until one is chosen, K is graded and not judged.
