"""SR-2876 — KRT's other neck passes floor at the net's rule ``track_width`` min.

SR-2860 fixed KRT's post-route width neck. Four more KRT sites narrowed a track
below a ``.kicad_dru`` ``(constraint track_width (min ...))``: the diff-pair
partner neck (bare fab minimum — a 0.266 mm ``DiffPair_USB`` leg could be
necked to 0.127), the terminal-graze neck (rule floor resolved with
``layer=None``), the graze-prune soft-joint neck (fab minimum) and the
routing-time neck-down width (no floor). Fixed on the fork branch
``silkroute-0.22.1-2876``.

This runs the fork's own regression test against the INSTALLED KRT, so it goes
red if the submodule is repinned to a KRT without the fix.
"""
from __future__ import annotations

import subprocess

import pytest

KRT_TEST = "tests/test_2876_neck_passes_respect_rule_floor.py"


def test_installed_krt_necks_respect_the_rule_floor():
    from kicad_mcp.autorouter.routability import KiCadRoutingToolsBackend
    backend = KiCadRoutingToolsBackend()
    ok, why = backend.available()
    if not ok:
        pytest.skip(why)
    script = backend.dir / KRT_TEST
    assert script.is_file(), f"KRT at {backend.dir} predates SR-2876 (no {KRT_TEST})"
    proc = subprocess.run([str(backend.python), str(script)], cwd=str(backend.dir),
                          capture_output=True, text=True, timeout=300, check=False,
                          stdin=subprocess.DEVNULL)
    assert proc.returncode == 0, proc.stdout[-2000:] + proc.stderr[-2000:]
    assert "OK" in proc.stderr
