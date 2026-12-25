"""Join the assessor's blind grades to the arms. usage: join.py STAGE1.json KEY.json"""
import collections, json, statistics as st, sys
g = {x["id"]: x for x in json.load(open(sys.argv[1]))}; key = json.load(open(sys.argv[2])); A = collections.defaultdict(list)
for run, k in key.items():
    t, a, _ = run.split("."); A[("trap" if t.startswith("t_") else "five", a)].append((run, g[k["answer"]]))
for k, v in sorted(A.items()):
    print(k, "n", len(v), "correct", round(sum(float(x["correct"]) for _, x in v), 1), "false claims", sum(len(x["false_claims"]) for _, x in v),
          "missed", sum(len(x["missed"]) for _, x in v), "clarity", round(st.mean(x["clarity"] for _, x in v), 2))
for v in A.values():
    for r, x in v:
        if float(x["correct"]) < 1 or x["false_claims"]: print(r, x["correct"], [str(c)[:260] for c in x["false_claims"]], x["missed"])
