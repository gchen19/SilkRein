"""SR-1642 A/B driver: control sheet vs tscircuit trace solver at fixed placement.

usage: ab_run.py OUT.jsonl CAP_UNITS [fixture ...]
"""
import json
import os
import re
import shutil
import sys
import time
import warnings
from pathlib import Path

warnings.filterwarnings("ignore")
sys.path.insert(0, str(Path(__file__).parent))
import ts_adapter as ta  # noqa: E402
from kicad_mcp import schematic_inspect as si  # noqa: E402
from kicad_mcp.authoring.sch_gd.verification.netlist import _run_cli_netlist, compare, parse_kicad_netlist  # noqa: E402

CTL = Path(os.environ["TS1642_CTL"])  # dir of control <fixture>.kicad_sch
ROOT = Path(os.environ.get("TS1642_OUT", Path(__file__).parent))
_W = re.compile(r'\(wire\s*\(pts\s*\(xy ([\d.\-]+) ([\d.\-]+)\)\s*\(xy ([\d.\-]+) ([\d.\-]+)\)\s*\)')


def wire_stats(txt):
    segs = [tuple(map(float, m)) for m in _W.findall(txt)]
    L = sum(abs(c - a) + abs(d - b) for a, b, c, d in segs)
    H = [(min(a, c), max(a, c), b) for a, b, c, d in segs if abs(b - d) < 1e-6]
    V = [(a, min(b, d), max(b, d)) for a, b, c, d in segs if abs(a - c) < 1e-6]
    X = sum(1 for x0, x1, y in H for x, y0, y1 in V if x0 + 1e-6 < x < x1 - 1e-6 and y0 + 1e-6 < y < y1 - 1e-6)
    return {"wire_mm": round(L, 1), "segs": len(segs), "x": X,
            "labels": txt.count("\t(label "), "glyphs": len(re.findall(r'lib_id "power:(?!PWR_FLAG)', txt)) - txt.count('(symbol (lib_id "power:')}


def score(path):
    p = si.score_schematic_report(str(path), lens="production")
    e = si.score_schematic_report(str(path), lens="eyeball")
    return p["lex"], e["lex"]


def parity(a, b):
    na = parse_kicad_netlist(_run_cli_netlist(a)[0])
    nb = parse_kicad_netlist(_run_cli_netlist(b)[0])
    ok1, d1 = compare(na, nb)
    ok2, d2 = compare(nb, na)
    return ok1 and ok2, (d1, d2)


def main():
    out, cap = Path(sys.argv[1]), float(sys.argv[2])
    names = sys.argv[3:] or sorted(p.stem for p in CTL.glob("*.kicad_sch"))
    tag = out.stem
    wd = ROOT / "runs" / tag
    wd.mkdir(parents=True, exist_ok=True)
    with out.open("a") as fh:
        for n in names:
            fwd = wd / n
            fwd.mkdir(exist_ok=True)
            ctl = fwd / "ctl.kicad_sch"
            shutil.copy(CTL / f"{n}.kicad_sch", ctl)
            row = {"fixture": n, "cap_units": cap}
            try:
                t0 = time.time()
                problem, meta = ta.build_problem(ctl, cap)
                sol = ta.run_solver(problem, fwd)
                row["solve_s"] = round(time.time() - t0, 1)
                row["solver_error"] = (sol.get("error") or "")[:300] or None
                ts = fwd / "ts.kicad_sch"
                row["emit"] = ta.emit(ctl, ts, sol, meta)
                row["n_traces"], row["n_labels_out"] = len(sol["traces"]), len(sol["labels"])
                row["ctl"] = {"prod": None, "eye": None, **wire_stats(ctl.read_text())}
                row["ctl"]["prod"], row["ctl"]["eye"] = score(ctl)
                row["ts"] = {"prod": None, "eye": None, **wire_stats(ts.read_text())}
                row["ts"]["prod"], row["ts"]["eye"] = score(ts)
                ok, diff = parity(ctl, ts)
                row["parity"] = ok
                if not ok:
                    row["parity_diff"] = str(diff)[:600]
            except Exception as exc:  # keep the census going; record the failure
                row["error"] = f"{type(exc).__name__}: {exc}"[:500]
            fh.write(json.dumps(row) + "\n"); fh.flush()
            print(json.dumps({k: row.get(k) for k in ("fixture", "parity", "error", "solver_error")}),
                  row.get("ctl", {}).get("prod"), "->", row.get("ts", {}).get("prod"),
                  row.get("ctl", {}).get("wire_mm"), "->", row.get("ts", {}).get("wire_mm"), flush=True)


if __name__ == "__main__":
    main()
