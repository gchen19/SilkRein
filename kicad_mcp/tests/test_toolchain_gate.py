"""Issue SR-1112 — the shared "required toolchain missing = RED" gate.

``KICAD_MCP_KRT_REQUIRED=1`` (SR-1088) exists so a lane that is *supposed* to
carry KiCadRoutingTools cannot read green by skipping its KRT-backed tests. It
was honoured by ``test_pcb_toys.py`` and by nothing else: five more KRT modules
plus SR-1087's openEMS wiring module went on bare-skipping, so four fifths of the
gates the nightly comment names could still vanish silently.

That is the bug class the guide calls out — *a gate that reports PASS without
asserting its thing* — and a gate with no test of its own is the same bug one
level up. So this file gates the gate:

  * the generic helper skips / fails / stays quiet exactly as documented,
    including the ``""``/``"0"`` "not required" spellings;
  * ``require_krt`` does that against a genuinely forced-absent checkout —
    ``KICAD_ROUTING_TOOLS_DIR`` at an empty directory — which is the only way
    to exercise the red path on a box where KRT *is* installed;
  * the decorator form (the drop-in for a bare ``skipif``) does the same;
  * no test file keeps a private skip on KRT — the structural half, because the
    behavioural tests above would still pass if a module quietly regrew one;
  * a KRT test that no CI lane collects fails wherever it runs (#1008);
  * and one end-to-end subprocess: a real ``pytest`` run of a real KRT-backed
    module, KRT forced absent, ``KICAD_MCP_KRT_REQUIRED=1`` → **failures, not
    skips**.

SR-1177 finished the sweep and added the openEMS mirror of all of that: the
nineteen remaining ``test_openems_*.py`` modules that still built a private
bindings ``skipif``, plus the two acceptance modules that bare-skipped on a
*solve* that never ran. Those are two different toolchain facts and get two
env vars — ``KICAD_MCP_OPENEMS_REQUIRED`` for "CSXCAD imports here" and
``KICAD_MCP_OPENEMS_SOLVER_REQUIRED`` for "a solve completes here" — so a mesh
or budget failure can never masquerade as a missing install.
"""
from __future__ import annotations

import ast
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from tests import conftest
from tests.conftest import (
    KRT_LANE_MARKS,
    KRT_REQUIRED_ENV,
    OPENEMS_REQUIRED_ENV,
    OPENEMS_SOLVER_REQUIRED_ENV,
    krt_state,
    openems_bindings_state,
    openems_solver_run_state,
    require_krt,
    require_openems_bindings,
    require_openems_solver_run,
    require_toolchain,
    requires_krt,
    requires_openems_bindings,
    toolchain_gate,
    toolchain_required,
)

TESTS = Path(__file__).resolve().parent

_ENV = "KICAD_MCP_TOOLCHAIN_GATE_SELFTEST_REQUIRED"


def _absent_krt(monkeypatch, tmp_path) -> None:
    """Force KRT unavailable *for real*: point discovery at an empty dir.

    Not a monkeypatched return value — the probe runs, resolves that directory,
    finds no ``route.py`` and says so. On this box KRT is installed, so without
    this the red path could never be exercised at all.
    """
    monkeypatch.setenv("KICAD_ROUTING_TOOLS_DIR", str(tmp_path))
    monkeypatch.delenv("KICAD_ROUTING_TOOLS_PYTHON", raising=False)
    ok, why = krt_state()
    assert not ok, f"forced-absent KRT still reports available: {why}"


# --- the env-var spelling ----------------------------------------------------


@pytest.mark.parametrize("value,expected", [
    (None, False),          # unset
    ("", False),            # set-but-empty is NOT a claim
    ("0", False),           # the explicit opt-out
    ("1", True),
    ("yes", True),          # anything else counts, as SR-1088 shipped it
    ("false", True),
])
def test_toolchain_required_reads_the_env_the_way_1088_shipped_it(
        monkeypatch, value, expected):
    if value is None:
        monkeypatch.delenv(_ENV, raising=False)
    else:
        monkeypatch.setenv(_ENV, value)
    assert toolchain_required(_ENV) is expected


