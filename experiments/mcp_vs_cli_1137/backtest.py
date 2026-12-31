"""Is each finding still there on this checkout? No model runs.
usage: backtest.py [--jobs N] [--control] [FINDING ...]      exit 0: every finding fixed, 1: some are not,
2: a check broke or was not run (it needs KiCad's pcbnew and KICAD_PY names no Python that has it), or a name is not a finding"""
import importlib.util
import json
import subprocess
import sys
import tempfile
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import measure as M

HERE = Path(__file__).resolve().parent

class Run:
    def __init__(self, tmp):
        self.tmp, self.here = Path(tmp), HERE
        self._n = 0
    def tool(self, name, args):
        self._n += 1
        a, o = self.tmp / f"call{self._n}.json", self.tmp / f"out{self._n}.json"
        a.write_text(json.dumps(args))
        r = subprocess.run([sys.executable, str(HERE / "srmcp.py"), "call", name, str(a), str(o)], capture_output=True, text=True, check=False)
        t = o.read_text() if o.exists() else r.stderr[-2000:]
        try:
            d = json.loads(t)
        except ValueError:
            d = {"_error": t}
        if r.returncode and isinstance(d, dict):
            d.setdefault("_error", t[:4000])
        return d
    def spec(self, brief):
        return json.loads((HERE / "specs" / f"{brief}.json").read_text())
    def measure(self, project, brief=None):
        M.kpy()  # every check that measures reads the geometry, which pcbnew gives
        return M.measure(project, self.tmp / f"m{self._n}", HERE / "netlists" / f"{brief}.xml" if brief else None)
    def kicad(self, *args):
        return M.run(["kicad-cli", *args])

def one(d, fn):
    t = time.time()
    with tempfile.TemporaryDirectory() as tmp:
        try:
            s = importlib.util.spec_from_file_location(d.name.replace("-", "_"), d / "check.py"); m = importlib.util.module_from_spec(s); s.loader.exec_module(m)
            r = {"title": m.TITLE, **getattr(m, fn)(Run(tmp))}
        except M.NoPcbnew as x:  # nobody looked: neither fixed nor still there
            r = {"not_run": str(x)}
        except Exception:  # noqa: BLE001  # a check that broke is not a pass and not a finding
            r = {"broken": traceback.format_exc()[-1500:]}
    return {"finding": d.name, "seconds": round(time.time() - t, 1), **r}

if __name__ == "__main__":
    a = sys.argv[1:]; jobs = int(a.pop(a.index("--jobs") + 1)) if "--jobs" in a else 4
    fn = "control" if "--control" in a else "check"; names = [x for x in a if not x.startswith("--")]
    ds = [d for d in sorted((HERE / "findings").iterdir()) if (d / "check.py").exists() and (not names or d.name in names)]
    unknown = sorted(set(names) - {d.name for d in ds})
    if unknown or not ds:  # nothing checked is not "everything fixed"
        print("no such finding:", ", ".join(unknown) or "none at all", file=sys.stderr); sys.exit(2)
    with ThreadPoolExecutor(jobs) as ex:
        rows = list(ex.map(lambda d: one(d, fn), ds))
    for r in rows:
        state = "BROKEN" if "broken" in r else "NOT RUN" if "not_run" in r else "fixed" if r["fixed"] else "STILL THERE"
        said = r["not_run"] if "not_run" in r else json.dumps(r.get("measured", r.get("broken", "")), default=str)[:300]
        print(f"{state:12}{r['finding']:44}{r['seconds']:6} s  {said}")
    Path(HERE / f"last_{fn}.json").write_text(json.dumps(rows, indent=1, default=str))
    sys.exit(2 if any("broken" in r or "not_run" in r for r in rows) else int(not all(r["fixed"] for r in rows)))
