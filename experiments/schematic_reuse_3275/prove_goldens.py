"""SR-3275 — pinned and kept against the full search, on the golden fixtures.

For one fixture, in ONE process and one fresh directory, through ``build_sch`` under
the ``auto`` policy:

  1. first build: no record, so the full search writes the sheet;
  2. the record's ``file`` entry is dropped, so the second build cannot keep the
     sheet and rebuilds it — from the recorded combo (``pinned``) where a selection
     ran, by the same single pass where the size gate skipped it;
  3. third build: ``kept``.

The row holds the three sheet hashes, how each build was answered, the pipeline
passes of each, and whether the result dicts agree (less ``schematic_reuse`` and the
``work_bound`` ledger, which describes the work that ran).

    PYTHONPATH=<tree>/kicad_mcp <venv>/bin/python prove_goldens.py --all --jobs 6 \
        --out results/goldens.jsonl          # one subprocess per fixture
    PYTHONPATH=<tree>/kicad_mcp <venv>/bin/python prove_goldens.py --one NAME
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

TIMEOUT_S = int(os.environ.get("SR3275_TIMEOUT_S", "2400"))


def one(name: str) -> dict:
    import kicad_mcp  # noqa: F401 — puts the packages on the path
    from kicad_mcp.authoring.sch.entry import build_sch
    from silkroute.schematic.authoring.sch import sheet_reuse
    from silkroute.schematic.authoring.sch_gd import run_stats
    from silkroute.schematic.authoring.sch_gd.verification import golden
    spec = golden.load_spec(name)
    sch = os.path.join(tempfile.mkdtemp(prefix="sr3275_"), "s.kicad_sch")
    record = sheet_reuse.record_path(sch)
    row = {"fixture": name, "parts": len(spec.get("parts", ())), "builds": []}
    results = []
    with sheet_reuse.policy("auto"):
        for step in range(3):
            if step == 1:
                rec = json.loads(record.read_text())
                rec.pop("file")
                record.write_text(json.dumps(rec))
            t0, c0 = time.perf_counter(), sum(os.times()[:4])
            with run_stats.collecting() as stats:
                res = build_sch(spec, sch, preserve_edits=False)
            row["builds"].append({
                "how": res["schematic_reuse"]["how"],
                "sha": hashlib.sha256(open(sch, "rb").read()).hexdigest()[:16],
                "passes": int(stats.get("pipeline_runs", 0)),
                "cpu_s": round(sum(os.times()[:4]) - c0, 1),
                "wall_s": round(time.perf_counter() - t0, 1)})
            results.append({k: v for k, v in res.items()
                            if k not in ("schematic_reuse", "work_bound")})
    sel = results[0].get("lever_selection") or {}
    row["selection_ran"] = bool(sel.get("ran"))
    row["combo"] = sel.get("combo")
    row["same_bytes"] = len({b["sha"] for b in row["builds"]}) == 1
    dumps = [json.dumps(r, sort_keys=True, default=str) for r in results]
    row["same_result"] = dumps[0] == dumps[1] == dumps[2]
    row["load"] = round(os.getloadavg()[0], 1)
    return row


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--one")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--names", nargs="*")
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--out")
    a = ap.parse_args()
    if a.one:
        print("ROW " + json.dumps(one(a.one)))
        return
    import kicad_mcp  # noqa: F401
    from silkroute.schematic.authoring.sch_gd.verification import golden
    names = a.names or golden.list_fixtures()
    done = set()
    if a.out and os.path.exists(a.out):
        done = {json.loads(ln)["fixture"] for ln in open(a.out) if ln.strip()}

    def run(name: str) -> dict:
        try:
            proc = subprocess.run(
                [sys.executable, "-W", "ignore", __file__, "--one", name],
                capture_output=True, text=True, timeout=TIMEOUT_S, check=False)
        except subprocess.TimeoutExpired:
            return {"fixture": name, "timeout_s": TIMEOUT_S}
        rows = [ln[4:] for ln in proc.stdout.splitlines() if ln.startswith("ROW ")]
        return json.loads(rows[-1]) if rows else {
            "fixture": name, "error": proc.stderr.strip().splitlines()[-1:]}

    with ThreadPoolExecutor(a.jobs) as pool:
        for row in pool.map(run, [n for n in names if n not in done]):
            if a.out:
                with open(a.out, "a") as fh:
                    fh.write(json.dumps(row) + "\n")
            b = row.get("builds") or []
            print(row["fixture"], [x["how"] for x in b], [x["passes"] for x in b],
                  "same bytes:", row.get("same_bytes"), "same result:",
                  row.get("same_result"), row.get("error") or row.get("timeout_s") or "",
                  flush=True)


if __name__ == "__main__":
    main()
