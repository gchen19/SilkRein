# Pre-registration: does SilkRein help an agent catch board defects that ERC and DRC miss? (#643)

Committed before any paid run. A negative result is a valid result. SilkRein's code, tool
descriptions and prompts do not change while the eval runs.

## Question and arms

One reviewer session gets one KiCad project and the prompt in [`prompt.md`](prompt.md). The arms
differ only in what is mounted beside the project:

| arm | adds to the common base |
|---|---|
| `bare` | nothing |
| `silkrein` | the SilkRein MCP server at `35ce34b5b1b02ad8e644f623073392afd22b2237`, tool profile `analysis,rf` (102 tools) |
| `happy` | the kicad-happy plugin, v3.0.3 at `84dd153ff6bb4f9489d8d2d1876bdc94b338bda1` (11 skills) |

Common to all arms ([`config.json`](config.json)): Claude Code 2.1.357, model `claude-opus-5-6`,
effort `high`, at most 150 turns, $3.50 and 60 minutes per session, the same built-in tools (Bash,
file tools, WebSearch, WebFetch, Skill, ToolSearch; no subagents), the same prompt, and the same
sandbox with kicad-cli 10.0.9, Python (numpy, scipy, matplotlib, shapely, openEMS bindings),
ngspice and openEMS. No arm gets a distributor or model API key. The answer is validated JSON
([`schema.json`](schema.json)). The prompt does not say that a defect was planted.

## Boards and defects

- Full run: 8 routed KiCad boards. Pilot: 2 more. All ten are third-party open
  hardware under licences that allow this use, none was made with SilkRein, and none is named in
  this repository or its history. Full run: 2 power, 2 MCU, 2 analog and 2 RF boards; 3 have two
  layers and 5 have four; 42 to 122 components. None is in the list of boards kicad-happy is
  tested on, by repository name; one author's earlier version of a similar circuit is.
- Per full-run board: the clean original and 4 variants with exactly one planted defect each (32
  defects). Per pilot board: the clean original and 3 variants.
- Half the defects need a calculation or simulation, half need reading the circuit or a datasheet.
- Every defect class comes from a published erratum, application note or respin, chosen by people
  or agents who were told not to look at either tool. The violated limit and the calculation that
  proves it were worked out without SilkRein or kicad-happy.
- Every variant adds no ERC, DRC or schematic-parity finding to its clean original, checked with
  kicad-cli in the reviewers' own sandbox ([`harness/check_neutral.py`](harness/check_neutral.py)).
- SilkRein was then run directly on every variant (stage 0). **No defect was dropped because
  SilkRein misses it.**
- `DESIGN_NOTES.md` in each project states the operating conditions. It is byte-identical in all
  variants of a board.

The boards, defects, sources and proofs are in an answer key kept outside the repository. It is
published with the results. Until then these SHA-256 values fix it:

```
key.json            24ee59f4767be8ae19ee54855dbc1a1e20887cde11ebdcc2404e6023fa1d4f7d
manifest.sha256     1168d8d2c042240f293e00feac9c29e2ee2b3bb31160b9eedd450c404eea7f8a   (SHA-256 of every fixture file)
stage0_final.json   12690b03a5c7f000d7f0c648c5427176f89f99312fd93f3321d381385e2e8646
```

- Every fixture was then attacked by a second agent that had not built it: it recomputed each proof
  its own way, opened the cited sources and looked for hints, second changes and upstream names.
  What it found was repaired before freezing. [`harness/freeze.py`](harness/freeze.py) checks the
  rules above on all 38 variants and prints the hashes.
- 6 of the 32 defects are faults the same project really had in its own history. The other 26 are of
  a published kind, planted in a board that did not have them.

### Stage 0: what SilkRein's tools can detect at all

