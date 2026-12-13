"""SR-1777 — emit fixtures under an ARM (a sch_gd lever dict), for A/B against the
parity run's default emit ("rec"). Same row shape as parity.py plus ``arm``.

Run with PYTHONPATH pointing at the checkout whose code the arm tests.

    python arm_emit.py --arm pin_aware --levers '{"pin_aware_place": true}' \
        --split dev --jobs 4
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from parity import erc, partitions  # noqa: E402


def one(name: str, emit_root: Path, levers: dict) -> dict:
    import kicad_mcp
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
    res = build_sch(spec, out, preserve_edits=False,
                    sch_gd_levers=levers or None, engine="sch_gd", **_kw)
    row = {"name": name, "seconds": round(time.time() - t0, 1), **partitions(spec, out),
           "erc": erc(out), "code": list(kicad_mcp.__path__)[0],
           "lever_selection": json.loads(json.dumps(res.get("lever_selection"), default=str))}
    row["parity"] = row["matched"] == row["total"] and row["extra"] == 0
    return row


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--arm", required=True)
    ap.add_argument("--levers", default="{}")
    ap.add_argument("--one")
    ap.add_argument("--emit-root", type=Path)
    ap.add_argument("--split", choices=("dev", "test"), default="dev")
    ap.add_argument("--names", default="")
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--timeout", type=int, default=3 * 3600)
    a = ap.parse_args()
    levers = json.loads(a.levers)
    emit_root = a.emit_root or HERE / f"emits_{a.arm}"
    if a.one:
        print("ROW " + json.dumps(one(a.one, emit_root, levers)))
        return
    out = HERE / "data" / f"arm_{a.arm}.jsonl"
    manifest = json.loads((HERE / "manifest.json").read_text())
    want = set(filter(None, a.names.split(",")))
    todo = [r for r in manifest["fixtures"] if r["split"] == a.split
            and (not want or r["name"] in want)]
    done = set()
    if out.exists():
        done = {json.loads(l)["name"] for l in out.read_text().splitlines() if l.strip()}
    todo = sorted((r for r in todo if r["name"] not in done), key=lambda r: -r["pins"])

    def run(r):
        t0 = time.time()
        try:
            p = subprocess.run([sys.executable, __file__, "--arm", a.arm, "--levers", a.levers,
                                "--one", r["name"], "--emit-root", str(emit_root)],
                               capture_output=True, text=True, timeout=a.timeout,
                               env=os.environ.copy())
            rows = [l[4:] for l in p.stdout.splitlines() if l.startswith("ROW ")]
            row = json.loads(rows[-1]) if rows else {
                "name": r["name"], "parity": False, "seconds": round(time.time() - t0, 1),
                "error": (p.stderr or "")[-1500:]}
        except subprocess.TimeoutExpired:
            row = {"name": r["name"], "parity": False, "error": f"timeout {a.timeout}s"}
        row.update(split=r["split"], arm=a.arm, levers=levers)
        with out.open("a") as f:
            f.write(json.dumps(row) + "\n")
        print(f"{a.arm} {row['name']:64s} parity={row['parity']} {row.get('matched')}/"
              f"{row.get('total')} erc={sum((row.get('erc') or {}).values())} "
              f"{row.get('seconds')}s {(row.get('error') or '')[-300:]}", flush=True)
    with ThreadPoolExecutor(a.jobs) as ex:
        list(ex.map(run, todo))
    print("ARM_DONE", flush=True)


if __name__ == "__main__":
    main()
