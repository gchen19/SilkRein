"""SR-1883 — route one placed board with the production router and grade it.

usage: route_and_grade.py <placed_dir> <routed_dir> <name> [engine=best]

One Freerouting user at a time: takes ``flock /tmp/silkroute-freerouting.lock``
and waits out any foreign Freerouting java before starting. The project's
``.kicad_pro`` / ``.kicad_dru`` are restored from the placed copy after routing
(SR-1864: the cooperative finish rewrites them), so the DRC below grades against
the ORIGINAL rules. Writes ``<routed_dir>/grade.json`` and prints it.
"""
from __future__ import annotations

import fcntl
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

# SR-2971: Freerouting's pass-cap memo is box-wide history keyed on the DSN — a board
# routed before runs capped and leaves its finish more time. Comparisons pin it off.
os.environ["SILKROUTE_FR_PASS_CAPS"] = "off"

src, dst, name = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
engine = sys.argv[4] if len(sys.argv) > 4 else "best"
LOCK = "/tmp/silkroute-freerouting.lock"

if dst.exists():
    shutil.rmtree(dst)
shutil.copytree(src, dst)
pcb = dst / f"{name}.kicad_pcb"


def drc(board: Path, tag: str) -> dict:
    rep = board.parent / f"drc_{tag}.json"
    subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "--severity-error", "--refill-zones",
                    "-o", str(rep), str(board)], capture_output=True, text=True, timeout=900)
    d = json.loads(rep.read_text())
    kinds: dict[str, int] = {}
    for v in d.get("violations", []):
        kinds[v["type"]] = kinds.get(v["type"], 0) + 1
    return {"errors": sum(kinds.values()), "by_kind": kinds, "unconnected": len(d.get("unconnected_items", []))}


def foreign_fr() -> bool:
    """A Freerouting JVM is running. Match the java EXECUTABLE (``pgrep -x``),
    not any command line that mentions java: a shell wrapper whose text holds
    ``FREEROUTING_JAVA=…/java && flock <this lock> …`` is a job WAITING for the
    lock this process holds, and counting it deadlocks both (SR-1906 run)."""
    ps = subprocess.run(["pgrep", "-ax", "java"], capture_output=True, text=True).stdout
    return any("freerouting" in line.lower() and ".jar" in line.lower() for line in ps.splitlines())


before = drc(pcb, "placed")
out = {"name": name, "engine": engine, "placed": before}
if before["errors"]:
    out["verdict"] = "not legal before routing — not routed"
else:
    with open(LOCK, "w") as lk:
        t_wait = time.time()
        fcntl.flock(lk, fcntl.LOCK_EX)
        while foreign_fr():
            time.sleep(15)
        out["waited_s"] = round(time.time() - t_wait, 1)
        from kicad_mcp.tools import routing
        t = time.time()
        r = routing.autoroute(str(pcb), out_pcb=str(pcb), engine=engine, timeout_s=1200)
        out["route_s"] = round(time.time() - t, 1)
    (dst / "route.json").write_text(json.dumps(r, indent=1, default=str))
    for ext in (".kicad_pro", ".kicad_dru"):
        orig = src / f"{name}{ext}"
        if orig.exists():
            shutil.copy(orig, dst / f"{name}{ext}")
    coop = r.get("cooperative") or {}
    out["route"] = {"ok": r.get("ok"), "engine_chosen": r.get("engine_chosen"),
                    "fr_unrouted": coop.get("fr_unrouted"), "coop_stage": coop.get("stage"),
                    "coop_adopted": coop.get("adopted"),
                    "engines": {k: {kk: v.get(kk) for kk in ("unconnected", "errors", "vias") if isinstance(v, dict)}
                                for k, v in (r.get("engines") or {}).items()} if isinstance(r.get("engines"), dict) else r.get("engines")}
    out["routed"] = drc(pcb, "routed")
    text = pcb.read_text()
    out["vias"] = len(re.findall(r"^\s*\(via\s", text, re.M))
    seg = re.findall(r"\(segment\s+\(start\s+([-\d.]+)\s+([-\d.]+)\)\s+\(end\s+([-\d.]+)\s+([-\d.]+)\)", text)
    out["segments"] = len(seg)
    out["track_mm"] = round(sum(math.dist((float(a), float(b)), (float(c), float(d))) for a, b, c, d in seg), 1)
    out["primary"] = out["routed"]["unconnected"] + out["routed"]["errors"]
(dst / "grade.json").write_text(json.dumps(out, indent=1, default=str))
print(json.dumps(out, default=str))