# --- the generic helper ------------------------------------------------------


def test_available_toolchain_is_a_no_op(monkeypatch):
    """Present → the test just runs, required or not."""
    monkeypatch.setenv(_ENV, "1")
    require_toolchain("Widget", True, "found", _ENV)   # must not raise


def test_missing_toolchain_skips_when_not_required(monkeypatch):
    monkeypatch.delenv(_ENV, raising=False)
    with pytest.raises(pytest.skip.Exception) as exc:
        require_toolchain("Widget", False, "no widget here", _ENV)
    msg = str(exc.value)
    assert "Widget unavailable: no widget here" in msg
    assert _ENV in msg, "the skip must name the way to make this a failure"


def test_missing_toolchain_FAILS_when_required(monkeypatch):
    """The whole point of SR-1112: on a lane that claims the tool, red."""
    monkeypatch.setenv(_ENV, "1")
    with pytest.raises(pytest.fail.Exception) as exc:
        require_toolchain("Widget", False, "no widget here", _ENV)
    msg = str(exc.value)
    assert _ENV in msg and "no widget here" in msg
    assert "Widget" in msg


def test_required_is_not_satisfied_by_a_falsy_spelling(monkeypatch):
    """``=0`` must skip, not fail — otherwise nobody can turn the lane off."""
    monkeypatch.setenv(_ENV, "0")
    with pytest.raises(pytest.skip.Exception):
        require_toolchain("Widget", False, "no widget here", _ENV)


# --- KRT, against a genuinely absent checkout --------------------------------


@pytest.mark.krt          # it calls the gate, so it needs the gate's mark
def test_require_krt_skips_when_krt_is_really_absent(monkeypatch, tmp_path):
    monkeypatch.delenv(KRT_REQUIRED_ENV, raising=False)
    _absent_krt(monkeypatch, tmp_path)
    with pytest.raises(pytest.skip.Exception) as exc:
        require_krt()
    assert "KiCadRoutingTools unavailable" in str(exc.value)
    assert KRT_REQUIRED_ENV in str(exc.value)


@pytest.mark.krt          # it calls the gate, so it needs the gate's mark
def test_require_krt_FAILS_when_absent_but_declared_required(monkeypatch, tmp_path):
    _absent_krt(monkeypatch, tmp_path)
    monkeypatch.setenv(KRT_REQUIRED_ENV, "1")
    with pytest.raises(pytest.fail.Exception) as exc:
        require_krt()
    assert KRT_REQUIRED_ENV in str(exc.value)
    assert "KiCadRoutingTools" in str(exc.value)


def test_krt_state_reason_names_the_resolved_checkout(monkeypatch, tmp_path):
    """"Which KRT answered" is the SR-1074 lesson; keep it in the message."""
    ok, why = krt_state()
    if ok:
        assert why.startswith("KRT v") and " at " in why
    _absent_krt(monkeypatch, tmp_path)
    _ok, why_absent = krt_state()
    assert str(tmp_path) in why_absent, why_absent


def test_krt_probe_is_rekeyed_by_the_discovery_env(monkeypatch, tmp_path):
    """The cache must not outlive a monkeypatched ``KICAD_ROUTING_TOOLS_DIR``.

    ``test_pcb_toys`` probed once per module; the five lifted call sites probed
    on every call. A plain global cache would have silently broken the second
    behaviour — hence the env-keyed memo, asserted here.
    """
    before = krt_state()
    _absent_krt(monkeypatch, tmp_path)
    assert krt_state() != before
    monkeypatch.undo()
    assert krt_state() == before


# --- the decorator form (the ``skipif`` replacement) -------------------------


