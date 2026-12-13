#!/usr/bin/env python3
"""SR-3014 - SR-2995's field-boundary census (distinct signal ball nets per layer).

    cd kicad_mcp && PYTHONPATH=$PWD .venv/bin/python ../experiments/bga_layers_3014/census.py \
        <spec.json> <board.kicad_pcb> [...]
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "kicad_mcp"))

from kicad_mcp.authoring.pcb.bga_escape import report_bga_escape  # noqa: E402
from tests.test_bga_layers_routed_2995 import _signal_nets_crossing  # noqa: E402

spec = json.loads(Path(sys.argv[1]).read_text())
for p in map(Path, sys.argv[2:]):
    u = report_bga_escape(p, spec=spec)["parts"][0]
    c = _signal_nets_crossing(p, u["rows"], u["pitch_mm"])
    sig = {r["net"] for r in u["rows"] if not r["plane_net"]}
    print(json.dumps({"board": p.parent.name, "crossing": {k: len(v) for k, v in sorted(c.items())},
                      "distinct": len(set().union(*c.values())), "of": len(sig),
                      "on_two_layers": sorted(n for n in sig if sum(n in v for v in c.values()) > 1),
                      "not_crossing": sorted(sig - set().union(*c.values()))}))
