"""SR-3016: KRT bga_fanout run DIRECTLY on x-shifted copies of a built board.

The KRT command line is captured once from fanout_board (cached as
OUT_DIR/cmd.json), then KRT is re-run on each shifted copy, so a sweep costs
one KRT run per offset and no judging. KRT_SCRIPT=<.../py_router/bga_fanout.py>
runs another KRT checkout with the same arguments (the before/after A/B);
FAB sets the fab profile (default jlcpcb_6layer).

Usage (from kicad_mcp/):
  PYTHONPATH=$PWD .venv/bin/python ../experiments/backside_caps_2925/krt_direct_3016.py \
      BUILD_DIR OUT_DIR dx ...
"""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from kicad_mcp.autorouter import fanout_stage as fs
sys.path.insert(0, str(Path(__file__).resolve().parent))
from shift_fanout_3001 import shifted  # noqa: E402

build, out = Path(sys.argv[1]), Path(sys.argv[2])
pcb = next(build.glob("*.kicad_pcb"))
captured = {}
real_run = subprocess.run
def fake(cmd, *a, **k):
    if isinstance(cmd, list) and any(str(c).endswith("bga_fanout.py") for c in cmd):
        captured["cmd"] = [str(c) for c in cmd]
        raise subprocess.TimeoutExpired(cmd, 0)
    return real_run(cmd, *a, **k)
cache = out / "cmd.json"
if cache.exists():
    captured = json.loads(cache.read_text())
else:
    out.mkdir(parents=True, exist_ok=True)
    fs.subprocess.run = fake
    d = out / "cap"; (d / "fan").mkdir(parents=True, exist_ok=True)
    for side in build.glob(pcb.stem + ".kicad_*"):
        shutil.copy(side, d / side.name)
    fs.fanout_board(d / pcb.name, d / "fan" / pcb.name, allow_via_in_pad=True,
                    fab_profile=os.environ.get("FAB", "jlcpcb_6layer"), timeout_s=1200)
    fs.subprocess.run = real_run
    cache.write_text(json.dumps(captured))
cmd = captured["cmd"]
for a in sys.argv[3:]:
    dx = float(a)
    d = out / f"dx{dx:+.3f}"; d.mkdir(parents=True, exist_ok=True)
    for side in build.glob(pcb.stem + ".kicad_*"):
        if side.suffix != ".kicad_pcb":
            shutil.copy(side, d / side.name)
    src = d / pcb.name
    src.write_text(shifted(pcb.read_text(), dx, 0.0))
    c = list(cmd); c[2] = str(src); c[c.index("--output") + 1] = str(d / "out.kicad_pcb")
    if os.environ.get("KRT_SCRIPT"):
        c[1] = os.environ["KRT_SCRIPT"]
    p = real_run(c, capture_output=True, text=True, stdin=subprocess.DEVNULL)
    (d / "stdout.txt").write_text(p.stdout + p.stderr)
    s = fs._krt_summary(p.stdout)
    print(json.dumps({"dx": dx, "req": s.get("requested"), "esc": s.get("escaped"),
                      "unesc": s.get("unescaped_nets")}), flush=True)