def test_toolchain_gate_decorator_skips_and_fails(monkeypatch):
    state = {"ok": False}
    gate = toolchain_gate("Widget", lambda: (state["ok"], "why"), _ENV)

    @gate
    def a_test(value):
        return value

    monkeypatch.delenv(_ENV, raising=False)
    with pytest.raises(pytest.skip.Exception):
        a_test(1)
    monkeypatch.setenv(_ENV, "1")
    with pytest.raises(pytest.fail.Exception):
        a_test(1)
    state["ok"] = True
    assert a_test(7) == 7, "an available toolchain must run the body untouched"


def test_toolchain_gate_preserves_the_fixture_signature_and_marks():
    """``functools.wraps`` has to carry both, or parametrize/fixtures break."""
    import inspect

    gate = toolchain_gate("Widget", lambda: (True, ""), _ENV)

    @gate
    @pytest.mark.parametrize("n", [1, 2])
    def a_test(tmp_path, n):
        return n

    assert list(inspect.signature(a_test).parameters) == ["tmp_path", "n"]
    assert any(m.name == "parametrize" for m in a_test.pytestmark)


# --- openEMS bindings: the same convention, not a second one -----------------


def test_openems_gate_uses_the_same_env_convention(monkeypatch):
    assert OPENEMS_REQUIRED_ENV == "KICAD_MCP_OPENEMS_REQUIRED"
    ok, _why = openems_bindings_state()
    if ok:
        monkeypatch.setenv(OPENEMS_REQUIRED_ENV, "1")
        require_openems_bindings()             # present → no-op
    else:
        monkeypatch.delenv(OPENEMS_REQUIRED_ENV, raising=False)
        with pytest.raises(pytest.skip.Exception):
            require_openems_bindings()
        monkeypatch.setenv(OPENEMS_REQUIRED_ENV, "1")
        with pytest.raises(pytest.fail.Exception):
            require_openems_bindings()


def test_openems_gate_fails_loudly_when_bindings_are_unimportable(monkeypatch):
    """Simulate a runner without CSXCAD, so the red path is asserted here even
    on a box that has the bindings installed."""
    gate = toolchain_gate(
        "openEMS/CSXCAD python bindings",
        lambda: (False, "ModuleNotFoundError: No module named 'CSXCAD'"),
        OPENEMS_REQUIRED_ENV)

    reached = []

    @gate
    def a_wiring_test():
        reached.append(True)

    monkeypatch.delenv(OPENEMS_REQUIRED_ENV, raising=False)
    with pytest.raises(pytest.skip.Exception):
        a_wiring_test()
    monkeypatch.setenv(OPENEMS_REQUIRED_ENV, "1")
    with pytest.raises(pytest.fail.Exception) as exc:
        a_wiring_test()
    assert "CSXCAD" in str(exc.value)
    assert not reached, "the gate let the body run with the bindings absent"


def test_1087_wiring_module_adopted_the_shared_gate():
    """SR-1087's module is the one the issue names; assert it, don't assume it."""
    mod = pytest.importorskip("tests.test_openems_djordjevic_wiring")
    assert mod.requires_openems is requires_openems_bindings, (
        "test_openems_djordjevic_wiring rebuilt its own bindings skipif — the "
        "entry-point group can vanish silently again")


# --- the structural half: nobody kept a private copy -------------------------


#: A skip whose words name KRT, or whose condition asks for it.
_KRT_WORDS = re.compile(r"\bKRT\b|KiCadRoutingTools|krt_ready|krt_state")


def _asks_for_krt(fn: ast.AST) -> bool:
    """Whether ``fn`` asks the KRT backend itself if KRT is there (#1104)."""
    text = ast.unparse(fn)
    return "KiCadRoutingToolsBackend" in text and ".available()" in text


