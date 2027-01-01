"""``check_keep.py`` of #1054 with every stated distance an error, as on the agents' boards (#1257).

    keep_held.py <board name> ...

KiCad stops counting an error kind at 199, so the tracks are laid at most fifty at a time.
"""
from __future__ import annotations

import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "router_brief_1054/trial"),
                str(HERE.parents[1] / "kicad_mcp/scripts")]


FEW = 50


def one(job: tuple[str, int]) -> str:
    name, start = job
    import check_keep
    import grade
    from lay_out import STATED
    plain, every = grade.drc, check_keep.probes

    def drc(pcb: Path) -> dict:
        pro = json.loads(pcb.with_suffix(".kicad_pro").read_text())
        said = pro["board"]["design_settings"].setdefault("rule_severities", {})
        said |= dict.fromkeys(STATED, "error")
        pcb.with_suffix(".kicad_pro").write_text(json.dumps(pro))
        return plain(pcb)

    grade.drc = drc
    check_keep.probes = lambda p, by: every(p, by)[start:start + FEW]
    try:
        return check_keep.one(name)
    finally:
        grade.drc, check_keep.probes = plain, every


if __name__ == "__main__":
    with ProcessPoolExecutor(4) as pool:
        jobs = [(n, k) for n in sys.argv[1:] for k in range(0, 250, FEW)]
        for (_, start), line in zip(jobs, pool.map(one, jobs), strict=True):
            if start == 0 or line.count("0 errors of 0") < 2:  # a board without a probe is still named
                print(line, flush=True)
