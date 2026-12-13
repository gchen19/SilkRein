"""SR-2947: is the pitch-first plan at its ceiling? Runs decap_underside_assign._Search on one
fixture with a node budget (and 40 random-order restarts). A run that ends under its budget
proved the optimum. Usage (from kicad_mcp/): PYTHONPATH=$PWD .venv/bin/python
../experiments/backside_caps_2925/search_ceiling_2947.py <fixture> <budget>"""
import json, sys, time
from pathlib import Path
from kicad_mcp.authoring.pcb.spec_parse import parse_spec
from kicad_mcp.authoring.pcb import decap_underside as du, decap_underside_assign as da
from kicad_mcp.authoring.pcb.placer_types import BoardPlacerConfig
fx = sys.argv[1]; budget = int(sys.argv[2])
spec = json.loads(Path(f"tests/datasets/bga_2549/{fx}.spec.json").read_text()); spec["board"]["backside_decouplers"] = True
cfg = BoardPlacerConfig(backside_decouplers=True)
c = parse_spec(spec)
c, inferred = du._with_inferred(c, cfg, None)
wanted = du.wanted_caps(c, cfg, None)
by_ref = {p.ref: p for p in c.parts}
net_of = {(str(r), str(pd)): n.name for n in c.nets for r, pd in n.nodes}
ctx = da._Ctx(by_ref, net_of, du._via_sites(c, wanted, by_ref), wanted, 0.05, 3.0)
ctx.ball_of = {r: by_ref[r].decouples.partition(".")[2] for r in wanted}
ctx.ball_of.update(da.respread(ctx, set(inferred)))
cands = {r: ctx.in_pitch(r) for r in wanted if ctx.ic_of(r) == "U1"}
print({r: len(v) for r, v in cands.items()})
t = time.time()
s = da._Search(cands, 0.05, budget)
print("pairs built", round(time.time() - t, 2), "hits", len(s.hits))
got = s.run()
print("nodes", s.nodes, "best", s.best[0], "t", round(time.time() - t, 2), "missing", sorted(set(s.refs) - set(got)))
import random
bestn = 0
for seed in range(40):
    rng = random.Random(seed)
    s2 = da._Search(cands, 0.05, 20000)
    s2._order = lambda mine, others: sorted(mine, key=lambda i: rng.random())
    s2.run()
    bestn = max(bestn, s2.best[0][0])
print("random restarts best", bestn)