def _krt_skips(source: str) -> list[str]:
    """The skips in ``source`` that go round the shared KRT gate.

    ``skipif`` can only ever skip, so none may be about KRT. A ``pytest.skip`` may say
    that the KRT found is the wrong version, but only in a function that has called
    ``require_krt()``: the gate decides whether KRT may be missing at all. The words of a
    skip need not name KRT (``pytest.skip(why)``), so every skip counts in a function that
    asks the backend for it (#1104).
    """
    tree = ast.parse(source)
    functions = [fn for fn in ast.walk(tree) if isinstance(fn, ast.FunctionDef)]
    gated = {id(c) for fn in functions if "require_krt()" in ast.unparse(fn)
             for c in ast.walk(fn)}
    asking = {id(c) for fn in functions if _asks_for_krt(fn) for c in ast.walk(fn)}
    return [f"line {node.lineno}: {ast.unparse(node)}" for node in ast.walk(tree)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr in ("skip", "skipif")
            and (_KRT_WORDS.search(ast.unparse(node)) or id(node) in asking)
            and (node.func.attr == "skipif" or id(node) not in gated)]


def test_no_test_skips_on_krt_outside_the_shared_gate():
    """Every test file, found and not listed: #1008 found private KRT skips in 20 files
    that a hand-kept list of six did not name."""
    files = sorted(TESTS.rglob("*.py"))
    assert len(files) > 1000
    bad = {f.name: skips for f in files if f.name not in ("conftest.py", Path(__file__).name)
           if "skip" in (text := f.read_text(encoding="utf-8")) and _KRT_WORDS.search(text)
           if (skips := _krt_skips(text))}
    assert not bad, f"use requires_krt or require_krt() from tests/conftest.py: {bad}"


@pytest.mark.parametrize(("source", "caught"), [
    ("@pytest.mark.skipif(not _krt_ready(), reason='x')\ndef test_a(): pass", True),
    ("def test_a():\n    if not ok: pytest.skip(f'KRT not available: {why}')", True),
    (("def _krt():\n    b = KiCadRoutingToolsBackend()\n    ok, why = b.available()\n"
     "    if not ok: pytest.skip(why)"), True),
    ("def test_a():\n    require_krt()\n    pytest.skip('KRT 0.22 has no such line')", False),
    (("def test_a():\n    require_krt()\n    ok, why = KiCadRoutingToolsBackend().available()\n"
     "    if not ok: pytest.skip(why)"), False),
    (("def test_a():\n    ok, why = FreeroutingJarBackend().available()\n"
     "    if not ok: pytest.skip(why)"), False),
    ("def test_a():\n    pytest.skip('kicad-cli not on PATH')", False),
])
def test_the_scan_for_private_krt_gates(source, caught):
    assert bool(_krt_skips(source)) is caught


# --- a KRT test that no lane collects (#1008) --------------------------------


class _Item:
    nodeid = "tests/test_x.py::test_x"

    def __init__(self, *marks: str) -> None:
        self.marks = [pytest.Mark(m, (), {}, _ispytest=True) for m in marks]

    def iter_markers(self):
        return iter(self.marks)


@pytest.mark.parametrize("present", [True, False])
@pytest.mark.parametrize("marks", [(), ("slow",)])
def test_a_krt_test_without_a_lane_mark_fails_with_or_without_krt(monkeypatch, marks, present):
    monkeypatch.setattr(conftest, "krt_state", lambda: (present, "why"))
    monkeypatch.setitem(conftest._RUNNING, "item", _Item(*marks))
    with pytest.raises(pytest.fail.Exception, match="has no lane mark"):
        require_krt()


@pytest.mark.parametrize("mark", sorted(KRT_LANE_MARKS))
def test_a_lane_mark_lets_the_gate_decide(monkeypatch, mark):
    monkeypatch.setattr(conftest, "krt_state", lambda: (True, "found"))
    monkeypatch.setitem(conftest._RUNNING, "item", _Item(mark))
    require_krt()


