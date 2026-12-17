#!/usr/bin/env python3
"""Say whether a diff changes only documentation that no code reads (#306).

    ci_docs_only.py BASE HEAD      # prints ``true`` or ``false``

ci.yml's ``plan`` job skips the pytest shards on ``true``. A full run costs
about 11.5 runner-hours of a 20-job account cap, and a design note cannot
change its outcome. ``true`` needs every changed file to

* be a ``.md`` at the repo root or under ``DOC_DIRS``, and
* have a file name that no tracked ``.py`` file mentions. Some tests assert on
  a document (``README.md``, ``antenna_workflow.md``), so those still run.

Anything else, an empty diff included, is ``false``. A git failure exits
non-zero: a diff that could not be read is not a docs-only diff.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOC_DIRS = ("design/", "docs/", "kicad_mcp/docs/")


def _git(*args: str, ok: tuple[int, ...] = (0,)) -> str:
    out = subprocess.run(["git", *args], capture_output=True, text=True,
                         cwd=ROOT, check=False)
    if out.returncode not in ok:
        raise SystemExit(f"ci_docs_only: git {args[0]} failed "
                         f"(rc={out.returncode}): {out.stderr.strip()[:400]}")
    return out.stdout


def changed_files(base: str, head: str) -> list[str]:
    # --no-renames: a file moved out of the code tree must show its old path.
    out = _git("diff", "--no-renames", "--name-only", "-z", base, head)
    return [f for f in out.split("\0") if f]


def is_doc(path: str) -> bool:
    return path.endswith(".md") and ("/" not in path or path.startswith(DOC_DIRS))


def mentioned_in_code(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    # git grep exits 1 when nothing matches.
    return bool(_git("grep", "-lF", "-e", name, "--", "*.py", ok=(0, 1)).strip())


def docs_only(files: list[str]) -> bool:
    return bool(files) and all(is_doc(f) and not mentioned_in_code(f) for f in files)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    print("true" if docs_only(changed_files(*sys.argv[1:])) else "false")
