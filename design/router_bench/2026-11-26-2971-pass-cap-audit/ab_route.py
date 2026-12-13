"""SR-2971 measurement: route one placed board twice per arm, the way an A/B
driver does (MCP ``routing.autoroute``, default options, cooperative finish).

arm ``memo``   — $SILKROUTE_FR_PASS_CAPS = a private, initially empty file:
                 models a box that has not routed this board yet, without
                 touching the shared ~/.cache memo. Route 2 sees route 1's entry.
arm ``pinned`` — inside fr_pass_cap.pinned("off"): the fix.

Usage: ab_route.py ARM REP SRC OUTDIR TIMEOUT
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

arm, rep, src, outdir, timeout = sys.argv[1], sys.argv[2], Path(sys.argv[3]), Path(sys.argv[4]), float(sys.argv[5])
out = outdir / f"{arm}{rep}"
out.mkdir(parents=True, exist_ok=True)
work = out / src.name
shutil.copy(src, work)
shutil.copy(src.with_suffix(".kicad_pro"), work.with_suffix(".kicad_pro"))

from kicad_mcp.autorouter import fr_pass_cap  # noqa: E402
from kicad_mcp.autorouter.freerouting import freerouting_busy  # noqa: E402
from kicad_mcp.tools import routing  # noqa: E402

while (busy := freerouting_busy()):
    print("waiting on foreign freerouting:", str(busy)[:160], flush=True)
    time.sleep(20)


def load1():
    return float(Path("/proc/loadavg").read_text().split()[0])


def copper(p: Path) -> str:
    items = []
    for m in re.finditer(r"\((segment|via|arc)\b.*?\(uuid [^)]*\)\s*\)", p.read_text(), re.S):
        s = re.sub(r"\(uuid [^)]*\)", "", m.group(0))
        s = re.sub(r"\s+", " ", s)
        st = re.search(r"\(start ([\d.\-]+ [\d.\-]+)\)", s)
        en = re.search(r"\(end ([\d.\-]+ [\d.\-]+)\)", s)
        if m.group(1) == "segment" and st and en:
            a, b = sorted([st.group(1), en.group(1)])
            s = re.sub(r"\(start [^)]*\)|\(end [^)]*\)", "", s) + f" {a}|{b}"
        items.append(s)
    return hashlib.sha256("\n".join(sorted(items)).encode()).hexdigest()[:10]


memo = outdir / "private_memo.json"
ctx = fr_pass_cap.pinned("off" if arm == "pinned" else memo)
l0 = load1()
t0 = time.time()
with ctx as st:
    r = routing.autoroute(str(work), out_pcb=str(work), timeout_s=timeout)
wall = round(time.time() - t0, 1)
(out / "route_result.json").write_text(json.dumps(r, indent=1, default=str))
row = {"arm": arm, "rep": rep, "fr_pass_caps": st, "load_start": l0, "load_end": load1(),
       "wall_s": wall, "pass_cap": r.get("pass_cap"), "partial": r.get("partial"),
       "timed_out": r.get("timed_out"), "unconnected_after": r.get("unconnected_after"),
       "drc_clean": r.get("drc_clean"),
       "budget_remaining_s": (r.get("budget") or {}).get("remaining_s"),
       "budget": r.get("budget"),
       "copper": copper(work) if work.exists() else None}
print(json.dumps(row, default=str), flush=True)
with open(outdir / "rows.jsonl", "a") as fh:
    fh.write(json.dumps(row, default=str) + "\n")
