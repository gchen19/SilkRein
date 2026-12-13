"""SR-1814 — the E agent's own verification: build a spec, report netlist parity + ERC.

    python check.py <spec.json> <out_dir> [--name NAME]

Builds through the shipped emitter with ONE deterministic pass (an explicit
lever bypasses the lever sweep, which can take hours), then prints the spec
partitions matched, extra partitions, ERC error kinds, and the build report's
declined poses.
"""
import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sealed_large_1777"))
from parity import erc, partitions  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("spec", type=Path)
    ap.add_argument("out_dir", type=Path)
    ap.add_argument("--name", default="sheet")
    a = ap.parse_args()
    from kicad_mcp.authoring.sch.entry import build_sch
    spec = json.loads(a.spec.read_text())
    a.out_dir.mkdir(parents=True, exist_ok=True)
    out = a.out_dir / f"{a.name}.kicad_sch"
    t0 = time.time()
    res = build_sch(spec, out, preserve_edits=False, engine="sch_gd",
                    sch_gd_levers={"use_plan": True})
    par = partitions(spec, out)
    kinds = erc(out)
    report = {"sch": str(out), "seconds": round(time.time() - t0, 1),
              "parity": par["matched"] == par["total"] and par["extra"] == 0,
              **par, "erc_errors": kinds,
              "layer2": json.loads(json.dumps(res.get("layer2"), default=str))}
    print(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
