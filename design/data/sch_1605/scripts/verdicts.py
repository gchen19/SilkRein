"""verdicts.py <census.json> — lex-only re-check of SR-1548's pick_vs_empty rows: which
eyeball verdicts the new kind flips, against the recorded two-judge consensus."""
import json
import sys
from pathlib import Path

B = Path(__import__("kicad_mcp").__file__).resolve().parents[1] / "tests" / "goldens" / "audit_selector_vlm" / "baseline.jsonl"
c = json.load(open(sys.argv[1]))["corpus"]


def pref(a, b):
    return "pick" if tuple(a) < tuple(b) else "empty" if tuple(b) < tuple(a) else "tie"


def judge(r):
    vs = [r.get(s) for s in ("vlm", "vlm_b")]
    if not all(vs) or len({v["prefer"] for v in vs}) > 1:
        return None
    p = vs[0]["prefer"]
    return "tie" if p == "tie" else r[p]


for line in B.read_text().splitlines():
    r = json.loads(line)
    if r["comparison"] != "pick_vs_empty" or r.get("identical"):
        continue
    fx = r["fixture"]
    p, e = c.get(f"{fx}/pick"), c.get(f"{fx}/empty")
    if not p or not e:
        continue
    b, a = pref(p["eye_before"], e["eye_before"]), pref(p["eye_after"], e["eye_after"])
    if b != a:
        j = judge(r)
        print(f"{fx:32s} eyeball {b:5s} -> {a:5s} | judges {j} "
              f"| {'AGREES now' if a == j else 'disagrees now' if j else 'contested'}"
              f" | pick {p['eye_after']} empty {e['eye_after']}")
