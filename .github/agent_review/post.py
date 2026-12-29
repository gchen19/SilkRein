#!/usr/bin/env python3
"""Post the agent review's verdict to its PR, then fail the check on ``block``.

    python3 -I .github/agent_review/post.py review.json            # in the workflow
    python3 -I .github/agent_review/post.py --dry-run review.json  # print the comment

Run by .github/workflows/agent-review.yml on the result JSON of ``claude -p``. The
agent has no GitHub token and no way to write; this script, from the base commit,
turns its verdict into the comment. So a PR that talks the agent round can change
what the comment says and nothing else.

One comment per PR, found by a hidden marker and edited in place, so a PR with
twenty pushes has one review comment and not twenty.

Env:  PR, REPO, HEAD_SHA, GH_TOKEN (none of them needed for ``--dry-run``)
Exit: 0 on ``pass``, 1 on ``block`` and on no verdict at all. A check that goes
      green because the agent crashed is the failure this project looks for in
      everybody else's code.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

MARKER = "<!-- silkrein-agent-review -->"
BOT = "github-actions[bot]"
#: GitHub refuses a comment over 65,536 characters.
MAX_BODY = 60_000
FOOTER = ("<sub>Automated and advisory: it neither approves nor blocks the merge. "
          "A maintainer decides.</sub>")


class NoVerdictError(Exception):
    """The agent did not finish with a usable verdict; the message says why."""


def clean(text: object) -> str:
    """The agent's text, which the PR's author can shape, made safe to post."""
    # A zero-width space stops an @name from notifying anybody.
    out = str(text).replace("@", "@\u200b").strip()
    return re.sub(r"sk-ant-[\w-]+", "[redacted]", out)


def command_text(text: object) -> str:
    """Escaped for a ``::error::`` line, where a newline could start another command."""
    return str(text).replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def read_review(raw: str) -> dict:
    """The verdict in the CLI's result JSON, or :class:`NoVerdictError`."""
    try:
        result = json.loads(raw)
    except ValueError:
        result = None
    if not isinstance(result, dict):
        msg = "the CLI printed no result; see the Review step's log"
        raise NoVerdictError(msg)
    review = result.get("structured_output")
    if result.get("is_error") or not isinstance(review, dict):
        reason = result.get("result") or result.get("errors") or "no structured output"
        msg = f"{result.get('subtype')}: {reason}"
        raise NoVerdictError(msg)
    findings = review.get("findings")
    if review.get("verdict") not in {"pass", "block"} or not isinstance(findings, list):
        msg = "the verdict does not match schema.json"
        raise NoVerdictError(msg)
    # A blocking finding under "pass" is a contradiction; it does not go green.
    if any(f.get("severity") == "blocking" for f in findings):
        review["verdict"] = "block"
    return review


def render(review: dict, sha: str) -> str:
    title = "blocking issues" if review["verdict"] == "block" else "pass"
    lines = [MARKER, f"**Agent review: {title}** · `{sha[:7]}`", "", clean(review["summary"])]
    for severity, heading in (("blocking", "Blocking"), ("suggestion", "Suggestions")):
        group = [f for f in review["findings"] if f.get("severity") == severity]
        if group:
            lines += ["", f"### {heading}", ""]
        for f in group:
            line = f":{f['line']}" if f.get("line") else ""
            where = clean(f["file"]).replace("`", "") + line
            detail = clean(f["detail"]).replace("\n", "\n  ")
            lines += [f"- `{where}` — **{clean(f['title'])}**  ", f"  {detail}"]
    body = "\n".join(lines)
    if len(body) > MAX_BODY:
        body = body[:MAX_BODY] + "\n\n(cut: too long for one comment)"
    return f"{body}\n\n{FOOTER}"


def gh(*args: str, payload: str | None = None) -> str:
    return subprocess.run(["gh", "api", *args], input=payload, stdout=subprocess.PIPE,
                          text=True, check=True).stdout


def post(repo: str, pr: str, body: str) -> None:
    pages = json.loads(gh("--paginate", "--slurp", f"repos/{repo}/issues/{pr}/comments"))
    mine = [c["id"] for page in pages for c in page
            if c["user"]["login"] == BOT and c["body"].startswith(MARKER)]
    where = (("PATCH", f"repos/{repo}/issues/comments/{mine[-1]}") if mine
             else ("POST", f"repos/{repo}/issues/{pr}/comments"))
    gh("-X", *where, "--input", "-", "--silent", payload=json.dumps({"body": body}))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("result", type=Path, help="the JSON that `claude -p` printed")
    ap.add_argument("--dry-run", action="store_true", help="print the comment, post nothing")
    args = ap.parse_args(argv)
    try:
        review = read_review(args.result.read_text(encoding="utf-8"))
    except NoVerdictError as e:
        print(f"::error::The agent returned no verdict. {command_text(clean(e))}")
        return 1
    body = render(review, os.environ.get("HEAD_SHA", "local"))
    if args.dry_run:
        print(body)
    else:
        post(os.environ["REPO"], os.environ["PR"], body)
    if review["verdict"] == "block":
        n = sum(f.get("severity") == "blocking" for f in review["findings"])
        print(f"::error::The agent review blocks this change (blocking findings: {n}). "
              "See its comment on the PR.")
        return 1
    print("::notice::The agent review passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
