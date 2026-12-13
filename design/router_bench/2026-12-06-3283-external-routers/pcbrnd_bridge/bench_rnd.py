"""Drive scripts/router_bench.py with the pcb-rnd arms added (scratch)."""
import sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, "~/SilkRoute/kicad_mcp/scripts")
import router_bench as rbench
import arms

_orig = rbench.engine_table

def engine_table(a):
    t = _orig(a)
    t["rnd_auto_nc"] = lambda pre, routed, ctx: arms.route_rnd_nc(pre, routed, ctx, a.timeout)
    for arm in arms.METHODS:
        t[arm] = (lambda arm: lambda pre, routed, ctx: arms.route_rnd(pre, routed, ctx, a.timeout, arm=arm))(arm)
    return t

rbench.engine_table = engine_table
if __name__ == "__main__":
    sys.exit(rbench.main(sys.argv[1:]))
