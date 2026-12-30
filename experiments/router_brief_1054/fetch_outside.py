"""Fetch the outside boards of the backtest (#1054): open hardware that is not in PCBench.

``outside_candidates.json`` names each board by repository, commit and path. This downloads
it with its project, saves it in the KiCad 10 format where it is older, lets KiCad check the
person's routing after a zone refill, and writes ``outside.json``: the boards that can serve,
and why the others cannot. No board is stored in this repository.

    cd kicad_mcp
    .venv/bin/python ../experiments/router_brief_1054/fetch_outside.py --jobs 3
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path[:0] = [str(REPO / "kicad_mcp"), str(REPO / "kicad_mcp/scripts")]

import router_bench_corpus as corpus
from kicad_mcp.autorouter.dsn import find_kicad_python
from silkrein.core.cli import find_kicad_cli

#: Files older than this are saved again by KiCad 10 before they are read.
CURRENT = 20240108
MAX_MB = 40
_FACTS = """
import json, sys, pcbnew
b = pcbnew.LoadBoard(sys.argv[1])
box, mm = b.GetBoardEdgesBoundingBox(), pcbnew.ToMM
nets = {}
for p in b.GetPads():
    if p.GetNetCode() > 0:
        nets[p.GetNetCode()] = nets.get(p.GetNetCode(), 0) + 1
print(json.dumps({"layers": b.GetCopperLayerCount(), "parts": len(b.GetFootprints()),
    "size_mm": [round(mm(box.GetWidth()), 1), round(mm(box.GetHeight()), 1)],
    "pads": len(b.GetPads()), "connections": sum(n - 1 for n in nets.values()),
    "tracks": sum(t.Type() != pcbnew.PCB_VIA_T for t in b.GetTracks()),
    "vias": sum(t.Type() == pcbnew.PCB_VIA_T for t in b.GetTracks())}))
"""


def cache() -> Path:
    return corpus.cache_root() / "outside"


def url(b: dict, path: str) -> str:
    path = urllib.parse.quote(path)
    if b["source"].startswith("https://github.com/"):
        repo = b["source"].removeprefix("https://github.com/")
        return f"https://raw.githubusercontent.com/{repo}/{b['commit']}/{path}"
    return f"{b['source']}/-/raw/{b['commit']}/{path}"


def get(b: dict, path: str) -> bytes | None:
    for wait in (2, 5, 15, 40, 0):
        try:
            with urllib.request.urlopen(url(b, path), timeout=120) as r:
                return r.read()
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            if exc.code not in (429, 502, 503) or not wait:
                raise
            time.sleep(wait)
    return None


def prepare(b: dict, py: str) -> tuple[Path, str]:
    """The board and its project in the cache, and the hash of the board as published."""
    folder = cache() / b["id"]
    raw, pcb = folder / "raw" / "board.kicad_pcb", folder / "board.kicad_pcb"
    if not raw.exists():
        data = get(b, b["path"])
        if not data or not data.lstrip().startswith(b"(kicad_pcb"):
            raise ValueError("the path holds no KiCad board")
        raw.parent.mkdir(parents=True, exist_ok=True)
        for ext in (".kicad_pro", ".kicad_dru"):
            if side := get(b, b["path"].removesuffix(".kicad_pcb") + ext):
                raw.with_suffix(ext).write_bytes(side)
        raw.write_bytes(data)
    if not pcb.exists():
        text = raw.read_text(errors="replace")
        if int(re.search(r"\(version (\d+)", text[:400])[1]) >= CURRENT:
            shutil.copy(raw, pcb)
        else:
            subprocess.run([py, "-I", "-c", corpus._CONVERT, str(raw), str(pcb)], check=True,
                           capture_output=True, timeout=300)
            pcb.write_text(corpus.unique_zone_ids(pcb.read_text(), b["id"]))
        for ext in (".kicad_pro", ".kicad_dru"):
            if raw.with_suffix(ext).exists():
                shutil.copy(raw.with_suffix(ext), pcb.with_suffix(ext))
    return pcb, hashlib.sha256(raw.read_bytes()).hexdigest()


def facts(b: dict, py: str) -> dict:
    row = dict(b)
    try:
        pcb, row["sha256"] = prepare(b, py)
        row["own_project"] = pcb.with_name("raw").joinpath("board.kicad_pro").exists()
        got = subprocess.run([py, "-I", "-c", _FACTS, str(pcb)], check=True, text=True,
                             capture_output=True, timeout=180).stdout
        row |= json.loads(next(ln for ln in got.splitlines() if ln.startswith("{")))
        rep = pcb.with_suffix(".ref.json")
        if not rep.exists():
            subprocess.run([find_kicad_cli(), "pcb", "drc", "--refill-zones", "--format", "json",
                            "--severity-all", "-o", str(rep), str(pcb)], check=True,
                           capture_output=True, timeout=600)
        drc = json.loads(rep.read_text())
        row["human_unconnected"] = len(drc["unconnected_items"])
        row["human_errors"] = dict(Counter(v["type"] for v in drc["violations"]
                                           if v["severity"] == "error"))
        row["mb"] = round(pcb.stat().st_size / 1e6, 1)
    except (OSError, ValueError, StopIteration, subprocess.SubprocessError) as exc:
        row["error"] = f"{type(exc).__name__}: {exc}"[:160]
    return row


def why_not(f: dict, twins: set) -> str | None:
    if "error" in f:
        return f["error"]
    if f["mb"] > MAX_MB:
        return f"over {MAX_MB} MB"
    if "invalid_outline" in f["human_errors"]:
        return "no closed board outline"
    if f["human_unconnected"]:
        return f"the published routing leaves {f['human_unconnected']} connections open"
    if (f["parts"], f["connections"]) in twins:
        return "the same design is in the PCBench part of the corpus"
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--jobs", type=int, default=3)
    a = ap.parse_args()
    named = json.loads((HERE / "outside_candidates.json").read_text())
    twins = {(b["parts"], b["connections"])
             for b in json.loads((HERE / "corpus.json").read_text())["boards"]}
    py, keep, left = find_kicad_python(), [], list(named["left_out"])
    with ThreadPoolExecutor(a.jobs) as ex:
        for f in ex.map(lambda b: facts(b, py), named["boards"]):
            why = why_not(f, twins)
            print(f["id"], why or "ok", flush=True)
            if why:
                left.append({"board": f["id"], "source": f["source"], "why": why})
            else:
                keep.append(f)
    (HERE / "outside.json").write_text(json.dumps({"boards": keep, "left_out": left}, indent=1)
                                       + "\n")
    print(len(keep), "boards;", len(left), "left out")
    return 0


if __name__ == "__main__":
    sys.exit(main())
