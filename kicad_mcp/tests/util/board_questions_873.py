"""What ``test_file_queries_873`` asks a board, and how KiCad's own answers were recorded.

The recorded answers are the live queries' (``pcb_path`` left out), so they hold what
KiCad says, not what this repository computes from the file. To record them again: open a
board of the test's fixture folder in KiCad's PCB Editor with the API server on
(Preferences, Plugins), then from ``kicad_mcp/``::

    .venv/bin/python -m tests.util.board_questions_873 <the board's path>
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

#: A corner of a pour, the middle of it (no edge near), a hole in it, its rim over that
#: hole, a rule area, a strip of tracks, a part, everything.
REGIONS = ((8, 38, 4, 4), (12, 41, 2, 2), (28, 49, 2, 2), (19, 49, 2, 2), (62, 42, 1, 1),
           (9, 29, 26, 3), (19, 8, 2, 2), (113, 44, 1, 1), (-500, -500, 2000, 2000))


def ask(pcb_path: Path | None) -> dict[str, dict]:
    """Every question, by name; ``None`` asks the board open in KiCad."""
    from silkrein.core import queries as q
    out = {"summary": q.board_summary(run_drc=False, pcb_path=pcb_path),
           "footprints": q.find_footprints(pcb_path=pcb_path),
           "footprints on F.Cu": q.find_footprints(layer="F.Cu", pcb_path=pcb_path),
           "footprints in a corner": q.find_footprints(in_rect_mm=[0, 0, 50, 12],
                                                       pcb_path=pcb_path)}
    out |= {f"net {n}": q.describe_net(n, pcb_path=pcb_path) for n in ("SIG", "GND")}
    out |= {f"region {r}": q.describe_region(*r, pcb_path=pcb_path) for r in REGIONS}
    return out


if __name__ == "__main__":
    pcb = Path(sys.argv[1])
    answers = ask(None)
    assert all(a["ok"] and a["source"] == "live" for a in answers.values()), answers
    rows = ",\n".join(f"{json.dumps(k)}: {json.dumps(v)}" for k, v in answers.items())
    pcb.with_suffix(".kicad.json").write_text("{\n" + rows + "\n}\n")
