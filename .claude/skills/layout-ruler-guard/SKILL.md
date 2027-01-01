---
name: layout-ruler-guard
description: The per-PR check for board changes — base-vs-head layout rulers on four fixed boards, failing only on a legality regression (unconnected, DRC errors, fab violations, courtyard overlaps, pad conflicts). Use before merging any PR that touches placement, routing or board emission, when the `layout-ruler-guard` CI job is red, or when asked whether a board change made boards worse. Covers the two stages, what runs in CI and what is run by hand, the measured noise, how to read the report, and what the guard cannot see.
---

# The layout-ruler guard for board changes

Decided on SR-2543: PCB changes get **no per-PR blind-judge guard yet**. The deterministic layout
rulers of SR-2546 (`experiments/authoring_ab_1792/harness/layout_rulers.py`) are the per-PR check
in the meantime, through `kicad_mcp/scripts/layout_ruler_guard.py` (SR-2778). The placed numbers were
measured on 2026-11-16 (`design/layout_ruler_guard_2778.md`); the routed ones on a mostly quiet box
on 2026-11-25/26 (SR-2796, `design/router_bench/2026-11-26-2796-routed-guard-quiet.md`).

It is a **legality gate, not a quality gate**. SR-2546 lined every ruler up against the blind panel
and none tracks it, so a craft column can inform a review and can never fail a PR.

## What it does

| | `placed` stage | `routed` stage |
|---|---|---|
| board | `build_project(schematic=False, place_board=True, generate_pours=True)` | that board through the default `autoroute` (Freerouting + cooperative finish), 2400 s budget, Freerouting's pass-cap memo **off** |
| where | **CI**, job `layout-ruler-guard` in `pr.yml`, only when the diff touches a board path | **by hand**, for a routing or placement PR |
| gates | DRC errors, fab violations, courtyard overlaps, pad conflicts | the same four **+ unconnected** |
| reproducible | yes: base twice and head gave the same bytes on all four boards | yes when a route finishes (identical copper 3 of 3 on all four boards); a route cut off at its budget is not: see "Noise" |
| cost | 387 CPU-s; 7 min wall at load 92 (8 ruler rows at ~42 CPU-s, builds in seconds) | 12 routes, one at a time: ~2 h 15 min wall at load 6–8 (afe4ch 3 min, rs485_node 5, rp2040_min 13, daq_node 21 per route) |