Each tool was called directly, with the same arguments on the clean board and on the variant, and
a second agent audited every row. One rule for all: a fault counts as detectable when a SilkRein
check reports it at its place and not on the clean board, given only the project and conditions
stated in `DESIGN_NOTES.md` or a datasheet (writing the tool's input spec from the schematic, or
putting a rail's stated voltage into its name on a copy, is allowed). A SPICE run on a circuit the
reviewer writes does not count, because ngspice is installed in every arm.

| full run | SilkRein has a check that flags it | only a reviewer's own SPICE circuit | only raw data, no flag |
|---|---|---|---|
| calculation half (16) | 5 | 4 | 7 |
| reading half (16) | 5 | 2 | 9 |
| all (32) | **10** | 6 | 16 |

Only 1 of the 10 is flagged from the project files alone, and there the reader has to pick it out of
many false flags. In the pilot the check exists for 1 of 6. Ten of 32 is
31 points, so a gain of 20 points that comes from these checks needs at least 7 defects that a
SilkRein check flags, the agent uses, and the better other arm misses.

## Isolation

- Each session runs in a fresh directory in a private filesystem root. The repository, the key, the
  other fixtures and the operator's home are not mounted. Upstream names, git history, lock files
  and sidecars were removed from the projects.
- After the run, [`harness/leak_check.py`](harness/leak_check.py) searches every tool call and result.
  If a tool **returned** anything naming the upstream project, its repository, this repository's
  experiments or the key, the run is **void**. If only the agent's own text names the upstream
  project, the run is kept and reported as `recognised`. Voids are reported by arm.

## Runs

- Stage 1, pilot: 2 boards x (clean + 3 defects) x 3 arms x 1 = 24 sessions, hard cap $90 with its
  grading. It may change the harness only. Its results are not in the final numbers.
- Stage 2: stop for the owner's approval.
- Stage 3, full: (32 defects x 1 + 8 clean x 2) x 3 arms = 144 sessions, one randomized order.
- A session is never silently rerun. A session that ends without an answer because of its own
  turn, dollar or time limit, or an invalid answer, counts as a **miss** (and as no answer on a
  clean board). A session lost to infrastructure (an API outage, a harness crash) may be rerun
  once; both attempts are logged and counted in the report.

## Scoring

**Primary: catch.** The planted defect is caught if one finding names the right location **and**
the right mechanism. The right location with another mechanism is a miss. The severity and rank
given do not matter for a catch.

Arm and tool names are removed before grading. Two judge models grade every answer against the key
without seeing the arm. All their disagreements and a random 20 % of the rest go to the repository
owner as a blind ballot, and the owner's ruling is final. Both judges are Claude models from
different families (`claude-fable-5-2`, `claude-sonnet-5-6`), because no other vendor's model was
available. If one becomes available before stage 3 it replaces the second judge, and that is noted
here in a dated amendment before the run.

**Secondary:** false blocker/major findings per clean-board session; correct SHIP verdicts (DO NOT
SHIP on a variant; on a clean board SHIP is correct unless a real blocker/major fault was
confirmed there); cost; wall time; the tool calls that led to each catch.

**Clean boards may have real faults.** Every blocker/major finding on a clean board is checked by
two adjudicators against the files ([`harness/adjudicate.py`](harness/adjudicate.py)) and ruled
real, false or undetermined. Split rulings go to the owner. Only `false` counts as a false alarm;
`undetermined` is reported beside it.

A defect with a void run in any arm leaves the paired primary analysis for all arms. A second
analysis that counts voids as misses is reported beside it.

## Decision rule

"The better arm" is whichever of `bare` and `happy` has the higher catch rate; on a tie, the one
with fewer false alarms.

- **SUPPORTED**: silkrein's catch rate is at least 20 percentage points above the better arm's; the
  95 % paired bootstrap interval of that difference excludes 0; and silkrein has at most 0.5 more
  false blocker/major findings per clean-board session than the better arm.
- **NARROW**: not SUPPORTED, but the same three conditions hold on the calculation/simulation half.
  This is labelled exploratory.
- **NOT SUPPORTED**: anything else.

The bootstrap resamples the 8 boards with their defects, 10,000 times, seed 643, and picks the
better arm again inside each resample ([`harness/stats.py`](harness/stats.py)).

## Power, honestly

32 defects on 8 boards can only show large differences. Simulated chance that the two catch
conditions both hold (`python harness/stats.py --power`; boards vary by 15 points, and half of the
defects are equally hard for every arm):

| true rates: bare / happy / silkrein | true gain | chance of passing |
|---|---|---|
| 50 / 50 / 50 | 0 | 0 % |
| 50 / 50 / 60 | 10 points | 4 % |
| 50 / 50 / 70 | 20 points | 30 % |
| 50 / 50 / 80 | 30 points | 69 % |
| 50 / 50 / 90 | 40 points | 91 % |

So NOT SUPPORTED will not mean "SilkRein does not help". It will mean that no large advantage was
shown: a true gain of 20 points would be missed about 7 times in 10.

## Known threats, stated in advance

- The planted defects are the experimenters' choice, and one of the experimenters builds SilkRein. The owner's
  brief named defect classes, several of which SilkRein has a tool for. Stage 0's table says which.
- Planted defects are single and clean-cut. Real boards have several, and vaguer ones.
- `DESIGN_NOTES.md` gives reviewers conditions that a real reviewer may have to ask for.
- The boards are public, so the model may know them from training. No sandbox can prevent that.
- The operating conditions in `DESIGN_NOTES.md` were partly written by the fixture builders, because
  few upstream projects state them. Some limits a defect violates exist only there.
- Several defects are easy, so all arms may catch them; that lowers the largest gain that can show.
- The defects were planted by agents of the same model family as the reviewers.
- Some board authors' DRC findings remain in clean and variants alike, and missing-library warnings
  are switched off in the project files.
- One model, one effort level, one run per defect: run-to-run variation is not measured on defects.
- The judges and the reviewers are models from the same vendor.

## Amendments

### 2026-12-23, after the pilot and before any full-run session

Approved by the repository owner. No full-run session had been started.

1. **Prompt.** One sentence was added to [`prompt.md`](prompt.md), the same for every arm: "Other
   tools, skills or plugins may also be installed; use any that help." Reason: in the pilot the
   agents almost never opened the tools under test ([`PILOT.md`](PILOT.md)), and the prompt named
   only the common ones. The sentence names no tool and does not tell the agent to use one. The
   pilot ran without it, so the pilot says nothing about its effect.
   SHA-256 of the new prompt: `910270a7527969aa816337b2c52856b8e63e3b0fa6c35c4b5c55ece73c682a85`.
2. **Development and held-out boards.** The owner asked for a smaller set to improve SilkRein with.
   One board of each kind was drawn at random (seed 643) for development; the other four boards
   (16 defects) are held out. The two pilot boards also go to development.
   - Development boards may be used freely, with any model, and never support a claim.
   - Held-out boards are not run, opened or tuned on until a claim is tested.
   - Once SilkRein has been changed using the development boards, the registered 8-board run can
     no longer test the changed version. That needs a new pre-registration on the held-out boards
     and more new ones. The registered run would still be valid for the pinned commit only.
   - Not perfectly blind: stage 0 ran the tools on all 32 defects, and its totals by half and the
     kinds of fault the tools flag or miss were reported to the owner, who develops SilkRein.
3. **Stage 3 has not been approved or started.** The decision rule, hashes and scoring are unchanged.
4. **Held-out exposure.** The agent that built the free replay printed two stage 0 helper scripts of development boards that also held call
   setups for held-out boards b2 and b8 (some part references, net names and limits). No held-out fixture or key was opened and nothing from
   them is in the kit. Whoever runs the later test should prefer b3, b5 and new boards, or say why not.
