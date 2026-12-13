"""SR-1777 — the parity gate: every fixture must emit, on the shipped schematic
path, a sheet whose kicad-cli netlist partitions equal the spec's.

One fresh interpreter per fixture (``--one``), N in parallel. Records parity,
ERC error kinds, wall time and the lever-selection report — never a render,
never a diagnose lex (TEST emits are sealed; see README).

    python parity.py --jobs 4 --out data/parity.jsonl        # resumable
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
KICAD_CLI = "kicad-cli"


def partitions(spec: dict, sch: Path) -> dict:
    xml = sch.with_suffix(".net.xml")
    subprocess.run([KICAD_CLI, "sch", "export", "netlist", "--format", "kicadxml",
                    "-o", str(xml), str(sch)], check=True, capture_output=True, timeout=300)
    refs = {p["ref"] for p in spec["parts"]}
    emitted = set()
    for net in ET.parse(xml).findall(".//net"):
        nodes = frozenset((n.get("ref"), str(n.get("pin")))
                          for n in net.findall("node") if n.get("ref") in refs)
        if len(nodes) >= 2:
            emitted.add(nodes)
    wanted = {frozenset((r, str(p)) for r, p in n["nodes"])
              for n in spec["nets"] if len(n["nodes"]) >= 2}
    return {"total": len(wanted), "matched": len(wanted & emitted),
            "extra": len(emitted - wanted),
            "missing_examples": [sorted(x)[:4] for x in list(wanted - emitted)[:3]]}


def erc(sch: Path) -> dict:
    rpt = sch.with_suffix(".erc.json")
    subprocess.run([KICAD_CLI, "sch", "erc", "--format", "json", "--severity-error",
                    "-o", str(rpt), str(sch)], check=False, capture_output=True, timeout=300)
    kinds: dict[str, int] = {}
    for sheet in json.loads(rpt.read_text()).get("sheets", []):
        for v in sheet.get("violations", []):
            kinds[v.get("type")] = kinds.get(v.get("type"), 0) + 1
    return kinds


def one(name: str, emit_root: Path) -> dict:
    try:                                     # main after SR-1732
        from kicad_mcp.authoring.sch.entry import build_sch
        _kw = {}
    except ImportError:                      # the pre-SR-1732 tree SR-1777 was carved on
        from kicad_mcp.authoring.sch.legacy_emit import build_sch
        _kw = {"strict_footprints": False}
    spec = json.loads((HERE / "fixtures" / name / "spec.json").read_text())
    out = emit_root / name / f"{name}.kicad_sch"
    out.parent.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    res = build_sch(spec, out, preserve_edits=False, engine="sch_gd", **_kw)
    dt = time.time() - t0
    sel = json.loads(json.dumps(res.get("lever_selection"), default=str))
    motifs = json.loads(json.dumps(res.get("layer2"), default=str))
    row = {"name": name, "seconds": round(dt, 1), **partitions(spec, out), "erc": erc(out),
           "lever_selection": sel, "layer2": motifs}
    row["parity"] = row["matched"] == row["total"] and row["extra"] == 0
    return row


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--one")
    ap.add_argument("--emit-root", type=Path, default=HERE / "emits")
    ap.add_argument("--out", type=Path, default=HERE / "data" / "parity.jsonl")
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--manifest", type=Path, default=HERE / "manifest.json")
    ap.add_argument("--timeout", type=int, default=3 * 3600)
    a = ap.parse_args()
    if a.one:
        print("ROW " + json.dumps(one(a.one, a.emit_root)))
        return
    import kicad_mcp
    print("kicad_mcp from", kicad_mcp.__path__, flush=True)
    manifest = json.loads(a.manifest.read_text())
    done = set()
    if a.out.exists():
        done = {json.loads(l)["name"] for l in a.out.read_text().splitlines() if l.strip()}
    todo = [r for r in manifest["fixtures"] if r["name"] not in done]
    todo.sort(key=lambda r: (r["split"] != "dev", -r["pins"]))   # DEV first, longest first
    a.out.parent.mkdir(parents=True, exist_ok=True)

    def run(r):
        t0 = time.time()
        try:
            p = subprocess.run([sys.executable, __file__, "--one", r["name"],
                                "--emit-root", str(a.emit_root)],
                               capture_output=True, text=True, timeout=a.timeout,
                               env=os.environ.copy())
            rows = [l[4:] for l in p.stdout.splitlines() if l.startswith("ROW ")]
            row = json.loads(rows[-1]) if rows else {
                "name": r["name"], "parity": False, "seconds": round(time.time() - t0, 1),
                "error": (p.stderr or "")[-1500:]}
        except subprocess.TimeoutExpired:
            row = {"name": r["name"], "parity": False, "error": f"timeout {a.timeout}s"}
        row["split"] = r["split"]
        with a.out.open("a") as f:
            f.write(json.dumps(row) + "\n")
        print(f"{row['split']:4s} {row['name']:64s} parity={row['parity']} "
              f"{row.get('matched')}/{row.get('total')} extra={row.get('extra')} "
              f"erc={sum((row.get('erc') or {}).values())} {row.get('seconds')}s "
              f"{(row.get('error') or '')[-160:]}", flush=True)
    with ThreadPoolExecutor(a.jobs) as ex:
        list(ex.map(run, todo))
    print("PARITY_DONE", flush=True)


if __name__ == "__main__":
    main()
