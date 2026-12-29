#!/usr/bin/env python3
"""Which tests a pull request's shards run: some test files, or all of them (#306).

    ci_pr_scope.py BASE HEAD      # prints ``FULL`` or ``tests/…`` paths

A full run is ~11.5 runner-hours and the account has 20 concurrent jobs, so
ci.yml runs the tests a PR affects and leaves the full suite to ``main``, where
a run is never cancelled by the next merge. ``ci_affected.py`` does the mapping;
this adds what it cannot see, measured by replaying it on the PR runs whose
shards had failed (the table is on #306):

* **A schematic-emitter change is ``FULL``** (``EMITTER``). Any test that builds
  a schematic depends on the emitter without importing the module that changed:
  ``sch_gd/trunk_destrike.py`` broke ``test_schematic_edit_1537`` that way.
  The tests that build a schematic are 46 of the suite's 47.5 test-hours, so
  there is nothing to select.
* **A change to the rules engine runs every test of it** (``RULES_ENGINE``,
  #1007). Its tests import the package, not the module that changed: for half of
  the engine's modules the mapping found 2 of its 44 test files or fewer, and #881
  and #934 merged that way. Not ``FULL``: the engine draws small sheets only, and
  its tests take minutes where the suite takes hours.
* **Tests that read the whole tree always run** (``TREE_NEEDLES``): ratchets and
  source scans, which any file can break.
* **A product change runs the tool replay** (``REPLAY``) and the planted-fault table
  (``PLANTED``). They call the tools through the server, so no import leads from a
  check to the test that would see it change (#903, #857).
* **Data files** select the test files that name them (``_data_files``).
* **The test setup itself is ``FULL``** (``SETUP``): dependencies, submodules,
  and the scripts and actions that run the shards.

``CI_AFFECTED_NO_DEFER`` is left unset: a file in ``ci_expensive.py``'s ledger
that is only an import away waits for the run on ``main``.

The reason for each decision goes to stderr, so the plan job's log explains it.
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import ci_affected  # noqa: E402
import product_tree  # noqa: E402

FULL = "FULL"
TESTS = ci_affected.TESTS                     # kicad_mcp/tests/
TESTS_DIR = ci_affected.TESTS_DIR

SETUP = re.compile(
    r"uv\.lock$|(kicad_mcp/|packages/[^/]+/)?pyproject\.toml$|(.*/)?conftest\.py$|\.gitmodules$|references/"
    r"|\.github/(actions/|workflows/ci\.yml$|ci_|product_tree\.py$|provision_)")

# A product root, whatever the file type (``product_tree`` knows only ``.py``).
PRODUCT = re.compile(r"kicad_mcp/kicad_mcp/|packages/[^/]+/src/")

# Below a product root: the emitter and scorer, and the build that drives them.
EMITTER = re.compile(r"(.*/)?authoring/(sch_gd/|sch/|project_builder)")

# Below a product root: the rules engine, what it knows about parts, and the build
# stage that ships or refuses its sheets. ``sch/rule_bridge.py`` is ``EMITTER``.
RULES_ENGINE = re.compile(
    r"(.*/)?authoring/(rule_layout/|part_identity/"
    r"|(rule_sheet_stage|sheet_layout|open_supplies|circuit_erc)\.py$)")

# A test file with one of these tests that engine: it names a package or module of
# it, or a spec check that reads ``part_identity``, or it asserts that the engine
# drew the sheet. An argument ``sheet_layout=`` does not count: most tests that
# pass it have the search engine draw.
RULES_NEEDLE = re.compile(
    r"\b(rule_layout|part_identity|rule_sheet_stage|rule_bridge|spec_check_(pinout|values))\b"
    r"""|\b(drawn_by|engine)\b[^\n]*==[^\n]*["']rule["']""")

# A test file with one of these reads the source tree, not a module of it.
TREE_NEEDLES = ("ls-files", "product_tree", "_ratchet.py")
TREE_GLOB = re.compile(r"""glob\(\s*["'][^"']*\*\.py["']""")

# Replays recorded MCP tool calls on real boards: any product module can change one.
REPLAY = "tests/test_tool_replay_903.py"
# Asks the checks for known faults, on the same boards and through the same boundary.
PLANTED = "tests/test_planted_faults_857.py"
REPLAY_GOLDENS = TESTS + "goldens/tool_replay/"
REPLAY_BOARDS = "evals/fixtures/planted_defects/"

# Directory names too common to say which tests read a file inside them.
COMMON_DIRS = {"data", "datasets", "docs", "design", "evals", "examples",
               "experiments", "fixtures", "renders", "scripts", "tests"}


def _handled_by_selector(path: str) -> bool:
    """Files ``ci_affected`` has a rule of its own for."""
    if path.startswith((ci_affected.FIXTURES, ci_affected.GOLDENS, REPLAY_GOLDENS)):
        return True
    if ci_affected._legacy_path(path).startswith(ci_affected.RECIPES):
        return True
    return path.endswith(".py") and (
        path.startswith((TESTS, *ci_affected.SCRIPT_ROOTS))
        or product_tree.is_product_path(path))


def full_reason(files: list[str]) -> str | None:
    """Why this diff needs the whole suite, or None."""
    for f in files:
        if SETUP.match(f):
            return f"{f} is part of the test setup"
        if not PRODUCT.match(f):
            continue
        if f.endswith(".py"):
            if EMITTER.match(f):
                return f"{f} is in the schematic emitter"
        elif not f.endswith(".md") and not _handled_by_selector(f):
            return f"{f} is product data"
    return None


def _reader(path: str) -> re.Pattern[str]:
    """Matches the source of a test that reads ``path``: its name, stem or
    directory as a whole component of a string literal, or an import of it.
    A mention in prose does not count: half the suite's comments cite
    ``LIMITATIONS.md``, and none of those tests open it."""
    p = Path(path)
    names = [p.name, p.stem]
    if p.parent.name and p.parent.name not in COMMON_DIRS:
        names.append(p.parent.name)
    rx = r"""["'/](?:""" + "|".join(map(re.escape, names)) + r""")["'/]"""
    if p.suffix == ".py":
        rx += rf"|\b(?:import|from)\s+(?:\w+\.)*{re.escape(p.stem)}\b"
    return re.compile(rx)


def _data_files(files: list[str], texts: dict[str, str]) -> set[str] | None:
    """Test files that name a changed file ``ci_affected`` has no rule for.

    ``texts`` maps every ``.py`` under ``tests/`` to its source. None means the
    whole suite: a helper names the file, or nothing names a file under
    ``tests/``, so who reads it is unknown.
    """
    out: set[str] = set()
    for f in files:
        if _handled_by_selector(f):
            continue
        rx = _reader(f)
        hits = {t for t, text in texts.items() if rx.search(text)}
        helpers = {t for t in hits if not _is_test_file(t)}
        if f.startswith(TESTS) and (helpers or not hits):
            why = f"named by the helper {min(helpers)}" if helpers else "named by no test"
            print(f"scope: FULL, {f} is test data {why}", file=sys.stderr)
            return None
        out |= hits - helpers
    return out


def _is_test_file(rel: str) -> bool:
    return rel.count("/") == 1 and rel.startswith("tests/test_")


def reads_the_tree(text: str) -> bool:
    return any(n in text for n in TREE_NEEDLES) or TREE_GLOB.search(text) is not None


def replay(files: list[str]) -> set[str]:
    """The replay and the planted faults, when the product, a recording or a board they
    run on changed."""
    ours = any(PRODUCT.match(f) or f.startswith((REPLAY_GOLDENS, REPLAY_BOARDS)) for f in files)
    return {REPLAY, PLANTED} if ours else set()


def rules_tests(files: list[str], texts: dict[str, str]) -> set[str]:
    """Every test of the rules engine, when any file of the engine changed. Not
    subject to the cost deferral: these are its own tests."""
    if not any(PRODUCT.match(f) and RULES_ENGINE.match(f) for f in files):
        return set()
    return {t for t, text in texts.items() if _is_test_file(t) and RULES_NEEDLE.search(text)}


def affected(base: str, head: str) -> str:
    """``ci_affected.py``'s answer, from a process of its own."""
    r = subprocess.run([sys.executable, str(HERE / "ci_affected.py"), base, head],
                       capture_output=True, text=True, check=False)
    sys.stderr.write(r.stderr)
    if r.returncode:
        raise SystemExit(f"ci_pr_scope: ci_affected.py failed (rc={r.returncode})")
    return r.stdout.strip()


def test_sources() -> dict[str, str]:
    root = TESTS_DIR.parent
    return {p.relative_to(root).as_posix(): p.read_text(encoding="utf-8", errors="ignore")
            for p in sorted(TESTS_DIR.rglob("*.py"))}


def scope(base: str, head: str) -> list[str] | None:
    """The test files to run, or None for all of them."""
    from ci_expensive import expensive_files
    files = ci_affected.changed_files(base, head)
    reason = full_reason(files)
    if reason:
        print(f"scope: FULL, {reason}", file=sys.stderr)
        return None
    selected = affected(base, head)
    if selected == FULL:
        print("scope: FULL, ci_affected.py", file=sys.stderr)
        return None
    texts = test_sources()
    data = _data_files(files, texts)
    if data is None:
        return None
    costly = expensive_files()
    tree = {t for t, text in texts.items()
            if _is_test_file(t) and t not in costly and reads_the_tree(text)}
    rules = rules_tests(files, texts)
    chosen = set(selected.split()) | data | tree | rules | replay(files)
    print(f"scope: {len(chosen)} of {sum(map(_is_test_file, texts))} test files "
          f"({len(selected.split())} by ci_affected.py, {len(data)} by data file, "
          f"{len(rules)} of the rules engine, {len(tree)} that read the tree)", file=sys.stderr)
    return sorted(chosen)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    chosen = scope(*sys.argv[1:])
    print(FULL if chosen is None else " ".join(chosen))