def test_the_decorator_carries_the_mark_and_the_gate(monkeypatch):
    monkeypatch.setattr(conftest, "krt_state", lambda: (False, "none"))
    monkeypatch.setenv(KRT_REQUIRED_ENV, "1")

    @requires_krt
    def a_test():
        return 7
    assert [m.name for m in a_test.pytestmark] == ["krt"]
    monkeypatch.setitem(conftest._RUNNING, "item", _Item("krt"))
    with pytest.raises(pytest.fail.Exception, match=KRT_REQUIRED_ENV):
        a_test()
    monkeypatch.setattr(conftest, "krt_state", lambda: (True, "found"))
    assert a_test() == 7


def test_the_gate_knows_which_test_is_running(request):
    assert conftest._RUNNING["item"] is request.node


# --- end to end: a real pytest run, KRT forced absent, lane says REQUIRED ----


@pytest.mark.parametrize("required,expect", [("0", "skip"), ("1", "fail")])
def test_a_real_krt_module_goes_red_under_the_env(tmp_path, required, expect):
    """The proof the gate gates, in the only currency that counts.

    ``test_router_backends.py::test_krt_route_pcb_live`` is the cheapest real
    KRT test in the corpus (one node). With ``KICAD_ROUTING_TOOLS_DIR`` at an
    empty directory it can never route, so the only question is *how* it
    declines: quietly (``=0``) or loudly (``=1``).
    """
    env = dict(os.environ)
    env["KICAD_ROUTING_TOOLS_DIR"] = str(tmp_path / "no-krt-here")
    env.pop("KICAD_ROUTING_TOOLS_PYTHON", None)
    env[KRT_REQUIRED_ENV] = required
    (tmp_path / "no-krt-here").mkdir()
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:randomly", "-q", "--no-header",
         "tests/test_router_backends.py::test_krt_route_pcb_live"],
        cwd=TESTS.parent, env=env, capture_output=True, text=True, timeout=900,
        check=False)
    out = proc.stdout + proc.stderr
    if expect == "skip":
        assert proc.returncode == 0, out
        assert "1 skipped" in out, out
    else:
        assert proc.returncode != 0, out
        assert "1 failed" in out, out
        assert KRT_REQUIRED_ENV in out, out


# =============================================================================
# SR-1177 — the openEMS half of the same sweep
# =============================================================================
#
# SR-1112 lifted the gate and converted one openEMS module. Nineteen more
# `test_openems_*.py` files still built their own `requires_openems =
# pytest.mark.skipif(...)`, in three drifted spellings of the same bindings
# probe; and two acceptance modules bare-`pytest.skip`ped on a solve that
# returned `ok=False`. Both are the same defect — a gate that can only ever
# decline quietly — but they are NOT the same toolchain fact, so they get two
# env vars, not one.

#: Discovered, never listed. A hard-coded roster is exactly how a new openEMS
#: module would slip past this scan; the point of the structural half is to
#: catch the copy nobody remembered to add.
OPENEMS_MODULES = sorted(p.name for p in TESTS.glob("test_openems*.py"))

#: The bindings probes these modules used to spell for themselves, in all three
#: variants SR-1177 found. Any of them reappearing in a gate is the regression.
_BINDINGS_TOKENS = ("CSXCAD", "openEMS", "bindings_available", "_HAVE_OPENEMS")


def test_the_openems_corpus_is_not_empty():
    """The guard on the guard: a glob that matches nothing passes vacuously."""
    assert len(OPENEMS_MODULES) >= 20, OPENEMS_MODULES
    assert "test_openems_djordjevic_wiring.py" in OPENEMS_MODULES


