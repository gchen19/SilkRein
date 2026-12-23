"""How the 15 boards of the ``pcbench-4l`` corpus were picked (#658).

No router result is read. ``facts`` measures every PCBench board with 4 or more
layers (KiCad 10 conversion, then KiCad's DRC of the human routing after a refill);
``select`` applies the rules below to those facts and writes the manifest.

    cd kicad_mcp
    S=../design/router_bench/2026-12-23-658-four-layer-corpus/select_boards.py
    .venv/bin/python $S facts --root <scratch dir> --out ../design/.../facts.jsonl
    .venv/bin/python $S select --facts ../design/.../facts.jsonl
"""
from __future__ import annotations

import argparse
import json
import math
import re
import subprocess
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
for p in (REPO / "kicad_mcp", REPO / "kicad_mcp/scripts"):
    sys.path.insert(0, str(p))

import router_bench_corpus as corpus  # noqa: E402

C = corpus.CORPORA[corpus.FOUR_LAYER]
MIN_LAYERS, MAX_PITCH_MM = 4, 0.65
CONNECTIONS = (80, 420)
#: KiCad 6 moved the net classes out of the board file into the ``.kicad_pro``, which
#: PCBench does not carry: a newer board would be graded under KiCad's defaults.
LAST_VERSION_WITH_RULES = 20171130
PER_TIER = 5
REFILL_TIMEOUT_S = 60

#: Runs in KiCad's own Python; prints one JSON object.
_MEASURE = r"""
import collections, json, math, sys, pcbnew
b = pcbnew.LoadBoard(sys.argv[1]); box = b.GetBoardEdgesBoundingBox()
names = [b.GetLayerName(x) for x in b.GetEnabledLayers().CuStack()]
nets, pitch, pads, seg = collections.Counter(), None, 0, collections.Counter()
for f in b.GetFootprints():
    at = []
    for q in f.Pads():
        pads += 1; at.append((q.GetNumber(), (q.GetPosition().x / 1e6, q.GetPosition().y / 1e6)))
        if q.GetNetname(): nets[q.GetNetname()] += 1
    if 6 <= len(at) <= 600:
        for i, (n, p) in enumerate(at):
            for m, r in at[:i]:
                d = math.dist(p, r)          # not between two pieces of one pin
                if m != n and d > 0.2 and (pitch is None or d < pitch): pitch = d
pours = [(z.GetNetname(), [b.GetLayerName(x) for x in z.GetLayerSet().CuStack()])
         for z in b.Zones() if not z.GetIsRuleArea() and z.GetNetname()]
print(json.dumps(dict(
    layers=b.GetCopperLayerCount(), size_mm=[round(box.GetWidth()/1e6, 1), round(box.GetHeight()/1e6, 1)],
    parts=len(b.GetFootprints()), pads=pads, connections=sum(n - 1 for n in nets.values()),
    min_pitch_mm=round(pitch, 2) if pitch else None,
    inner_pours=sum(1 for _, ls in pours if set(ls) & set(names[1:-1])), pours=len(pours))))
"""


def facts_of(folder: str, pcbs: Path, root: Path, py: str) -> dict:
    src = pcbs / folder / C.source_file
    meta = json.loads((pcbs / folder / "metadata.json").read_text())
    head = src.read_text(errors="replace")[:400]
    row = {"pcbench": folder, "source": meta.get("source"),
           "licenses": corpus.license_names(meta.get("licenses")), "sha256": corpus.sha256(src),
           "file_version": int((re.search(r"\(version (\d+)", head) or [0, 0])[1])}
    try:
        pcb = corpus.convert({"id": folder, **row}, root=root, kicad_python=py, corpus=C)
        got = subprocess.run([py, "-I", "-c", _MEASURE, str(pcb)], capture_output=True, text=True,
                             timeout=120, check=True).stdout
        row |= json.loads([ln for ln in got.splitlines() if ln.startswith("{")][-1])
        rep = pcb.with_suffix(".ref.json")
        subprocess.run(["kicad-cli", "pcb", "drc", "--refill-zones", "--format", "json",
                        "--severity-all", "-o", str(rep), str(pcb)], capture_output=True,
                       timeout=REFILL_TIMEOUT_S, check=False)
        drc = json.loads(rep.read_text())
        row["human_unconnected"] = len(drc["unconnected_items"])
        row["human_errors"] = dict(Counter(v["type"] for v in drc["violations"]
                                           if v["severity"] == "error"))
    except Exception as exc:
        row["error"] = type(exc).__name__
    return row


