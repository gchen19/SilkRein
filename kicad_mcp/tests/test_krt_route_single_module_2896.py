"""SR-2896 — run as a script, KRT's route.py is ONE module object.

``python py_router/route.py`` runs route.py as ``__main__``. Mid-routing,
plane_pad_tap -> route_planes' top-level ``from route import
_dump_engine_config`` (and repair_planes' ``from route import batch_route``)
used to load a SECOND copy of it under the name ``route``, with its own
globals and function attributes — the split behind SR-2805. The SR-2855 audit
found nothing left that differs today, so this is hardening: route.py now
aliases ``sys.modules['route']`` to ``__main__`` at its script entry, the way
the GUI front (which imports ``route`` once) has always run. Fixed on the fork
branch ``silkroute-0.22.1-2896``.

This runs the fork's own regression test against the INSTALLED KRT, so it goes
red if the submodule is repinned to a KRT without the alias.
"""
from __future__ import annotations

import subprocess

import pytest

KRT_TEST = "tests/test_2896_script_route_is_main.py"


def test_installed_krt_route_script_is_one_module():
    from kicad_mcp.autorouter.routability import KiCadRoutingToolsBackend
    backend = KiCadRoutingToolsBackend()
    ok, why = backend.available()
    if not ok:
        pytest.skip(why)
    script = backend.dir / KRT_TEST
    assert script.is_file(), f"KRT at {backend.dir} predates SR-2896 (no {KRT_TEST})"
    proc = subprocess.run([str(backend.python), str(script)], cwd=str(backend.dir),
                          capture_output=True, text=True, timeout=600, check=False,
                          stdin=subprocess.DEVNULL)
    assert proc.returncode == 0, proc.stdout[-2000:] + proc.stderr[-2000:]
    assert "OK" in proc.stderr
