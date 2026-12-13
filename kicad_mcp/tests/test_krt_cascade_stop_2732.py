"""SR-2732 — a stop requested inside a KRT Phase 3 rip-up cascade is taken at once.

SR-2566 (PR SR-2730) made the pinned KRT honour ``KICAD_STOP_FILE`` at every phase
boundary and between Phase 3 nets, but not INSIDE a net's rip-up cascade (rip a
blocker, retry the tap, re-route the victims, rip again for a victim...). On the
TFBGA-216 board one such cascade ran 198 s, so a stop touched at the grace point
could be overrun and the run killed with no board. The fork (branch
``silkroute-0.22.1-2732``) now polls the stop at every rung of the cascade:
a stop between rungs restores what the cascade ripped, and a successful retry
seen with the stop is dropped before its victims re-route — the board is back
to its exact pre-cascade copper and the run goes straight to its WRITE.

This runs the pinned KRT on one of its own boards whose Phase 3 enters a
cascade, touches the stop file the moment the cascade's first rip lands, and
reads back how long the cascade ran past the stop and whether any copper that
was on the board when it began is gone.

The board was ``esp_prog`` until SR-3606 removed it from KRT's history (licence);
since SR-3612 it is ``interf_u_unrouted_placed`` (a KiCad demo, CC BY-SA 4.0, see
KRT's THIRD_PARTY_BOARDS.md). It is selected by path, not by KRT pin: its first
Phase 3 cascade (VCC, ripping /PC-A2) has an N=1 retry that succeeds, which is
the path SR-2732 added -- ~12 s for the whole run. Most kept boards (watchy,
haasoscope_pro_max_test, interf_u_unrouted, lvds_converter_dualclk_gnd) only
reach the cheaper between-rungs restore, whose retry fails.
"""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
import textwrap
from pathlib import Path

import pytest

from tests.conftest import require_krt

#: route.py's __main__ with try_phase3_ripup wrapped (first cascade only).
_DRIVER = textwrap.dedent('''
    import os, runpy, sys, time
    sys.path.insert(0, os.path.join(sys.argv[1], "py_router"))
    sys.path.insert(0, os.path.join(sys.argv[1], "rust_router"))
    import phase3_routing as p3
    STOP = os.environ["KICAD_STOP_FILE"]
    _cascade0, _rip0 = p3.try_phase3_ripup, p3.rip_up_net
    t_stop = []

    def _sig(pcb):
        return ({(round(s.start_x, 4), round(s.start_y, 4), round(s.end_x, 4),
                  round(s.end_y, 4), s.layer, s.net_id) for s in pcb.segments},
                {(round(v.x, 4), round(v.y, 4), v.net_id) for v in pcb.vias})

    def _rip(*a, **k):
        out = _rip0(*a, **k)
        if out[0] is not None and not t_stop:
            open(STOP, "w").close()
            t_stop.append(time.monotonic())
            print("TEST: stop touched", flush=True)
        return out

    def _cascade(net_id, cr, feb, lms, lmv, pcb, *a, **k):
        if t_stop:
            return _cascade0(net_id, cr, feb, lms, lmv, pcb, *a, **k)
        before = _sig(pcb)
        p3.rip_up_net = _rip
        try:
            res = _cascade0(net_id, cr, feb, lms, lmv, pcb, *a, **k)
        finally:
            p3.rip_up_net = _rip0
        if t_stop:
            after = _sig(pcb)
            lost = len(before[0] - after[0]) + len(before[1] - after[1])
            print(f"TEST: overshoot={time.monotonic() - t_stop[0]:.3f} lost={lost} "
                  f"kept={res is not None}", flush=True)
        return res

    p3.try_phase3_ripup = _cascade
    sys.argv = [os.path.join(sys.argv[1], "py_router", "route.py")] + sys.argv[2:]
    runpy.run_path(sys.argv[0], run_name="__main__")
''')


#: a kept KRT board whose first Phase 3 cascade has a successful N=1 retry
_BOARD = "interf_u_unrouted_placed.kicad_pcb"


def _backend():
    require_krt()
    from kicad_mcp.autorouter.routability import KiCadRoutingToolsBackend
    return KiCadRoutingToolsBackend()


def test_the_pinned_krt_polls_the_stop_inside_the_cascade():
    b = _backend()
    src = (Path(b.dir) / "py_router" / "phase3_routing.py").read_text()
    assert "def _cascade_stop(state)" in src, f"KRT at {b.dir} predates SR-2732"
    # every cascade frame polls it: the root ladder (entry, each rung, the
    # retry-success branch), the victim ladder, and the victim re-route's two
    # ladder gates
    assert src.count("_cascade_stop(state)") >= 7


def test_a_stop_inside_a_rip_up_cascade_is_honoured_promptly():
    b = _backend()
    board = Path(b.dir) / "kicad_files" / _BOARD
    if not board.exists():
        pytest.skip(f"no {_BOARD} in {b.dir}")
    with tempfile.TemporaryDirectory() as td:
        out = os.path.join(td, "out.kicad_pcb")
        env = dict(os.environ, KICAD_STOP_FILE=os.path.join(td, "stop"),
                   PYTHONUNBUFFERED="1")
        r = subprocess.run(
            [b.python, "-c", _DRIVER, str(b.dir), str(board), "--output", out,
             "--nets", "*", "--escalation", "off"],
            cwd=str(b.dir), env=env, capture_output=True, text=True, timeout=600,
            stdin=subprocess.DEVNULL, check=False)
        log = r.stdout + r.stderr
        assert r.returncode == 0, log[-3000:]
        m = re.search(r"TEST: overshoot=([\d.]+) lost=(\d+) kept=(\w+)", log)
        assert m, log[-3000:]
        overshoot, lost, kept = float(m.group(1)), int(m.group(2)), m.group(3)
        # KRT 0.22.1 / SR-2566: the cascade ran on (on esp_prog: two nested
        # re-routes, 49 pieces of pre-cascade copper replaced) before it
        # looked at the stop
        assert "rip-up cascade: dropping the N=1 retry" in log, log[-3000:]
        assert lost == 0 and kept == "False", log[-3000:]
        # ~1.8-2.0 s here, almost all of it the N=1 retry's own tap route
        # (21 MST edges; esp_prog: ~0.07 s); loose, the box is shared -- the
        # log assertions are what tell the two apart
        assert overshoot < 5, overshoot
        # anchored to a line start: KRT echoes its command line, so the
        # driver's own source (which contains both markers) is in the log too
        assert log.count("\nTEST: stop touched\n") == 1, log[-3000:]
        after_stop = log.split("\nTEST: stop touched\n", 1)[1]
        in_cascade = after_stop.split("\nTEST: overshoot=", 1)[0]
        assert "dropping the N=1 retry" in in_cascade, in_cascade[-3000:]
        assert not re.search(r"Re-routing \d+ (ripped )?net", in_cascade), in_cascade[-3000:]
        assert "Retry SUCCESS" not in in_cascade
        assert "CHECKPOINT STOP (KICAD_STOP_FILE)" in after_stop, log[-3000:]
        assert Path(out).read_text().count("(segment") > 0