def why_not(f: dict) -> str | None:
    if "error" in f:
        return "KiCad does not convert, refill or check it"
    if f["layers"] < MIN_LAYERS:
        return "fewer than 4 copper layers in the file"
    if f["file_version"] > LAST_VERSION_WITH_RULES:
        return "the file does not carry the designer's net classes"
    if "invalid_outline" in f["human_errors"]:
        return "no closed board outline"
    if f["human_unconnected"]:
        return "the human routing leaves connections open"
    if not f["inner_pours"]:
        return "no pour on an inner layer"
    if f["min_pitch_mm"] is None or f["min_pitch_mm"] > MAX_PITCH_MM:
        return f"no part with a pad pitch of {MAX_PITCH_MM} mm or less"
    if not CONNECTIONS[0] <= f["connections"] <= CONNECTIONS[1]:
        return f"not between {CONNECTIONS[0]} and {CONNECTIONS[1]} connections"
    return None


def select(facts: list[dict]) -> tuple[list[dict], Counter]:
    """The picked boards, in size order with their tier, and why the others are not."""
    out: Counter = Counter()
    left: list[dict] = []
    repos, twins = set(), set()
    for f in sorted(facts, key=lambda f: (-f.get("connections", 0), f["pcbench"])):
        why = why_not(f)
        if why is None:
            repo = (f["source"] or f["pcbench"]).lower().rstrip("/")
            twin = (tuple(f["size_mm"]), f["parts"])
            if repo in repos or twin in twins:       # the biggest board of each is kept
                why = "a bigger board of the same repository, or a copy of the design, is in"
            repos.add(repo)
            twins.add(twin)
        if why:
            out[why] += 1
        else:
            left.append(f)
    left.reverse()
    out["not picked: enough boards of that size"] = len(left) - 3 * PER_TIER
    third = len(left) / 3
    picked = []
    for n, tier in enumerate("ABC"):
        group = left[math.ceil(n * third):math.ceil((n + 1) * third)]
        step = (len(group) - 1) / (PER_TIER - 1)
        picked += [{**group[round(k * step)], "tier": tier} for k in range(PER_TIER)]
    return picked, out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    fa = sub.add_parser("facts")
    fa.add_argument("--root", type=Path, required=True, help="where converted boards go")
    fa.add_argument("--out", type=Path, required=True)
    se = sub.add_parser("select")
    se.add_argument("--facts", type=Path, required=True)
    se.add_argument("--out", type=Path, default=C.manifest)
    a = ap.parse_args()
    if a.cmd == "facts":
        from kicad_mcp.autorouter.dsn import find_kicad_python
        py, pcbs = find_kicad_python(), corpus.ensure_pcbench()
        a.root.mkdir(parents=True, exist_ok=True)
        if not (a.root / "PCBench").exists():        # one checkout, converted boards apart
            (a.root / "PCBench").symlink_to(pcbs.parent)
        folders = sorted(m.parent.name for m in pcbs.glob("*/metadata.json")
                         if (json.loads(m.read_text()).get("layers") or 0) >= MIN_LAYERS)
        with ThreadPoolExecutor(4) as pool, a.out.open("w") as fh:
            for row in pool.map(lambda f: facts_of(f, pcbs, a.root, py), folders):
                fh.write(json.dumps(row) + "\n")
        return 0
    picked, out = select([json.loads(ln) for ln in a.facts.read_text().splitlines()])
    keep = ("source", "licenses", "layers", "sha256", "size_mm", "parts", "connections",
            "min_pitch_mm")
    a.out.write_text(json.dumps({
        "corpus": C.name,
        "about": ("15 PCBench boards (MIT) with 4 or more copper layers, a poured inner layer and "
                  "a fine-pitch part (#658). Board files are NOT redistributed: fetch them with "
                  "router_bench_corpus.py prepare --corpus pcbench-4l."),
        "pcbench_url": corpus.PCBENCH_URL, "pcbench_commit": corpus.PCBENCH_COMMIT,
        "boards": [{"id": p["pcbench"], "tier": p["tier"], "pcbench": p["pcbench"],
                    **{k: p[k] for k in keep}} for p in picked]}, indent=1) + "\n")
    for why, n in out.most_common():
        print(f"{n:4}  {why}")
    for p in picked:
        print(p["tier"], p["connections"], p["pcbench"], p["size_mm"], p["min_pitch_mm"],
              p["layers"], p["licenses"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
