#!/usr/bin/env python3
"""SR-3014 — per open net, what KRT says holds it (one single-net KRT run each,
every other net's copper locked, plane layers forbidden). Read-only on the board.

    cd kicad_mcp && PYTHONPATH=$PWD .venv/bin/python ../experiments/bga_layers_3014/blockers.py \
        <board.kicad_pcb> NET [NET ...]
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path

from kicad_mcp.autorouter.routability import KiCadRoutingToolsBackend


def main(argv: list[str]) -> int:
    pcb, nets = Path(argv[0]).resolve(), argv[1:]
    be = KiCadRoutingToolsBackend()
    for net in nets:
        with tempfile.TemporaryDirectory(prefix="blk3014_") as td:
            src = Path(td) / pcb.name
            for ext in (".kicad_pcb", ".kicad_pro", ".kicad_dru"):
                if pcb.with_suffix(ext).exists():
                    shutil.copy(pcb.with_suffix(ext), src.with_suffix(ext))
            r = be.route_pcb(src, Path(td) / "out.kicad_pcb", nets=[net], locked_nets=[net],
                             options={}, timeout_s=600)
            s = (r.stats or {}).get("summary") or {}
            print(json.dumps({"net": net, "routed": s.get("routed_single"),
                              "failed": s.get("failed_single"),
                              "blockers": s.get("blockers"),
                              "boxed_in": [b.get("verdict") for b in s.get("boxed_in") or []]},
                             default=str), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
