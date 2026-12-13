import json, sys
sys.path.insert(0, '/tmp/scratch')
from sx import parse, find, findall
SPEC = '/home/user/SilkRoute/experiments/authoring_ab_1792/specs/rp2040_min.spec.json'
spec = json.load(open(SPEC))
t = parse(open(sys.argv[1]).read())
nets = find(t, 'nets')
got = {}
for n in findall(nets, 'net'):
    name = find(n, 'name')[1].lstrip('/')
    nodes = frozenset((find(x, 'ref')[1], find(x, 'pin')[1]) for x in findall(n, 'node'))
    got[name] = nodes
want = {n['name']: frozenset(tuple(x) for x in n['nodes']) for n in spec['nets']}
ok = True
for name, nodes in want.items():
    g = got.get(name)
    if g != nodes:
        ok = False
        print('MISMATCH', name, 'missing', sorted(nodes - (g or set())), 'extra', sorted((g or set()) - nodes))
for name in got:
    if name not in want and not name.startswith('unconnected-'):
        print('EXTRA NET', name, sorted(got[name]))
comps = find(t, 'components')
for c in findall(comps, 'comp'):
    ref = find(c, 'ref')[1]
    p = next(p for p in spec['parts'] if p['ref'] == ref)
    v = find(c, 'value')[1]; fp = find(c, 'footprint')[1]
    ls = find(c, 'libsource'); lib = find(ls, 'lib')[1] + ':' + find(ls, 'part')[1]
    if v != p['value'] or fp != p['footprint'] or lib != p['symbol']:
        print('PART MISMATCH', ref, v, fp, lib)
print('components', len(findall(comps, 'comp')), 'nets', len(got), 'OK' if ok else 'BAD')
