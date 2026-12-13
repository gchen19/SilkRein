"""SR-3031 — buy one slice of the remaining planted pairs under a hard total cap.

usage: buy_3031.py <out> <board> <std|mir|both> <judge[,judge]> [--pairs ID ...] [--tiles] [--dry-run]
                   --key-file F [--cap 9.50]

`judge` is opus | sonnet | fable. A slice is some pairs of one board for some judges; `judge_api.py`
has no pair filter, so the slice is a directory of symlinks to the composed pair PNGs with a manifest
of just those pairs, judged into the board's ordinary <out>/judging/<board>/<std|mir>/batch1 (ballots
already there are never re-bought). The skill's STD and MIR panels fix which order each judge sees in
which run: Opus and Fable unmirrored in STD, Sonnet unmirrored in MIR.

--max-usd of every run is what is left of the cap (the sum of every api_run.json under <out>/judging
subtracted from it), halved when both orders go out at once, rounded down to a cent: the worst case
of what is submitted can never take the total over the cap.
"""
import argparse
import json
import math
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
JUDGE_API = HERE.parent / "authoring_ab_1792" / "harness" / "judge_api.py"
MODEL = {"opus": ("j1", "claude-opus-5-5"), "sonnet": ("j2", "claude-sonnet-5-5"), "fable": ("j3", "claude-fable-5-1")}
MIRRORED_IN = {"std": {"j2"}, "mir": {"j1", "j3"}}      # the skill's STD / MIR panels


def spent(out: Path) -> float:
    return sum(b["usd"] for f in out.glob("judging/*/*/batch1/api_run.json") for b in json.loads(f.read_text())["ballots"])


def in_flight(out: Path) -> list:
    return sorted(out.glob("judging/*/*/batch1/api_state.json"))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("out"); ap.add_argument("board"); ap.add_argument("run", choices=("std", "mir", "both"))
    ap.add_argument("judges")
    ap.add_argument("--pairs", nargs="*")
    ap.add_argument("--tiles", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--key-file")
    ap.add_argument("--cap", type=float, default=9.50)
    a = ap.parse_args(argv)
    out = Path(a.out).resolve()
    if in_flight(out):
        raise SystemExit(f"a submitted batch is not collected yet, its cost is unknown: {in_flight(out)}")
    batch = out / "pairs" / a.board / "batch1"
    manifest = json.loads((batch / "manifest.json").read_text())
    pairs = a.pairs or sorted(manifest)
    if set(pairs) - set(manifest):
        raise SystemExit(f"not in the batch: {sorted(set(pairs) - set(manifest))}")
    runs = ("std", "mir") if a.run == "both" else (a.run,)
    left = a.cap - spent(out)
    share = math.floor(left / len(runs) * 100) / 100
    print(f"spent ${spent(out):.4f}, left ${left:.4f}, --max-usd {share:.2f} per run", flush=True)
    procs = []
    for run in runs:
        sl = out / "slices" / a.board / f"{run}_{a.judges.replace(',', '+')}_{len(pairs)}_{pairs[0]}"
        sl.mkdir(parents=True, exist_ok=True)
        (sl / "manifest.json").write_text(json.dumps({p: manifest[p] for p in pairs}, indent=1))
        for p in pairs:
            for name in (f"{p}.png", f"{p}_m.png"):
                if not (sl / name).exists():
                    os.symlink(batch / name, sl / name)
        spec = ",".join(f"{j}{'_mirrored' if j in MIRRORED_IN[run] else ''}={m}" for j, m in (MODEL[x] for x in a.judges.split(",")))
        cmd = [sys.executable, str(JUDGE_API), str(sl), "--out", str(out / "judging" / a.board / run / "batch1"),
               "--judges", spec, "--max-usd", f"{share:.2f}"]
        cmd += ["--key-file", a.key_file] if a.key_file else []
        cmd += ["--tiles"] if a.tiles else []
        cmd += ["--dry-run"] if a.dry_run else []
        procs.append((run, subprocess.Popen(cmd)))
    rc = max(p.wait() for _, p in procs)
    print(f"spent ${spent(out):.4f} of ${a.cap:.2f}", flush=True)
    return rc


if __name__ == "__main__":
    sys.exit(main())
