#!/usr/bin/env python3
"""Turn the gate runs in ``predictions/raw/`` into ``predictions.json``, and hash
everything the result depends on into ``frozen.json``. Run once, before ordering.

    python freeze.py --commit <the commit whose source the gate runs used>

Stops if a nominal run was not on the exact board file in ``boards/``, if the runs
used different source or solver builds, or if that source is not the commit's.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess

import numpy as np

from analyze import DESIGNS, HERE, WINDOW_HZ, read_sweep, sha256

RAW = HERE / "predictions" / "raw"
FROZEN = ["predictions.json", "PREREGISTRATION.md", "PROTOCOL.md", "analyze.py"]
FROZEN_GLOBS = ["predictions/raw/*.json", "boards/*.json", "boards/*.kicad_pcb", "boards/*.kicad_pro",
                "boards/*.kicad_dru", "fab/**/*.*"]


def one(values: set, what: str) -> str:
    if len(values) != 1:
        msg = f"runs disagree on {what}: {values}"
        raise SystemExit(msg)
    return next(iter(values))


def commit_source_hash(commit: str) -> str:
    """``run_gate.source_hash`` of a commit's tree."""
    def git(*args: str) -> bytes:
        return subprocess.run(["git", "-C", str(HERE.parents[1]), *args], capture_output=True,
                              check=True).stdout
    names = [n for n in git("ls-tree", "-r", "--name-only", commit, "packages").decode().split("\n")
             if n.endswith(".py") and n.split("/")[2] == "src"]
    h = hashlib.sha256()
    for n in sorted(names, key=lambda n: n.split("/")):
        h.update(f"{n}\0".encode() + git("show", f"{commit}:{n}"))
    return h.hexdigest()


def sweep(run: dict) -> tuple[np.ndarray, np.ndarray]:
    """The graded sweep as ``(Hz, S11)``, inside the analysis window."""
    z = run["zin"]["antennas"]["AE1"]
    f, zin = np.array(z["freq_hz"]), np.array(z["re"]) + 1j * np.array(z["im"])
    keep = (f >= WINDOW_HZ[0]) & (f <= WINDOW_HZ[1])
    return f[keep], ((zin - 50) / (zin + 50))[keep]


def summary(run: dict) -> dict:
    v = run["verdict"]
    return {"resonance_hz": v["resonance"]["f_hz"], "resonance_kind": v["resonance"]["kind"],
            "resonance_s11_db": v["resonance"].get("s11_db"),
            "in_band_max_db": v["s11"]["in_band_max_db"], "in_band_min_db": v["coverage"]["min_db"],
            "bandwidth_hz": read_sweep(*sweep(run))["bw_hz"] or 0.0,
            "gate_in_band_bandwidth_hz": v["s11"]["bandwidth_at_bar_hz"],
            "passed": v["passed"], "reasons": v["reasons"], "engine": v["engine_health"]["verdict"],
            "solved_file_sha256": run["solved_file_sha256"]}


def check_prose(designs: dict) -> None:
    """Every dimension and prediction the pre-registration states is the recorded one."""
    text = (HERE / "PREREGISTRATION.md").read_text()
    dims = json.loads((HERE / "boards" / "boards.json").read_text())
    want = []
    for name, d in designs.items():
        mm = dims[name]["dims_mm"]
        want.append(f"| {mm['arm_mm']:.4f} | {mm['feed_offset_mm']:.4f} |")
        want.append(nominal_row(name, d))
        want += [sensitivity_row(name, k, v) for k, v in variants(d)]
    missing = [w for w in want if w not in text]
    if missing or "@@" in text:
        msg = "PREREGISTRATION.md does not state:\n" + "\n".join(missing)
        raise SystemExit(msg)


def variants(d: dict) -> list[tuple[str, dict]]:
    return [("as_ordered", d["as_ordered"]), *d["sensitivity"].items()]


def nominal_row(name: str, d: dict) -> str:
    return (f"| {name} | {d['resonance_hz'] / 1e9:.4f} | {d['in_band_max_db']:.2f} | "
            f"{d['in_band_min_db']:.2f} | {d['bandwidth_hz'] / 1e6:.0f} | "
            f"{'PASS' if d['passed'] else 'FAIL'} |")


def sensitivity_row(name: str, variant: str, v: dict) -> str:
    return (f"| {name} | {variant} | {v['resonance_hz'] / 1e9:.4f} | {v['in_band_max_db']:.2f} | "
            f"{v['bandwidth_hz'] / 1e6:.0f} | {'yes' if v['in_band_max_db'] <= -10 else 'no'} | "
            f"{'PASS' if v['passed'] else 'FAIL'} |")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--commit", required=True)
    commit = ap.parse_args().commit
    runs = {p.stem: json.loads(p.read_text()) for p in sorted(RAW.glob("*.json"))}
    source = one({r["product_source_sha256"] for r in runs.values()}, "the source tree")
    if source != commit_source_hash(commit):
        msg = f"the runs' source is not that of {commit}"
        raise SystemExit(msg)
    designs = {}
    for name in DESIGNS.values():
        board = sha256(HERE / "boards" / f"{name}.kicad_pcb")
        mine = {k.partition("__")[2]: r for k, r in runs.items() if k.startswith(name)}
        one({r["board_sha256"] for r in mine.values()} | {board}, f"the board file {name}")
        one({mine["nominal"]["solved_file_sha256"], board}, f"the solved file {name}")
        f, s = sweep(mine["nominal"])
        s_db = 20 * np.log10(np.abs(s))
        band = (f >= 2.4e9) & (f <= 2.4835e9)
        designs[name] = {
            "board_sha256": board, **summary(mine["nominal"]),
            "in_band_curve": [[round(a / 1e9, 6), round(b, 2)]
                              for a, b in zip(f[band], s_db[band], strict=True)],
            "as_ordered": summary(mine["as_ordered"]),
            "sensitivity": {k: summary(r) for k, r in mine.items() if k not in {"nominal", "as_ordered"}}}
    out = {"gate_call": one({json.dumps(r["gate_call"]) for r in runs.values()}, "the gate call"),
           "gate_module": one({r["gate_module"] for r in runs.values()}, "the gate module"),
           "gate_module_sha256": one({r["gate_module_sha256"] for r in runs.values()}, "the gate"),
           "product_commit": commit, "product_source_sha256": source,
           "openems_library_sha256": one({r["openems_library_sha256"] for r in runs.values()}, "openEMS"),
           "designs": designs}
    (HERE / "predictions.json").write_text(json.dumps(out, indent=1) + "\n")

    check_prose(designs)
    files = [HERE / n for n in FROZEN]
    files += [p for g in FROZEN_GLOBS for p in HERE.glob(g) if p.is_file()]
    table = {str(p.relative_to(HERE)): sha256(p) for p in sorted(set(files))}
    (HERE / "frozen.json").write_text(json.dumps({"files": table}, indent=1) + "\n")
    print(f"{len(table)} files frozen; frozen.json {sha256(HERE / 'frozen.json')}")
    for name, d in designs.items():
        for k, v in {"nominal": d, "as_ordered": d["as_ordered"], **d["sensitivity"]}.items():
            print(f"{name:14s} {k:14s} {v['resonance_hz'] / 1e9:.4f} GHz  {v['in_band_max_db']:7.2f} dB  "
                  f"bw {v['bandwidth_hz'] / 1e6:5.0f} MHz  {'PASS' if v['passed'] else 'FAIL'}  "
                  f"{v['engine']}")


if __name__ == "__main__":
    main()
