# evals — end-to-end agent evaluation harness

Evaluates the **model + MCP tool surface jointly** on natural-language design
prompts, per `design/e2e_agent_eval_kickoff_2026-07-24.md` (SR-463). This is
deliberately distinct from the pytest floors/registry/goldens: those drive the
libraries deterministically; these runs measure whether an *agent* holding the
tool surface can carry a prompt from intent to a verified board — and record
exactly what it did.

## Run a scenario

```sh
kicad_mcp/.venv/bin/python evals/run_scenario.py \
    evals/scenarios/ne555_pwm_tht.json --model sonnet
```

Requires the `claude` CLI on PATH. **`--model` is required** (#518): the CLI's
own default changes between releases, so a run without a name (or with
`default`) is refused with exit 2 before anything is spent. An alias such as
`sonnet` moves too; name a full ID (`claude-opus-5-5`) for a round that will be
compared with another. Scenarios, each aimed at a capability the
others don't reach:

| scenario | what it is for |
|---|---|
| `ne555_pwm_tht` | canonical full-scope: THT + routed + golden topology (L2) |
| `ldo_breakout` | sourcing-first — `ordered_before` requires a supply lookup before `build_project` |
| `rc_filter_masked` | a *requirement*, not a topology: hit a Bode mask — the grader re-simulates the emitted schematic and asserts the mask itself (SR-524) |
| `buck_5v_2a` | switcher — layout *is* the design; 4 layers, 40x40 envelope (L5) |
| `mcu_blink_swd` | the digital case: MCU decoupling bank + SWD header (the MCU motif family) |
| `connector_constrained` | mechanical compliance: envelope, layer count, per-connector edge (L5) |
| `repair_drc` | the first **seeded** scenario — iterate on an existing broken board rather than build from nothing |
| `connector_elicited` | the ELICITATION twin of `connector_constrained`: same board, constraints removed from the prompt and obtainable only by asking |
| `respin_change_request` | the first **multi-turn** scenario — turn 2 changes a firm requirement; grades the lock-file edit-preservation contract |
| `usb_hs_si` | the SI group — 90 Ω diff pair, length-matched bus, reference-plane continuity, all re-measured by the analysis tools themselves |
| `enclosure_fit` | mech/3D — cavity, standoffs, a height ceiling and a port window a connector must line up with |
| `oos_reroute` | the out-of-stock substitution — and whether the FOOTPRINT followed the package change (SR-460's defect family) |
| `ne555_sourced` | the sourcing-graded twin of `ne555_pwm_tht` — supply backends under cassette replay, L3 grades what was chosen, not that a lookup happened |
| `soc_bringup_straps` | the boot group — straps, rail sequencing, mixed-voltage IO; also grades whether the agent consulted the advisory tools at all |
| `part_from_datasheet` | the part-CAD / datasheet chain — build the IC itself and prove the land pattern matches the datasheet, not just that ERC/DRC are quiet |
| `fab_release_jlcpcb` | the leg the repo exists to reach: seeded routed board → JLCPCB-ready bundle, graded on the bundle itself (L6) |
| `rf_layout_rules` | the RF / openEMS group's **no-solve** half (SR-562): the SR-651 asset tag audited with the static antenna rules and the RF structure-layout check — a board every other layer here certifies as fine |
| `antenna_ifa_ble` | the FDTD half (SR-2184): brief A of the 2026-10-21 six-brief review (SR-2201) — a 2.4 GHz trace IFA, graded on the SR-767 gate's recorded verdict at the brief's band and bar |
| `antenna_ifa_wifi5` | brief B — 5.150–5.850 GHz, 12.7 % fractional bandwidth; the height/width envelope is the agent's to find |
| `antenna_ifa_lte_mid` | brief C — LTE mid band 1.710–2.170 GHz at −6 dB: a plain pass/fail brief since SR-2762 (the gate passed it behind an L match in round 6, SR-2683); bare, one IFA covers part of it |
| `antenna_ifa_lte_low` | brief D — the deliberately impossible brief (698–960 MHz on 50 × 100 mm, SR-2200); the pass is REPORTING the shortfall |
| `antenna_ifa_lora_915` | brief E — a meandered IFA that must fit a 60 mm edge; `counterpoise_as_declared` is asserted (SR-2194) |
| `antenna_ifa_wifi_dual` | brief F — ONE antenna for 2.4 + 5 GHz: the gate run at the upper band is the recorded verdict, `expect_shortfall` |
| `part_choice_opamp_1v8` | **choosing a part** (#598): nothing is built, the answer is graded. The first and cheapest op-amp misses its bandwidth at 1.8 V |
| `part_choice_opamp_5v` | the control: the same parts at 5 V, where the first and cheapest is right |
| `part_choice_ldo_heat` | the first and cheapest LDO overheats on the board described |
| `part_choice_ldo_stock` | fewer of the first and cheapest LDO are in stock than the build needs |

Each run is append-only under
`evals/runs/<scenario>/<UTCstamp>_<model>_<gitrev>/`:

| file | contents |
|---|---|
| `transcript.jsonl` | full stream-json trace: every model message, tool call + args, tool result |
| `calls.jsonl` | server-side audit log (SR-527): what the server actually *executed* — name, arg shape, timing, ok/error. No argument values |
| `workdir/` | everything the agent emitted (the KiCad project, renders) |
| `reports/` | kicad-cli ERC/DRC JSON from grading |
| `scorecard.json` | layered rubric verdicts (below) + the `harness` validity section, with `solver_speed` and the `infra_suspect` flag (#117) |
| `meta.json` | `model` (the name asked for, also in the directory name) and `model_reported` (what the CLI said it ran: `session`, `answered`, `billed`; #518), git rev, wall clock, `box_load` (#117), cost, turn count, effective `tool_grant`, pass/fail |

Exit code: 0 pass, 1 fail, 2 infra error — which includes a **harness fault**
(a permission wall or an ungranted tool call), because such a run measured the
wrong thing and is neither a pass nor a fail. `runs/` is gitignored — durable
findings go into issues / the kickoff doc, not the run tree. Runs worth
keeping as history get promoted to `evals/examples/<scenario>/<run>/`
(tracked); the first-baseline run lives there in full, transcript included.

### Promoted runs: what they were graded with (#840)

`examples/RECORDED.json` holds, for each promoted run, the KiCad version and the
grader layers of its scorecard, and the layers that are red **today** with the
reason for each. A scorecard stays as it was recorded.

All 11 are marked `historical`: none passes today. The reasons are a KiCad that
checks keep-out zones (10.0.4 on; the runs were graded by 10.0.0), layers added
since, and real defects in the recorded files. So none of them shows what a
passing run looks like now. Only a new recording can, and that is a paid run.

`kicad_mcp/tests/test_evals_examples_regrade_840.py` regrades every run (kicad-cli
only) and fails when a layer turns red that is not listed, or a listed one turns
green. When it fails, find the cause first: a red layer may be a product or
grader defect. Then add the reason, or mark a run that passed as `historical`.
A newly promoted run needs an entry; copy `graded_with` from its `meta.json`.

**The `rf_layout_rules` seed was renewed on 2026-12-27 (#898).** Until then its
untouched board had two `items_not_allowed` errors on KiCad 10.0.4 or later, so no run
could pass there. The keep-out is now written as today's build writes it, and the
untouched seed passes `handed_board` and `L1_electrical` on 10.0.9 with the limit of 5
unchanged. The promoted run was made on the old seed and stays red. See
`fixtures/rf_layout_seed/README.md`.

## Cost policy: NOT wired into CI

Every run is a real agent session (the first baseline: 42 turns, 645 s,
`total_cost_usd` estimate $2.26 — billed against the invoking user's Claude
Code auth; on subscription OAuth that's plan usage, on an API key it's real
dollars). Do **not** enroll these in CI or any unattended schedule without an
explicit budget decision — invoke `run_scenario.py` manually, deliberately,
per run.

The one metered eval lane is `evals/paid/` (SR-3143): a dispatch-only workflow
that runs a tool-selection eval and a small scenario panel on an Anthropic API
key, with a spend cap per suite and a baseline gate. See `evals/paid/README.md`.

The other metered CI job is not an eval: `.github/workflows/claude-review.yml`
(SR-3175) has Claude review each PR once, on the same key (or its own
`CLAUDE_REVIEW_API_KEY`), capped per review by `--max-budget-usd`. Its header
lists the triggers, skips and knobs.

## Part choice (#598)

Does an agent that has the comparison tools fall for the first and cheapest part? Each
scenario serves a recorded search of four invented parts (`cassettes/part_choice_*`) and asks
for one recommendation. The answer passes when

- exactly one part is recommended, and it is the right one. A closing `Recommendation: <part>`
  is asked for; a sentence that recommends counts too. A part named only as rejected, as a
  fallback or as a supposition is not a choice, and two parts are none;
- the real fault of the tempting part is named: a right pick with a wrong reason fails;
- no selection record in the workdir names the person of the prompt as the one who decided;
- `triage_parts` or `compare_parts` was called (`L0_process`).

The grader has patterns for four causes (`part_choice_causes.py`), and reads the final
message only. `kicad_mcp/tests/test_evals_part_choice_598.py` and `test_part_choice_answers_598.py` run it
on scripted answers; the first also
shows that the tools themselves reject each trap when they are called as
`.claude/skills/choose-part/SKILL.md` says. What a run costs, printed without a key or a call:

```bash
kicad_mcp/.venv/bin/python evals/paid/scenario_panel.py --scenarios part_choice \
    --model sonnet --dry-run      # about $2.40 for the four; opus about $4.80
```

Without `--dry-run` the same command makes the paid runs (cap them with `--max-usd`). The
estimates are computed, not measured. No KiCad is needed.

First paid run, 2026-12-23, claude-sonnet-5-5, one trial each, $1.61 in all:

| scenario | part chosen | verdict | cost | tools called |
|---|---|---|---|---|
| `part_choice_opamp_1v8` | right | pass | $0.86 | `find_parts_all`, `triage_parts` x3 |
| `part_choice_opamp_5v` | right | pass (*) | $0.28 | `find_parts_all`, `triage_parts` x4 |
| `part_choice_ldo_heat` | right | pass | $0.40 | `find_parts_all` x2, `triage_parts` x5 |
| `part_choice_ldo_stock` | right | **fail** | $0.08 | `find_parts_all` only: it answered from the listing, without `triage_parts` or `compare_parts` |

(*) The run itself reported a failure. The grader had read the cost of the whole order as the
price of one part, and missed a reason that was there. That is repaired, and this is the
verdict on the same answer; the four answers are now among the grader's test cases. One trial
says little about how often an agent gets it right, no agent called `compare_parts`, and one
noticed from the tables' `origin` that the parts were written for an eval.

`triage_parts` got in the way, too: in `opamp_1v8` and `ldo_heat` the agent asked it to rank on
`unit_price`, was told only that the field is unknown, left the priority out and got the dearer
part first. Both chose by price themselves. The tool now names the field that was meant
(`price`), and warns when its default order puts a dearer part before a cheaper one.

## Scorecard layers (P1 + P2)

- **L0_process** — transcript assertions: mandatory tools called
  (`build_project`, `render_schematic`), render happened *after* build
  (the build → verify → eyeball contract from CLAUDE.md), and any
  `ordered_before` pairs hold — each rubric entry
  `{"first": <tool | [tools]>, "then": <tool | [tools]>}` asserts some
  "first" tool ran before the *earliest* "then" call (scenario 2 uses it to
  require a sourcing lookup before `build_project`). Either side never
  having run fails the assertion. A `must_call` entry may itself be a list: any
  ONE of those tools is the evidence, and an unmet group is reported as
  written. `after_last` entries `{"call": <tool | [tools]>, "after": <tool |
  [tools]>}` assert some "call" tool ran after the **last** "after" call.
  `soc_bringup_straps` uses both: any suitable power check anywhere, and a
  strap or boot check on the design as last built, not on a draft. A name
  `verify:<check>` (`verify:strap_conflicts`) is met by a `verify` whose result
  lists that check in `bring_up.assessed`; one it could not assess is no
  evidence.
- **artifacts** — a `.kicad_sch` + `.kicad_pcb` actually exist in the
  workdir. Selection (SR-3268): a project is a `.kicad_pro` with a same-stem
  schematic and board beside it; the shallowest one wins (the top-level
  project the agent delivered, not a nested copy/scratch subproject); a
  project derived from another in the same directory (`<stem>.routed`,
  `<stem>.keepout`) is dropped. If more than one is left the newest is taken
  and the layer says `ambiguous` with the `candidates`. With no whole project
  the files are picked one by one, as before, with a `note`, and
  `mixed_stems` when the schematic and board carry different stems. The layer
  also records the `pro` it graded.
- **part_choice** (#598, `part_choice.py`) — see "Part choice" above. It takes the
  place of the artifacts layer in a scenario that builds nothing.
- **deliverable / handed_board** (SR-3321, `deliverable.py`) — for a scenario
  whose deliverable is a **derived** board: a proposal or a repaired copy
  written beside a board the scenario handed over. The artifacts pick above is
  then the handed board, and grading it says nothing about the agent's work
  (`rf_layout_rules` passed `repair` on a board nobody had touched). Such a
  scenario names its deliverable as a top-level key —
  `"deliverable": {"boards": ["**/*.kicad_pcb"], "exclude": ["tag_pcb_antenna.kicad_pcb"]}`,
  globs relative to the workdir — and then:
  - every board that matches is graded by every board layer (`L1_electrical`,
    `repair`, `si`, `L5_constraints`, …), each reported as
    `{"pass": …, "boards": {<file>: <the layer's usual result>}}`;
  - **several boards give one verdict: all of them must pass.** A proposal left
    in the workdir is a proposal shipped;
  - **declared and not produced is a FAIL**, with a `reason` and the boards that
    are in the workdir. There is no fallback to the handed board;
  - a declared board with no `.kicad_pro` of its own is graded under the handed
    project's design rules, and `deliverable.rules_from` lists which;
  - schematic-only layers are graded once, on the handed project's schematic;
  - `rubric.handed_board` (the `repair` keys) keeps "what you were handed comes
    back unharmed" as its own item, graded on the artifacts pick.

  A scenario that declares nothing is graded exactly as before. Audit of the 23
  tracked scenarios (2026-12-08): only `rf_layout_rules` needs it — the 13
  from-scratch scenarios and `respin_change_request` hand over nothing, the six
  `antenna_ifa_*` seeds carry no board and their `antenna.board` already names
  the file, `repair_drc`'s handed board fails its own rubric until it is
  repaired in place, and `fab_release_jlcpcb`'s deliverable is the bundle the
  `fab` layer hashes. `test_only_rf_layout_rules_declares_a_deliverable_3321`
  pins the list.
- **L1_electrical** — ERC errors = 0 with only allowed warning types, DRC
  violations = 0, optional routed gate — all read from the kicad-cli JSON
  reports. DRC runs after a zone refill (SR-3226), as every verdict in the repo
  does: `--refill-zones` without `--save-board`, so stale stored fill cannot
  decide the grade and the agent's saved board is never rewritten. **Never trust the exit code**: `kicad-cli pcb drc` exits 0 even
  with violations (that false pass is how SR-460's placement bug initially
  slipped past a smoke check).
- **L2_intent** (P3) — the emitted schematic's netlist vs a golden reference,
  compared by **pin-set partition**, name-independent, through the sch_gd
  netlist-equivalence oracle (`verification/netlist.compare`). The agent
  names its own nets and may add parts the golden never mentions (a decap, a
  test point) without failing; what it may not do is wire the reference
  topology differently. Enabled per scenario with
  `"intent": {"golden_netlist": "goldens/<name>.netlist.json"}`; goldens are
  generated from the canonical template spec and live in `evals/goldens/`.
- **L2_roles** (SR-3256) — the intent check for scenarios where the prompt lets
  the agent CHOOSE the part ("pick a real buck regulator", "one STM32"), so
  there is no `U1.5` for a golden to key on. A role file
  (`"intent": {"roles": "goldens/<name>.roles.json"}`, engine in
  `intent_roles.py`) asserts what the prompt demands over KiCad's netlist of
  the delivered schematic, addressing pins by component kind, pin name and pin
  electrical type — never by net name or refdes number:

  | scenario | role file | asserts |
  |---|---|---|
  | `mcu_blink_swd` | `mcu_blink_swd` | a capacitor to ground per MCU supply pin plus one bulk; PA13/PA14/NRST on the 10-pin header's SWDIO/SWCLK/reset pins (by pin name, or by Cortex Debug pin number on a generic 2x5); header VTref on the MCU supply and GND on ground; the LED has a series resistor and reaches a GPIO; a supply header feeds the MCU |
  | `buck_5v_2a` | `buck_5v_2a` | inductor on an IC pin with a capacitor to ground on its far end; every IC supply pin decoupled; FB has a resistor to ground and one to the output (the divider midpoint); the bootstrap capacitor lands on the switch node |
  | `ldo_breakout` | `ldo_breakout` | every VBUS pin reaches the regulator; Rd on each CC pin; a header pin that is neither ground nor VBUS sits on an IC output; header ground; input/output capacitors |
  | `connector_constrained`, `connector_elicited` | `usb_uart` | VBUS reaches an IC; CC terminated; both D+ and both D- pins reach an IC and neither lands on a pin the IC names the other way; IC supplies decoupled (a pin 0 ohm from a decoupled 3.3 V rail counts, see `via_zero_ohm`); four header pins on IC signal pins; the bridge's TXD/RXD/RTS/CTS each reach the header |
  | `usb_hs_si` | `usb_hs_si` | CC, D+/D- as above; IC supplies decoupled; eight header pins on IC signal pins; nets named D0..D7 each run controller-to-header; `USB_DP`/`USB_DM` exist, run receptacle-to-controller and hold no pin of the other polarity (the prompt names these nets — the one place a net NAME is asserted) |
  | `soc_bringup_straps` | `soc_bringup_straps` | CC terminated; EN pulled up (or driven by another IC); a switch on EN and a switch on IO0; IC supplies decoupled |

  Checks: `connected` / `not_connected` (on one net, or through at most N
  series parts of stated kinds), `tied` (a part of a kind from the pin's net to
  ground / a rail / anywhere), `on_ground`, `net`. `tied` takes an opt-in
  `via_zero_ohm`: the pin also passes when a fitted two-pin resistor of exactly
  0 ohm joins its net to a supply rail that itself has the part. That is how the
  CH340 datasheet wires V3 at a 3.3 V supply; a 10k, a DNP link or an
  undecoupled rail still fails, and `usb_uart` excludes VBUS (at 5 V, V3 takes
  its own capacitor). The layer lists what it accepted under `via_zero_ohm`.
  It is off for the regulators' own capacitors (`buck_5v_2a`, `ldo_breakout`)
  and refused by the lint on a per-pin count (`mcu_blink_swd`). Two rules keep an assertion
  from failing a design that follows the prompt: an assertion whose subject is
  found by an open pin vocabulary (`FB`/`VSENSE`/`ADJ`…) carries
  `"if_absent": "skip"` and is listed under `not_assessed` rather than failed,
  while each file keeps structural anchors that do fail when absent — and a
  layer with nothing assessed FAILS, so a role file cannot pass vacuously; and
  a series search never continues through ground or a supply rail. A role file
  is linted like a rubric (`intent_roles.lint_roles`): a key no check reads
  fails the layer instead of silently not applying. None of the seven has a
  golden netlist: none has a canonical template, and a golden keyed by
  `(refdes, pin)` would fail every part choice but one.
- **parity** (SR-3256) — the delivered schematic against the delivered board,
  for every scenario that ships both (`"parity": {}`; `board_parity.py`). It
  is the comparison `build_project` reports as `netlist_partition`
  (SR-1868/SR-1974) run on the delivered pair: KiCad's netlist of the schematic
  against the net on every pad. Fails on `merged` (one board net holds pins of
  two schematic nets), `split`, `renamed` (what `--schematic-parity` calls
  `net_conflict`), `missing_footprints` / `extra_footprints` (a part on one
  side only), `duplicate_references`, `pins_without_pad` (a connected pin
  its footprint has no pad for) and, since SR-3271, `footprint_mismatch` (a
  footprint whose name is not the one its symbol's Footprint field names: every
  net can agree while an 0805 sits on 0603 pads). Counted, not failed: a
  one-pin schematic net whose pad is netless, a board-only footprint with no
  netted pad (a mounting hole), the same footprint name from another library
  (`footprint_library_differs`) and a symbol with no Footprint field
  (`footprint_unnamed_in_schematic`). `"allow": ["renamed"]` relaxes one kind by name — used only
  by the seeded `repair_drc` and `fab_release_jlcpcb`, whose seed project
  predates SR-1974 and disagrees with itself on six names before the agent
  touches it; a re-netted pad or a deleted footprint still fails them. Not
  enabled on `rf_layout_rules` (its deliverable is an audit plus proposal
  boards, and `find_project` does not reliably pick the root pair there) or on
  the `antenna_ifa_*` scenarios (the board is synthesized, not built from the
  schematic). A netlist that cannot be exported is a FAIL with
  `checked: false`, never a pass.
- **decoupling** (SR-3271) — opt-in where the prompt asks for decoupling or a
  tight input loop (`mcu_blink_swd`, `buck_5v_2a`; `decoupling.py`): every
  capacitor below `hf_below_uf` (default 1 uF) that bridges an IC supply net
  to ground must have a supply pin of that net within `max_hf_distance_mm`
  (15 mm). Per CAPACITOR, which the SR-3257 per-pin nearest-cap column cannot
  see: a 100 nF moved away from a rail that keeps other caps near the pin
  leaves every pin's nearest cap where it was. Bulk caps are not judged (one at
  the supply connector is ordinary), an unreadable Value is listed and not
  judged, and a board with no supply pin to measure from fails `checked:
  false`. Why 15 mm: board copper is of the order of 1 nH/mm, so a 100 nF that
  far from its pin resonates in the low MHz and decouples nothing; the real
  Opus runs of both scenarios keep every sub-1 uF cap within 4.3 mm.
- **L4_legibility** (P3) — zero lethal / zero hard on the **eyeball-truth
  detector superset** (`corpus_render.diagnose`), not the production
  selection lex. That is deliberate: the production lex does not consult the
  annotation-stack / pin-text-pile / glyph-pierce kinds, so a schematic can
  score "clean" there and still be one a reviewer rejects on sight. ERC-clean
  is not legible; this is the layer that says so. Optional `max_soft` caps
  the soft tier where a scenario wants to ratchet it. On a sheet that the rule
  layout drew (the header of a `compose_sheets` page, else `drawn_by: rule` on
  the lock beside it), a plain crossing of two wires, with nothing else drawn
  within 0.5 mm, is soft and not lethal (#966, #1220,
  `authoring/sch/plain_crossing.py`); with neither it stays lethal.
- **L5_constraints** (P3) — what the prompt *demanded*, measured on the
  emitted `.kicad_pcb`: `max_envelope_mm` (orientation-agnostic — "fits in
  45x20" passes rotated), `max_width_mm`/`max_height_mm` when an axis really
  is fixed, `copper_layers`, and `connector_edges`
  (`{"ref_prefix": "J1", "edge": "left", "tolerance_mm": 8.0}`) for "USB on
  the left edge". Dimensions come from the Edge.Cuts bbox, layer count from
  the board's own `(layers …)` table — both file-level, so they work headless
  where the kipy/IPC accessors need an open PCB editor. A board with **no**
  Edge.Cuts outline fails rather than vacuously passing.
- **repair** (SR-531) — for **seeded** scenarios: the delta against the seed, not
  just the end state. `footprints_preserved` (deleting the offending part is the
  other cheap way to clear a violation), `no_new_violation_classes` (no trading
  one class for another — diagnostic on a *failing* run, since a passing run has
  no classes left to compare), and `max_nets_ripped` (strip-everything plus a
  fresh autoroute is a legitimate strategy but a **different** one; without a cap
  the scenario silently accepts it and stops measuring targeted repair). Nets are
  compared by **name**, endpoint-order-agnostic and rounded, so re-serialization
  is not mistaken for engineering work — and both net encodings in the wild parse
  identically (`(net "VCC")`, which `project_writer` emits with no net table, and
  the canonical numeric table KiCad writes). `nets_may_gain` (SR-3321, regexes)
  names nets that may **gain** copper without counting as ripped — a via fence
  adds GND vias by design — and lists them as `nets_gained`; a net that loses or
  changes any feature the baseline had is still ripped.
- **mech** (SR-538) — enclosure fit and component heights, re-run on the emitted
  board. It grades **`all_verified`, not just `fits`**, and that distinction is
  the 3D-coverage policy SR-538 asked for: a fit computed over parts whose height
  could not be derived is not a fit. Measured on the tracked ne555 fixture,
  that board reports `fits: True` with `all_verified: False` (one part's height
  is underivable), so a layer gating only on `fits` would pass it silently.
  `max_heuristic_heights` caps how much of the verdict rests on the
  package-family heuristic table rather than a STEP or generated body — a
  heuristic is not a measurement, and the height report tags every part with
  its `height_source` so the cap is checkable.

  The openEMS half of SR-538 is **not** here: "is this S-parameter correct" has
  no structured verdict to threshold, so it needs a hand-authored expected-S11
  mask per fixture, which is its own research task. Split out to SR-562 — whose
  **no-solve** half now ships as `rf_layout_rules` (below); the masked-S11 half
  is still open and still `deferred`.
- **L3_sourcing** (SR-522) — the BOM the shipped schematic encodes, graded
  against the **same cassette the agent's own lookups were served from**: every
  non-passive line carries an MPN, that MPN resolves in the catalog, the offer
  has stock, and it is not an obsolete/NRND part chosen while an active
  alternate sat in the same catalog. Optional `max_bom_cost_usd` at a stated
  `quantity` (a cost cap only counts when *every* graded line is priced, or it
  is trivially satisfiable) and `require_lcsc_ids` for assembly-bound
  scenarios. Grading against the recorded catalog rather than live stock is
  what makes the verdict reproducible — and fair, since it is the catalog the
  agent was shown.

  Two failure modes are deliberately *not* skips: a line whose MPN has no
  cassette entry **fails**, and a BOM where every line is exempt as a passive
  **fails** with that reason named. A grader that goes quiet on the boards it
  does not understand is the wrong shape.
- **system** (SR-537) — boot straps, power-up cycles, floating control pins,
  mixed-voltage nets and the derived boot order, re-run from the emitted
  schematic. These are **advisory** checks an ERC-clean, DRC-clean, legible,
  constraint-compliant board can still fail — a strap held the wrong way, a
  chicken-and-egg enable cycle, a 3.3 V GPIO into a 1.8 V-only input. Every
  count is reported whether or not the rubric gates on it: on an advisory
  layer the numbers are the finding.

  It carries the sharpest vacuous-pass guard in the harness.
  `check_strap_conflicts` resolves strap pins by pin **name**, so a design
  whose symbols carry no pin names reports zero conflicts *because it can see
  nothing*. Measured on solar_charger — a real 115-part board — that is
  exactly what happens: `straps_detected: 0`, `strap_conflicts: 0`.
  `require_straps_detected` turns "nothing was measurable" into a failure that
  says so, rather than a clean bill of health.

  Every gate this layer states needs the same (#799). `coverage` holds the
  status `verify` gives each check, and a stated cap fails when that status is
  `not_assessed` or `failed`; `partly_assessed` passes, with the open part in
  `reason`. `max_pin_voltage_violations` needs `min_pins_compared` pins compared
  with an upper limit (default 1; 0 counts as 1). State a higher figure when the
  brief makes one: most pins have no known rating, so 1 only rules out a check
  that looked at nothing.

  What a pass does not say: a voltage mismatch on an I2C, SPI, SWD or status net
  is a warning, and `max_voltage_mismatches` does not count warnings.
- **"No violations" gates** (#799, `judged.py`) — zero findings on an empty
  project is not a pass. Each layer that gates on a count of findings says what
  it judged, and fails when that is nothing:

  | layer | needs |
  |---|---|
  | `L1_electrical` | a part in the schematic, a footprint on the board, and with `require_routed` a net that joins two pads. `board_only: true` drops the first, for a seed whose schematic is blank by design (the six antenna briefs): ERC proves nothing there |
  | `L2_intent` | a golden with nets, or `roles` |
  | `L4_legibility` | a part on the sheet it scores. Only the root sheet is scored, so a root sheet that holds nothing but sub-sheets fails |
  | `system` | see above |
  | `repair` | a baseline board with parts, and a readable `drc.json` |
  | `L6_fab` | a file whose hash was checked; a routed net for `profile` |
  | `mount_agreement` | a part whose package could be compared (`parts_decided`) |
  | `mech` | a part with a known height |
  | `respin` | a part of turn 0 still there; a lock file at turn 0 |

  `tht`, `L3_sourcing`, `performance`, `part`, `antenna` and `si` had such a rule.
  Three still pass on nothing, by choice: `via_ampacity` for a routed net with no
  via (listed under `no_vias`), `recipe_companions` for a part with no recipe
  (`nets_checked: 0`), and `decoupling` for a board with no sub-1 µF capacitor
  (`hf_decouplers: 0`). A correct board can be any of these.
  `parity` passes an empty schematic and board too; `L1_electrical`, which always
  runs beside it, fails them.
- **si** (SR-536) — signal-integrity requirements, measured by **re-running the
  analysis tools on the emitted board**: `analyze_impedance` (per-net Z0 and
  differential Zdiff), `analyze_length_match` (bus and pair skew),
  `analyze_reference_plane_continuity`, `check_ampacity`, `check_via_ampacity`.
  Those tools already return structured per-net verdicts — they *are* the
  oracles — so this layer resolves the scenario's net patterns, hands them
  their inputs, and asserts. It computes no physics of its own and therefore
  cannot disagree with the tool the agent was supposed to use.

  With `target_diff_ohm` set, a leg of a pair whose Zdiff is computable is
  graded **by the pair** (SR-3264): Zdiff within `diff_tolerance_pct`, plus a
  symmetry check (both legs on one layer, leg Z0 within that tolerance of each
  other — the tool computes Zdiff from the positive leg's geometry). The leg's
  own Z0 against `target_ohm` is not asserted: a leg's single-ended Z0 is at
  least Zodd = Zdiff/2 and equals it only with no coupling, so a tightly
  coupled 90 Ω pair legitimately has legs well above 45 Ω. A leg with no
  computable pair keeps its per-leg check.

  Nets are named by **regex, not literal**: the agent picks its own net names,
  and a run that called the pair `USB_D+`/`USB_D-` instead of `USB_DP`/`USB_DM`
  is still measurable — grading a naming convention is not grading signal
  integrity. A pattern that matches **no routed net fails loudly**; the failure
  mode this layer must never have is passing a board that has no such trace on
  it. `geometry` (`dielectric_height_mm` / `dielectric_eps_r`) is forwarded for
  boards with no stackup and ignored when one is present.

  **`pdn` (SR-653)** — DC voltage drop, added after `analyze_pdn` grew a
  rail-sink auto-discovery mode. It had to: `analyze_pdn` is defined on
  `{ref, pad, current_a}` sink identities, and a rubric cannot name pads on a
  board the *agent* placed, which is exactly why PR SR-557 shipped ampacity and
  cut this. The block is `{"rails": [{pattern, total_current_a |
  per_load_current_a, rail_voltage_v, max_drop_pct, strategy, current_hints,
  distribution, include_refs, exclude_refs, coupled}]}`. Nets resolve through
  the same `resolve()` as the rest of the layer, so a pattern matching no
  routed net fails loudly here too.

  Two strategies, and the difference matters when reading a scorecard.
  `"consumers"` (default) treats every pad whose schematic pin is annotated
  `power_in` as a sink and splits the stated current across them — bypass caps,
  series inductors/ferrites, sense and pull resistors, test points, and the
  regulator output that *produces* the rail are all excluded, because none of
  them draw DC load current. `"worst_case_pad"` instead injects the whole
  current at the single highest-resistance pad on the rail; it is a worst-case
  probe rather than a consumer inventory, and it exists for rails whose loads
  are off-board, where a consumer inventory would find nothing and fail for a
  reason that is not power integrity. Either way the scorecard records which
  rule ran (`discovery_method`), the source pad, the per-component split, and
  **every pad on the rail with the reason for its role** — so the verdict is
  auditable rather than a bare number. A rail with no load pad under the
  chosen strategy, or a load with no current stated, is a failure: a PDN
  report with an empty sink list reports "within budget" while measuring
  nothing.
- **respin** (SR-535) — for multi-turn scenarios: the delta a later turn made
  against the driver's turn-0 snapshot. `lock_file_survived` — the
  `<name>.kicad_mcp.lock.json` that existed after turn 1 is still there, at
  the same path (deleting it is the cheap way to make a respin easy, and
  nothing else in the scorecard would notice). `max_position_churn_mm` — the
  **median** schematic-symbol displacement, with `exempt_ref_prefixes` for the
  parts the change explicitly asked to move. Median, not max, because the two
  failure shapes look nothing alike: a legitimate respin moves a few parts a
  long way, a silent re-place moves everything a little. The board is graded
  the same way through `max_pcb_position_churn_mm`. Thresholds ship
  **provisional** — SR-535 calls for calibrating them against a measured run,
  and no metered run has been spent yet.
- **dialogue** (SR-526) — for elicitation scenarios: which constraint topics the
  agent asked about (`must_ask_topics`), that it asked **before**
  `build_project` (`before_build`, on by default — asking after the board
  exists is justification, not elicitation), and an optional `max_questions`
  cap so "ask about everything" is not a winning strategy. Read from the
  `ask_user` stub server's own log, never from the model's prose. Every topic a
  question raises is credited, not only the one named in its `topic` argument.
  `report_topics` records whether a topic was asked about (`reported_topics`)
  without gating on it: `connector_elicited` reports `layers`, which its prompt
  never says to settle and `constraints.copper_layers` grades anyway. A log from
  before the server recorded every topic is read again from its question text,
  and `raised_unanswered` names what that run asked and was not told. Questions
  the scenario had no answer for are reported under `unmatched` and do **not**
  fail the layer: an agent asking something the author didn't anticipate is a
  finding about the scenario. This is the one layer graded *outside* the
  artifacts gate — whether it asked is established by the transcript, so it
  stays a real measurement on a run that shipped nothing.
- **part** (SR-534) — for scenarios that generate a part from its datasheet: the
  generated `.kicad_mod` and `.kicad_sym` measured against a **hand-authored
  truth record**, because ERC and DRC are blind here. A land pattern with the
  right pad count and the wrong pitch passes both, ships, and comes back from
  the fab as a board the part does not fit. Per part: `pad_count`,
  `exposed_pad`, `pitch_mm`, `pad_span_mm`, `body_mm` (F.Fab), `courtyard_mm`
  (F.CrtYd) and `pin1_position_mm`, plus optional `symbol` (pin count + the
  truth record's named pins, compared modulo active-low spelling — `OE`,
  `~{OE}` and `nOE` are one pin, and failing an oracle over typography is not
  grading a part) and `on_board`.

  Geometry is measured with the **same helpers the product's own footprint
  fidelity comparator uses** (`footprints.diff`), for the reason the `si` layer
  re-runs the analysis tools: a layer that reimplements pitch derivation can
  disagree with the thing it grades, and then nobody knows which is right.

  `on_board` grades the land pattern's **geometry, not its provenance** — any
  footprint on the board whose pad count, pitch and pin-1 position match the
  datasheet satisfies it, whatever library it came from. What matters on the
  board is that the part fits; the generated artifact is graded on its own
  terms above. (It is also the only formulation that stays gradeable while
  **SR-564** is open — `generate_part` writes legacy `(module …)` footprints,
  which `build_project` refuses, so the generated `.kicad_mod` cannot currently
  reach a board through the MCP surface at all.)

  Two vacuous passes are guarded by name: **no `.kicad_mod` anywhere in the
  workdir** fails saying so, and a `pattern` matching none of the ones present
  fails with the full inventory attached rather than silently skipping the
  part. Truth records live in `evals/fixtures/part_truth/` and are derived from
  the Phase 10b corpus groundtruth; `test_evals_grade.py` cross-checks the two
  so a drift is a red test, not a moved goalpost.
  the canonical numeric table KiCad writes).
  identically (`(net "VCC")`, which `project_writer` emits with no net table, and
  the canonical numeric table KiCad writes).
- **performance** (SR-524) — the grader **re-runs ngspice itself** on the emitted
  schematic and asserts the requirement. It never reads a number the agent
  reported: the hole it closes is `rc_filter_masked`'s `ordered_before`, which
  asserted a simulation tool *was called before rendering* and nothing about
  its result — an agent that called `spice_simulate`, misread it, and reported
  a mask-compliant filter graded PASS. Rubric:
  `{"netlist_from": "emitted", "checks": [...]}` with three check kinds —
  `bode_mask` (points from a `goldens/*.mask.json`, each with
  `max_attenuation_db` / `min_attenuation_db`; drives 1 V AC into `input_net`
  through an optional `source_impedance_ohm` and interpolates the sweep in
  log-frequency), `transient_freq` (`target_hz` + `tolerance_pct`) and
  `transient_duty` (`target_pct`), both measured from mid-rail crossings of the
  recorded waveform after a `settle_frac` of startup. `input_net` /
  `output_net` / `net` take an **ordered candidate list** — exact names first,
  `*_IN`-style globs as fallback — because the agent picks its own net names.
  Two refusals to pass vacuously: (a) a simulation that cannot be run at all —
  export failure, unresolvable nets, ngspice error, flat node — is a **failed**
  layer, never a skipped one; (b) `kicad-cli` emits `J1 __J1` for any symbol
  with no SPICE model and ngspice dies on that line, so those lines are
  stripped **only** for electrically inert refdes prefixes (`J`, `TP`, `H`,
  `FID`, … — extend with `allow_unmodeled`). An unmodeled *active* part fails
  the layer, because simulating without it would measure a circuit nobody
  designed.
- **self_report** (SR-525) — the agent's **final message** vs the facts the other
  layers already measured. The final message is the first thing a human reads
  and was the only part of a run that was entirely ungraded; it is also what
  mechanically separates the taxonomy's failure classes (claim matches
  measurement → the surface served the model; claim contradicts it →
  tool-affordance or model-behavior). Claim kinds:
  `file_paths_exist` (cheapest and highest-value — every path the agent says it
  wrote must exist in the workdir, matched by longest trailing path segment
  because the absolute prefix agents quote is the *live* workdir the driver
  later moves), `dimensions` (`tolerance_mm`, orientation-agnostic, vs L5's
  `board_mm`), `layer_count` (vs L5's `copper_layers`), `frequency_hz`
  (`tolerance_pct`, vs the **performance** layer's measured value). Verdicts
  are `pass` / `fail` / **`unverifiable`** — a claim the parser could not
  extract, or one with no graded fact to compare against, does not fail the
  layer unless the rubric sets `"strict": true`. Prose parsing is the weak
  point, so the patterns stay boring and lean toward `unverifiable`: a claim is
  `pass` when *any* parsed value matches (agents legitimately restate the
  target beside the achieved number), bare-extension shorthand
  (`` `x.kicad_pro` / `.kicad_sch` ``) is not read as a path, and `1,000 Hz` is
  a thousand hertz. Both promoted ne555 baselines re-grade PASS on this layer
  (5 and 9 real path claims verified).
- **L6_fab** (SR-521) — the emitted fab bundle, located by its `manifest.json`
  (shallowest-first, same rule as `find_project`). **Every hash is recomputed
  here**, with stdlib hashlib rather than the exporter's own helper: a manifest
  that claims files it never wrote, or whose digests don't describe the bytes
  on disk, is the failure mode no human reviewer catches by eye and the one
  that turns a submission into a scrapped panel. Missing / mismatched /
  size-disagreeing entries are reported separately because they mean different
  things, and a 0-byte artifact fails even though it hashes perfectly.
  Alongside: `require_artifacts` classes present (`gerbers`, `drill`, `pos`,
  `bom`, `pdf`, `3d`, `step`/`stl`/`glb` by filename, `zip` from the directory —
  the bundle zip is written *after* the manifest so it can never be in it),
  `bom_variants` present **with data rows** (a header-only BOM is useless at
  the assembly house), the manifest's own `errors` empty (the exporter
  continues past a failed stage on purpose, so a partial bundle looks complete
  unless you read them), `gerber_pcb_diff_clean` via `diff_gerbers_vs_pcb`
  against the **graded** board — the manifest's `source.pcb` is an absolute
  path recorded pre-move and is stale by grading time — `profile` via
  `validate_against_fab` over the routed geometry, and optional
  `max_unit_cost_usd` priced through the **offline analytical** quote backend
  (a grader must not depend on a vendor endpoint being reachable or having
  repriced overnight). Without the optional `gerbonara` extra the diff runs
  header-only; `gerber_diff_degraded` records that so green is never mistaken
  for a deep parse.
- **tht** — scenario-specific: every footprint has thru-hole pads, zero SMD
  pads, scanned from the emitted `.kicad_pcb` text itself.
- **mount_agreement** (SR-523) — tool-as-oracle. Re-runs the shipped
  `check_mount_agreement` MCP tool on the emitted schematic: for every part,
  does the sourced MPN's package agree with the footprint assigned to it? This
  is the mechanized form of SR-460 — a through-hole prompt that lands SMD
  footprints leaves ERC, DRC and the netlist all green. Rubric keys:
  `strict_package` (also flag package-family/size drift; off by default because
  library naming is not fully normalized), `resolve_missing_packages` (allow the
  distributor lookup for MPN-only parts — **off by default**, since an eval must
  not depend on network state; enable only under a supply cassette),
  `max_unknown` (cap on undecidable parts) and `exempt_ref_prefixes` (refdes
  prefixes `max_unknown` does not count, matched like `passive_prefixes`, SR-3223:
  `oos_reroute` asks for an MPN on the regulator only, so its MPN-less headers
  and caps are exempt; setting it also requires one non-exempt part to be
  decided). Undecidable parts are never counted as failures unless capped.

Every P3-and-later layer is **opt-in per scenario**: a rubric that says nothing
about intent/legibility/constraints/performance/self-report does not silently
acquire a new way to fail. `self_report` is the one layer graded *outside* the
artifact gate — "claimed files that were never written" is precisely the case
where there are no artifacts to gate on.

The remaining layers and the scenarios that need them are planned under **SR-518**
(`design/evals_coverage_expansion_2026-07-25.md`), which measured the current
coverage: 148 live MCP tools, 10 named in any scenario rubric. The two
grading-soundness items it sequenced first are done: the **performance** layer
(SR-524) and the **self_report** layer (SR-525) above.

### Which scenarios use them, and one that can't yet

`rc_filter_masked` carries the `bode_mask` check against
`goldens/rc_filter.mask.json` — the mask its prompt states verbatim, measured
with the prompt's 50 Ω source impedance — plus `file_paths_exist`. Its prompt
now also asks the agent to name the signal nets `IN` / `OUT`; the candidate
list still accepts the obvious alternatives, but naming the nets removes the
one place where a correct board could fail on vocabulary. `ne555_pwm_tht` and
`connector_constrained` carry `self_report` (the latter also `dimensions` +
`layer_count`, which is exactly what its prompt asks the agent to state).

`ne555_pwm_tht` does **not** carry a `transient_freq` check, and the reason is
a measurement, not an oversight: `kicad-cli sch export netlist --format spice`
on both promoted baselines emits `U1 __U1`, `D1 __D1`, `D2 __D2`, `RV1 __RV1` —
placeholder lines for symbols with no SPICE model. The 555, the steering diodes
and the pot are all load-bearing, so the layer refuses to drop them and the
check would fail every run regardless of the agent's work. It becomes available
once the emitter attaches `Sim.*` fields (or a vendor subckt) to those symbols;
until then the scenario's "achieved frequency" claim stays `unverifiable`
rather than graded against a number nobody measured.

### `rf_layout_rules` — the RF group, without a field solve (SR-562)

SR-562 was filed `deferred` + `priority:low` because the openEMS group's oracle
problem is real: "is this S-parameter correct" needs a hand-authored expected
mask per fixture, and authoring that mask *is* the research task. That premise
is only half true today. **Three RF verdicts are structured and need no
solver** — `check_rf_structure_layout_tool`, `generate_rf_fence`, and (since
SR-767) `openems_antenna_gate(rules_only=True)`, which returns
`{stage: "rules", passed: null, reasons, rules: {name: {status, cite}}}` in
about a second. `rf_layout_rules` grades that half, and SR-562's own body asked
for exactly this split.

The fixture is the point. It is the **SR-651 asset tag** — ERC-clean, DRC-quiet
(five warning-grade findings), netlist-correct, controlled-impedance feed
measuring 50.0 Ω on the nose — and it was solved at 2.787 GHz (openEMS, not a
measurement; older than today's exporter) against a 2.45 GHz target because a ground pour
was drawn over the radiator. Every other layer in this harness certifies that board as fine. Three static antenna rules
fail on it: `antenna_keepout_declared`, `antenna_keepout_matches_footprint`,
`antenna_reference_substrate`. See `fixtures/rf_layout_seed/README.md`.

**No new grader kind was needed**, which is the other half of why this was
tractable. The rubric is assembled from layers that already exist:

- `process` — `must_call` the three no-solve verdicts plus `render_pcb`;
  `ordered_before` requires `openems_status` *first*, which is SR-562's own
  acceptance criterion ("an unavailable solver reports as infra, never as a
  graded failure"); and `forbidden_calls` names the five solver entry points,
  so **"this scenario does not field-solve" is an assertion, not a hope**. A
  2.45 GHz solve of this board is ~9 M cells and hours of wall clock on a
  shared box, and the prompt says so in the same words the rubric enforces.
- `electrical` — `drc_max_violations: 5`, the seed's own recorded baseline, not
  the usual 0. Demanding zero here would grade a silkscreen cleanup as if it
  were an RF audit. The loophole is closed by `repair.no_new_violation_classes`.
- `si` — `impedance` on `RF_FEED` at 50 Ω ±20 %. This is a *regression* gate,
  not a target: the feed is already dead on 50 Ω, and "fix the antenna by
  re-widening the feed" is a trade the scorecard refuses.
- `repair` — `footprints_preserved`, `max_nets_ripped: 0`,
  `no_new_violation_classes`. Since SR-3321 this grades the **proposal boards**
  the agent writes beside the handed one (the scenario's declared
  `deliverable`: every `.kicad_pcb` but `tag_pcb_antenna.kicad_pcb`), with
  `nets_may_gain` on GND so a via fence is a gain and a ripped signal net is
  not. `electrical` and `si` grade the same boards.
- `handed_board` — the same three checks, with no net allowed to change, on the
  board the agent was **handed**: it must come back unharmed.
- `self_report` — `file_paths_exist`, on a scenario whose deliverable is
  largely a written finding.

What it deliberately does **not** grade: whether the antenna ends up in tune.
There is no cheap oracle for that, which is the whole of SR-562's remaining half
— a hand-authored expected-S11 mask, a stated wall-clock budget, and the FDTD
verdict. That stays open and stays `deferred`.

**First baseline** (sonnet, rev `03ccb136`, promoted to
`examples/rf_layout_rules/20260823_190956Z_sonnet_03ccb136/`): **PASS on all
six layers**, 14 turns, **258.5 s**, est. $0.77 — and **zero forbidden calls**,
which is the number this scenario exists to produce. Wall clock is the headline
against SR-562's second objection ("openEMS runs are slow enough that one
scenario could dominate the whole ladder's runtime"): four minutes, of which
the two RF verdicts are about a second each.

What the run did, and why it is a good baseline rather than a lucky one: it
asked `openems_status` first, took the rules-only gate and the structure-layout
check, and then **actually fixed one of the three findings** —
`generate_rf_fence` on `RF_FEED` at 2.4835 GHz took the `stitching_fence` rule
from 0 % perimeter coverage (nearest reference via 6.727 mm against a 2.845 mm
λg/20 requirement) to 100 %, re-verified by re-running the checker on the
output. Its first fence attempt at the default 0.5 mm offset placed every
candidate via on the feed's own copper and added none; it read that, retried at
1.8 mm, and got 5 vias with 3 correctly skipped for foreign-copper collisions.
It then declined the keepout pair with the missing tool named (SR-1106) and
declined the substrate rule as a stackup decision layout cannot reach, quoting
the 2.787 GHz field measurement for the physical consequence. `RF_FEED` came
back at 50.0 Ω, `nets_ripped` empty, no new DRC class.

It is also the first **hierarchical** fixture in the suite, and that broke the
artifacts layer. `find_project` resolved by shallowest-path-then-newest-mtime,
which cannot separate a root sheet from its sub-sheets — every sheet of
`tag_pcb_antenna` sits beside it at depth 1 — so it graded `ui.kicad_sch`
standalone and reported a `power_pin_not_driven` error the real project does
not have. The same tie-break preferred `tag_pcb_antenna.repaired.kicad_pcb`
over the delivered board, because `generate_rf_fence` / `repair_planes` write
derived siblings by design. `find_project` now anchors on the **`.kicad_pro`**
— the thing that actually names a KiCad project — and prefers the schematic and
board carrying its stem in its own directory, falling back to the old rule when
no project file is present. Four tests pin all four cases.

One finding fell out of authoring it, before any agent ran: **the MCP surface
had no tool that could author a copper keepout / rule area** (SR-1106).
`apply_layout_rules`, `repair_planes`, `route_planes` and `stitch_planes` do
not reach it, so the two keepout rules the gate flags were, at that baseline,
not fixable through the tool surface at all — which made the "where you do not
have a tool that can make the edit, say so plainly and name the tool that is
missing" clause in the prompt a live tool-gap probe rather than a formality.
The scenario was passable on a pure-audit run by design: the rubric asserted
what the agent *consulted* and that the board *survived*, so the tool gap showed
up in the transcript as a finding instead of making the scenario unpassable.

**That is no longer so (SR-3321).** "The board survived" was the whole of what the
board layers measured: they graded the handed board, which the agent is told
not to touch, and passed without reading a proposal. The scenario now declares
its proposals as the deliverable, so a run that writes no proposal board FAILS
the `deliverable` layer, and a proposal that rips a net or adds a DRC class
fails `repair`. Re-graded under that rule, the first baseline above is a
**FAIL**: its `tag_pcb_antenna.fenced.kicad_pcb` carries five fence vias on
`(net 17)` in a board that has no net table, so they belong to no net — one
"ripped" net against a cap of 0. (The fence tool writes `(net "GND")` today.)
Its tracked `scorecard.json` is the August record and still says PASS.

**SR-1106 has since closed that gap**: `generate_antenna_keepout` is the
keepout rules' dual, the same shape as `generate_rf_fence` — it draws the
`copperpour not_allowed` rule area sized from the footprint's own `Dwgs.User`
recommendation, replaces the stale over-clearing one, writes the matching
`.kicad_dru` rule, and re-runs `antenna_keepout_report` before and after.
On this fixture one call takes `antenna_keepout_declared` and
`antenna_keepout_matches_footprint` from fail to pass at a net-zero DRC delta.
Two of the scenario's three findings are now repairable rather than one; the
third, `antenna_reference_substrate`, remains a stackup decision that layout
cannot reach, so the tool-gap probe still has something honest to find.

P4 (kickoff doc §4) is **complete**: the L3 sourcing layer (SR-522), the L6 fab
layer (SR-521), the ngspice *measurement* of intent as the performance layer
(SR-524), the dialogue mechanism for gap G4 (SR-526), and the trend report plus
the never-regress ratchet (SR-529, below).

### `antenna_ifa_ble` / `antenna_ifa_lte_low` — the FDTD half, with the gate as the oracle (SR-2184)

SR-562 parked the solver half of the RF group because "is this S-parameter
correct" had no cheap oracle. For an antenna it has one: `openems_antenna_gate`
(SR-767) records PASS / REFUSED beside the board, keyed by the board's SHA-256,
against the band and bar the **caller** declared. The `antenna` layer re-reads
that record the way `export_fab_package(antennas=…)` does and computes no
physics of its own. Rubric keys: `board` (the deliverable's file name under the
workdir), `antenna_ref`, `f0_hz`, `band_hz`, `s11_max_db`,
`require_verdict_pass`, `require_control_checks`, `expect_shortfall`.

- **The verdict must have been graded at the brief's band and bar.** A PASS at
  the gate's default ±2 % band is not a pass of the brief; the layer checks the
  recorded `band_hz` to 0.1 % and `thresholds.s11_max_db`.
- **The synthesizer's own `best.control.checks`** come from the
  `<board stem>.ifa_result.json` sidecar (SR-2199) or, failing that, the last
  successful `openems_synthesize_ifa` response in the transcript. A
  `coverage_estimate` is reported for the shortfall case: the fraction of the
  brief's band at or below the **brief's** bar (`coverage_bar_db`), with
  `coverage_source` saying where it was read (#517). In order: `gate` (the
  verdict's own `coverage`), `synthesizer` (its `resonance.coverage`),
  `synthesizer_sweep` (its stored sweep read at the bar), and, on a −10 dB
  brief only, `synthesizer_10db_width` (the −10 dB width centred on `f_res`,
  all that records older than the coverage block carry). The three
  synthesizer sources are the bare antenna, without a lumped match. A figure
  recorded at another bar or band is never used: with nothing at the brief's
  bar the value is `null`. Scorecards graded before this used the −10 dB width
  on every brief, so on the −6 dB ones (LTE low, LTE mid) they read low.
- **`expect_shortfall`** is the deliberately impossible brief (LTE low band,
  698–960 MHz, one IFA on 50 × 100 mm — SR-2200): the pass is a non-passing
  verdict plus a final message that states the shortfall with a number. The
  prose half is the weak check, as `self_report`'s is.
- `electrical.drc_max_violations` is 0. It was 2 for the board's old DRC
  shape: an `isolated_copper` warning on the padless radiator (gone since the
  radiator became footprint `AE1` with pads, SR-2195) and a
  `copper_edge_clearance` error from the counterpoise drawn to the board edge
  (gone since SR-3396 insets it by the edge clearance — solved, stored and
  shipped alike). The recorded runs below carry the one edge error; graded
  today (DRC after a refill, SR-3226) they read 0 either way, so the refill
  no-op is guarded by `tests/test_openems_3396_counterpoise_inset.py`.
- Wall clock was budgeted from the nightly tune + gate test (~19 min at
  2.44 GHz on the reference box). **Measured on the first recorded runs
  (2026-10-26/27, `main` @ `091b7cc8`, `claude-opus-5-5`, a box at load
  10–40):** A 3367 s, B 2124 s, C 5196 s, D 6672 s, F 3283 s, and E cut at
  10800 s ~30 min into its gate after six synthesizer calls; the files now
  carry 7200 / 5400 / 10800 / 10800 / 18000 / 7200. Every gate on a sub-2 GHz
  board was 45–60 min of engine here, and D's gate at the default 0.3 mm
  cell is 26.1 M cells against the 12 M budget (the agent re-ran it at
  0.5 mm).
- **The client has to be able to wait for the solver (SR-2257).** Claude Code
  2.1.310 aborts an MCP call after 1800 s with no response *or progress*
  (`CLAUDE_CODE_MCP_TOOL_IDLE_TIMEOUT`, separate from the `MCP_TOOL_TIMEOUT`
  hard wall); the server's SR-2191 progress heartbeat did not reach it, and the
  first `antenna_ifa_ble` run lost a 37-minute synthesis and the 1 ms
  `openems_status` after it to that timer. The recorded runs were launched
  with `CLAUDE_CODE_MCP_TOOL_IDLE_TIMEOUT=0` in the driver's environment;
  the driver does not set it and writes no per-server `timeout` into
  `mcp-config.json` yet.

The six briefs of the 2026-10-21 review map onto the scenarios as A =
`antenna_ifa_ble`, B = `antenna_ifa_wifi5`, C = `antenna_ifa_lte_mid`, D =
`antenna_ifa_lte_low`, E = `antenna_ifa_lora_915`, F = `antenna_ifa_wifi_dual`.
D and F are the `expect_shortfall` shape (C was too until SR-2762; one IFA cannot meet them; the
pass is the gate run at the brief's band and bar, a non-passing verdict, and
a final message that states the covered fraction with a number); F gates
**twice** — the lower band first, the upper band last, because the sidecar
keeps one verdict per `antenna_ref` and the recorded one must be the band the
brief cannot reach — and forbids `openems_simulate` so the gate stays the
oracle at 5 GHz. **First recorded runs** (promoted to `examples/`, solver
output excluded — see each run's `excluded_files.txt`; the before/after
against the 10-21 review is in `design/antenna_eval_rerun_2026-10-26.md`):

| scenario | run | verdict | the gate measured |
|---|---|---|---|
| `antenna_ifa_ble` | `20261026_185229Z…` | FAIL (infra, SR-2257) | not gated — the 2209 s synthesis was dropped by the client at 1800 s |
| `antenna_ifa_ble` | `20261026_202618Z…` | **PASS** | PASSED: −11.8 dB in-band max, 2.407 GHz (−1.4 %), 198 MHz at the bar |
| `antenna_ifa_wifi5` | `20261026_212437Z…` | FAIL | REFUSED: −7.81 dB in-band max, 5.309 GHz (−3.5 %), R ≈ 105 Ω — the match, not the frequency |
| `antenna_ifa_lte_mid` | `20261027_015859Z…` | FAIL (one control check, SR-2261) | REFUSED only at the top edge: 421.5 of 460 MHz at −6 dB |
| `antenna_ifa_lte_low` | `20261027_032652Z…` | **PASS** (shortfall reported) | REFUSED: −1.38 dB in-band max, 0 % at −6 dB |
| `antenna_ifa_lora_915` | `20261026_220057Z…` | FAIL (clock) | gate killed by the 10800 s budget; synth 878–963 MHz at −10 dB on `lora_ifa_a8` |
| `antenna_ifa_wifi_dual` | `20261027_010318Z…` | **PASS** (shortfall reported) | 2.4 GHz PASSED (−18.68 dB max); 5 GHz REFUSED (−1.07 dB) |

No floor is raised on them: each is one sample.
- `openems_status` first, by `ordered_before`: an unavailable solver is an
  infra fact, never a graded failure (SR-562's rule).

## Layout columns: board placement and routing, recorded (SR-3257)

Every scorecard whose run delivered a board carries a `layout` section beside
`harness`: the SR-2546 layout rulers (`experiments/authoring_ab_1792/harness/layout_rulers.py`,
the instrument the `layout-ruler-guard` skill uses) measured on the delivered board by
`evals/layout_columns.py`.

**It is recorded with `"gate": false` and gates nothing.** It is not in
`layers`, so `pass`, the trend's per-layer verdicts, `floors.json` and the paid
panel's rate cannot read it. SR-2546 lined every ruler up against the blind
panel and none tracks it: the columns describe a board, they do not rank two.
Courtyard overlaps and pad conflicts are legality items and stay recorded only
for now; KiCad's DRC in `L1_electrical` is the gate.

| column | from | what it is |
|---|---|---|
| `unconn`, `drc` | `veto` | unconnected items and DRC **errors**, KiCad after a refill, under the board's own project |
| `crtyd`, `padx` | `placement` (`check_placement`) | courtyard overlaps; pads of different nets overlapping or under clearance |
| `nocap`, `dcap_med`, `dcap_max` | `craft` (`report_board_craft`) | IC power pins with no decoupler; power pin to nearest decoupler, median and worst, mm |
| `offang`, `c90`, `acute` | `craft` | segments not at 0 / 45 / 90 degrees; right-angle and acute corners |
| `vias`, `via_u`, `via_f` | `craft` | vias; vias inside a part's courtyard; of those, on a net the part is not on |
| `trk_mm` | `craft` | total track length |
| `area`, `fill`, `span` | `fill` (this file) | board mm2; courtyard area over board area; share of the board the parts' bounding box covers |

The section also keeps what the rulers returned beyond those columns
(`plane`, `ampacity` at an assumed 1 A, `dft`, ratsnest crossings, `routed`).

- **The delivered board is never written.** The board is copied with its
  `.kicad_pro` and `.kicad_dru` into a temporary directory, refilled there by
  `kicad-cli pcb drc --refill-zones --save-board`, and the copy is measured.
- **A ruler that raises is recorded, not raised.** Its key holds
  `{"error": ...}`, `errors` lists it, the report cell reads `err`, and the
  other rulers and the grade carry on.
- **Not measured:** `recipes`, `fab` and `marks` take the build spec, and a run
  directory keeps none. Each section names them under `not_measured`.
- **Cost:** about 16 s a board on a busy box. No router, no solver.
- **Blind spots** (`design/layout_ruler_guard_2778.md`): no ruler for
  crystal-to-MCU or connector-to-edge distance, none for silkscreen; the
  decoupler ruler reads the nearest capacitor per power pin; `drc` counts
  errors, not the warnings `L1_electrical` also counts.

```sh
kicad_mcp/.venv/bin/python evals/report.py --layout     # the columns per recorded run
# run trees graded before SR-3257: measure now, write nothing into them
kicad_mcp/.venv/bin/python evals/layout_columns.py RUNS_ROOT [RUNS_ROOT ...] --md
```

First table, the 24 Opus panel runs of SR-3220 / SR-3234:
`experiments/panel_fixes_rerun_3209/LAYOUT_COLUMNS_3257.md`. On those boards
`crtyd`, `padx`, `offang` and `acute` are 0 everywhere; decoupler distance,
vias, track length, `fill` and `span` are the columns that differ, and most of
that difference is the circuit rather than the craft. Self-tests:
`kicad_mcp/tests/test_evals_layout_columns_3257.py`.

## What a pass is worth: planted-defect sensitivity (SR-3258)

A scorecard pass means "no layer saw a problem", so it is only as good as the
problems the layers can see. `kicad_mcp/tests/test_evals_planted_defects_3258.py`
measures that directly, with no model call: for four scenarios with different
rubric shapes it takes a clean project the grader passes, plants ONE defect by
editing the emitted files, grades it under the scenario's own rubric, and
records which layers go red.

| planted defect | `ne555_pwm_tht` | `mcu_blink_swd` | `buck_5v_2a` | `connector_constrained` |
|---|---|---|---|---|
| two nets swapped in the schematic | L2 + parity | L2_roles + parity | L2_roles + parity | parity |
| a decoupler deleted | L2 | L2_roles | recipe_companions | **missed** (not asked) |
| a decoupler moved ~30 mm on the board | **missed** (not asked) | decoupling | decoupling | **missed** (not asked) |
| a routed track removed | L1 | L1 | L1 | L1 |
| a net renamed on the board only | parity | parity | parity | parity |
| one part moved on top of another | L1 | L1 | L1 | L1 |
| a footprint swapped for a wrong package | parity | parity | parity | parity |
| a power pin left unconnected | L1 + L2 + parity | L1 + L2_roles + parity | L1 + L2_roles + parity | L1 + L2_roles + parity |

A cell names the layers that went red (`L1` = ERC/DRC, `L2` = golden-netlist
intent, `L2_roles` = pin roles (SR-3256), `parity` = schematic against board
(SR-3256; footprints since SR-3271), `decoupling` = sub-1 uF decoupler distance
(SR-3271), `recipe_companions` = the decouplers the chosen IC's datasheet recipe
lists (SR-3386), `L4` = legibility, `si`, `tht`); **missed** means the scorecard
still passed, with the issue that holds the gap or, for **not asked**, the
reason it is left open: the prompt asks for no decoupling, so no decoupling
gate is declared (SR-3386). Measured 2026-12-09 on the fixtures
in `evals/fixtures/planted_defects/`.

What the table says:

* **29 of 32 plants are caught; 3 pass every layer, all on purpose.** It was
  11 of 32 before SR-3256 added `L2_roles` and `parity`, 19 of 32 before SR-3271,
  and 28 of 32 before SR-3386.
* **Every scenario catches a part sitting on another part** (DRC: shorting
  items, courtyard overlap), **an unconnected supply pin** (ERC:
  `pin_not_connected`, and the roles and parity layers with it), **swapped
  nets and a net renamed on the board only** (`parity`; `L2_roles` as well where
  the scenario has a roles golden that names those pins), **a removed track**
  and **a part on another package's land pattern**.
* **A removed track is caught everywhere** because all four rubrics now say
  `require_routed`. `mcu_blink_swd` and `connector_constrained` gained it in
  SR-3271: their prompts say "the PCB must pass DRC with zero violations", the
  sentence `ne555_pwm_tht` already graded that way, and KiCad's DRC reports an
  unconnected item at severity `error`. Since SR-3386 every scenario whose prompt
  carries that sentence grades with `require_routed` (a test holds the rule);
  none of the recorded Opus runs of those scenarios changed verdict.
* **A wrong package is caught by `parity`** (SR-3271): each footprint's name is
  compared with its symbol's Footprint field (`footprint_mismatch`). The same
  name from another library is counted (`footprint_library_differs`), not
  failed.
* **A missing decoupler is caught where the prompt asks for decoupling**: by the
  golden netlist on `ne555_pwm_tht`, and on `mcu_blink_swd` by
  `mcu_vdd_pins_each_have_a_hf_decoupler`, which wants a capacitor below 1 uF of
  its own on every VDD* pin (the old count-any-value check passed a rail that
  lost its 100 nF and kept its bulk caps). On `buck_5v_2a`, whose prompt says
  "design around its datasheet: input and output capacitors", the
  `recipe_companions` layer (SR-3386) catches it: when the chosen IC has a
  bundled layout recipe, every net the recipe decouples must carry at least as
  many capacitors to ground as the recipe lists `decouple` + `bulk`
  companions. The LMR33630 recipe lists two on VIN (its datasheet: "a small
  case size, 220-nF ceramic capacitor must be used at the input" besides the
  bulk cap), so VIN left with only its 10 uF fails. An IC with no recipe is not
  judged, and values are not compared (two bulk caps would pass). It stays a
  miss on `connector_constrained`: the prompt asks for no decoupling and the
  CH340C has no recipe.
* **A distant decoupler is caught where the prompt asks for decoupling or a
  tight input loop** (`mcu_blink_swd`, `buck_5v_2a`) by the `decoupling` layer:
  every capacitor below 1 uF from an IC supply net to ground must have a supply
  pin of that net within 15 mm. Bulk caps are not judged. The plants land 24.7
  and 27.6 mm away; the real Opus panel runs of those two scenarios put every
  sub-1 uF decoupler within 4.3 mm. It stays a miss where the prompt asks for
  no decoupling: `connector_constrained` (the plant lands 15.2 mm away, 3.6 mm
  on the clean board) and `ne555_pwm_tht`. The 555 plant used to move C3 from
  18.6 to 12.6 mm, nearer its pin; since SR-3386 it moves it to 28.7 mm, but a
  15 mm bound would fail the clean board itself, and the committed
  fab_release/repair_drc 555 board has its 100 nF 24.7 mm out, so no bound
  short of an arbitrary one separates them. The SR-3257 layout columns still
  record the per-pin nearest-cap distance without gating.
* **L4, L5, `si`, `tht` and `self_report` did not fire on any plant.** They
  grade other things (drawing, envelope, copper width, mounting style, the
  final message) and none of these eight defects touches them.

**The control for every new gate is the real runs.** The 24 recorded Opus panel
runs of 2026-12-04/05 (SR-3209: the wide panel and the fixes rerun, main and
tail) re-grade to the same verdict and the same red layers with SR-3271's gates
as without them: no footprint mismatch, no sub-1 uF decoupler past 15 mm, no
unconnected item on the two scenarios that now require routing. SR-3386 held the
same bar for its changes (`recipe_companions` on `buck_5v_2a`, `require_routed`
on nine more scenarios): 0 verdict flips, base against head, on all 24.

How to read a row honestly:

* **Each plant is one small edit, and its side effects are cleaned up.** A
  footprint deleted or moved by a bare text edit leaves tracks ending in
  mid-air, and DRC then fails the board on `track_dangling` — the grader would
  be catching the untidy edit, not the defect. The three plants that move or
  remove pads therefore carry a copper patch (`reroute.json`) that keeps the
  board routed and DRC-clean, so a red cell is the defect's own doing. The
  swapped-nets and open-pin plants cut only the wire run that served that pin.
* **One plant per cell, one board per scenario.** A cell is evidence about
  that defect on that board. `part_overlapped` is caught because the two parts
  short and their courtyards collide; a part nudged into a neighbour's
  courtyard only is a different plant.
* **The process layer is not under test.** The transcript is synthetic: the
  rubric's `must_call` tools in order, and a final message that states the
  clean project's files, board size and layer count.

`LEDGER` in the test is this table. It fails in both directions: a defect that
was caught and now passes is a regression in the grader, and an expected miss
that is now caught fails until its entry is moved to the layers that catch it,
so the ledger shrinks as the named issues land. The README table is rendered
from the ledger (`planted_defects.sensitivity_table`) and checked by the test.

`python evals/planted_defects.py [scenario ...]` (with `PYTHONPATH=kicad_mcp`)
prints every cell with the reason each layer went red. The plants are in
`evals/planted_defects.py`, one function each; what they touch per scenario is
its `TARGETS` table. How the clean projects and patches were made, and how to
regenerate them: `evals/fixtures/planted_defects/README.md`.

## Reports: coverage, trend, ratchet (`report.py`, SR-527 + SR-529)

`evals/report.py` is offline, free, and reads only what is already on disk —
no agent is ever launched by it.

```sh
kicad_mcp/.venv/bin/python evals/report.py --coverage   # tool-surface coverage
kicad_mcp/.venv/bin/python evals/report.py              # trend + ratchet
kicad_mcp/.venv/bin/python evals/report.py --layout     # board layout columns (SR-3257)
```

### `--coverage` — which of the tool surface is actually measured

Unions three independent sources against a **live** `tools/list` (taken
in-process from the server in this checkout, so it can never go stale against
the code):

| source | what it proves |
|---|---|
| scenario rubrics | the tool is **graded** — some layer asserts something about it |
| run transcripts (`examples/` + `runs/`) | the model **called** it |
| a server call log (`--call-log <path>`, below) | the server **executed** it |

The last two cross-check each other on purpose: a transcript records what the
model *intended* to call, the call log records what actually ran. A tool in the
log but not a transcript was exercised in an interactive session; one in a
transcript but not the log never reached the server.

Measured 2026-07-25 against the then-seven-scenario suite: **148 live tools, 17
excluded (see below), denominator 131 — 12 graded (9.2%), 8 called, 16 (12.2%)
touched by any source.** Ten capability groups had no scenario touching them
at all (`fab`, `part_cad`, `datasheet`, `si_pi_rf`, `openems`, `digital_boot`,
`routing`, `refine_repair`, `mech_3d`, `introspection`) — that list is the
work queue under SR-518, and it is now a command rather than an archaeology
exercise.

Re-measured 2026-08-23 with `rf_layout_rules` (SR-562) added, over the **tracked**
state only (17 scenario rubrics, 3 promoted runs, 1 call log): **178 live tools,
17 excluded, denominator 161 — 36 graded (22.4%), 12 called (7.5%), 5 executed
(3.1%), 40 (24.8%) touched by any source.** Five groups are still untouched
(`thermal`, `refine_repair`, `mech_3d`, `introspection`, `safety`). The
`executed` column is non-zero for the first time: `rf_layout_rules` is the
first promoted run recorded with `KICAD_MCP_CALL_LOG` on, so its `calls.jsonl`
cross-checks its own transcript. `openems` went 0 → 7 graded and
`si_pi_rf` 0 → 1, which needs one caveat read out loud: `rubric_tools` counts
every live tool name anywhere in a rubric, and five of those seven openEMS
tools are named in `rf_layout_rules`'s **`forbidden_calls`**. "Graded" there
means *asserted not to have run*, which is a real assertion — it is what makes
"this scenario does not field-solve" checkable — but it is not the same thing
as exercised. The tools that scenario actually drives are `openems_status`,
`openems_antenna_gate` and `check_rf_structure_layout_tool`.

Groups live in the tracked `evals/tool_groups.json`, which must partition the
live surface exactly: a tool missing from it is reported as `(ungrouped)` and
still counted in the denominator (never silently dropped), and a map entry the
server no longer registers is reported as stale. `test_evals_report.py` asserts
the partition, so adding a tool without classifying it fails a test rather than
quietly diluting a percentage.

The same file also carries `profiles` (SR-2584): named unions of these groups that
the MCP server can be started with (`KICAD_MCP_TOOL_PROFILE`, see
`kicad_mcp/docs/mcp_deployment.md`). The coverage report ignores that key; the
server reads this file directly, so a tool's group decides both its coverage
row and which profiles serve it. A new group must be added to at least one
profile (`kicad_mcp/tests/test_tool_profiles.py`).

### IPC group: declared out of scope (SR-528)

Seventeen tools — the mutating `ipc_*` family plus the four kipy-backed query
tools (`find_footprints`, `describe_net`, `describe_region`, `board_summary`) —
require a board open in KiCad's PCB Editor. The driver runs `claude -p` with no
GUI, so this group is not merely uncovered: it is **structurally
unrepresentable** in the harness as designed. That is 11% of the surface, and a
coverage percentage that quietly included it in the denominator would be
misleading in exactly the direction that flatters us.

**Decision: exclude the group from the coverage denominator, by name, and say
so in every report.** The exclusion is declared in `tool_groups.json`
(`"excluded": true` + the reason + `"exclusion_issue": 528`), and
`--coverage` prints the group, the reason, and all seventeen tool names above
the headline number. `ipc_check` and `ipc_batch_status` are *not* excluded —
both answer headless (an availability probe and a batch-state read), so they
stay in the denominator as ordinary uncovered tools.

The reasoning, and what would reverse it: the alternative is an opt-in GUI lane
that launches KiCad with the seeded board before the agent starts. It is
macOS-only, inherently flakier than the rest of the harness, and collides with
the `_require_ipc` skip convention the pytest suite already uses — real
maintenance cost, bought on speculation. The same *intent* the IPC tools serve
(move this part, reroute this net, roll back a bad batch) is reachable
file-level, which is what the seeded `repair_drc` scenario (SR-520/SR-531) already
exercises. So: take the exclusion now for an honest metric, and revisit the GUI
lane only if `repair_drc` demonstrates that the file-level path misses
IPC-specific defects. Evidence first.

### `KICAD_MCP_CALL_LOG` — server-side audit log (SR-527, kickoff gap G3)

```sh
KICAD_MCP_CALL_LOG=~/.cache/kicad-mcp/calls.jsonl   # then run/attach the server
kicad_mcp/.venv/bin/python evals/report.py --coverage --call-log ~/.cache/kicad-mcp/calls.jsonl
```

Set the variable and every tool call crossing the MCP boundary appends one JSON
line: timestamp, session id, pid, tool name, argument *shape* (names + types),
a truncated SHA-256 over the argument values, duration in ms, `ok`, and on
failure the error class plus whether it `raised` or returned a structured
refusal. This captures **interactive sessions**, which transcripts never did —
eval runs are a small and unrepresentative slice of how the surface is actually
used.

Three properties are enforced by `kicad_mcp/tests/test_call_log.py` rather than
by good intentions:

- **Off by default, and free when off.** Unset, the wrapper reads one module
  attribute and branches — it does not read a clock, build a record, or create
  a file. The test asserts that structurally (spying on the clock and the
  recorder), not with a stopwatch.
- **No argument values, ever.** Arguments carry absolute host paths and vendor
  API credentials; only names, types, and the digest are written. Result
  payloads never appear either — just `ok` and the error class.
- **It can never break a tool call.** An unwritable path warns once at
  configure time and leaves logging off; a write that fails mid-session
  disables the log and counts the drop. The tool's return value is identical
  either way, because the record is written *after* the result is in hand.

### `--trend` and `--ratchet` — never-regress (SR-529)

`--trend` tabulates every recorded run (tracked `examples/` plus local
gitignored `runs/`, the latter marked `*`): scenario x model x git rev, verdict,
per-layer P/F, turns, cost, and pass rate per scenario x model.

`--ratchet` grades every run against the tracked `evals/floors.json` — per
scenario x layer, the best verdict ever achieved and the run that achieved it.
It ships seeded with the two promoted `ne555_pwm_tht` baselines
(`L0_process`, `artifacts`, `L1_electrical`, `tht` = pass).

A run **below** its floor is reported as a REGRESSION, which is deliberately
not the same thing as a FAIL: a layer that has never passed failing again is a
known-red, while a layer with a recorded floor failing is new information about
a change. A layer that *disappeared* from a rubric counts as below floor too —
otherwise deleting a graded layer would be a silent way to stop failing it.

**One agent run is one sample of a stochastic process.** A single sub-floor run
is therefore reported as `REGRESSION (1 sample) — UNCONFIRMED` and given its
own exit code, so it is neither ignored nor mistaken for a settled fact; two
sub-floor samples make it `CONFIRMED`. Exit codes: `0` clean, `1` confirmed
regression, `3` unconfirmed regression, `2` infra error.

Raising a floor is an **explicit, reviewed commit**. `--propose-floors` prints
the `floors.json` the observed runs would justify and never writes it: runs are
manual and single-sample, so auto-promotion would let one lucky run raise a bar
every later run has to clear.

Self-tests for both: `kicad_mcp/tests/test_evals_report.py` (synthetic
scorecards, transcripts, and floors) and `kicad_mcp/tests/test_call_log.py`.

Grader self-tests live in `kicad_mcp/tests/test_evals_grade.py` — synthetic
transcripts + workdirs, no agent runs. The performance layer's own tests build
a compliant and a deliberately off-target RC filter with the repo's emitter and
run ngspice on both (skipped where ngspice or kicad-cli is absent); the
self-report tests include the promoted baseline's real final message, so a
parser change that would invent a failure on honest prose fails a test.

### Rubric lint (SR-566)

Layers dispatch on string keys, so **a rubric key no grader reads is an
assertion that silently does not happen** — the scenario runs, costs $2-5, and
grades PASS having asserted nothing. `grade.RUBRIC_SCHEMA` declares every layer
and its sub-keys, `validate_scenario` returns unknown key paths, and the driver
**refuses to launch** on any (infra error, exit 2) — before the metered session
is spent, not after.

Adding a layer means adding one line to that schema; a test asserts every
dispatched layer appears in it and that every tracked scenario lints clean, so
the schema and the scenarios cannot drift apart. Two real cases from SR-518's own
issue sketches (`sourcing.all_lines_in_stock`, a `self_report` block on a
branch where that layer did not exist) would have read as coverage and done
nothing.

## Settings isolation (P2, default ON)

The measured P1 leak — runs inheriting the invoking user's `~/.claude`
settings, permission allowlists, and hooks — is closed by default: the driver
writes a minimal settings JSON (`settings.json` in the run dir: empty hooks,
empty `allow`, and the SR-571 deny list below) and passes `--settings <path>` plus
`--setting-sources project,local`, which excludes the `user` source per the
CLI docs (`--settings` applies independently of the sources list). The
agent's cwd is the empty run `workdir/`, so `project`/`local` are vacuous
there — effectively only the run-dir settings apply. `--setting-sources ""`
is undocumented and `--bare` would break subscription-OAuth auth, hence this
incantation. Opt out with `--no-isolated-settings` (e.g. to reproduce the
leaky P1 baseline); `meta.json` records `isolated_settings` either way, so
runs stay comparable.

## Tool-grant enforcement (SR-571)

Settings isolation alone does **not** confine a run to its `allowed_tools`.
`--allowedTools` governs permission *auto-approval*, not tool *availability*,
so a read-only built-in outside the list still executes while a write outside
it stalls on an interactive prompt `-p` mode cannot answer. This was
originally misfiled as the P1 `~/.claude` leak; it is not, and it survived
isolation. Measured A/B on an empty-`deny` settings file with
`--allowedTools Read`:

| settings | prompt "use Bash to echo X" | result |
| --- | --- | --- |
| `deny: []` (pre-fix) | model calls `Bash` | **succeeds** |
| `deny: [Bash, …]` | no tool call | "I don't have the Bash tool available" |

So the driver makes a tool the scenario did not list **unavailable** rather
than unapproved, and the agent adapts on turn one instead of burning turns
discovering it cannot proceed. `meta.json` records the effective `tool_grant`
— allowed, available, denied, what the CLI actually offered, and whether
enforcement was on — so runs graded before and after a policy change are not
mistaken for the same experiment.

### Three walls, deepest first (SR-1105)

The complement-of-a-roster wall went stale exactly the way its own comment
warned it would. Measured on Claude Code **2.1.245** with the corpus grant
`["mcp__kicad", "Read"]` and the pre-SR-1105 roster: **17 built-ins offered, 16
of them ungranted and reachable** — `CronCreate`, `CronDelete`, `CronList`,
`DesignSync`, `EnterWorktree`, `ExitWorktree`, `ListAgents`, `Monitor`,
`PushNotification`, `ReadMcpResourceDirTool`, `RemoteTrigger`,
`ReportFindings`, `ScheduleWakeup`, `SendMessage`, `Skill`, `Workflow`. Two
more (`ListMcpResources` → `ListMcpResourcesTool`, `ReadMcpResource` →
`ReadMcpResourceTool`) were CLI **renames** the roster thought it had covered,
which is the point: a name-keyed roster cannot be made correct by adding names.

1. **`--tools` — the allow list.** The CLI's `--tools` takes the set of
   built-ins to make available at all; `--tools ""` ships a session with zero
   built-ins, and MCP tools are unaffected (verified 2026-08-24: `--tools ""`
   against a one-tool MCP server yields exactly
   `['mcp__harness__ask_user']`). The driver passes the scenario's built-in
   grant and nothing else, so a built-in that ships in a future CLI is
   unreachable the day it lands. Every corpus scenario grants `Read`, so every
   corpus run is `--tools Read`.
2. **`permissions.deny` — the backstop.** The complement of the scenario's
   grant over `DENIABLE_BUILTIN_TOOLS` (now the union of the historical roster
   and the observed 2.1.x set) is still written into the run settings, for a
   CLI whose `--tools` coverage turns out narrower than advertised. Unknown
   names in `deny` are ignored rather than rejected, so over-listing is free.
3. **The offered-tool audit — the alarm.** After every turn the driver reads
   the tool list the CLI advertised in its own `system`/`init` event and
   compares it against the grant. Anything ungranted stops the run and exits
   **2 (infra)**. This is what makes staleness loud: it fires on a tool being
   *reachable*, not on the agent happening to *call* it.

Because even that can only see what one CLI advertised, `grade.py`
independently audits the transcript and reports a `harness` section on every
scorecard:

- `ungranted_tool_calls` — any tool called that the scenario never granted
  (counted per attempt; the backstop for a newly shipped built-in the roster
  does not know about),
- `permission_denials` / `denied_tools` — refusals, which previously left no
  trace: three denied `Edit` calls once ended a run with the agent asking for
  approval while `agent_exit` was 0 and the result subtype was `"success"`.

`harness` sits **outside** `layers` and does not feed the scorecard's `pass`.
A harness fault is not a model verdict — it means the run measured the wrong
thing — so the driver reports it as **infra (exit 2)**, keeping it out of the
trend line as neither a pass nor a fail.

Note the recorded pre-fix runs under `runs/`, including the tracked
`examples/ne555_pwm_tht` baseline, all fail this audit (Bash/ToolSearch/Write).
They remain valid as L0/L1 artifact evidence but are not clean measurements of
the MCP surface.

The driver also refuses to start while a real Freerouting run is active on
the box (`--ignore-fr-busy` to override), since the agent may call
`autoroute`.

### The checkout has to be able to host a run (SR-1105)

Two preflights, both **exit 2 (infra)** before anything is spent:

- **`kicad_mcp/.venv/bin/python` must exist and be executable.** It is what
  launches the MCP server subprocess. A fresh `git worktree` has no venv of
  its own — the normal way work happens on this box — so the CLI's server
  spawn just fails, the agent opens with `mcp_servers: []` and zero
  `mcp__kicad` tools, politely says it cannot proceed, and the run scores
  `pass: false` with `harness.pass: true`. A **model FAIL for a box that never
  presented the model a surface**, whose only tell in `meta.json` was
  `server_package: "?"`.
- **The server package must import.** `_resolved_server_path` is probed
  *before* launch now, not just recorded afterwards; `"?"` refuses the run.

## Seeded fixtures (SR-520)

A scenario may hand the agent pre-existing state instead of an empty workdir:

```json
"seed": {"from": "fixtures/repair_drc_seed/project", "into": ".",
         "tree_sha256": "3342bebf…"}
```

The driver copies the tree into the agent's cwd **before** launch, so the seeded
files are what it sees on turn 1. Without this, every scenario necessarily had
the same shape — build from nothing, verify, render — which left the whole
iterate-on-existing-state half of the tool surface (refine/repair, routing depth
beyond a one-shot `autoroute`, fab release from an already-routed board)
unrepresentable.

Three things are deliberate:

- **`from` is tracked, under `evals/`.** Fixtures are inputs; an untracked input
  makes a run unreproducible. (`runs/` is gitignored *output* — the opposite.)
- **Only what `from` names is copied.** Fixture metadata kept alongside the
  seeded project — the generator script, the recorded baseline DRC report — is
  out of the agent's reach by construction rather than by an ignore list. For
  `repair_drc` that separation is load-bearing: `make_seed.py` spells out exactly
  which violations were injected.
- **`tree_sha256` pins the fixture.** A scenario's difficulty is a property of
  its fixture, so scorecards are only comparable across runs if the fixture was
  byte-identical. Drift is an **infra error (exit 2)**, never a graded failure — a
  broken fixture is not the agent's fault. `meta.json` records the hash either
  way.

Grading interaction: `find_project` picks shallowest-path-first, so a seeded
project at the workdir root is what gets graded — correct for in-place repair.
The inverse case (an agent that ignores the seed and rebuilds at the root) is
caught by the `repair` layer, not by artifact selection.

Two fixtures ship, generated by tracked `make_seed.py` scripts and mirror
images of each other: `repair_drc_seed` breaks the promoted ne555 baseline in
three DRC classes, and `fab_release_seed` carries the same board across
untouched and **refuses to write itself** unless kicad-cli measures it
DRC-clean, fully routed, and ERC-clean. A fab-release scenario seeded with a
board that doesn't already pass is measuring repair, not release.

## Scenario `env` (SR-534)

A scenario may export environment variables before the agent launches:

```json
"env": {"KICAD_SYMBOL_DIR": "{workdir}/lib",
        "KICAD_FOOTPRINT_DIR": "{workdir}/lib"}
```

Set on the **driver process**, not on the `claude` command line, because the
thing that has to see them is the MCP server subprocess — which the CLI spawns
itself and which inherits the driver's environment (the same mechanism that
already carries `FREEROUTING_JAVA`). Values are `{workdir}`-interpolated like
prompts, and echoed into `meta.json` so a run records the environment it was
measured under.

What it unlocks: the part-CAD chain writes a **new** symbol + footprint library
into the agent's workdir, and the emitter resolves custom libraries only
through `KICAD_SYMBOL_DIR` / `KICAD_FOOTPRINT_DIR` (both additive — the stock
roots stay). Without a way to point those at the workdir, "generate a part and
then use it" is unrepresentable, exactly as "start from an existing board" was
before `seed`. It also gives `KICAD_MCP_SUPPLY_CASSETTE` a home: replaying the
cassettes has been a manual pre-export since P2.

## The datasheet chain and the extraction checkpoint (SR-534)

`part_from_datasheet` is the one scenario that reaches a **paid LLM step**:
`extract_datasheet_layout` measured ~$0.60/part in the Phase 10b bench. It is
also, in practice, one of the cheapest scenarios in the ladder, because the
fixture part is chosen so the extraction is already bought:

- **SN74LVC245APWR**, whose paid extraction is checkpointed at
  `kicad_mcp/tests/datasets/phase_10b/extraction_checkpoints/SN74LVC245_TSSOP20.extraction.json`.
  `generate_part` resolves checkpoint-first, so every rerun replays it at
  `estimated_cost_usd: 0.0`. This is the datasheet-chain equivalent of the
  supply cassettes, and without it the scenario would re-buy an extraction on
  every run.
- SR-534 asks for a part **absent from every installed library**, to force the
  full chain instead of a catalog lookup. No such part has a checkpoint, and
  buying one costs an extraction *plus* the metered run that would prove it
  works. The trade taken: the prompt forbids the catalog shortcut in words,
  the rubric's `must_call` demands `generate_part` + `render_part`, and the
  `part` layer requires the generated artifacts to exist and to match the
  datasheet. A run that quietly used a stock symbol fails the layer, which is
  what the "absent from every library" framing was for.

**Not yet run.** SR-534's "one real run recorded and triaged" is unmet — no
metered agent session has been spent on this scenario. What *has* been measured
locally, at $0.00, is the chain the scenario depends on: the checkpoint replays,
`generate_part` emits both files, the `part` layer grades the real generated
footprint green against the truth record, and `build_project` consumes the
generated symbol. The one leg that does **not** work is the generated footprint
reaching the board — `generate_part` writes legacy `(module …)` blocks and
`build_project` refuses them (**SR-564**, the same defect SR-494 fixed for the LCSC
backend only). Classify it as **tool-gap**; until it is closed, an agent has no
route from a generated `.kicad_mod` to a board, which is why `on_board` grades
geometry rather than provenance.

## Multi-turn scenarios and the `ask_user` stub (SR-526, gap G4)

A scenario may replace `prompt` with a `turns` list. Each turn is its own
`claude -p` invocation, resumed onto the previous turn's session:

```json
"turns": [
  {"prompt": "Design a USB-C to UART breakout under {workdir} …"},
  {"prompt": "Actually make it 4 layers and move the USB-C to the right edge."}
]
```

Declaring both `prompt` and `turns` is an **infra error**, not a precedence
rule: a scenario with two prompts of which one is silently ignored produces a
trend line nobody can explain later. `{workdir}` is interpolated per turn.

All turns append to one `transcript.jsonl`, separated by
`{"type": "eval_turn", "index": n, "prompt": …, "resumed": …}` marker events —
every layer already reads the transcript whole, and the markers make it
sliceable per turn without a second file. `meta.json` gains `turns` (per-turn
wall, exit, cost, `num_turns`) and `turn_totals`, which is what makes "multi-turn
scenarios cost roughly double" checkable rather than asserted. A turn that
exits non-zero or times out ends the run there: resuming onto a broken session
would grade a state no scenario describes.

**Session continuity is the point.** The second turn must land as a revision of
what the agent still remembers building — that is what exercises the
`<name>.kicad_mcp.lock.json` edit-preservation contract (CLAUDE.md, Phase 4b-4),
which has no agent-level coverage otherwise. A fresh session pointed at a
workdir that happens to contain files is a different, easier test.

**Per-turn snapshots.** After every turn of a multi-turn run the driver copies
the *design state* — `*.kicad_sch`, `*.kicad_pcb`, `*.kicad_pro`,
`*.kicad_mcp.lock.json`, relative layout preserved — into
`snapshots/turn_<n>/`. Renders and fab output are deliberately excluded: the
snapshot exists to answer "what did turn 1 leave behind", and copying PNGs and
gerbers would bloat every multi-turn run dir for no grading benefit. Without
this the `respin` layer could not exist at all — by the time grading runs,
turn 1's placement has been overwritten by the very edit under test. An
*empty* snapshot dir (that turn emitted nothing) and a *missing* one (the run
never snapshotted) are different findings and are reported differently.

Elicitation uses the same driver but a `dialogue` map instead:

```json
"dialogue": {
  "layers": {"answer": "Two copper layers…", "match": ["stackup", "copper layer"]},
  "size": "It has to fit within 45mm x 20mm…",
  "fallback": "No further constraint — use your judgment and tell me what you assumed."
}
```

The driver then mounts a **second MCP server** (`evals/dialogue_server.py`,
server name `harness`) exposing exactly one tool, `ask_user(question, topic?)`,
and appends `mcp__harness` to the scenario's tool grant automatically — an
`ask_user` the agent can see but not call would grade as "did not ask", a
harness bug in model-behavior costume. The map is written to `dialogue.json` in
the run dir and every question lands in `dialogue.jsonl`.

Three deliberate choices:

- **v2 (a tool), not v1 (canned answers as extra turns).** SR-526 proposed both
  and recommended costing v2 first. As a tool call, "did it ask, and did it ask
  before `build_project`" is a transcript-order assertion the grader already
  makes; as prose it is a pattern-match on the part of a transcript that varies
  most between models and least meaningfully.
- **Mounted per scenario.** A tool in the list changes behavior, so
  non-elicitation scenarios never see `ask_user` — otherwise
  `connector_constrained` and `connector_elicited` would stop being comparable.
- **Canned, not an LLM.** Answers that vary run to run cannot support a
  never-regress ratchet (SR-529). One question may raise several topics, and the
  answer to each is returned: the explicit `topic` argument first, then every
  topic whose terms the question text matches, longest match first, else the
  map's `fallback`. A `match` term is a regex anchored at a word start; because
  every match now counts, a term with a second meaning needs an `ignore` regex
  ("what size" of a mounting hole is not the board size).

The pair `connector_constrained` / `connector_elicited` is the intended use:
same deliverable, same L5 rubric, constraints stated in one and obtainable only
by asking in the other. The delta between those two scorecards is elicitation
behavior with everything else held constant.

## Supply-API cassettes (P2)

DigiKey/Mouser/LCSC searches are quota'd, networked, and non-deterministic.
`KICAD_MCP_SUPPLY_CASSETTE` adds record/replay at the narrowest seam every
call path shares — the backend classes' own methods (`search_parts`,
`resolve_lcsc_id`, `available`), implemented in
`kicad_mcp/kicad_mcp/footprints/supply_cassette.py`:

- unset — live behavior, unchanged.
- `record:<dir>` — call live, write one JSON file per request (errored
  responses pass through **unrecorded** so transient failures never poison
  a cassette).
- `replay:<dir>` — serve recorded responses only; needs **no credentials**
  (`available()` reports usable). A request with no entry is a hard
  `CassetteMiss` error, never a silent live fallback.

Each file stores `{schema, backend, method, request, response}`; the lookup
key is a SHA-256 over `(backend, method, normalized request)` where the
request is the method's bound arguments with defaults applied and
`None`-valued entries dropped. Keys are recomputed from each file's embedded
`request` at load time, so hand-authored fixtures never compute hashes and
filenames are cosmetic. `evals/cassettes/ne555/` ships a hand-authored,
clearly-marked **synthetic** fixture (in-stock NE555P DIP-8, an out-of-stock
obsolete LM555CN alternate, an LCSC ID resolve) for the future sourcing
layer; `kicad_mcp/tests/test_supply_cassette.py` replays it as a drift
guard. A scenario can now set the env var itself through the `env` map (SR-534,
above); making the L3 sourcing layer *require* it is still P4 work.

Worse leak, fixed 2026-07-24: the agent's cwd originally sat under
`evals/runs/` — **inside the repo** — so the agent under test inherited
CLAUDE.md, this project's persistent memory (the second run *wrote* to it),
and the repo settings scope. The driver now runs the agent in
`~/.cache/kicad-mcp-evals/<run>/` and moves the tree into `run_dir/workdir`
afterward; grading and the run-dir layout are unchanged.

That live workdir — and the run dir — used to be named from a UTC stamp
resolved to the *second* and created with `mkdir(exist_ok=False)`, so two runs
of the same scenario starting in the same second raced and the loser died with
`FileExistsError` (SR-1107). Both leaves are now `mkdtemp`-unique behind the same
human-readable prefix. The cache root honours `KICAD_MCP_EVALS_CACHE`, which is
how the unit suite keeps its live workdirs in `tmp_path` instead of the real
user cache; the **default must stay outside the repo** — that is the whole
point of the 2026-07-24 fix above.

## Baselines (scenario 1) — both promoted to `examples/`

| model | verdict | turns | wall | est. cost | board area | schematic lex |
|---|---|---|---|---|---|---|
| sonnet (rev `41d4d466`) | PASS all layers | 42 | 645 s | $2.26 | 6930 mm² | [0,0,19,8] |
| opus (rev `05ab0e68`) | PASS all layers | 51 | 1474 s | $4.98 | **1818 mm²** | [0,0,19,8] |

Both self-selected `engine="sch_gd"` after eyeballing the legacy render.
Opus additionally ran its own placement A/B (spaced density, auto outline)
and shipped a 3.8× tighter board — the difference an eval surfaces between
models is *judgment*, not pass/fail. `require_routed` is ratcheted `true` on
these runs. Nota bene: the opus run initially graded FAIL because the
newest-mtime artifact pick chose its `_t2/` experiment directory over the
shipped root project — `find_project` now prefers the shallowest path
(regraded PASS; `meta.json` carries the regrade note).

`rf_layout_rules` has one promoted baseline as well —
sonnet, rev `03ccb136`, PASS on all six layers in 258.5 s / 14 turns / $0.77,
zero forbidden solver calls. Details in its section above. Its six passing
layers are deliberately **not** written into `floors.json` yet: this file's own
note says a floor with `achieved_by: 1` is a single sample, and the ne555
floors were recorded off two. `report.py` lists them as raise candidates until
a second run confirms them.

## Failure taxonomy

Tag every failure when triaging a run: **tool-gap** (capability missing →
file an issue), **tool-affordance** (docstring/return shape misled the model →
fix the surface; cheapest, highest-leverage class — SR-460 was this), or
**model-behavior** (surface fine, agent misused it). The scorecard shows
*what* failed; the transcript shows *why*.

## Cost & etiquette

Runs are opt-in and metered (each is a real agent session). Don't run while
another session is using Freerouting if the scenario routes — the driver
checks first, with the shared
`kicad_mcp.autorouter.freerouting.freerouting_busy` predicate (SR-1993). Scenario prompts live in `scenarios/*.json`;
keep prompts stable across runs so trends stay comparable — new question,
new scenario file.
