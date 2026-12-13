"""Attribute each netlist-parity failure: solver (an island the solver never labelled/joined, a solver
error, or a short in the solver's own geometry) vs adapter (every island labelled, still split)."""
import json, os, sys
from collections import Counter
from kicad_mcp.authoring.sch_gd.verification.netlist import parse_kicad_netlist
os.chdir(os.environ.get("TS1642_OUT", os.path.dirname(os.path.abspath(__file__))))
arm = sys.argv[1]
tot = Counter(); rows = {}
for l in open(f'{arm}.jsonl'):
    r = json.loads(l)
    if r.get('parity'):
        continue
    d = f'runs/{arm}/{r["fixture"]}'
    strip = lambda s: frozenset(f'{a}.{b}' for a, b in s if not a.startswith('#'))
    C = [strip(s) for s in parse_kicad_netlist(open(d + '/ctl.net').read()).values()]
    T = [strip(s) for s in parse_kicad_netlist(open(d + '/ts.net').read()).values()]
    C = [c for c in C if c]; T = [t for t in T if t]
    sol = json.load(open(d + '/solution.json'))
    labelled = [set(lb['pins']) for lb in sol['labels']]
    shorts = [t for t in T if sum(1 for c in C if c & t) > 1]
    opens = [c for c in C if sum(1 for t in T if c & t) > 1]
    solver_open = adapter_open = 0
    for c in opens:
        pieces = [c & t for t in T if c & t]
        unl = [p for p in pieces if not any(lb and lb <= p for lb in labelled)]
        if unl:
            solver_open += 1
        else:
            adapter_open += 1
    if r.get('solver_error'):
        cause = 'solver_error'
    elif solver_open and not adapter_open:
        cause = 'solver_open'
    elif adapter_open and not solver_open and not shorts:
        cause = 'adapter_open'
    elif shorts and not opens:
        cause = 'short'
    else:
        cause = 'mixed'
    tot[cause] += 1
    rows[r['fixture']] = dict(cause=cause, shorts=len(shorts), solver_open=solver_open, adapter_open=adapter_open)
for k, v in rows.items():
    print(k, v)
print(arm, dict(tot))
