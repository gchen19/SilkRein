"""SR-1855 — posed-wire fidelity on the SR-1814 arm-E specs (the agent-posed sealed SR-1777 TEST sheets).

Each fixture's final agent spec (``experiments/arm_e_1814/runs/<split>/<name>/<name>.spec.json``) is
rebuilt exactly as the agent's own check built it (``build_sch``, ``engine="sch_gd"``,
``sch_gd_levers={"use_plan": True}`` — one deterministic pass), in a fresh interpreter per fixture.

usage (from the repo root, with the kicad_mcp venv):
    PYTHONPATH=kicad_mcp python experiments/mechanics_bench_1852/arm_e_posed.py --out DIR [--jobs 4] [--only NAME ...]

Columns (DIR/results.jsonl, one row per fixture):
  parity                 kicad-cli netlist partitions == the ORIGINAL sealed fixture spec's (verify_e.py's rule)
  erc                    ERC error kinds
  lex / lex_kinds        diagnose lex and its LETHAL/HARD kinds (bench.sheet_lex)
  poses / declined       result["draw"] counts
  posed_wires_rewritten  result["draw"]["rewritten_wires"]: posed segments a repair pass redrew; detail names them
  sch_sha                sha256 of the emitted sheet, to tell an unchanged emit from a changed one
"""
import argparse, hashlib, json, os, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ARM_E = HERE.parent / "arm_e_1814"
SL = HERE.parent / "sealed_large_1777"


def one(name, split, out_root):
    sys.path.insert(0, str(SL)); sys.path.insert(0, str(HERE))
    from parity import erc, partitions
    from bench import sheet_lex
    from kicad_mcp.authoring.sch.entry import build_sch
    spec = json.loads((ARM_E / "runs" / split / name / f"{name}.spec.json").read_text())
    orig = json.loads((SL / "fixtures" / name / "spec.json").read_text())
    out_dir = out_root / name; out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{name}.kicad_sch"
    t0 = time.time()
    res = build_sch(spec, out, preserve_edits=False, engine="sch_gd", sch_gd_levers={"use_plan": True})
    row = {"name": name, "split": split, "seconds": round(time.time() - t0, 1)}
    par = partitions(orig, out)
    row["parity"] = par["matched"] == par["total"] and par["extra"] == 0
    row["matched"], row["total"], row["extra"] = par["matched"], par["total"], par["extra"]
    row["erc"] = erc(out)
    row["lex"], row["lex_kinds"] = sheet_lex(str(out_dir))
    dr = res.get("draw") or {}
    c = dr.get("counts") or {}
    row["poses"], row["declined"] = c.get("posed"), (c.get("declined") or 0) + (c.get("not_reached") or 0)
    rw = dr.get("rewritten_wires") or []
    row["posed_wires_rewritten"] = sum(len(x["segments"]) for x in rw)
    row["posed_wires_detail"] = [(x["draw"], x["net"], len(x["segments"]), x["why"][:160]) for x in rw]
    row["sch_sha"] = hashlib.sha256(out.read_bytes()).hexdigest()[:16]
    return row


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--one"); ap.add_argument("--split", default="test")
    ap.add_argument("--out", type=Path, required=True); ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--only", nargs="*")
    a = ap.parse_args()
    if a.one:
        print("ROW " + json.dumps(one(a.one, a.split, a.out), default=str)); return
    import kicad_mcp
    print("kicad_mcp from", kicad_mcp.__path__, flush=True)
    names = sorted(d.name for d in (ARM_E / "runs" / a.split).iterdir()
                   if (d / f"{d.name}.spec.json").exists() and (not a.only or d.name in a.only))
    a.out.mkdir(parents=True, exist_ok=True)

    def run(n):
        p = subprocess.run([sys.executable, __file__, "--one", n, "--split", a.split, "--out", str(a.out)],
                           capture_output=True, text=True, env=os.environ.copy())
        rows = [l[4:] for l in p.stdout.splitlines() if l.startswith("ROW ")]
        row = json.loads(rows[-1]) if rows else {"name": n, "error": (p.stderr or "")[-1500:]}
        with (a.out / "results.jsonl").open("a") as f:
            f.write(json.dumps(row) + "\n")
        print(f"{n:60s} parity={row.get('parity')} lex={row.get('lex')} "
              f"rewritten={row.get('posed_wires_rewritten')} {row.get('seconds')}s {row.get('error', '')[-200:]}",
              flush=True)
    with ThreadPoolExecutor(a.jobs) as ex:
        list(ex.map(run, names))
    print("ARM_E_DONE", flush=True)


if __name__ == "__main__":
    main()
