"""SR-1405 — a code comment that cites a design doc must cite one that exists.

The repo leans hard on `design/*.md` notes as the evidence behind a threshold,
a lever default or a byte-identity claim. A citation to a file that is not
there is worse than no citation at all: it reads as though the evidence exists
and can be consulted, so the next reader trusts a number they cannot check —
or, as happened here, re-measures it from scratch.

## What this found when it was written

20 broken citations. Seventeen pointed at notes that had been moved into
`design/_archive/` by the 2026-08 archive sweep without their citations being
updated; three name a document that is nowhere in the repo.

⚠ And SR-1405 itself was filed on a FALSE premise — it reported
`design/rank_wrapping_2026-06-29.md` as missing. That file is present, added by
`8aeb5d9e` and on `main` since the 2026-07-03 merge, and it does carry the
corpus byte-identity evidence `test_rank_wrap.py` cites. The error came from a
sibling note describing that commit as "committed NOT pushed" — true when
written, stale afterwards. Both notes are corrected in the same change. That is
the second reason this gate exists: it answers "is this citation live?"
mechanically, instead of by a reading that can be six weeks out of date.

## Resolution rule

A citation resolves if the path exists from the repo root, OR — for a citation
written inside `kicad_mcp/` — from `kicad_mcp/`. Both spellings are in use and
both are legitimate: `design/` is a real directory at the repo root AND inside
`kicad_mcp/`.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
_PROJECT = _REPO / "kicad_mcp"

# A `design/…md` or `docs/…md` path mentioned in a comment or docstring.
_CITE = re.compile(r'(?:design|docs)/[A-Za-z0-9_./+-]+\.md')

# Not citations: an ellipsis inside prose, and the synthetic paths the
# ci_affected regression tests feed their selector.
_NOT_A_CITATION = {"design/.../README.md", "design/foo.md",
                   # SR-3639: a doc that exists only in the public overlay
                   # (`.github/public_release/overlay/docs/`), and a synthetic
                   # path the leak-gate cases feed the scanner.
                   "docs/agent_claims.md", "docs/notes.md",
                   # Files in the throwaway repo of test_ci_docs_only_306.py.
                   "docs/free.md", "docs/pinned.md", "docs/code.md",
                   "design/plan.md"}

# Documents that are genuinely gone — no file of that name anywhere in the
# tree. Their citation sites are annotated in place so a reader is not sent
# looking; this list is what stops the count growing. Delete an entry if the
# document is ever recovered.
_MISSING_DOCS = {
    "design/phase17_session10_e3_findings_2026-06-09.md",
    "design/sch_gd_scope_D_findings_2026-06-08.md",
    "design/sch_gd_step0_verdict_2026-05-30.md",
}


def _sources() -> list[Path]:
    """Every TRACKED `*.py` / `*.sh` in this checkout.

    ⚠ `git ls-files`, not `rglob` (SR-1413). An `rglob` walk of the repo root also
    descends into `.claude/worktrees/agent-*/` — this box carries 39 nested agent
    checkouts, each a stale copy of the tree with pre-SR-1405 citations — so the
    gate failed on a developer box while passing in CI, whose fresh
    `actions/checkout` has none of them. That is the wrong way round: green where
    it cannot help, red where it would. It also made the verdict depend on how
    many worktrees happened to be lying around, which is not a property of the
    commit.

    Tracked content is exactly the right population and needs no exclusion list
    to keep in sync with the next directory convention — the previous `/wt`,
    `/.venv` and `/references/` special cases all disappear with it (and `/wt`
    never matched `.claude/worktrees` or `.wt-assettag` anyway, which is how this
    got through).
    """
    out = subprocess.run(
        ["git", "ls-files", "-z", "--", "*.py", "*.sh"],
        cwd=_REPO, capture_output=True, text=True, check=False)
    if out.returncode != 0:
        return []
    return [_REPO / n for n in out.stdout.split("\0") if n]


def _citations() -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for p in _sources():
        try:
            text = p.read_text(errors="ignore")
        except OSError:
            continue
        rel = str(p.relative_to(_REPO))
        for cite in _CITE.findall(text):
            if cite in _NOT_A_CITATION:
                continue
            found.setdefault(cite, set()).add(rel)
    return found


def _resolves(cite: str, sources: set[str]) -> bool:
    if (_REPO / cite).exists():
        return True
    # Written inside kicad_mcp/, where `design/` is also a real directory. Code
    # moved into packages/ (SR-3084) keeps the citations it was written with.
    return (any(s.startswith(("kicad_mcp/", "packages/")) for s in sources)
            and (_PROJECT / cite).exists())


def test_every_cited_design_doc_exists():
    """The gate. A new citation must point at a document that is really there."""
    cites = _citations()
    broken = {c: sorted(v) for c, v in cites.items()
              if c not in _MISSING_DOCS and not _resolves(c, v)}
    assert not broken, (
        "citations to design docs that do not exist — move the citation to the "
        "document's real path (the 2026-08 sweep moved many into "
        "`design/_archive/`), or add it to _MISSING_DOCS and annotate the "
        "citation site so a reader is not sent looking:\n"
        + "\n".join(f"  {c}\n" + "".join(f"      <- {s}\n" for s in v)
                    for c, v in sorted(broken.items())))


def test_the_missing_doc_list_can_only_shrink():
    """If a declared-missing document reappears, delete its entry.

    Without this the list is write-only and would keep asserting a hole that
    has been filled — the same stale-declaration failure `ci_deselect --verify`
    exists to catch.
    """
    back = sorted(d for d in _MISSING_DOCS
                  if (_REPO / d).exists() or (_PROJECT / d).exists())
    assert not back, (
        f"these are declared missing but are now in the tree — delete them "
        f"from _MISSING_DOCS: {back}")


def test_the_scan_actually_finds_citations():
    """Non-vacuity. If the regex or the file walk broke, `broken` would be
    empty and the gate above would pass having examined nothing."""
    cites = _citations()
    assert len(cites) >= 100, f"only {len(cites)} citations found — scan broke"
    assert any(c.startswith("design/_archive/") for c in cites), (
        "no archive citation found; the SR-1405 retargeting has been reverted "
        "or the archive moved again")