@pytest.mark.parametrize("name", OPENEMS_MODULES)
def test_no_openems_module_builds_its_own_bindings_skipif(name):
    """No ``pytest.mark.skipif`` in these files mentions the bindings.

    Nineteen of them did. ``skipif`` can only ever skip, so on a runner that is
    supposed to carry CSXCAD they vanished and the lane read green — with no
    ``KICAD_MCP_OPENEMS_REQUIRED`` to turn that into the red it should be.
    File-presence skipifs (``not _ANTENNA.exists()``) are a different class and
    stay.
    """
    tree = ast.parse((TESTS / name).read_text())
    offenders = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fn = node.func
        if not (isinstance(fn, ast.Attribute) and fn.attr == "skipif"):
            continue
        text = ast.unparse(node)
        if any(tok in text for tok in _BINDINGS_TOKENS):
            offenders.append(f"line {node.lineno}: {text}")
    assert not offenders, (
        f"{name}: bindings skipif(s) that ignore {OPENEMS_REQUIRED_ENV} — use "
        f"requires_openems_bindings from tests.conftest:\n  "
        + "\n  ".join(offenders))


@pytest.mark.parametrize("name", OPENEMS_MODULES)
def test_openems_modules_do_not_probe_the_bindings_for_themselves(name):
    """No module-level ``try: import CSXCAD … except: _HAVE_OPENEMS = False``.

    Nine files carried that block. Deleting the ``skipif`` but keeping the
    probe is how a private gate grows back under a new name, so the probe goes
    too: ``openems_bindings_state()`` is the one place that asks.
    """
    tree = ast.parse((TESTS / name).read_text())
    offenders = [
        f"line {n.lineno}: module-level try/import assigning {sorted(flags)}"
        for n in tree.body
        if isinstance(n, ast.Try)
        for flags in [{
            t.id
            for sub in ast.walk(n) if isinstance(sub, ast.Assign)
            for t in sub.targets
            if isinstance(t, ast.Name) and "OPENEMS" in t.id.upper()
        }]
        if flags
    ]
    assert not offenders, (
        f"{name}: private bindings probe is back — use "
        f"openems_bindings_state() from tests.conftest:\n  "
        + "\n  ".join(offenders))


@pytest.mark.parametrize("name", OPENEMS_MODULES)
def test_a_modules_requires_openems_is_the_shared_object(name):
    """Where the alias survives, it must BE the shared gate, not a look-alike.

    Structural on purpose: importing 26 modules to compare identities is slow
    and would let an ``ImportError`` read as "nothing to check". The assignment
    is either the bare shared name or the module does not define one at all.
    """
    tree = ast.parse((TESTS / name).read_text())
    for n in tree.body:
        if not isinstance(n, ast.Assign):
            continue
        if not any(getattr(t, "id", None) == "requires_openems" for t in n.targets):
            continue
        assert isinstance(n.value, ast.Name) and \
            n.value.id == "requires_openems_bindings", (
                f"{name}:{n.lineno}: requires_openems = "
                f"{ast.unparse(n.value)} — must be the shared "
                f"requires_openems_bindings")


@pytest.mark.parametrize("name", OPENEMS_MODULES)
def test_no_openems_module_bare_skips_on_the_solver(name):
    """No ``pytest.skip`` here declines because the *solver* did not run.

    Two did — ``pytest.skip(f"solver unavailable: {t.get('error')}")`` after
    calling ``tune_ifa`` — on the ``-m openems`` tier, the one lane whose whole
    purpose is to run the engine. Board/data-file skips are a different class
    and stay.
    """
    tree = ast.parse((TESTS / name).read_text())
    offenders = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fn = node.func
        if not (isinstance(fn, ast.Attribute) and fn.attr == "skip"):
            continue
        text = ast.unparse(node)
        if "solver" in text.lower():
            offenders.append(f"line {node.lineno}: {text}")
    assert not offenders, (
        f"{name}: bare solver skip(s) that ignore "
        f"{OPENEMS_SOLVER_REQUIRED_ENV} — use require_openems_solver_run():\n  "
        + "\n  ".join(offenders))


