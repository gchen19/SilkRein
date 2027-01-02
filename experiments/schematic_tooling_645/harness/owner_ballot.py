"""The owner's blind ballot: owner_ballot.py build OUT CALLER=PAIRS_DIR ... | score KEY.json ANSWERS.json [--panel VERDICTS.json]

`build` takes the pairs that run_free.py composed (both sheets pass the gate), draws the order and the sides anew, brings two
pairs back with their sides swapped, and writes OUT/page/{index.html,img/} and OUT/key.json. The key is never published.
`score` counts wins with ties, usable sheets and how steady the repeats are. DEVIATIONS.md 9 and 10 hold the rules.
"""
import argparse
import hashlib
import json
import random
import re
from pathlib import Path

from PIL import Image

HERE = Path(__file__).resolve().parent
SKIP = {("opus", "afe4ch")}                       # the owner has seen this pair with its arms named
TELLS = re.compile(r"opus|sonnet|haiku|arm_|_vs_|control|repeat|swap|/home/|sheet_tool", re.IGNORECASE)


def make_key(cells, rng, repeats=2):
    """[{id, caller, fixture, A, B, repeat_of}] in a drawn order; a repeat is at least four places after its first showing."""
    cells = sorted(cells)
    rng.shuffle(cells)
    rows = [{"caller": c, "fixture": f, "A": a, "B": "PA"[a == "P"], "repeat_of": None} for c, f in cells for a in [rng.choice("PA")]]
    early = rng.sample(range(max(1, len(rows) - 3)), min(repeats, max(1, len(rows) - 3)))
    rows += [rows[i] | {"A": rows[i]["B"], "B": rows[i]["A"], "repeat_of": f"p{i + 1:02d}"} for i in early]
    return [{"id": f"p{i:02d}", **r} for i, r in enumerate(rows, 1)]


def build(a):
    dirs = dict(x.split("=", 1) for x in a.pairs)
    cells = [(c, p.stem) for c, d in dirs.items() for p in Path(d, "sides", f"P_{c}").glob("*.png") if (c, p.stem) not in SKIP]
    seed = hashlib.sha256(("645-owner:" + ",".join(f"{c}/{f}" for c, f in sorted(cells))).encode()).hexdigest()
    key, page, pairs = make_key(cells, random.Random(seed)), a.out / "page", []
    (page / "img").mkdir(parents=True)
    for k in key:
        row = {"id": k["id"]}
        for side in "AB":
            src = Path(dirs[k["caller"]], "sides", f"{k[side]}_{k['caller']}", f"{k['fixture']}.png")
            img, name = Image.open(src).convert("RGB"), f"img/{k['id']}{side.lower()}.png"
            img.save(page / name)
            row[side] = {"src": name, "w": img.width, "h": img.height}
        pairs.append(row)
    data = json.dumps({"build": seed[:10], "pairs": pairs})
    if TELLS.search(data):
        raise SystemExit("the page data names a side")
    (page / "index.html").write_text((HERE / "owner_ballot.html").read_text().replace("/*DATA*/", data))
    (a.out / "key.json").write_text(json.dumps(key, indent=1) + "\n")
    print(f"{len(cells)} pairs, {len(key) - len(cells)} repeats -> {page}")


def score(a):
    key, ans = json.loads(a.key.read_text()), json.loads(a.answers.read_text())
    ans = ans.get("answers", ans)
    named = {k["id"]: (k[v] if (v := (ans.get(k["id"]) or {}).get("vote")) in ("A", "B") else v) for k in key}
    first = [k for k in key if not k["repeat_of"]]
    out = {"answered": sum(v is not None for v in named.values()), "of": len(key)}
    for who in ("all", *sorted({k["caller"] for k in first})):
        ids = [k for k in first if who in ("all", k["caller"])]
        n = {w: sum(named[k["id"]] == w for k in ids) for w in ("P", "A", "TIE")}
        ok = {arm: [ans[k["id"]].get(f"ok{s}") for k in ids for s in "AB" if k[s] == arm and k["id"] in ans] for arm in "PA"}
        out[who] = n | {"P_wins_ties_half_down": n["P"] + n["TIE"] // 2,
                        "usable": {arm: f"{v.count('yes')} of {len([x for x in v if x])}" for arm, v in ok.items()}}
    out["repeats_same"] = [named[k["id"]] == named[k["repeat_of"]] for k in key if k["repeat_of"]]
    out["per_pair"] = {f"{k['caller']}/{k['fixture']}": named[k["id"]] for k in first}
    if a.panel:                                    # {"caller/fixture": "P" | "A" | "TIE"}
        panel = json.loads(a.panel.read_text())
        both = {c: (panel[c], v) for c, v in out["per_pair"].items() if v and c in panel}
        out["panel_has_a_preference_owner_none"] = sorted(c for c, (j, o) in both.items() if j != "TIE" and o == "TIE")
        out["opposite"] = sorted(c for c, (j, o) in both.items() if {j, o} == {"P", "A"})
        out["agree"] = sorted(c for c, (j, o) in both.items() if j == o)
    print(json.dumps(out, indent=1))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(required=True)
    b = sub.add_parser("build")
    b.add_argument("out", type=Path)
    b.add_argument("pairs", nargs="+", metavar="CALLER=PAIRS_DIR")
    b.set_defaults(run=build)
    s = sub.add_parser("score")
    s.add_argument("key", type=Path)
    s.add_argument("answers", type=Path)
    s.add_argument("--panel", type=Path, help="the model judges' verdicts, to list where they and the owner differ")
    s.set_defaults(run=score)
    a = ap.parse_args()
    a.run(a)


if __name__ == "__main__":
    main()
