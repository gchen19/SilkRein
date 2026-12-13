"""SR-2925: fanout_board alone on each built board + the per-cap census.

Usage: fan.py WORK TAG CONSENT(0|1) fx...
"""
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from capcensus import census
from kicad_mcp.autorouter.fanout_stage import fanout_board, public

W = Path(sys.argv[1]); tag = sys.argv[2]; consent = sys.argv[3] == "1"
PITCH = {"bga100_stm32f103": 0.8, "bga216_stm32f429_sdram": 0.8, "ufbga81_stm32u073_hdi": 0.5}
PROF = {"bga100_stm32f103": "jlcpcb_4layer", "bga216_stm32f429_sdram": "jlcpcb_6layer", "ufbga81_stm32u073_hdi": "jlcpcb_hdi_6layer"}
for fx in sys.argv[4:]:
    pcb = W / fx / "build" / f"{fx}.kicad_pcb"
    out = W / fx / f"fan_{tag}" / f"{fx}.kicad_pcb"
    t = time.time()
    r = fanout_board(pcb, out, allow_via_in_pad=consent, fab_profile=PROF[fx],
                     timeout_s=float(os.environ.get("FAN_TIMEOUT", 180)))  # SR-2949: loaded box
    placed = json.loads((W / fx / "build_result.json").read_text())["placement"]["decouplers_under"]["placed_refs"]
    c = census(out, placed, PITCH[fx])
    p = public(r)
    (out.parent / "fanout.json").write_text(json.dumps(p, indent=1, default=str))
    arr = [e for e in p["parts"] if e.get("kind") == "area_array"]
    print(fx, tag, round(time.time() - t, 1), "s", {k: p.get(k) for k in ("copper", "drc_errors_added_by_type", "unconnected_after")},
          [{k: e.get(k) for k in ("balls_to_escape", "escaped", "refused", "left_to_router", "by_method")} for e in arr], [{k: v for k, v in (e.get("backside_caps") or {}).items() if k in ("pads", "connected", "by_how")} for e in arr])
    print("  caps", {k: v for k, v in c.items() if k != "rows"})
    (out.parent / "capcensus.json").write_text(json.dumps(c, indent=1))
