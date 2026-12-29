"""SR-2732 — a stop requested inside a KRT Phase 3 rip-up cascade is taken at once.

SR-2566 (PR SR-2730) made the pinned KRT honour ``KICAD_STOP_FILE`` at every phase
boundary and between Phase 3 nets, but not INSIDE a net's rip-up cascade (rip a
blocker, retry the tap, re-route the victims, rip again for a victim...). On the
TFBGA-216 board one such cascade ran 198 s, so a stop touched at the grace point
could be overrun and the run killed with no board. Our KRT patch 03
(``krt_patches``) polls the stop at every rung of the cascade:
a stop between rungs restores what the cascade ripped, and a successful retry
seen with the stop is dropped before its victims re-route — the board is back
to its exact pre-cascade copper and the run goes straight to its WRITE.

This runs the pinned KRT on one of its own boards whose Phase 3 enters
cascades, touches the stop file at a chosen point inside one, and reads back
how long the cascade ran past the stop and whether any copper that was on the
board when it began is gone.

The board was ``esp_prog`` until SR-3606 removed it from KRT's history (licence);
since SR-3612 it is ``interf_u_unrouted_placed`` (a KiCad demo, CC BY-SA 4.0, see
KRT's THIRD_PARTY_BOARDS.md).

**The stop is touched at two points (#908), not only at the first rip.** The path
SR-2732 added is the drop of a retry that worked. On KRT 0.22.1 the first cascade
of this board has one, so a stop at the first rip reached it. On 0.25.0 that first
cascade's retry fails and only the cheaper between-rungs restore ran. ``retry``
waits for the first cascade in which a retry really comes back better, on either
version, so the drop is always what it tests.

**KRT's plan of all nets is off here.** 0.25.1+ makes it by default, and with it the
nets of this board need no cascade, so there would be none to stop.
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

#: route.py's __main__ with the outermost try_phase3_ripup call watched. The stop
#: file is touched inside it at $STOP_AT: ``rip`` as its first rip lands, ``retry``
#: as a retry leaves fewer taps open than the cascade began with. The same method
#: as KRT's own tests/test_2732_cascade_stop.py.
_DRIVER = textwrap.dedent('''
    import os, runpy, sys, time
    sys.path.insert(0, os.path.join(sys.argv[1], "py_router"))
    sys.path.insert(0, os.path.join(sys.argv[1], "rust_router"))
    import phase3_routing as p3
    STOP, AT = os.environ["KICAD_STOP_FILE"], os.environ["STOP_AT"]
    _cascade0, _rip0, _taps0 = p3.try_phase3_ripup, p3.rip_up_net, p3.route_multipoint_taps
    t_stop, open_taps = [], []        # open_taps: the outermost cascade's, while it runs

    def _sig(pcb):
        return ({(round(s.start_x, 4), round(s.start_y, 4), round(s.end_x, 4),
                  round(s.end_y, 4), s.layer, s.net_id) for s in pcb.segments},
                {(round(v.x, 4), round(v.y, 4), v.net_id) for v in pcb.vias})

    def _touch(where):
        if where == AT and open_taps and not t_stop:
            open(STOP, "w").close()
            t_stop.append(time.monotonic())
            print("TEST: stop touched", flush=True)

    def _rip(*a, **k):
        out = _rip0(*a, **k)
        if out[0] is not None:
            _touch("rip")
        return out

    def _taps(*a, **k):
        out = _taps0(*a, **k)
        if out and open_taps and out.get("tap_edges_failed", 0) < open_taps[0]:
            _touch("retry")
        return out

    def _cascade(net_id, cr, feb, lms, lmv, pcb, *a, **k):
        if open_taps or t_stop:             # a nested one, or after the stop
            return _cascade0(net_id, cr, feb, lms, lmv, pcb, *a, **k)
        before = _sig(pcb)
        open_taps.append(cr.get("tap_edges_failed", 0))
        try:
            res = _cascade0(net_id, cr, feb, lms, lmv, pcb, *a, **k)
        finally:
            open_taps.clear()
        if t_stop:
            wired = sorted({pcb.nets[c[-1]].name for c in (*before[0], *before[1])})
            print("TEST: wired=" + ",".join(wired), flush=True)
            after = _sig(pcb)
            lost = len(before[0] - after[0]) + len(before[1] - after[1])
            print(f"TEST: overshoot={time.monotonic() - t_stop[0]:.3f} lost={lost} "
                  f"kept={res is not None}", flush=True)
        return res

    p3.try_phase3_ripup, p3.rip_up_net, p3.route_multipoint_taps = _cascade, _rip, _taps
    sys.argv = [os.path.join(sys.argv[1], "py_router", "route.py")] + sys.argv[2:]
    runpy.run_path(sys.argv[0], run_name="__main__")
''')

#: Prints the nets that have a track or a via on a board.
_WIRED_NETS = textwrap.dedent('''
    import os, sys
    sys.path.insert(0, os.path.join(sys.argv[1], "py_router"))
    from kicad_parser import parse_kicad_pcb
    pcb = parse_kicad_pcb(sys.argv[2])
    print("WIRED=" + ",".join(sorted({pcb.nets[o.net_id].name
                                      for o in (*pcb.segments, *pcb.vias)})))
''')


#: a kept KRT board with Phase 3 cascades whose retries fail and ones that work
_BOARD = "interf_u_unrouted_placed.kicad_pcb"


def _backend():
    require_krt()
    from kicad_mcp.autorouter.routability import KiCadRoutingToolsBackend
    return KiCadRoutingToolsBackend()


@pytest.mark.krt
def test_the_pinned_krt_polls_the_stop_inside_the_cascade():
    b = _backend()
    src = (Path(b.dir) / "py_router" / "phase3_routing.py").read_text()
    assert "def _cascade_stop(state)" in src, f"KRT at {b.dir} predates SR-2732"
    # every cascade frame polls it: the root ladder (entry, each rung, the
    # retry-success branch), the victim ladder, and the victim re-route's two
    # ladder gates
    assert src.count("_cascade_stop(state)") >= 7


@pytest.mark.krt
@pytest.mark.parametrize(("stop_at", "how_it_ended"), [
    # either no further rung runs, or this rung's retry worked and is dropped
    ("rip", r"rip-up cascade: (no rung N=\d+|dropping the N=\d+ retry)"),
    # a retry that worked is dropped before its victims re-route (SR-2732)
    ("retry", r"rip-up cascade: dropping the N=\d+ retry"),
], ids=["rip", "retry"])
def test_a_stop_inside_a_rip_up_cascade_is_honoured_promptly(stop_at, how_it_ended):
    b = _backend()
    board = Path(b.dir) / "kicad_files" / _BOARD
    if not board.exists():
        pytest.skip(f"no {_BOARD} in {b.dir}")
    with tempfile.TemporaryDirectory() as td:
        out = os.path.join(td, "out.kicad_pcb")
        # #980: KRT 0.25.1's plan of the nets together routes this whole board, and no
        # cascade ever starts. Without it Phase 3 has the cascades this test stops.
        env = dict(os.environ, KICAD_STOP_FILE=os.path.join(td, "stop"),
                   STOP_AT=stop_at, PYTHONUNBUFFERED="1", KICAD_PLAN_TOGETHER="0")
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
        # Before SR-2732 the cascade ran on (on esp_prog: two nested re-routes, 49
        # pieces of pre-cascade copper replaced) before it looked at the stop.
        assert lost == 0 and kept == "False", log[-3000:]
        # At ``rip`` on 0.22.1 ~1.8-2.0 s, almost all of it the N=1 retry's own tap
        # route (21 MST edges); otherwise hundredths of a second. Loose, the box is
        # shared -- the log assertions are what tell the two apart.
        assert overshoot < 5, overshoot
        # anchored to a line start: KRT echoes its command line, so the
        # driver's own source (which contains both markers) is in the log too
        assert log.count("\nTEST: stop touched\n") == 1, log[-3000:]
        after_stop = log.split("\nTEST: stop touched\n", 1)[1]
        in_cascade = after_stop.split("\nTEST: overshoot=", 1)[0]
        assert re.search(how_it_ended, in_cascade), in_cascade[-3000:]
        assert not re.search(r"Re-routing \d+ (ripped )?net", in_cascade), in_cascade[-3000:]
        assert "Retry SUCCESS" not in in_cascade
        assert "CHECKPOINT STOP (KICAD_STOP_FILE)" in after_stop, log[-3000:]
        assert Path(out).read_text().count("(segment") > 0
        # ...and every net that had copper when the cascade began has some in the file
        r = subprocess.run([b.python, "-c", _WIRED_NETS, str(b.dir), out],
                           capture_output=True, text=True, timeout=120, check=True)
        had = re.search(r"^TEST: wired=(.+)$", log, re.MULTILINE).group(1).split(",")
        shipped = re.search(r"^WIRED=(.+)$", r.stdout, re.MULTILINE).group(1).split(",")
        assert had and not set(had) - set(shipped), sorted(set(had) - set(shipped))
