"""SR-2912 — every runnable KRT tool carries a ``KRT_TOOL`` registry declaration.

KRT's own ``tests/test_937_tool_registry.py`` (its anti-deletion gate)
failed for months on the fork SilkRein used until #908: the four scripts ported into
``py_tools`` for v0.22.1 (SR-1609) — ``stitch_planes``, ``plane_escape``,
``prune_orphan_stubs``, ``qfp_dogbone_fanout`` — had no declaration. Nothing on
the SilkRein side ran that test, so the red was invisible here. Those four are
SilkRein's own tools now and live in this repository (#908), where nothing registers
them with KRT; a copy a KRT tree still carries is covered by the completeness check below,
which looks at every runnable script in the checkout.

This runs KRT's registry test against the INSTALLED KRT, so a repin to a
KRT where a runnable tool has lost (or never had) its declaration goes red here.
"""
from __future__ import annotations

import subprocess

import pytest

KRT_TEST = "tests/test_937_tool_registry.py"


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
