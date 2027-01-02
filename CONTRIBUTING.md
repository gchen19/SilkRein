# Contributing to SilkRein

Thanks for your interest. Issues, bug reports and pull requests are welcome,
from people and from AI coding agents alike. This page covers what you need for
a first PR: the licence terms, a clean-machine setup, the issue-first flow, and
the checks CI runs. AI agents should also read [`CLAUDE.md`](CLAUDE.md), the
working guide for agents in this repo.

## Licence of contributions

SilkRein is licensed under the [Apache License, Version 2.0](LICENSE).
Contributions are accepted under the same licence: **inbound = outbound**.
By opening a pull request you agree that your contribution is licensed under
Apache-2.0, as section 5 of the licence and GitHub's Terms of Service (section
D.6) already provide. There is no CLA, and no DCO sign-off is required.

Only contribute work you have the right to license this way. If you port code
or an algorithm from another project, say so in the PR, keep its attribution
in the ported source, and add it to
[`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md). Its licence has to be
compatible with Apache-2.0 (MIT, BSD and Apache-2.0 are; GPL is not). Do not
commit vendor datasheets, vendor CAD downloads (symbols, footprints, 3D
models) or other files whose terms do not allow redistribution; a test that
needs one should fetch it, or skip without it.

## Setting up on a clean machine

You need **Python ≥ 3.11**, **git** and **KiCad 10** (for `kicad-cli`). On
Ubuntu 24.04:

```bash
sudo add-apt-repository ppa:kicad/kicad-10.0-releases
sudo apt install kicad poppler-utils
git clone https://github.com/gchen19/SilkRein.git
cd SilkRein
```

Then pick one of the two Python setups.

- **uv** (quickest): `uv sync --all-packages --extra dev` creates one `.venv`
  at the repo root with every `silkrein-*` package editable.
- **pip** (what CI uses):

  ```bash
  cd kicad_mcp
  python -m venv .venv
  .venv/bin/pip install -e ".[dev]"
  ```

  The commands below assume this layout (`kicad_mcp/.venv/bin/python`). With
  uv, use `.venv/bin/python` instead.

Check the install from `kicad_mcp/`. This builds a small board from a spec and
checks it with KiCad, in about a minute (with uv, use `../.venv/bin/python`):

```bash
.venv/bin/python -m pytest -q -rs tests/test_phase_8_end_to_end.py
```

Every test should pass; a skip names what is missing. The whole default suite
(`-n auto -q`) runs for hours, also on a fast desktop: run the tests your change
touches, and leave the rest to CI.

Optional tools, needed only for the parts of the tree that use them:

| tool | for | how |
|---|---|---|
| Freerouting 2.6.0 + Java 25 | autorouting, `@freerouting` tests | `kicad_mcp/.venv/bin/python .github/provision_freerouting.py` downloads the pinned jar (SHA-256 checked); point `FREEROUTING_JAVA` at a Java 25 runtime |
| KiCadRoutingTools | the `krt` routing engine, routability diagnostics | `kicad_mcp/.venv/bin/python .github/provision_krt.py` checks out the official KRT and applies our patches (needs a Rust toolchain the first time) |
| ngspice | SPICE simulation | `sudo apt install ngspice` |
| openEMS | FDTD field solves | see `kicad_mcp/docs/antenna_workflow.md` |

Tests that need a missing tool skip rather than fail. A run without ngspice ends
with a list of the SPICE tests it left out. Hosted CI installs ngspice in its
default test jobs, so a pull request runs the SPICE tests it affects. Freerouting and KiCad are
downloaded or installed separately; neither is part of this repository.

## Every change starts as an issue

1. **Find or open an issue.** Use the issue templates (bug report, feature
   request, question); they set the type label. Add at least one domain label
   (`schematic`, `pcb design`, `rf`) and any subsystem label that applies. The
   label table is in [`CLAUDE.md`](CLAUDE.md#issue-labels). For anything beyond
   a small fix, agree the approach on the issue before writing it.
2. **Branch off `main`** as `<type>/<issue-number>-<short-slug>`, for example
   `fix/<n>-erc-false-positive` or `feat/<n>-qfn-thermal-pad`. `<type>` is
   `feat`, `fix`, `chore`, `docs` and so on. The issue number in the name lets
   two people (or agents) who pick up the same problem find each other's
   branch.
3. **Reference the issue** in the commit subject (`fix(sch_gd): #<n> — …`)
   and in the PR. Write `Closes #<n>` only when the PR really closes the
   issue; GitHub closes it on merge, even inside "does not close #<n>".
4. **Open the PR** against `main` and fill in what changed, why, and how you
   verified it.

AI agents claim an issue before starting, so that two agents do not work on
the same one; the protocol is in [`docs/agent_claims.md`](docs/agent_claims.md).
Human contributors can simply comment on the issue that they are taking it.

**Looking for a first issue?** Start with
[`low-risk`](https://github.com/gchen19/SilkRein/issues?q=is%3Aissue+is%3Aopen+label%3Alow-risk):
a mistake there does little harm, free local tests can prove the fix, and nothing is left to
decide. It does not mean easy, and the pull request is reviewed like any other. Read the
comments first, in case somebody has already taken it. Maintainers set the label; if you think
an issue should have it, say so there. The conditions are in
[`CLAUDE.md`](CLAUDE.md#issue-labels).

### Pull requests from outside the project

These apply to anyone without write access to the repository:

- **Wait for a maintainer's OK on the issue** before you write anything beyond a small fix.
  A `low-risk` label counts as that OK. Opening the issue does not, and a pull request sent
  without an OK may be closed.
- **At most two open pull requests at a time**, drafts included. GitHub refuses a third
  until one of the two is merged or closed.
- **CI starts when a maintainer approves the run**, on every push. Run the checks below
  yourself first; it is the quickest way to a review.
- **It is merged only with green tests**, `pytest (default markers)` included, and after
  a maintainer has read it.
- **Some files need a maintainer**: workflows and scripts under `.github/`, git hooks,
  `CLAUDE.md`, `.claude/` and the guides they send agents to (this one included),
  dependency files (`pyproject.toml`, `uv.lock`), submodules and symlinks. They run on,
  or give orders to, a maintainer's machine. A pull request that changes one fails the
  `leak gate` job until a maintainer approves that exact commit
  (`.github/outside_pr_gate.py`), and the tests start only then.
  `.github/tool_surface.json` is exempt. If your change needs one of these files, say so
  on the issue first.

### Issue references: `SR-NNNN` and `#NNNN`

`SR-1234` in code comments, tests, commit messages and `design/` docs names an
issue in the project's **archived internal tracker**, where development
happened before this repository became the main one. That tracker is not
public: read an `SR-` reference as a stable label for a past decision, not as
a link. A bare `SR-1234` here means an issue or PR in this repository. Do not
renumber `SR-` references, and write new references as `#<n>` against this
repository.

## Checks a PR must pass

CI runs on GitHub-hosted runners (`.github/workflows/ci.yml`):

- **ruff** (the hard gate): from `kicad_mcp/`,
  `.venv/bin/python -m ruff check --config pyproject.toml kicad_mcp tests ../packages`;
- **the ratchets** (below);
- **the project's name**: SilkRein replaced SilkRoute in December 2026, and  <!-- legacy-name -->
  `python scripts/rename_to_silkrein.py --check` refuses new uses of the old one;
- **`uv lock --check`**: after changing any dependency, run `uv lock` and
  commit the lock file;
- **pytest** with the default markers, sharded across jobs. The shards start
  once lint and the leak scan pass, and are skipped for a PR that changes only
  documents no test reads (`.github/ci_docs_only.py`). A PR runs the tests it
  affects (`.github/ci_pr_scope.py`; the `plan` job's log lists them and says
  why), and `main` runs the full suite after the merge. The full suite takes
  about 11.5 runner-hours of a small shared pool. To run it on a PR, add the
  `full-ci` label before you push, or run the CI workflow by hand on the branch
  (`gh workflow run ci.yml --ref <branch>`). Push when the work is ready rather
  than per commit;
- **live routing tests**: a PR that changes a router, a routing tool, the
  KiCadRoutingTools pin or these tests also runs one job with the real
  Freerouting and KiCadRoutingTools (`.github/ci_routing_pr.py`,
  `ROUTING_PR` in `.github/ci_shards.py`). A new routing tool needs a test
  there: `kicad_mcp/tests/test_routing_contract_1008.py` says what kind;
- **a leak scan** for machine-specific identifiers (hostnames, home
  directories, runner and account names). Keep them out of code, docs, commits
  and issues.

### The agent review

`Agent review` (`.github/workflows/agent-review.yml`) has Claude read a
maintainer's PR from a branch in this repository, and posts one comment that is
updated on each push. It is advisory: red means it found something the maintainer
should look at, not that the merge is blocked, and it never approves. A PR from a
fork gets no secrets, so it is not reviewed this way; the check passes with a
notice and a maintainer reads the PR. A draft is reviewed when it is marked ready.
What it looks for is in `.github/agent_review/prompt.md`.

### A branch from before the rename to SilkRein

Do not merge `main` into it directly: about 1,200 files moved, and git reports
conflicts that are only the rename. Commit your work, then:

```bash
git fetch origin
git show origin/main:scripts/rename_to_silkrein.py > /tmp/rename_to_silkrein.py
python /tmp/rename_to_silkrein.py --carry origin/main
git merge origin/main
```

`--carry` first merges the last `main` before the rename, so a conflict it
stops on there is an ordinary one. It then leaves one merge commit, and the
PR's diff shows only your change. The old environment variables, plugin
entry-point group and key directory still work.

### The ratchets

Ratchets do not demand that existing debt be paid down; they refuse to let a
change add to it, counted against the merge base. They are the checks most
likely to surprise a first PR. Run them from the repo root before pushing:

```bash
PY=kicad_mcp/.venv/bin/python
$PY .github/lint_ratchet.py    --vs-base origin/main
$PY .github/size_ratchet.py    --vs-base origin/main
$PY .github/layer_ratchet.py   --vs-base origin/main
$PY .github/version_ratchet.py --vs-base origin/main
$PY .github/docstring_ratchet.py
$PY .github/tool_surface.py    --vs-base origin/main
```

- **lint**: a much broader ruff rule set than the hard gate (`RUFF_SELECT` in
  the script: pyupgrade, tryceratops, perflint, simplify, …), whose finding count may not grow. A
  clean `ruff check` says nothing about it. Typical findings are imitations of
  older code: `Optional[X]` instead of `X | None`, `typing.List`, a long
  f-string inside `raise ValueError(...)`, a list-building `for` loop.
- **size**: a product function of ≥ 400 lines may not gain a line, and a
  module of ≥ 1,500 lines may gain at most 20 per PR. Put new logic in its own
  function or module and call it.
- **layer**: the tree is split into `silkrein-*` packages in layers
  (core < parts / analysis / route < schematic / layout / em / firmware / fab
  < authoring < server). No new import may cross the package table;
  `layer_ratchet.py --which <module>` names a module's package.
- **version**: package versions follow `packages/VERSIONING.md`. Bumps happen
  in release PRs, not feature PRs.
- **docstring**: an MCP tool's docstring is the description the agent reads,
  and clients truncate it at 2,048 characters. A tool under that budget may
  not exceed it, and one in the script's over-budget ledger may not grow.
- **tool surface**: a tool's arguments, types and defaults match
  `.github/tool_surface.json` (`tool_surface.py --update` rewrites it). A breaking
  change or a changed default needs `--reason "why"`. Results are held by
  `tests/test_tool_replay_903.py`; `packages/VERSIONING.md` says how to re-record it.

### Extra evidence for some changes

- **Schematic writer (`sch_gd`)**: run the gate train,
  `kicad_mcp/scripts/sch_gd_gate_train.sh fast` at minimum (from
  `kicad_mcp/`), and paste its summary into the PR. Render the schematic and
  look at it; ERC-clean does not mean legible.
- **Board changes** (placement, routing, board emission): paste a base-vs-head
  table from `kicad_mcp/scripts/layout_ruler_guard.py` into the PR; see
  `.claude/skills/layout-ruler-guard/SKILL.md`.
- **Autorouter**: run `pytest -m "freerouting or krt"` (Freerouting tests are
  skipped by default, KRT ones wherever it is not provisioned).
- **A check** (new, or one that now finds more or less): bring its rows in
  `kicad_mcp/tests/_planted_table.py`. Each row plants one fault in a clean design
  and names the check that has to report it; the top of the file says how to add
  one. A fault that the check misses is written there as a miss with its issue,
  and is not left out. `tests/test_planted_faults_857.py` runs the table, a second
  time with every net called N1, N2, ..., and also on the clean designs.

The slow tiers, the openEMS solver runs and paid model evals do not run in
hosted CI; run the ones your change touches locally and say so in the PR.

## The test record

Every pull request says how you know it works, in a form somebody else can repeat. A list of
green tests is not enough: tests written with a fix tend to agree with it, right or wrong.

1. **The commit.** The full hash the results below were made on. After a later push, run them
   again or say what was not repeated.
2. **Red, then green.** For a bug, the new test fails without your change and passes with it.
   Paste both results. To get the first one, check out the product files of the merge base and
   keep your tests. A failure from a missing import does not count; the test has to reach the
   wrong answer.
3. **A real design.** Run the change on a design that you did not make for the test. The
   board of `solar_charger/` is the usual one. Paste the command and the part of the output
   that shows the result.
4. **A second source.** Where the change computes something (a length, a position, a count, a
   pairing), compare it with KiCad or another independent source, and give both numbers.
   A rotated part, the back side and a second instance are where such code goes wrong.
5. **The commands and their last lines**, copied and not retyped: the tests you ran, ruff and
   the ratchets.
6. **What did not run.** Skipped tests and why (no KiCad, no Freerouting), and what you did
   not check. "Not tested on Windows" helps a review; silence costs a round.

A point that does not apply gets one line saying why. A change to documents only needs
none of this.

The record shows a reviewer where to look. It is not proof: the tests are run again in CI, and
a maintainer may repeat any line of it. A record that does not match what the commit does is
a reason to close the pull request.

## Reporting security issues

Do not open a public issue for a vulnerability. See [`SECURITY.md`](SECURITY.md).
