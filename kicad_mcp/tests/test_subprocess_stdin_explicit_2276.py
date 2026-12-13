"""SR-2276 — every product child-process spawn states its stdin explicitly.

On Windows under pytest's fd capture (and under a CI runner or a service) the
FIRST child spawned with an inherited stdin succeeds and every later one dies at
spawn with ``OSError [WinError 6] The handle is invalid`` — whatever the
executable (kicad-cli, python, java, ...). ``stdin=subprocess.DEVNULL`` sidesteps
it. ``test_kicad_cli_stdin_devnull_2258.py`` pins that for kicad-cli; this sweep
covers every other spawn in the package (Freerouting's java, KRT's python,
ngspice, pdftoppm, git, ...).

The sweep is AST-based, so it sees every spelling: ``subprocess.run``, an
``import subprocess as sp`` alias, ``from subprocess import Popen``. A call passes
when it names ``stdin=`` (any value) or ``input=`` (which implies a pipe), or
forwards ``**kwargs`` (the caller is then responsible). A child that genuinely
must inherit stdin goes in ``_ALLOW`` with its reason."""
from __future__ import annotations

import ast
import subprocess
import sys

import pytest

from tests.util.product_tree import product_files

_SPAWNS = {"run", "Popen", "check_output", "check_call", "call"}

# "relative/path.py:function_name" -> why this child must inherit stdin.
_ALLOW: dict[str, str] = {}


def _spawn_calls(tree: ast.AST):
    modules, direct = set(), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules |= {a.asname or a.name for a in node.names if a.name == "subprocess"}
        elif isinstance(node, ast.ImportFrom) and node.module == "subprocess":
            direct |= {a.asname or a.name for a in node.names if a.name in _SPAWNS}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        if (isinstance(f, ast.Attribute) and f.attr in _SPAWNS
                and isinstance(f.value, ast.Name) and f.value.id in modules) \
                or (isinstance(f, ast.Name) and f.id in direct):
            yield node


def _enclosing_functions(tree: ast.AST) -> dict[int, str]:
    owner: dict[int, str] = {}
    for fn in ast.walk(tree):
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for sub in ast.walk(fn):
                # ast.walk is breadth-first, so the innermost def is written last
                owner[id(sub)] = fn.name
    return owner


def _sweep():
    offenders, found = [], 0
    for rel, py in product_files().items():         # moved code too (SR-3087)
        tree = ast.parse(py.read_text(encoding="utf-8"), filename=str(py))
        owner = _enclosing_functions(tree)
        for call in _spawn_calls(tree):
            found += 1
            kws = {k.arg for k in call.keywords}
            if kws & {"stdin", "input", None}:
                continue
            key = f"{rel}:{owner.get(id(call), '<module>')}"
            if key not in _ALLOW:
                offenders.append(f"{key} (line {call.lineno})")
    return found, offenders


def test_every_product_spawn_states_its_stdin():
    found, offenders = _sweep()
    assert found >= 30, found    # the sweep still sees the call sites it guards
    assert not offenders, (
        "spawn inherits stdin — pass stdin=subprocess.DEVNULL (WinError 6 under "
        f"capture on Windows, SR-2276), or add it to _ALLOW with a reason: {offenders}")


def test_the_sweep_catches_every_spelling():
    src = (
        "import subprocess\nimport subprocess as sp\nfrom subprocess import Popen as P\n"
        "def a(): subprocess.run(['x'], capture_output=True)\n"
        "def b(): sp.check_output(['x'])\n"
        "def c(): P(['x'])\n"
        "def ok(): subprocess.run(['x'], stdin=subprocess.DEVNULL)\n"
        "def ok2(): subprocess.run(['x'], input='y')\n"
        "def ok3(**kw): subprocess.run(['x'], **kw)\n")
    calls = list(_spawn_calls(ast.parse(src)))
    assert len(calls) == 6
    bare = [c for c in calls if not {k.arg for k in c.keywords} & {"stdin", "input", None}]
    assert len(bare) == 3


def test_allowlist_entries_still_exist():
    # a stale allow entry would silently cover a future spawn in that function
    for key in _ALLOW:
        rel, fn = key.split(":")
        tree = ast.parse(product_files()[rel].read_text(encoding="utf-8"))
        assert any(isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == fn
                   for n in ast.walk(tree)), key


@pytest.mark.skipif(sys.platform != "win32", reason="WinError 6 only reproduces on Windows")
def test_product_spawns_survive_an_invalidated_stdin_on_windows():
    # Under pytest's fd capture the first inherited-stdin spawn succeeds and later
    # ones fail (SR-2276). Spend that first spawn here, then call real product spawns
    # repeatedly: each must still start.
    subprocess.run([sys.executable, "-c", "pass"], capture_output=True, check=False)
    from kicad_mcp.server_provenance import _git
    for _ in range(3):
        assert _git("rev-parse", "HEAD"), "git spawn failed"
    from kicad_mcp.autorouter.freerouting import _find_java, _java_major
    java = _find_java()
    if java:
        for _ in range(2):
            assert _java_major(java), f"java -version spawn failed ({java})"
