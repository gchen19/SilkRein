# Agent claims: who is working on which issue

Several agents (and people) work on this repository at once, often under the
same GitHub account. `.github/claim.py` makes "who holds issue N" a fact every
one of them can read, so two agents never pick up the same issue.

This repository is public, so the script runs in **public mode**: nothing it
writes to GitHub names your machine, your user name or your directories.

## The commands

```bash
python .github/claim.py whoami              # your identity; check this first
python .github/claim.py claim 123           # take issue 123; exit 3 if held
python .github/claim.py claim 123 --ttl 720 # a long job (TTL in minutes)
python .github/claim.py heartbeat 123       # optional, see "Liveness"
python .github/claim.py release 123         # PR opened, or you are done
python .github/claim.py status              # who holds what
python .github/claim.py reap --dry-run      # what the reaper would release
```

`claim` creates the work branch `<type>/<issue>-<slug>` off `main` (type from
the issue's labels, or `--type`) and prints the `git switch` to run.

## Identity: your session, never your machine

A claim belongs to an **agent session**. The name is resolved in this order:

1. `--agent NAME`;
2. `$SILKROUTE_AGENT_ID` (or `$SILKROUTE_AGENT`);
3. a session id inherited from the environment: `$SILKROUTE_SESSION_ID`, or
   `$CLAUDE_CODE_SESSION_ID` under Claude Code. It is hashed into a short
   `agent-xxxxxxxx`, and the raw id is never sent.

In public mode there is no fourth step: with none of these, `claim` and
`heartbeat` refuse (exit 2) and tell you to set `SILKROUTE_AGENT_ID`. They also
refuse a name you picked that contains your hostname or user name.

## What a claim record contains

A claim is two records, both public:

- a **lock ref**, `refs/silkroute-claims/<issue>`, pointing at a small JSON
  blob. Creating a ref that already exists fails, so this is the one genuine
  test-and-set GitHub offers: of two agents racing for an issue, exactly one
  wins. The namespace is hidden from `git ls-remote --heads`, the branch list
  and a default fetch, but `git ls-remote` without `--heads` lists it, so
  anyone can read it.
- a **claim comment** on the issue, whose last-edited time is the heartbeat.

Anyone can comment on a public issue, so a claim comment counts only when its
author has write access (the API's `author_association`); any other is ignored.
Likewise a fork's PR whose branch has the same name is not the claim's PR.

Both carry: the issue, the branch, the agent name, how the name was resolved
(`explicit`, `env:SILKROUTE_AGENT_ID`, `session:claude_code_session_id`, …), a
**box id**, the TTL and timestamps.

The **box id** (`box-<8 hex>`) replaces the hostname. It is random, made once
per clone and kept in `.git/silkroute-claims/box-id`; it cannot be turned back
into a machine name. It exists for the reaper (below), which needs to know
whether a claim was made in the clone it is running in.

Never sent: the hostname, the user name, the working directory or any path.
The local files under `.git/silkroute-claims/` (one breadcrumb per claim, and a
`sessions/` table) do record the worktree path, because they stay on your
machine.

## Liveness

Every run of `claim.py`, whatever the subcommand, refreshes every claim your
session holds. A claim that goes un-refreshed for its TTL (default 240 min)
expires. A job that runs long without calling the script should claim with a
`--ttl` that covers it.

## The reaper

`claim` first releases expired claims, but it deletes a branch only when it can
prove nothing is lost:

- a branch with an open PR is never touched;
- a branch with commits is kept, and the issue gets the `stale-claim` label;
- a branch that a worktree in this clone is holding uncommitted or unpushed
  work on is left alone entirely;
- an empty branch whose claim came from a different box id is kept too, because
  this clone cannot see that box's worktrees.

Take over a kept branch deliberately with `claim <n> --adopt`. Adoption takes
the same lock ref, so of two agents adopting at once one gets 0 and the other
3. `--force` on `--adopt` breaks the lock; talk to the other agent first.

`reap --issue <n> --break-lock` removes a lock ref with no claim comment (a
claim that died between the two writes) without waiting for its TTL.

## Exit codes

| code | meaning |
|---|---|
| 0 | done |
| 2 | could not run: a `gh` failure, or public mode without a session identity |
| 3 | somebody else holds the issue; pick another |
| 4 | you **lost** a claim you held, and a worktree here may hold work on it: push it now |

An authentication failure (for example, another session ran `gh auth switch`)
is reported as an error, never as a missing record, so it never produces a
false exit 4.

## How public mode is selected

`.github/claim_public.json` with `{"public": true}` turns it on. The variable
`SILKROUTE_CLAIM_PUBLIC=1` also turns it on, but no variable can turn it off
while that file is present, and a file that cannot be parsed counts as public.
The lock ref, the reaper, `--adopt` and the exit codes work the same way in
both modes. The tests are `kicad_mcp/tests/test_public_claim_mode.py`; they run
the whole protocol against a fake GitHub and fail if a hostname, user name or
path appears in anything sent.
