"""SR-2912 — every runnable KRT tool carries a ``KRT_TOOL`` registry declaration.

KRT's own ``tests/test_937_tool_registry.py`` (the fork's SR-937 anti-deletion
gate) failed on the pinned fork for months: the four scripts ported into
``py_tools`` for v0.22.1 (SR-1609) — ``stitch_planes``, ``plane_escape``,
``prune_orphan_stubs``, ``qfp_dogbone_fanout`` — had no declaration. Nothing on
the SilkRoute side ran that fork test, so the red was invisible here. Fixed on
the fork branch ``silkroute-0.22.1-2912`` (all four declared actors).

This runs the fork's registry test against the INSTALLED KRT, so a repin to a
KRT where a runnable tool has lost (or never had) its declaration goes red here.
"""
from __future__ import annotations

import subprocess

import pytest

KRT_TEST = "tests/test_937_tool_registry.py"

#: The four tools SR-2912 declared — named so the failure says which one went dark.
PORTED_1609 = ("stitch_planes.py", "plane_escape.py",
               "prune_orphan_stubs.py", "qfp_dogbone_fanout.py")

#: Reads each declaration by AST through KRT's own resolver (never an import).
_PROBE = ("import sys, krt_registry as R\n"
          "for n in sys.argv[1:]:\n"
          "    print(n, R.declaration(R.ROOT, 'py_tools/' + n))\n")


def _krt():
    from kicad_mcp.autorouter.routability import KiCadRoutingToolsBackend
    backend = KiCadRoutingToolsBackend()
    ok, why = backend.available()
    if not ok:
        pytest.skip(why)
    return backend


def test_installed_krt_tool_registry_is_complete():
    backend = _krt()
    script = backend.dir / KRT_TEST
    assert script.is_file(), f"KRT at {backend.dir} has no {KRT_TEST}"
    proc = subprocess.run([str(backend.python), str(script)], cwd=str(backend.dir),
                          capture_output=True, text=True, timeout=600, check=False,
                          stdin=subprocess.DEVNULL)
    assert proc.returncode == 0, proc.stdout[-3000:] + proc.stderr[-2000:]
    assert "ALL PASS" in proc.stdout, proc.stdout[-3000:]


def test_the_1609_ports_declare_themselves():
    """Cheap, AST-only twin of the completeness case for the four tools SR-2912
    fixed — it does not need the 11 s ``--help`` probe to name the culprit."""
    backend = _krt()
    proc = subprocess.run(
        [str(backend.python), "-c", _PROBE, *PORTED_1609],
        cwd=str(backend.dir), capture_output=True, text=True, timeout=120,
        check=False, stdin=subprocess.DEVNULL)
    assert proc.returncode == 0, proc.stderr[-2000:]
    missing = [ln.split()[0] for ln in proc.stdout.splitlines() if ln.endswith(" None")]
    assert not missing, f"no KRT_TOOL declaration in: {missing}\n{proc.stdout}"
    assert len(proc.stdout.splitlines()) == len(PORTED_1609), proc.stdout
