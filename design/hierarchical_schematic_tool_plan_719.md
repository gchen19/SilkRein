# A tool for hierarchical schematics: the agent divides, the tool draws (#719)

2026-12-24. A plan, with first measurements from a prototype in
[`experiments/hier_compose_719`](../experiments/hier_compose_719/README.md).

> **State on 2026-12-29: phases 1 and 2 are built.** The tools `check_sheets` and `compose_sheets`, the library
> `silkrein.authoring.sheets`, the drawing code `silkrein.schematic.authoring.block_sheets` and the skill
> `hierarchical-schematic` exist. Names of prototype files below (`compose.py`, `tidy.py`, `together.py`, `pages.py`) stand for that code.
> A separate command line was not needed: `silkrein` runs every tool from a shell.
> Phase 3 is open: `build_project` still draws its own sheets unless it is called with `schematic=False`; until then
> `sync_board_to_schematic` gives the board the net names of the composed sheets. Stages C and D have not been run, and the
> three patents below still have to be read by a lawyer.

## The answer in short

1. **Draw a large sheet as a page of titled blocks.** The rule layout (#366) is fast and gets the circuit right, but it
   draws well only when the circuit is small, and it gives up on the largest sheets. Real sheets are large: 21 parts
   at the median, one in five over 40 (#741). Each block is drawn alone, and names join the blocks.
2. **The agent says what belongs together. The tool does all geometry.** In the test the agent was given the
   sheets and returned blocks and net names: 2,000 to 6,100 output tokens, 16 to 49 s.
3. **A prototype draws four real projects this way** (63 to 160 parts): every part drawn, every wired pin joined as the
   spec says, no ERC error, 24 to 66 s at full effort. It was repaired on these same four, so this is not a
   success rate. In two of the four, one sheet still has a drawing fault that the product refuses.
4. **Build two tools over one library**: `check_sheets` and `compose_sheets`, with a CLI and a skill.
   `build_project` stays the step that makes the board.
5. **The spec needs almost nothing new.** `clusters` can hold the blocks. The first job is to stop today's
   keys from switching the fast engine off.
6. **Nobody but the author has judged a page.** The plan asks the owner to look at real pages before most of
   the tool is built, and before the larger spend.

Words used here. *Block*: up to 15 parts with one function and a title. *Joined pin*: a pin on a signal net that
has two or more pins in the block. *Port*: a net that leaves its sheet. *Declined*: the layout gave no
drawing. *Fault*: something the layout's own check finds wrong in a drawing. *Must-rule*: an owner's rule that
the product enforces. *DEV* projects are open for development, *TEST* projects are locked.

## Where the work stands

| Part | State | What is known |
|---|---|---|
| Rule layout, one sheet up to 15 parts | PR #771, merged 2026-12-25 | 150 of 150 dev circuits netlist-exact; 49 % "usable" by the count of #719: 63 % at 3–9 parts, 36 % at 10–15 |
| Search engine, one sheet | on `main` | 15 of 40 larger sheets timed out at 900 s (#719) |
| Hierarchical build | on `main`, search engine only | 63 parts in 6 min, 114 in 22 min (search cut short); 68 and 160 parts not finished after 40 and 30 min (#741, loaded machine). `sheet_layout="rule"` is ignored without a warning (#766) |
| Root sheet | boxes; pins and wires only for nets marked `hierarchical` | #153 is mostly solved by PR #179, but still open |
| Vision judge | calibrated for one circuit on one sheet, drawn two ways | sees 1 defect in 5 on a stack of pages; its protocol excludes the root; not calibrated on the newest model |
| Agent writes the file itself | measured on flat sheets (#645, not merged) | $1.00–3.86 and 5–17 min a sheet. Letting a tool draw what the agent placed saves only 17 % |
| Dividing without a model | measured (#741, #719) | agrees poorly with people: adjusted Rand index 0.22 for sheets, 0.15 for groups on a sheet |
| Several blocks on one page | proposed by #719, not drawn there | drawn by this prototype |

So agents are expensive when they choose positions and cheap when they name groups, and the tool is the
other way round. That decides the split.

## What the prototype showed

| Project (parts) | Blocks | Time | Crossings | Whole: time | Whole: crossings | Other faults |
|---|---|---|---|---|---|---|
| complex_hierarchy (68) | 7 | 24 s | 0 | 23 s | 4 | 1 |
| pic_programmer (63) | 8 | 28 s | 8 | 61 s | 18 | 1 |
| multichannel (114) | 13 | 39 s | 12 | 33 s | 36 | 8 |
| coldfire (160) | 17 | 66 s | 39 | 80 s | 139 parts not drawn | 6 |

One run each, full effort, blocks by the larger model tier. The other plans are in the experiment's README.
*Whole* is each human sheet drawn in one piece by the same code.

- **Blocks help most on the large sheets.** In one piece, the coldfire sheets of 66 and 73 parts are declined, and the 56-part
  sheet of pic_programmer is a sprawl on A1; in blocks it is a readable A3 page. At 26 to 29 parts a whole sheet competes.
  From what size blocks pay is open, and stage A measures it.

- **Do not choose a division by its crossings.** Cutting a circuit hides crossings behind names. A rule without a model
  cut 1.6 to 3.3 times as many nets as the agent did, and often had fewer crossings for it. On multichannel it took
  feedback parts away from their op-amp. The author found that page worse, knowing which was which.
- **30 joined pins is a warning level.** All 5 blocks above it had more than 3 crossings; so did 7 of 99 below. Each group is
  only 3 different circuits. In #719, 60 of 64 sheets up to 30 were fine, and 39 of 71 at 31–60. Parts alone say less.
- **Wires on the root work for a few nets**: 0 to 4 crossings on three projects, 259 on coldfire with 53 nets.

Each of these was found by a failure, and the product needs the same:

| Finding | What the product must do |
|---|---|
| Asked sheet by sheet, a rail is a supply here and a signal there | Classify every net once, on the whole circuit |
| A supply that is a plain wire inside one block was not joined to the rest | Show its global name in every block |
| The layout hangs a source symbol on an input that comes from another sheet | Never on a port |
| Two blocks, or four copies of one, each brought a PWR_FLAG | One owner for each net, never a repeated block |
| Fifty ports in a column at the edge made buses and crossings round a big chip | Name a net with one pin in the block at that pin (12 crossings became 1) |
| `check_netlist_partition` says `ok: true` when a whole sheet is missing | Missing parts must fail a project. By design the check only counts them, in `unverified_pins` |
| The same check does not look at pins the spec leaves open | Report a net that picked up such a pin |

## Who decides what

| Decision | Who |
|---|---|
| Sheets, blocks, titles, reading order | agent, or the spec's author |
| Names for unnamed nets that leave a block | agent |
| Facts the circuit does not say (part kind, what a capacitor serves, who drives a net) | agent, when the tool asks |
| Port direction | tool, from the driver and the pin types; the agent may overrule |
| Every position, wire, label, flag, page size, the root | tool |
| Whether the circuit is right | KiCad, never a model |
| Whether a page reads well | the agent looks at each page once; the owner decides |

Every decision is written to the spec. Nobody edits the drawn file to express one.

## The tool

| Tool | Does | Time target |
|---|---|---|
| `check_sheets(spec_path)` | Checks the division. Errors: a part without a sheet when others have one, a part in no block or in two, a package on two sheets, a name used twice. Warnings: over 15 parts or 30 joined pins, a `Net-(...)` name that leaves its block. Lists parts, joined pins and nets cut for each block | 2 s |
| `compose_sheets(spec_path, out_dir, project_name, sheets=None, effort="full")` | Draws all sheets, or only those named, with the root; runs netlist and ERC on the whole project; returns a row for each block and a PNG path for each page | full: about 1 min for 160 parts; `"preview"`: half or less |

Both take a path: a 200-part spec sent inline costs about 12,000 output tokens at every call. Results stay near 2 kB with
the rest in a file. Descriptions fit in 2,000 characters, and the order of work stands first in them, because an outside
client does not see skills.

**When a block is declined**, `ok` is false, the other blocks and sheets are still written, and the block appears as an
empty titled frame that lists its parts. `build_project` refuses such a project by name. Each reason has one next step:
too many joined pins → split, with the nets that cut least; time → split; a fault → which part, and which fact would help.
The search engine is a choice for a whole sheet, made by name, and never a silent fallback.

**Reuse.** The key of a block is its circuit, its ports with their shapes, the class and shown name of each net, the
flags it owns, the effort and the engine version. A full drawing answers a preview request, never the reverse.

**CLI:** `python -m silkrein.authoring.sheets check|compose`, JSON out, exit 1 on an error.

**Skill:** `.claude/skills/hierarchical-schematic/SKILL.md`, one page: how to choose functions, the block rules of the
experiment's prompt (preferring 3 to 9 parts, with 30 joined pins), and the loop: divide → `check_sheets` until clean →
`compose_sheets` → look at each page once → split or add a fact for the worst blocks → compose again → `build_project`.
At most two rounds, unless a check fails.

**Where the code goes:** geometry (block pages) in `silkrein-schematic`; steps, checks and CLI in `silkrein-authoring`;
the MCP wrappers in `silkrein`.

## The spec

What the agent writes, with existing keys only:

```json
{"parts": [{"ref": "R5", "sheet": "CH1"}],
 "sheets": [{"name": "CH1", "title": "Channel 1"}],
 "clusters": [{"name": "CH1/tone", "title": "Tone control", "sheet": "CH1", "parts": ["R5", "C6"]}]}
```

First, repairs without new keys:

- The rule layout refuses a sheet with `clusters` or with a `net_style`. Only 3 of the 13 sheets in the four projects are small
  enough for it, and after `plan_spec` those 3 are refused too, because it writes `net_style`. Accept a cluster that has no
  `motif` or `anchor`, and read `net_style` as an instruction for the port.
- Under `auto` a sheet over 15 parts goes to the search. With declared blocks the limit applies to each block.
- `clusters[].name` is unique in the project, so it is an id (`CH1/tone`); `title` is what the page shows. Half of the
  prototype's plans used equal names on repeated sheets and would be refused.
- A part without a sheet in a project that has sheets is an error of `check_sheets`. `build_project` draws such a spec as one
  flat sheet, and PR #772 (#767) adds a warning that says so.
- An unnamed net is renamed in `nets[].name`. No second name for a net.
- A sheet with declared blocks counts as `split: "never"`, so that `build_project` does not divide it again.

Then, each optional:

| Key | For | When |
|---|---|---|
| `sheets[].purpose` | one sentence under the root's box | phase 2 |
| `sheets[].layout` | `rule` or `search` for one sheet | phase 3 |
| `nets[].role`, more words for `parts[].type`, a `strap` pin role | facts the layout cannot infer (#769); name `role` together with #702 | phase 2 |
| `sheets[].parent`, `sheets[].instance_of` | nesting, and one file used by several sheets (#156) | deferred |

Repeated circuits need no key: equal blocks are found and drawn once, with one file for each sheet.

## The generator

1. The rule layout takes ports with their shapes, the names of crossing supplies and the class of each net from outside.
2. The emitter writes hierarchical labels, the instance path, and identifiers that belong to the file.
3. Each net that stays on one sheet gets one global label, by the rule `hierarchy.py` uses today. Otherwise KiCad says
   `/CH1/NAME`, the board says `NAME`, and `netlist_partition` reports it as renamed.
4. A new module packs blocks on a page with frames and titles.
5. Blocks are drawn in worker processes, equal blocks once.
6. The root draws wires up to about 12 nets and names beyond that.
7. A power symbol may not land on a part's body (the fault left in two of the four projects).

**The hand-over to `build_project` is the main risk.** The contract: both call the same library function with the same
folder and project name. Each sheet has its normal lock file, with a mark for blocks and their keys. When the keys match, the
file is kept byte for byte. A part moved by hand is kept while its block is unchanged; when the block changed, the sheet is
backed up and named in the result.

No second generator is needed. The search engine stays for whoever asks for it.

## Cost and time

| Way | Model cost | Time | Basis |
|---|---|---|---|
| Agent writes every sheet | about $2.7 at 60 parts, $6.3 at 160 | 12 to 28 min | a line through six flat sheets of 9 to 89 parts, one run each (#645); 160 is beyond them |
| Today's hierarchical build | none | 6 min to over 40 min | four projects (#741), board included |
| **Agent divides given sheets, tool draws** | **$0.25–0.50 a plan with prompt caching, $0.65–1.20 without; the smaller tier about half or less** | **about 1 to 2 min** | measured tokens, computed prices; one round, sheets given, no corrections |

Full effort is the default: it adds under 40 s, and took multichannel from 81 crossings to 12. Preview is for the first look.
The target for the finished tool is two rounds, under $1.50 and under 5 min for 160 parts. It is not measured.

## How to evaluate it

**Vetoes:** every part drawn; every wired pin joined as the spec says; no ERC error; no fault or broken must-rule that the
shipping check refuses. **Reported:** crossings, nets cut, time, tokens. **Verdict:** the owner's vote. Likeness to the human
sheets is reported and never decides, because a design has several good divisions.

| Stage | Question | Data | Cost | Rule, fixed before the run |
|---|---|---|---|---|
| A | Does it hold on projects it was not tuned on? From what size do blocks help? | the 30 DEV projects of #741, human sheets; each drawn whole, and in blocks by the rule without a model | none | stop and repair when over 10 % fail a veto or the median is over 5 min. A package on two sheets is counted apart |
| B | Does the owner accept the pages, and is the agent's division worth paying for? | 8 of the 30, drawn at random; blocks by an agent and by the rule (its nets named too), shown unlabelled in random order (**changed 2026-12-25:** the owner found clear problems in both drawings and writes critiques in place of a vote) | about $8 | agent preferred on 7 of 8 (3.5 % by luck), else the free rule is the default. Of 20 agent pages, 12 usable: go on; 8 to 11: repair and show 20 new ones; fewer: stop |
| C | Same sheet, by blocks or by its human author: where is the tool weaker? | 40 pairs and 4 identical controls, vision judge | about $5, and $6 if the judge is calibrated again | none; it says what to improve |
| D | Does the tool help an agent? With the tools, or writing files itself, from a netlist without sheets | 16 projects, one run each | $90–110 | see below |

Stage D: files arm about $55, tool arm $8–24, judging $15, and $10 to test with planted faults whether a judge can see a project's
pages as separate images. Until that test passes, only the owner votes. 12 or more of 16, ties as half, is better: 3.8 % by luck,
and found 63 % of the time when the tool truly wins three in four. 4 or fewer is worse: stop. **5 to 11 means not separated, not
equal**; then ship only if the owner calls at least as many of its pages usable, at half the cost or less. Four projects first
(about $25) replace these guesses with prices.

`schematizer` 0.3.0 (MIT) was run on the four DEV projects after this plan was written. It draws them correctly in one or two seconds, also the
sheets our layout declines, but its pages read worse: overlapping labels, or a sprawl without groups. On the eight
projects of stage B it shorts nets on two and, without labels, gives up on four. It does not replace the blocks; at most it is a fast preview behind the netlist check. Numbers:
[`experiments/hier_compose_719`](../experiments/hier_compose_719/README.md).

### What stage B taught (2026-12-25)

The owner's notes changed the split of the work between the agent and the tool:

- **The agent proposes blocks; the tool repairs them.** Where a crystal, a pull-up, a protection part or a series resistor belongs follows
  from the circuit, so no model is asked. `together.py` does it for any division, and says what it moved.
- **A crystal may change its sheet** to stand at its chip. The tool has to report that, because the board and a human's sheets refer to it.
- **Digital signals between chips are names, not buses or bundles of wire.** Chips that share many of them get a block each.
- **One part, one symbol** in the whole project.
- **The tool reports nets that reach nothing**, such as a crystal without a chip. That is a fault of the design, and no layout shows it.
- **The free rule can make sheets the owner calls good** (2026-12-27, two sheets), after rules written while looking at them. An agent still gives better titles.
- **Neither division is the default yet.** The notes do not separate the agent's from the free rule's. The free rule leaves more parts in the
  wrong place, which the repair corrects; so the paid division must show its worth again after the repair.

The passes of `tidy.py` patch the drawing from outside. In the product they belong in the rule layout, so phase 1 grows by them.

## Phases

| Phase | Work | Issues | Needs | Done when | Suggested holder |
|---|---|---|---|---|---|
| 0 | a failing check for absent parts and sheets; stage A with the prototype | a new issue; #719 | nothing | a project with a sheet removed fails the check; stage A reported | this session; the runs by the #719 session, which holds the data |
| 1 (built) | ports, supply names and net classes from outside; `clusters` and `net_style` accepted; the power-symbol fault | #766 | PR #771 merged | the four DEV projects reproduce without patches, no refused fault | #366 session |
| — | stage B | #719 | phase 0 | the faults in the owner's two critiques are repaired (done, accepted by the owner 2026-12-26), and a new look on unused projects accepts the pages (20 drawn on 2026-12-26, 16 right at the first try and all after a repair; the owner's notes on 20 sheets are turned into rules; second and third look 2026-12-27: every sheet with a verdict is good or acceptable, also two drawn without an agent) | owner |
| 2 (built) | block pages, library, CLI, the two tools, the skill | #719, #365, #769 | phase 1 **and stage B passed** | an agent with only the tool descriptions completes the four projects | this session |
| 3 | `build_project` keeps composed sheets | #766, #768 | phase 2 | compose, then build: sheet files identical, board and schematic names equal | #719 session |
| — | stage D | #719 | phase 3 | the rule above | — |
| 4 | nesting, shared sheet files (buses on the root only if the names do not satisfy the owner) | #156, #153 | a need | — | deferred |

Worth doing even if stage B fails: phase 0, phase 1 and #767.

Both other sessions were sent the measurements, a proposed split of the work and three questions each. Neither had answered
when this was written, so the holders are a proposal, not an agreement.

## Decisions for the owner

1. ~~How should a large sheet be organised?~~ **Decided by the owner (2026-12-25): titled blocks on one page, and further sheets of the same
   function when they do not fit.** The prototype does it (`pages.py`):
   - The limit is the paper, A3, and not a number of blocks: two sheets with 9 blocks fit well, and the owner called one of them clean.
   - The blocks go on the fewest sheets, and of those divisions the one with the fewest nets between the sheets is taken. No model is asked.
   - The sheets are called `<function>_p1`, `_p2`, as `build_project` names such pages today.
   - The root is wired up to 3 crossings. Above that every pin has its net's name in place of wires, and each box lists its blocks.
2. **Blocks in `clusters`?** Recommended. One side effect: the board placer also groups parts by cluster. The choice is to
   accept that, and check it with the layout guard, or to mark such clusters as page-only.
3. **Money:** stage B is done, the owner gave critiques in place of votes (2026-12-25): [`STAGE_B.md`](../experiments/hier_compose_719/STAGE_B.md). Stages C and D (about $95 to $120) only if
   B passes.
4. ~~May `schematizer` be installed and run?~~ Yes (2026-12-24), and done: see the evaluation section.

## Not tested, and known limits

- **No blind look, no owner's look.** Pages with no error can still read badly.
- **Blocks of 10 to 15 parts are a risk**: only 36 % of single sheets that size were usable in #719, and nearly half of the blocks
  here are that large.
- The four projects are public KiCad examples a model may know, and the prototype was tuned on them. **On the eight unseen projects of
  stage B the first pass joined pins wrongly on two**, from the prototype's naming of nets that cross blocks. The netlist check caught both,
  and they are repaired, so the rate on new projects is again unknown: stage A stays necessary.
- **How well an agent chooses the sheets is not measured.** They were given.
- One run and one plan for each cell, so the spread is unknown.
- Not run: the shipping checks, the board, captions, locks and hand edits. Times cover drawing, root, netlist and ERC.
- Patents: searches for this plan and before it found US 7,917,877, US 8,504,953 (partition, then arrange) and US 7,386,823
  (rule-based diagram generator). This is not a legal assessment; that belongs to a lawyer, before phase 2.
- **A slip with the locked data.** A listing script opened four TEST specs of `hier_corpus_157`
  (`jetson_agx_thor_baseboard`, `openair_max`, `royalblue54l_feather`, `vme_wren`) because it matched their names wrongly, and
  printed their part, sheet and net counts. No circuit was read or drawn, and nothing here uses those counts.
