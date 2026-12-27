"""KRT keeps the fixes that used to be our patches (#992).

KRT 0.25.2 holds a rule's minimum width in every neck, keeps a ball grid's escapes off
the part's own balls and writes no track on a set of layers. Before it, those were our KRT
patches 04, 05 and 06 (SR-2860, SR-2876, SR-2898; SR-3024; SR-770), and each patch brought
its test into the KRT tree. The patches are gone; their tests are in ``krt_scripts/`` and
run here in the Python of the INSTALLED KRT, so a pin without a fix goes red.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from tests.conftest import require_krt

SCRIPTS = Path(__file__).parent / "krt_scripts"


@pytest.mark.parametrize("script", sorted(p.name for p in SCRIPTS.glob("check_*.py")))
def test_the_installed_krt_has_the_fix(script):
    require_krt()
    from kicad_mcp.autorouter.routability import KiCadRoutingToolsBackend
    backend = KiCadRoutingToolsBackend()
    path = os.pathsep.join(str(p) for p in (backend.dir, backend.dir / "py_router",
                                            backend.dir / "rust_router"))
    proc = subprocess.run([str(backend.python), str(SCRIPTS / script)], cwd=str(backend.dir),
                          env={**os.environ, "KRT_ROOT": str(backend.dir), "PYTHONPATH": path},
                          capture_output=True, text=True, timeout=600, check=False,
                          stdin=subprocess.DEVNULL)
    assert proc.returncode == 0, proc.stdout[-3000:] + proc.stderr[-3000:]


def test_all_five_are_there():
    assert len(list(SCRIPTS.glob("check_*.py"))) == 5
