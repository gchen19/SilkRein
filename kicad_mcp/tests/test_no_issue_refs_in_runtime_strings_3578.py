"""No tracker reference inside a runtime string of product code (SR-3578).

A string literal that is not a docstring is program output: a warning, a
``reason``, a ``rationale``, a field of a returned record. An issue number in
one is private-tracker text the public build should not print, and the public
export rewrites it (``#N`` -> ``SR-N``) while leaving stored data (goldens,
JSON fixtures) as it was — so any test that compares that output with stored
data passes here and fails in the public tree (SR-3578, found on
``test_isolation_partition_2596``).

Scope is product code: every ``packages/*/src/**/*.py``. Docstrings, bare
string statements and comments may cite issues freely. A deliberate exception
goes in :data:`LEDGER` with its reason.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

from tests.util.product_tree import product_files

REPO = Path(__file__).resolve().parents[2]

#: ``#`` + three to five digits, not part of a word, a URL anchor or an HTML
#: entity. Six or eight digits is a colour (``#173524``); a three-digit colour
#: (``SR-333``) or one after ``fill:`` / ``color=`` is excluded below.
_REF = re.compile(r"(?<![\w&#/.])#([1-9]\d{2,4})(?![\w])")
_COLOUR = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")
_COLOUR_CTX = re.compile(r"(?i)(?:colou?r|fill|stroke|background)[\w-]*\s*[:=]\s*$")

#: ``(path under packages/, issue number) -> why the reference stays``.
LEDGER: dict[tuple[str, int], str] = {
    ("silkroute-schematic/src/silkroute/schematic/authoring/sch_gd/ic_symbol_synth.py", 1637):
        "the Description property of a synthesised symbol is written into the "
        ".kicad_sch; changing it moves schematic-writer output, which needs the "
        "gate train (SR-3578 leaves it for a sch_gd PR)",
    ("silkroute-route/src/silkroute/route/autorouter/routability_finalize.py", 562):
        "matches KiCadRoutingTools' own log line 'Plane finalize (#562)' — an "
        "upstream KRT reference the export keeps",
    ("silkroute-route/src/silkroute/route/autorouter/routability_summary.py", 562):
        "matches KiCadRoutingTools' own log line 'Plane finalize (#562)' — an "
        "upstream KRT reference the export keeps",
    ("silkroute-schematic/src/silkroute/schematic/authoring/sch_gd/registry_rescue.py", 2026):
        "GUARD_HANDOFF_TAG namespaces a sch_gd rescue-cache key; it is never "
        "printed, and renaming it is a schematic-lane change",
}


def _docstring_nodes(tree: ast.AST) -> set[int]:
    """``id()`` of every docstring and bare string statement."""
    out = set()
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        if not isinstance(body, list):
            continue
        for stmt in body:
            if isinstance(stmt, ast.Expr) and isinstance(stmt.value, (ast.Constant, ast.JoinedStr)):
                out.add(id(stmt.value))
                out.update(id(n) for n in ast.walk(stmt.value))
    return out


def runtime_refs(text: str) -> list[tuple[int, int, str]]:
    """``[(lineno, issue, literal), ...]`` for each reference in a live string."""
    tree = ast.parse(text)
    skip = _docstring_nodes(tree)
    hits = []
    for node in ast.walk(tree):
        if id(node) in skip or not isinstance(node, ast.Constant):
            continue
        if not isinstance(node.value, str):
            continue
        s = node.value
        if _COLOUR.match(s):
            continue
        for m in _REF.finditer(s):
            if _COLOUR_CTX.search(s[:m.start()]):
                continue
            hits.append((node.lineno, int(m.group(1)), s[max(0, m.start() - 40):m.end() + 20]))
    return hits


def _product_files() -> list[Path]:
    root = REPO / "packages"
    return sorted(p for p in product_files().values()
                  if p.is_relative_to(root) and "__pycache__" not in p.parts)


def test_scanner_sees_runtime_strings_and_skips_docstrings():
    # written with "@" for "#": the public export rewrites a literal "#N" here too
    src = '''
"""Module doc (@1234)."""
X = "plain (@1235)"
Y = ("implicit "
     "concat (@1236)")
def f(n):
    """Function doc @1237."""
    "bare statement @1238"
    return f"{n} formatted (@1239)", "@333", "@ff0000", 'fill:@555', "a@1240"
'''.replace("@", "#")
    assert sorted(i for _, i, _ in runtime_refs(src)) == [1235, 1236, 1239]


def test_product_runtime_strings_carry_no_issue_numbers():
    root = REPO / "packages"
    found, seen = [], set()
    for p in _product_files():
        rel = p.relative_to(root).as_posix()
        for line, issue, lit in runtime_refs(p.read_text(encoding="utf-8")):
            if (rel, issue) in LEDGER:
                seen.add((rel, issue))
                continue
            found.append(f"packages/{rel}:{line}: #{issue} in {lit!r}")
    assert not found, (
        f"{len(found)} issue reference(s) inside runtime strings of product code. "
        "Say what the code means without the number (cite the issue in a comment "
        "or docstring instead), or ledger a deliberate one in LEDGER:\n  "
        + "\n  ".join(found))


def test_ledger_entries_are_live():
    """A ledger entry whose reference is gone is stale. In the public tree the
    export has rewritten ``#N`` to ``SR-N`` in the file, so that form counts."""
    root = REPO / "packages"
    stale = []
    for (rel, issue) in LEDGER:
        p = root / rel
        text = p.read_text(encoding="utf-8") if p.exists() else ""
        if f"#{issue}" not in text and f"SR-{issue}" not in text:
            stale.append(f"{rel} #{issue}")
    assert not stale, f"stale LEDGER entries: {stale}"
