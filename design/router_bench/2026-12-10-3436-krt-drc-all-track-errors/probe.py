"""SR-3436 direct probe: KRT's oracle argv through the shim of <tree>, on a routed board.
Prints unconnected count, a digest of the unconnected list, violation count by type."""
import sys, json, hashlib, os, tempfile, shutil, collections, time
tree, board = sys.argv[1], sys.argv[2]
sys.path.insert(0, tree + "/packages/silkrein-core/src")
sys.path.insert(0, tree + "/references/KiCadRoutingTools/py_router")
from silkrein.core import drc_canon_shim as shim
import kicad_oracle
assert shim.__file__.startswith(tree), shim.__file__
staged, tmpdir = kicad_oracle._fast_connectivity_project(board)   # KRT's own staging (SR-420)
fd, out = tempfile.mkstemp(suffix=".json"); os.close(fd)
t0 = time.time()
rc = shim.main(["pcb", "drc", staged, "--format", "json", "-o", out, "--severity-all", "--refill-zones"])
dt = time.time() - t0
d = json.load(open(out)); os.unlink(out); shutil.rmtree(tmpdir, ignore_errors=True)
unc = d.get("unconnected_items", [])
key = json.dumps([[(i.get("description"), i.get("pos")) for i in u.get("items", [])] for u in unc], sort_keys=True)
links = kicad_oracle.kicad_unconnected(board, os.environ["SILKREIN_REAL_KICAD_CLI"]) if False else None
kinds = collections.Counter(v.get("type") for v in d.get("violations", []))
print(json.dumps({"tree": os.path.basename(tree), "board": os.path.basename(os.path.dirname(board)), "rc": rc,
                  "unconnected": len(unc), "unc_digest": hashlib.sha256(key.encode()).hexdigest()[:12],
                  "violations": sum(kinds.values()), "kinds": dict(kinds), "secs": round(dt, 1)}))
