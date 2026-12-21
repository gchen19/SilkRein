"""Build each fixture's SHIPPED sheet (unmodified spec, sch_gd auto-select) and
record ERC, the netlist partition and the eyeball score: the baseline the
datasheet-shaped drawings are compared with.

    PYTHONPATH=<repo>/kicad_mcp python build_shipped.py <out_root>
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from common import FIXTURES, assert_tree, build, load_fixture_spec, run_erc

if __name__ == "__main__":
    print("kicad_mcp from", assert_tree())
    out_root = Path(sys.argv[1])
    for fx in sys.argv[2:] or FIXTURES:
        spec = load_fixture_spec(fx)
        t = time.time()
        res = build(spec, out_root / f"{fx}_shipped", fx)
        sch = out_root / f"{fx}_shipped" / f"{fx}.kicad_sch"
        print(fx, "built in", round(time.time() - t, 1), "s", sch.is_file())
        np = res.get("netlist_partition")
        print(" netlist_partition:", json.dumps(np, default=str)[:400])
        print(" erc:", run_erc(sch))
