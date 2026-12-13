"""SR-2898 — route_planes' plane-tap neck floors at the fab minimum raised to the
net's rule ``track_width`` min.

``_neck_plane_segments`` necked a tap that grazes foreign copper to a flat
0.1 mm: below the 2-layer JLC fab floor (0.127 mm) and blind to a net's
``.kicad_dru`` ``(constraint track_width (min ...))``. It now floors at
``_fab_track_floor`` raised through the SR-530 ``config.track_floor`` (the rules
``create_plane`` already installs via ``install_layer_clearances``), on the
segment's own layer as SR-2876 does. Fixed on the fork branch
``silkroute-0.22.1-2898``.

SR-2909: since SR-562 ``create_plane`` draws no taps, so that plane-step neck was
dead and is gone (branch ``silkroute-0.22.1-2909``). The fork test now pins the
same floor cases on the route step's ``_neck_terminal_grazes``, which necks the
plane-pad taps the pour-launch / in-run plane finalize lay, and checks that the
plane finalize no longer carries the dead neck.

This runs the fork's own regression test against the INSTALLED KRT, so it goes
red if the submodule is repinned to a KRT without the fix.
"""
from __future__ import annotations

import subprocess

import pytest

KRT_TEST = "tests/test_2898_plane_neck_rule_floor.py"


def test_installed_krt_plane_neck_respects_the_rule_floor():
    from kicad_mcp.autorouter.routability import KiCadRoutingToolsBackend
    backend = KiCadRoutingToolsBackend()
    ok, why = backend.available()
    if not ok:
        pytest.skip(why)
    script = backend.dir / KRT_TEST
    assert script.is_file(), f"KRT at {backend.dir} predates SR-2898 (no {KRT_TEST})"
    proc = subprocess.run([str(backend.python), str(script)], cwd=str(backend.dir),
                          capture_output=True, text=True, timeout=300, check=False,
                          stdin=subprocess.DEVNULL)
    assert proc.returncode == 0, proc.stdout[-2000:] + proc.stderr[-2000:]
    assert "OK" in proc.stderr
