"""#908 — KRT 0.25's per-net header with a ``(y ripped)`` count is still a header.

KRT 0.25 prints how many nets wait to be routed again: ``[21/32 (12 failed)
(1 ripped)] Routing PD12 (id=18)``. Both readers of that line stopped at the
failed count. ``krt_progress`` then reported a main pass stuck at an early net,
and ``_split_net_blocks`` put a net's text into the block of the net before it,
so one net's blockers were reported for another.
"""
from __future__ import annotations

import re
from pathlib import Path

from kicad_mcp.autorouter import routability as r
from kicad_mcp.autorouter.krt_run import krt_progress

REAL = (Path(__file__).parent / "datasets/krt_regrade_908/"
        "ufbga81_krt_v0.25.0_657b8f1a_stdout.txt").read_text()
#: The passes of the real run, each from its own "Routing N single-ended" line.
#: This run ripped nothing in its first pass, but its laps did; the loop that
#: prints the header is the same one.
PASSES = ["Routing " + p for p in re.split(r"^Routing (?=\d+ single)", REAL,
                                           flags=re.MULTILINE)[1:]]

LOG = "\n".join([
    "[1/4] Routing A (id=1)", "    Blocking obstacles: XA(1)",
    "[2/4 (1 failed)] Routing B (id=2)", "    Blocking obstacles: XB(1)",
    "[3/4 (2 ripped)] Routing C (id=3)", "    Blocking obstacles: XC(1)",
    "[4/4 (1 failed) (2 ripped)] Routing D (id=4)", "    Blocking obstacles: XD(1)",
])


def test_each_net_keeps_its_own_block():
    blocks = r._split_net_blocks(LOG)
    assert set(blocks) == {"A", "B", "C", "D"}
    for net, text in blocks.items():
        assert r._classify_block(text)["blockers"] == [f"X{net}"]


def test_progress_counts_the_nets_after_a_rip():
    se = krt_progress(LOG)["single_ended"]
    assert se == {"attempted": 4, "total": 4, "failed": 1, "last_net": "D"}
    assert krt_progress("[3/4 (2 ripped)] Routing C (id=3)\n")["single_ended"] == {
        "attempted": 3, "total": 4, "failed": 0, "last_net": "C"}


def test_a_recorded_pass_is_read_to_its_end():
    ripped = [p for p in PASSES if "ripped)] Routing" in p]
    assert len(ripped) >= 2
    for text in ripped:
        headers = re.findall(r"^\[.*\] Routing (\S+) ", text, re.MULTILINE)
        assert set(r._split_net_blocks(text)) == set(headers)
        se = krt_progress(text)["single_ended"]
        assert se["attempted"] == se["total"] == len(headers)
        assert se["last_net"] == headers[-1]
