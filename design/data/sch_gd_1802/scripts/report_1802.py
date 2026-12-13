"""Aggregate a census_1802.json and match every wire x caption finding against
the step-1 SVG-ink verdicts. Usage: report_1802.py <census.json> [<base.json>]"""
from __future__ import annotations
import csv, json, sys
from collections import Counter, defaultdict
from pathlib import Path

DATA = Path("/home/user/SilkRoute/"
            "design/data/sch_gd_1802")
cur = json.load(open(sys.argv[1]))
base = json.load(open(sys.argv[2])) if len(sys.argv) > 2 else None

# --- step-1 verdicts, keyed (fixture, caption, wire_box) ------------------
V = {}
for r in json.load(open(DATA / "verdicts_1802.json")):
    V[(r["fixture"], r["caption"], tuple(round(c, 3) for c in r["wire_box"]))] = r
SOFT = {}
for r in csv.DictReader(open(DATA / "soft_annotation_over_annotation.csv")):
    SOFT[(r["fixture"], r["item_a"], r["item_b"])] = r["verdict"]


def wirecap(h):
    """(caption_name, wire_box) for a wire x caption HARD/cosmetic, else None."""
    if "wire_segment" not in h["kinds"]:
        return None
    i = h["kinds"].index("wire_segment")
    j = 1 - i
    if h["kinds"][j] != "free_text":
        return None
    return h["names"][j], tuple(round(c, 3) for c in h["boxes"][i])


def collect(blob, key):
    hard, soft, cosm, unmatched = [], [], [], []
    for fx, d in blob.items():
        if "error" in d:
            print("ERR", fx, d["error"]); continue
        for h in d[key]:
            if h["kind"] == "label_over_annotation" and h["tier"] in ("hard", "soft"):
                wc = wirecap(h)
                if wc is None:
                    if h["tier"] == "hard":
                        unmatched.append((fx, h))
                    continue
                (hard if h["tier"] == "hard" else cosm).append((fx, wc, h))
            elif h["kind"] == "annotation_over_annotation":
                soft.append((fx, tuple(sorted(x or "" for x in h["names"])), h))
            elif h["kind"] == "sub_threshold_graze" and wirecap(h):
                cosm.append((fx, wirecap(h), h))
    return hard, soft, cosm, unmatched


for label, key in (("OFF", "off_hits"), ("ON", "on_hits")):
    hard, soft, cosm, unm = collect(cur, key)
    print(f"\n===== flag {label} =====")
    print(f"HARD label_over_annotation (wire x caption): {len(hard)}"
          f"   [non-wire HARD loa: {len(unm)}]")
    print(f"SOFT annotation_over_annotation           : {len(soft)}")
    print(f"SOFT/cosmetic wire x caption              : {len(cosm)}")
    if label == "ON":
        vs = Counter()
        miss = []
        for fx, wc, h in hard:
            r = V.get((fx, wc[0], wc[1]))
            if r is None:
                miss.append((fx, wc)); vs["UNKNOWN(new)"] += 1
            else:
                vs[r["verdict"]] += 1
        print("  survivors by step-1 verdict:", dict(vs))
        if miss:
            print("  NOT IN step-1 CSV (new findings):")
            for m in miss: print("   ", m)
        # which step-1 rows disappeared
        sv2 = {}
        for fx, wc, h in cosm:
            if h["kind"] != "label_over_annotation":
                continue
            r = V.get((fx, wc[0], wc[1]))
            sv2[r["verdict"] if r else "UNKNOWN(new)"] = sv2.get(
                r["verdict"] if r else "UNKNOWN(new)", 0) + 1
        print("  SOFT wire x caption by step-1 verdict:", sv2)
        for fx, wc, h in sorted(cosm):
            if h["kind"] == "label_over_annotation":
                r = V.get((fx, wc[0], wc[1]))
                print(f"    SOFT {fx:26s} {wc[0]:20s} "
                      f"{r['verdict'] if r else 'UNKNOWN(new)'}")
        seen = {(fx, wc[0], wc[1]) for fx, wc, h in hard} | {
            (fx, wc[0], wc[1]) for fx, wc, h in cosm
            if h["kind"] == "label_over_annotation"}
        gone = Counter()
        gone_real = []
        for k, r in V.items():
            if k not in seen:
                gone[r["verdict"]] += 1
                if r["verdict"] == "REAL":
                    gone_real.append((r["fixture"], r["caption"], r["wire_axis"]))
        print("  step-1 rows NO LONGER hard:", dict(gone))
        if gone_real:
            print("  !! REAL findings dropped:")
            for g in gone_real: print("   ", g)
        sv = Counter()
        for fx, names, h in soft:
            sv[SOFT.get((fx, names[0], names[1]),
                        SOFT.get((fx, names[1], names[0]), "UNKNOWN(new)"))] += 1
        print("  SOFT stacks by step-1 verdict:", dict(sv))
        # per-fixture
        byfx = defaultdict(lambda: [0, 0, 0])
        for fx, wc, h in hard: byfx[fx][0] += 1
        for fx, n, h in soft: byfx[fx][1] += 1
        for fx, wc, h in cosm: byfx[fx][2] += 1
        print("  per-fixture (HARD, SOFT, cosmetic wirexcap):")
        for fx in sorted(byfx):
            print(f"    {fx:30s} {tuple(byfx[fx])}")

# --- lex + digest identity ------------------------------------------------
if base:
    for tag in ("default", "off"):
        same = diff = 0
        moved = []
        for fx, d in cur.items():
            b = base.get(fx, {})
            if "error" in d or "error" in b:
                continue
            if (d[f"{tag}_lex"] == b[f"{tag}_lex"]
                    and d[f"{tag}_digest"] == b[f"{tag}_digest"]):
                same += 1
            else:
                diff += 1
                moved.append((fx, b[f"{tag}_lex"], d[f"{tag}_lex"],
                              b[f"{tag}_digest"][:8], d[f"{tag}_digest"][:8]))
        print(f"\n{tag.upper()} lens identity vs base: {same} identical, {diff} moved")
        for m in moved:
            print("   ", m)

tot = [0, 0, 0, 0]
for fx, d in cur.items():
    if "error" in d: continue
    for i in range(4): tot[i] += d["on_lex"][i]
totoff = [0, 0, 0, 0]
for fx, d in cur.items():
    if "error" in d: continue
    for i in range(4): totoff[i] += d["off_lex"][i]
print(f"\ncorpus lex  OFF={tuple(totoff)}  ON={tuple(tot)}")