def test_the_backend_available_flag_is_exactly_the_bindings_probe():
    """Why ``test_openems_fill_export`` could join the bindings gate at all.

    Its predicate was ``OpenEMSBackend().available()["available"]``, which reads
    as though it might also require the standalone ``openEMS`` binary. It does
    not: ``available()`` returns ``bindings_available()`` and reports a missing
    binary as an informational ``warning`` only, because the python bindings run
    the engine in-process. Pinned here so that if the backend ever *does* fold
    the binary into that flag, the module that was routed onto the bindings gate
    on this basis goes red instead of quietly changing meaning.
    """
    from kicad_mcp.openems import OpenEMSBackend

    backend = OpenEMSBackend()
    info = backend.available()
    assert info["available"] is backend.bindings_available()
    if info["available"]:
        assert "solver_binary" in info, \
            "a missing binary must stay reportable, just not gating"


# --- the solver-run gate -----------------------------------------------------


def test_solver_run_state_reads_the_result_dict():
    assert openems_solver_run_state({"ok": True}) == (
        True, "the solver returned a result")
    ran, why = openems_solver_run_state({"ok": False, "error": "no CSXCAD"})
    assert (ran, why) == (False, "no CSXCAD")
    ran, why = openems_solver_run_state({"ok": False})
    assert ran is False and "named no error" in why


def test_solver_run_gate_skips_or_fails_on_its_own_env(monkeypatch):
    """And is NOT governed by the bindings var — that is the whole point."""
    assert OPENEMS_SOLVER_REQUIRED_ENV == "KICAD_MCP_OPENEMS_SOLVER_REQUIRED"
    assert OPENEMS_SOLVER_REQUIRED_ENV != OPENEMS_REQUIRED_ENV
    dead = {"ok": False, "error": "engine exited 1"}

    monkeypatch.delenv(OPENEMS_SOLVER_REQUIRED_ENV, raising=False)
    monkeypatch.setenv(OPENEMS_REQUIRED_ENV, "1")   # the OTHER toolchain fact
    with pytest.raises(pytest.skip.Exception):
        require_openems_solver_run(dead)

    monkeypatch.setenv(OPENEMS_SOLVER_REQUIRED_ENV, "1")
    with pytest.raises(pytest.fail.Exception) as exc:
        require_openems_solver_run(dead)
    assert "engine exited 1" in str(exc.value)
    assert OPENEMS_SOLVER_REQUIRED_ENV in str(exc.value)

    require_openems_solver_run({"ok": True})        # a real solve → no-op


# --- end to end: a real openEMS module, bindings blocked ---------------------


_BLOCKER = """import sys


class _Block:
    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0] in ("CSXCAD", "openEMS"):
            raise ImportError(
                f"No module named {name!r} (blocked by the SR-1177 selftest)")
        return None


sys.meta_path.insert(0, _Block())
"""


@pytest.mark.parametrize("required,expect", [("0", "skip"), ("1", "fail")])
def test_a_real_openems_module_goes_red_under_the_env(tmp_path, required, expect):
    """The openEMS twin of the KRT end-to-end proof, in the same currency.

    CSXCAD *is* installed on the boxes that matter, so the red path is only
    reachable by blocking the import for real — a ``sitecustomize`` on
    ``PYTHONPATH`` installing a ``sys.meta_path`` finder that raises. The test
    body would need the bindings, so the only question is how it declines.
    """
    (tmp_path / "sitecustomize.py").write_text(_BLOCKER)
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(
        [str(tmp_path)] + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))
    env[OPENEMS_REQUIRED_ENV] = required
    node = ("tests/test_openems_graphic_copper.py"
            "::test_export_draws_graphic_copper_and_says_so")
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:randomly", "-q", "--no-header",
         node],
        cwd=TESTS.parent, env=env, capture_output=True, text=True, timeout=600,
        check=False)
    out = proc.stdout + proc.stderr
    if expect == "skip":
        assert proc.returncode == 0, out
        assert "1 skipped" in out, out
    else:
        assert proc.returncode != 0, out
        assert "1 failed" in out, out
        assert OPENEMS_REQUIRED_ENV in out, out
        assert "CSXCAD" in out, out