Board set, both stages: `afe4ch`, `rp2040_min`, `rs485_node` (2-layer, 40–45 parts) and
`daq_node` (4-layer, 89 parts) — the SR-1792 specs the rulers were back-filled on, so every column
has a history. **None of the four names a board size, so both sides are placed by the cascade**: the
floorplan, the default for a board with a size (#162), is not checked by this guard. A change to it is
measured with `experiments/placement_default_162`. Each side is built by **its own checkout's code**; every board is measured by
**one** instrument, the rulers of the checkout the script runs from.

**The verdict.** `fail` when a gated column on the head board is above **every** base run; the
base is built twice by default, so the comparison carries its own noise measurement. Also `fail`
when the head side builds no board, routes no board, or a gated column cannot be measured there:
what could not be checked does not pass. `no_verdict` (exit 2) when the base side built nothing.
The DRC count is always KiCad's DRC (`run_drc(rules_from=<the board>)`) on a refilled copy under the
board's own `.kicad_pro` **and `.kicad_dru`**, never a router's summary. A board with no
`.kicad_pro` is refused, so its columns read as not measurable.

**`UNRESOLVED` (routed stage only, exit 2).** `autoroute` ships a *partial* board when it runs
out of its budget (`--route-timeout-s`, 2400 s). The guard counts a route as cut off when
`autoroute` says `partial` / `timed_out` **or** the budget ran out in any stage
(`budget.remaining_s` ≤ 1 s: a KRT finish that eats the rest of the clock reports
`partial: False`, SR-2796). On a board where any side's route was cut off, a head that is worse on
`unconnected` or `drc_errors` is `UNRESOLVED`, not `FAIL`: the count measures how far a
wall-clock cut-off got. The other three gated columns still fail there.

## Running it

```bash
# two checkouts: the PR branch (HEAD) and a control at its merge-base
git worktree add --detach ~/SilkRoute-worktrees/ctl-<issue>-base $(git merge-base origin/main HEAD)
ln -sfn ~/SilkRoute/kicad_mcp/.venv ~/SilkRoute-worktrees/ctl-<issue>-base/kicad_mcp/.venv
PY=kicad_mcp/.venv/bin/python; W=$HOME/tmp/guard_<issue>          # any scratch dir outside the repo

# placed stage (what CI runs; no router)
$PY kicad_mcp/scripts/layout_ruler_guard.py refs --base ~/SilkRoute-worktrees/ctl-<issue>-base --head $PWD \
    --stage placed --out $W/placed

# routed stage (by hand). One Freerouting user box-wide: check first, and expect to wait.
pgrep -af 'freerouting.*\.jar'                      # must print nothing that is not yours
kicad_mcp/.venv/bin/python kicad_mcp/kicad_mcp/ci_solver_job.py   # exit 1 = the nightly solver job is live: wait
kicad_mcp/.venv/bin/python .github/provision_krt.py && (cd ~/SilkRoute-worktrees/ctl-<issue>-base && kicad_mcp/.venv/bin/python .github/provision_krt.py)
nice -n 10 $PY kicad_mcp/scripts/layout_ruler_guard.py refs --base ~/SilkRoute-worktrees/ctl-<issue>-base --head $PWD \
    --stage routed --out $W/routed
```

- Exit 0 pass, 1 a legality regression, 2 no verdict (or unresolved). `$W/<stage>/report.md` is the table to
  paste into the PR; `report.json` has every cell, `rows/` the full ruler rows, and each side's
  board is kept under `<side>/<stage>/<board>/`.
- `--resume` keeps the boards and rows already under `--out` and redoes only what is missing: a
  route that died is retried without re-routing the others.
- `--boards afe4ch,rp2040_min` narrows the set; say so in the PR when you do.
- Provision KRT in **both** checkouts before the routed stage, or the two sides route with
  different finishers and the comparison is of the provisioning.
- The route worker takes its own lock and waits (up to `--max-wait-s`, 3600) on any foreign
  Freerouting; it never kills one.
- The route worker switches Freerouting's pass-cap memo off (`SILKREIN_FR_PASS_CAPS=off`) for
  its own route, whatever your environment says. The memo is box-wide state keyed on the DSN's
  bytes: with it on, the first route of a board learns a cap and later routes of the same board
  run capped, so base 1 and base 2 / head were different router configurations (rp2040_min 12
  vs 5 unconnected on identical code, SR-2796). `route.json` records `fr_pass_caps`.
- Don't lower `--route-timeout-s` to save time: it is a ceiling, a route that finishes costs
  what it takes, and at 600 s two of the four boards cannot finish even on a quiet box.
- `pair --base-pcb A --head-pcb B --spec S.json` compares two boards you already have.
- `bite --out DIR` re-proves the gate on planted defects (below). Run it after changing the guard
  or a grader it reads.

**Cadence.** `placed` is automatic. Run `routed` by hand before asking for a merge when the PR
touches `kicad_mcp/autorouter/`, `tools/routing.py`, the KRT or Freerouting pins, or changes where
`build_project` places parts (the placed report shows `head board identical to base` when it does
not). A router change that is about one board class still goes through `scripts/router_bench.py`;
this guard is four small boards, not the bench.

## Reading the report

- **Legality table.** `0 -> 0` is base -> head; `2/5 -> 5` means the two base runs differed. A
  `FAIL` cell is the regression; the board is kept, open it.
- **`head board identical to base`** — the PR did not move this board at this stage. The usual
  placed-stage result for a PR that does not touch the placer.
- **Craft table.** Only the cells that moved past their floor are listed, as `worse` / `better`.
  The floor is the larger of the spread between the base runs and a materiality floor (10 % or 2
  counts; 0.05 on a fraction). These floors are chosen, not fitted. A `worse` here is a question
  to answer in the PR, not a failure.
- **Noise.** The columns on which the base runs disagreed with each other. If the column you care
  about is listed, this run cannot resolve it.
- **`instrument`.** The base board read differently under the base checkout's graders than under
  the head's: the PR changed a ruler, not (only) a board. Say so in the PR.
- **`rule_severities_changed`.** The two sides' project files grade DRC differently. A rule
  lowered from `error` hides the errors it used to raise from `drc_errors`.
- **`custom_rules_changed`.** The two sides' `.kicad_dru` files differ; it names the rules removed,
  added or edited. Each side is graded under its own file, so a dropped rule hides the errors it
  used to raise, a dropped waiver raises errors on an unchanged board, and a new rule can `FAIL`
  a board whose copper did not move. Read it before believing a changed `drc_errors`.
- **`UNRESOLVED` / `route cut off at its time budget`.** Those sides' boards are partial routes.
  An `UNRESOLVED` cell means: head was worse than both base runs, and this run cannot tell a
  regression from a busy box. Wait for a quiet box (`uptime`; the solver-job probe above), delete
  that board's `routed/` directories under `--out` and re-run with `--resume`; or raise
  `--route-timeout-s` so the routes finish. A `pass` on a cut-off board is weak evidence for
  the same reason: say in the PR that the routes were partial.

## Noise

**Placed (2026-11-16): none.** Base twice and head (the same code): byte-identical `.kicad_pcb`
on all four boards, every ruler column equal.

**Routed, quiet box (2026-11-25/26, SR-2796; `design/router_bench/2026-11-26-2796-routed-guard-quiet.md`).**
The same code (main 822b6777) three times, base 1 / base 2 / head:

| board | at 600 s, memo on (as shipped by SR-2778) | memo off, 1800 s (`refs`, load 6–8) | wall per route | copper across the three |
|---|---|---|---|---|
| afe4ch | 1 / 1 / 1, finished | 1 / 1 / 1, finished | ~3 min | identical |
| rp2040_min | **12 / 5 / 5**: base 1 cut off; base 1 learned a pass cap, the other two ran capped | 5 / 5 / 5, finished | 10–14 min | identical |
| rs485_node | 0 / 0 / 0; base 1 (load 17) cut off on other copper | 0 / 0 / 0, finished | ~5 min | identical |
| daq_node | 14 / 14 / 14, all three out of budget (two said `partial: False`) | 5 / 5 / 5; head (load 15) cut off at Freerouting's 1139 s self-stop. **At 2400 s: 5 / 5 / 5, all finished** | 20–23 min | at 2400 s identical; at 1800 s the cut head differs |

- **A finished route reproduces itself exactly**: identical copper (segment direction aside) and
  identical counts, on every board, every time. Freerouting 2.5.0's `.ses` is the same whenever
  the same passes complete.
- **A cut-off route does not**: its copper is however far the clock let it get. That is what
  `UNRESOLVED` is for, and why the default budget is 2400 s (Freerouting's self-stop ~1520 s;
  daq_node needs ~1040–1100 s quiet, more at load 15).
- **The counts are not zero**: afe4ch 1 unconnected + 1 DRC error, rp2040_min 5, rs485_node 2
  DRC errors, daq_node 5, on every run. The guard compares head with base, so they do not fail;
  they are what the router did on these boards on those dates. (afe4ch's was the spoked
  asked-for pour: since #324 a 2-layer board's asked-for ground pour is solid.)
- **On a busy box (2026-11-16, load 60–140, 600 s, memo on)** the spreads were 0/0/2, 42/37/28,
  0/2/0 and 65/56/54 with every route cut off; afe4ch read FAIL on no change under the plain
  rule, which is why `UNRESOLVED` exists. Run the routed stage when `uptime` is under ~8.
- **Read before 2026-12-24 (#703) the DRC ignored the `.kicad_dru`.** Older `drc_errors` counts,
  this section's included, are not comparable with today's: they miss custom-rule violations and
  count errors those rules waive (on main at `afc322f1` the placed stage read 0 / 4 / 0 / 4 blind
  and reads 0 / 0 / 0 / 0 with the rules; the 4 were the USB-C connector's own peg holes). The routed counts
  have not been re-measured.
- The routed `.kicad_pcb` files are not byte-identical even when the copper is (tracks written
  in another order), so the report's `head board identical to base` stays false at that stage.
- That is still why the routed stage is not in CI and always builds the base twice. No
  `--head-runs`: on a finished route a second head run replicates a number that does not move.

## Does it bite? (`bite`, 74 rows, 0 not as expected)

- 15 planted legality defects (5 on each of afe4ch, rp2040_min, daq_node): a track shorting two
  pads, a 0.05 mm track, a 0.1 mm via drill, a passive nudged into its neighbour's courtyard, a
  pad dropped on a foreign pad. **15 of 15 fail, each on the column it was planted for.**
- 3 planted defects only the `.kicad_dru` can see (one per board, #703): a custom rule holds one net
  to its narrowest track, and that net's longest track is drawn 0.02 mm under it, still above the
  `.kicad_pro` minimum. **3 of 3 fail on `drc_errors`**; the same boards without the rules file
  pass, and so do the clean boards with it.
- 3 clean controls (the same board twice): pass, every column equal.
- The 47 committed SR-2542 variants: the 12 that KiCad calls unconnected fail (6 `open_net`,
  3 `decap_far_open`, 3 `gnd_pour_removed`); **the 35 that are legal and worse pass** — every
  `decap_far`, `xtal_far`, `power_narrowed`, `ortho_jogs`, `extra_vias`, `gnd_cut_usb`,
  `connector_inboard`, `signal_on_plane`. That is the design, and the limit.

## What it cannot see

- **Crystal-to-MCU distance and connector-to-edge distance.** No ruler exists; a crystal moved
  from 7 to 15 mm or a header moved inboard changes no column.
- **A far decoupler when another capacitor is nearer.** The decoupling ruler reads the nearest
  capacitor per power pin: 0 of 3 planted moves on daq_node moved it.
- **Any legal-but-worse board.** No craft column gates, by decision.
- **A lowered DRC severity** in the emitted `.kicad_pro`, or **a custom rule dropped** from the
  emitted `.kicad_dru` (both reported, not failed).
- **Anything the four boards do not exercise:** BGA escape, dense switchers, RF, more than four
  layers, hand placements. `scripts/router_bench.py` and `scripts/pcb_bench.py` cover those.
- **The schematic.** `build_project(schematic=False)`; schematic PRs follow `judge-schematic`.

## Pair it with the PCB judge (SR-3180)

The first two blind spots are what the blind PCB judge does see (SR-3031: Opus in both orders names
a far crystal and a connector off the edge). For a placement or routing PR, after the routed stage,
judge base vs head with the `judge-schematic` per-PR protocol (Opus, both orders, ≥ 4 pixel-identical
controls) plus `--targeted`: beside the holistic LEFT/RIGHT/TIE the judge answers *which side puts the
crystal(s) closer to and better routed to the MCU* and *which keeps connectors at the edge with
sensible clearance*, each tallied on its own, mirrored and control-checked exactly like the holistic
verdict. From the repo root, with `$W` the guard's `--out` parent:

```bash
H=experiments/authoring_ab_1792/harness; J=$HOME/tmp/pcbjudge_<issue>
# 1. the judge's stimulus is pcb_stimulus.py's panel stack (review_board.py PNGs are for your eyes;
#    compose_pairs refuses them). Copy the stack, never re-save it: its PNG record is what is checked.
for s in base1 head; do for b in afe4ch rp2040_min rs485_node daq_node; do
  $PY $H/pcb_stimulus.py $W/routed/$s/routed/$b/$b.kicad_pcb $J/render/$s/$b
  mkdir -p $J/png/$s && cp $J/render/$s/$b/pcb_stack.png $J/png/$s/$b.png
done; done
# 2. blind pairs, seeded sides, 4 identical controls, sealed key
$PY $H/compose_pairs.py $J/pairs --modality pcb --controls 4 base=$J/png/base1 head=$J/png/head
# 3. Opus on the image and on its mirror, with the targeted question (--dry-run first: prints the estimate)
for b in $J/pairs/batch*; do
  $PY $H/judge_api.py $b --out $J/j_std/$(basename $b) --judges j1=claude-opus-5-6          --targeted --max-usd 1 --key-file ~/.secrets/anthropic_key
  $PY $H/judge_api.py $b --out $J/j_mir/$(basename $b) --judges j1_mirrored=claude-opus-5-6 --targeted --max-usd 1 --key-file ~/.secrets/anthropic_key
done
# 4. unseal: holistic tally, then `targeted crystal` and `targeted connector`; exit 1 = a control drew a preference
$PY $H/judge_report.py $J/pairs --head head --runs $J/j_std $J/j_mir
```

- **Cost.** The skill's measured figure is **$0.025 per pair** for Opus in both orders, on schematic
  pairs (SR-2108). The PCB per-PR cost is **not yet measured**: the holistic Opus stack ballots in
  the SR-2542 logs ran $0.013–0.015 each, and the targeted ask's extra output is not measured at all
  (`--dry-run` adds an assumed allowance and says so). A 4-layer pair re-judged with `--tiles` is the
  skill's $0.12 per pair.
- **Reading it.** A `base wins` on `crystal` or `connector` is the finding the ruler table cannot
  make; read its reasons. afe4ch has no crystal, so its crystal row should TIE. Four boards are far
  below the 8 pairs a tally needs, so this is evidence, never significance. A daq_node (4-layer) TIE
  is not evidence of no change: re-judge it with `--tiles` into its own `--out` and report it beside.
- **A gate signal, never an objective (SR-1743).** Paste it beside the routed table; never search
  the placer or router against it. Its noise floor on real board pairs and its targeted questions
  are uncalibrated until SR-3180's calibration run (seeded crystal and connector moves on these four
  boards) is bought.

## Rules

- Never add a craft column to `LEGALITY` on the strength of a table here. A new gate column needs
  its own planted-defect proof and a ruling (SR-2546 "For the next pre-registration").
- Never drop `--base-runs` to 1 on the routed stage to save time: the verdict rule needs the
  second base run to tell a regression from a busy box.
- Never turn an `UNRESOLVED` into a pass or a fail by re-running until it flips. Re-run once,
  on a quiet box, and report both runs.
- Do not use the guard as a search objective for the placer or the router (SR-1743).
