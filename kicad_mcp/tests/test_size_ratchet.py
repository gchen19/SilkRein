"""``.github/size_ratchet.py`` (SR-1665) — oversized code may not grow.

While SR-604 sat open ``glue.py`` went 4,659 -> 5,937 lines and ``board_placer``
4,711 -> 5,627: the decomposition lost to a dozen lines per PR. ``PLR0915``
counts offending functions, so a 4,000-line function reaching 4,200 is still
"1". These cases pin the policy (``compare``), the measurement
(``measure_source``), and the whole thing end to end in a throwaway git repo.
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[2] / ".github" / "size_ratchet.py"


@pytest.fixture()
def sr():
    if not _SCRIPT.exists():
        pytest.skip(f"{_SCRIPT} not present")
    spec = importlib.util.spec_from_file_location("_size_ratchet_under_test", _SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)          # fresh module per test: main() rebinds REPO_ROOT
    return mod


def _cmp(sr, base, head, *, tol=0):
    return sr.compare(base, head, threshold=100, tolerance=tol, kind="function")


# --- policy -------------------------------------------------------------------------

def test_growth_of_an_oversized_entry_fails_and_names_it(sr):
    fails, _ = _cmp(sr, {"m.py::f": 150}, {"m.py::f": 151})
    assert len(fails) == 1 and "m.py::f" in fails[0] and "150 -> 151" in fails[0]


def test_tolerance_is_inclusive(sr):
    assert _cmp(sr, {"m.py": 150}, {"m.py": 170}, tol=20)[0] == []
    assert len(_cmp(sr, {"m.py": 150}, {"m.py": 171}, tol=20)[0]) == 1


def test_unchanged_and_shrinking_pass_and_shrink_is_reported(sr):
    assert _cmp(sr, {"m.py::f": 150}, {"m.py::f": 150}) == ([], [])
    fails, notes = _cmp(sr, {"m.py::f": 150}, {"m.py::f": 120})
    assert fails == [] and any("shrank" in n and "(-30)" in n for n in notes)


def test_small_code_may_grow_freely_below_the_threshold(sr):
    assert _cmp(sr, {"m.py::f": 10}, {"m.py::f": 99}) == ([], [])


def test_growing_across_the_threshold_is_growth_not_a_new_entry(sr):
    """90 -> 110 must not be laundered through the 'totals did not rise' rule."""
    fails, _ = _cmp(sr, {"m.py::f": 90, "m.py::g": 500}, {"m.py::f": 110, "m.py::g": 100})
    assert len(fails) == 1 and "crossed" in fails[0] and "m.py::f" in fails[0]


def test_a_split_may_create_a_new_oversized_entry_while_the_total_falls(sr):
    # glue.py 5,937 -> façade + a still-large glue_run.py: progress, must pass.
    fails, notes = _cmp(sr, {"glue.py": 5937}, {"glue.py": 60, "glue_run.py": 4300})
    assert fails == []
    assert any("accepted" in n and "glue_run.py" in n for n in notes)
    assert any("no longer oversized" in n and "glue.py" in n for n in notes)


def test_a_pure_move_keeps_the_total_equal_and_passes(sr):
    # pdn.py::analyze_pdn (496) -> pdn_analyze.py::analyze_pdn (496), the SR-1666 case.
    base = {"pdn.py::analyze_pdn": 496}
    assert _cmp(sr, base, {"pdn_analyze.py::analyze_pdn": 496})[0] == []
    # …but a move that GROWS it does not hide behind the rename.
    assert len(_cmp(sr, base, {"pdn_analyze.py::analyze_pdn": 497})[0]) == 1


def test_a_brand_new_oversized_entry_fails(sr):
    fails, _ = _cmp(sr, {}, {"new.py::big": 400})
    assert len(fails) == 1 and "new oversized" in fails[0] and "new.py::big (400)" in fails[0]


def test_deleting_an_oversized_entry_is_reported_not_failed(sr):
    fails, notes = _cmp(sr, {"old.py::f": 300}, {})
    assert fails == [] and any("gone" in n for n in notes)


def test_exempt_entries_are_invisible_in_both_directions(sr, monkeypatch):
    monkeypatch.setattr(sr, "EXEMPT", {"tbl.py": "generated lookup table"})
    assert _cmp(sr, {"tbl.py": 200}, {"tbl.py": 900}) == ([], [])
    # …and an exempt file shrinking must not fund somebody else's new offender.
    fails, _ = _cmp(sr, {"tbl.py": 900}, {"tbl.py": 100, "new.py": 400})
    assert len(fails) == 1 and "new.py" in fails[0]


# --- measurement --------------------------------------------------------------------

def test_function_size_is_the_def_span_without_its_decorators(sr):
    src = "import functools\n\n@functools.cache\n@staticmethod\ndef f():\n    a = 1\n    return a\n"
    modules, functions = sr.measure_source("m.py", src)
    assert modules == {"m.py": 7}
    assert functions == {"m.py::f": 3}


def test_methods_and_closures_are_measured_under_their_qualname(sr):
    src = ("class C:\n"
           "    def m(self):\n"
           "        def inner():\n"
           "            return 1\n"
           "        return inner\n"
           "async def a():\n"
           "    pass\n")
    _, functions = sr.measure_source("m.py", src)
    assert functions == {"m.py::C.m": 4, "m.py::C.m.inner": 2, "m.py::a": 2}


def test_functions_nested_in_control_flow_are_still_found(sr):
    src = ("if True:\n    def f():\n        pass\n"
           "try:\n    def g():\n        pass\nexcept E:\n    pass\n")
    assert set(sr.measure_source("m.py", src)[1]) == {"m.py::f", "m.py::g"}


def test_line_count_with_and_without_a_trailing_newline(sr):
    assert sr.measure_source("m.py", "a = 1\nb = 2\n")[0] == {"m.py": 2}
    assert sr.measure_source("m.py", "a = 1\nb = 2")[0] == {"m.py": 2}
    assert sr.measure_source("m.py", "")[0] == {"m.py": 0}


def test_a_syntax_error_still_counts_the_module(sr):
    modules, functions = sr.measure_source("m.py", "def (:\n" * 5)
    assert modules == {"m.py": 5} and functions == {}


def test_only_product_python_is_in_scope(sr):
    assert sr._is_product("kicad_mcp/kicad_mcp/analysis/pdn.py")
    assert not sr._is_product("kicad_mcp/tests/test_pdn.py")
    assert not sr._is_product("kicad_mcp/kicad_mcp/authoring/tests/test_x.py")
    assert not sr._is_product("kicad_mcp/kicad_mcp/data/table.json")
    assert not sr._is_product(".github/size_ratchet.py")


# --- end to end, in a throwaway repo ---------------------------------------------------

def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
                   cwd=cwd, check=True, capture_output=True)


def _func(name: str, lines: int) -> str:
    return f"def {name}():\n" + "".join(f"    v{i} = {i}\n" for i in range(lines - 1))


@pytest.fixture()
def repo(tmp_path, sr, monkeypatch):
    monkeypatch.setattr(sr, "MODULE_MIN_LINES", 60)
    monkeypatch.setattr(sr, "FUNCTION_MIN_LINES", 30)
    monkeypatch.setattr(sr, "MODULE_TOLERANCE", 5)
    pkg = tmp_path / "kicad_mcp" / "kicad_mcp"
    pkg.mkdir(parents=True)
    (pkg / "big.py").write_text(_func("huge", 40) + _func("small", 5) + "x = 0\n" * 20)
    (pkg / "tiny.py").write_text(_func("t", 5))
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "base")
    _git(tmp_path, "checkout", "-q", "-b", "work")
    return tmp_path, pkg


def _run(sr, root: Path, capsys) -> tuple[int, str]:
    rc = sr.main(["--repo-root", str(root), "--vs-base", "main"])
    return rc, capsys.readouterr().out


def test_e2e_untouched_branch_passes(sr, repo, capsys):
    rc, out = _run(sr, repo[0], capsys)
    assert rc == 0 and "0 changed product file(s)" in out


def test_e2e_an_uncommitted_line_in_an_oversized_function_fails(sr, repo, capsys):
    root, pkg = repo
    (pkg / "big.py").write_text(_func("huge", 41) + _func("small", 5) + "x = 0\n" * 20)
    rc, out = _run(sr, root, capsys)                 # working tree, nothing committed
    assert rc == 1 and "big.py::huge  40 -> 41" in out and "no growth allowed" in out


def test_e2e_small_functions_grow_freely_within_the_module_tolerance(sr, repo, capsys):
    root, pkg = repo
    (pkg / "big.py").write_text(_func("huge", 40) + _func("small", 9) + "x = 0\n" * 20)
    (pkg / "tiny.py").write_text(_func("t", 25))
    assert _run(sr, root, capsys)[0] == 0            # big.py +4 <= 5; tiny.py is nobody's business


def test_e2e_an_untracked_new_monolith_fails(sr, repo, capsys):
    root, pkg = repo
    (pkg / "fresh.py").write_text("y = 1\n" * 80)    # never `git add`ed
    rc, out = _run(sr, root, capsys)
    assert rc == 1 and "new oversized module" in out and "fresh.py (80)" in out


def test_e2e_a_committed_split_passes(sr, repo, capsys):
    root, pkg = repo
    (pkg / "big_impl.py").write_text(_func("huge", 40) + "x = 0\n" * 20)
    (pkg / "big.py").write_text("from .big_impl import huge\n" + _func("small", 5))
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "split")
    rc, out = _run(sr, root, capsys)
    assert rc == 0, out
    assert "no longer oversized" in out and "accepted" in out


def test_e2e_an_unresolvable_base_refuses_instead_of_passing(sr, repo):
    with pytest.raises(SystemExit) as exc:
        sr.main(["--repo-root", str(repo[0]), "--vs-base", "no-such-ref"])
    assert exc.value.code not in (0, None)


def test_e2e_report_lists_offenders_largest_first(sr, repo, capsys):
    assert sr.main(["--repo-root", str(repo[0]), "--report"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert "big.py" in out[0] and "module" in out[0]
    assert "big.py::huge" in out[1]
    assert "1 module(s)" in out[-1] and "1 function(s)" in out[-1]


def test_a_functions_leading_docstring_is_not_counted(sr):
    """SR-1871: the ratchet measures code mass; a docstring (an MCP tool's published
    contract) is not. Only the LEADING docstring is excluded: a later string
    expression is code-shaped text and still counts."""
    src = ('def f(a):\n'
           '    """Line one.\n\n    Line three.\n    """\n'
           '    x = 1\n'
           '    "not a docstring"\n'
           '    return x\n'
           'def g():\n'
           '    return 2\n')
    _mods, fns = sr.measure_source("kicad_mcp/kicad_mcp/m.py", src)
    assert fns["kicad_mcp/kicad_mcp/m.py::f"] == 8 - 4
    assert fns["kicad_mcp/kicad_mcp/m.py::g"] == 2


def test_growing_only_the_docstring_of_an_oversized_function_passes(sr):
    """The SR-1871 motivating case: a new knob documented on an oversized tool."""
    body = "".join(f"    x{i} = {i}\n" for i in range(sr.FUNCTION_MIN_LINES))
    before = f'def tool():\n    """Doc."""\n{body}'
    after = f'def tool():\n    """Doc.\n\n    new_knob: does a thing.\n    """\n{body}'
    _m, base = sr.measure_source("kicad_mcp/kicad_mcp/t.py", before)
    _m, head = sr.measure_source("kicad_mcp/kicad_mcp/t.py", after)
    assert base == head
