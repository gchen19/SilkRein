"""Turn the raw rows (kept outside the repo) into the committed ``data/*.jsonl`` and the tables.

    python summarize.py RAW_DIR            # writes data/*.jsonl, prints the README tables

The raw rows quote the strangers' files (net names, part values, symbol names in the report
texts). The committed rows keep ids, numbers, rule ids and trigger codes only.
"""
from __future__ import annotations

import collections
import json
import re
import statistics as st
import sys
from pathlib import Path

import taxonomy

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"


def _rows(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text().splitlines() if x.strip()] if path.exists() else []


def _box_code(why: str) -> str:
    for code, words in (("unreadable_pin_names", "cannot be read"), ("strip_without_names", "strip_without"),
                        ("off_grid", "one grid"), ("pins_face_each_other", "point at each other"),
                        ("against_flow", "against the flow")):
        if words in why:
            return code
    return "other"


def _code(t: str) -> str:
    """A trigger without the names in it."""
    head, *rest = t.split(":")
    if head == "box":
        return "box:" + _box_code(":".join(rest[1:]))
    if head in ("missed", "fault"):
        return f"{head}:{rest[0]}"
    if head == "erc_beyond_human":
        return t
    return head


def clean_level(r: dict) -> dict:
    e = r.get("extra") or {}
    return {
        "id": r["id"], "parts": r["parts"], "result": r["result"], "seconds": r.get("seconds"),
        "netlist_ok": r.get("netlist_ok"), "erc": r.get("erc"), "cut_short": r.get("cut_short"),
        "missed": r.get("missed"), "undecided": len(r.get("undecided") or ()),
        "unknown_parts": r.get("unknown_parts"),
        "boxes": dict(collections.Counter(_box_code(w) for w in (r.get("boxes") or {}).values())),
        "faults": r.get("faults"), "inferred_classes": len(e.get("inferred_classes") or {}),
        "joined_by_name": len(e.get("joined_by_name") or ()), "renamed": len(e.get("renamed") or {}),
        "evaluated": e.get("evaluated"), "load": r.get("load"),
        **({"why": "declined" if r["result"] == "declined" else "crashed"} if r["result"] != "drawn" else {}),
    }


def clean_tax(t: dict) -> dict:
    return {**{k: v for k, v in t.items() if k != "triggers"},
            "triggers": {k: sorted({_code(x) for x in v}) for k, v in t["triggers"].items()}}


def clean_human(h: dict) -> dict:
    nets = [{k: v for k, v in n.items() if k != "net"} for n in h.get("nets", ())]
    return {**{k: v for k, v in h.items() if k != "nets"}, "nets": nets}


def band(n: int) -> str:
    return "3-9" if n <= 9 else "10-15" if n <= 15 else "16-40"


def span_table(rows: list[dict]) -> list[str]:
    def bucket(s):
        return "<25" if s < 25 else "25-50" if s < 50 else "50-100" if s < 100 else ">=100"
    t = collections.defaultdict(collections.Counter)
    tb = collections.defaultdict(collections.Counter)
    for r in rows:
        for n in r.get("nets", ()):
            if "span_mm" not in n or n["ground"]:
                continue
            t[bucket(n["span_mm"])][n["how"]] += 1
            tb[n["between_groups"]][n["how"]] += 1
    out = ["| net span (not ground) | nets | wired | label | power symbol | open |", "|---|---|---|---|---|---|"]
    for k in ("<25", "25-50", "50-100", ">=100"):
        c, n = t[k], sum(t[k].values())
        out.append(f"| {k} mm | {n} | " + " | ".join(f"{100 * c[h] / n:.0f} %" if n else "-"
                                                    for h in ("wired", "label", "power", "open")) + " |")
    for k in (False, True):
        c, n = tb[k], sum(tb[k].values())
        out.append(f"| {'between' if k else 'inside'} visual groups | {n} | " + " | ".join(
            f"{100 * c[h] / n:.0f} %" if n else "-" for h in ("wired", "label", "power", "open")) + " |")
    return out


def group_table(rows: list[dict]) -> list[str]:
    out = ["| measure | 5.08 mm gap | 10.16 mm gap | 20.32 mm gap | wire islands |", "|---|---|---|---|---|"]
    def stat(get):
        groups = [get(r) for r in rows if r.get("parts_on_sheet")]
        per = [len(g) for g in groups]
        sizes = [s for g in groups for s in g]
        multi = [s for s in sizes if s > 1]
        big = [max(g) / sum(g) for g in groups if g]
        return (f"{st.median(per):.0f}", f"{st.mean(sizes):.1f}", f"{st.median(multi) if multi else 0:.0f}",
                f"{max(sizes)}", f"{100 * st.median(big):.0f} %", f"{100 * sum(1 for s in sizes if s == 1) / len(sizes):.0f} %")
    cols = [stat(lambda r, g=g: r["groups"][g]) for g in ("5.08", "10.16", "20.32")] + [stat(lambda r: r["islands"])]
    names = ("groups per sheet (median)", "parts per group (mean)", "parts per group of 2+ (median)",
             "largest group (max)", "share of the sheet in its largest group (median)", "singletons")
    for i, name in enumerate(names):
        out.append(f"| {name} | " + " | ".join(c[i] for c in cols) + " |")
    return out


def agreement(rows: list[dict]) -> list[str]:
    out = ["| against | sheets | pair precision (median) | pair recall (median) | ARI (median) | blocks inside one group |",
           "|---|---|---|---|---|---|"]
    for key, inside in (("agreement", "blocks_in_one_group"), ("agreement_islands", "blocks_in_one_island")):
        a = [r[key] for r in rows if key in r]

        def med(k, a=a):
            return st.median([x[k] for x in a if x[k] is not None])
        ins = sum(x[inside][0] for x in a), sum(x[inside][1] for x in a)
        out.append(f"| {'visual groups (20.32 mm)' if key == 'agreement' else 'wire islands'} | {len(a)} | "
                   f"{med('pair_precision'):.2f} | {med('pair_recall'):.2f} | {med('ari'):.2f} | {ins[0]}/{ins[1]} |")
    return out


def search_table(raw: Path) -> list[str]:
    """Rule layout, search engine and human original on the circuits of the search sample."""
    search = {r["id"]: r for r in _rows(raw / "search.jsonl")}
    if not search:
        return []
    lv0 = {r["id"]: r for r in _rows(raw / "level0.jsonl")}
    own_rh = {r["id"]: r for r in _rows(raw / "owner_rule_human.jsonl")}
    own_s = {r["id"]: r for r in _rows(raw / "owner_search.jsonl")}
    ids = sorted(search)
    drawn = [i for i in ids if search[i]["result"] == "drawn"]
    out = [f"Sample: {len(ids)} circuits; search drew {len(drawn)}, "
           + ", ".join(f"{k} {n}" for k, n in collections.Counter(
               search[i]["result"] for i in ids if search[i]["result"] != "drawn").items()), ""]

    def sec(v):
        return f"{st.median(v):.1f} / {max(v):.1f}" if v else "-"
    out += ["| | rule layout | search engine | human original |", "|---|---|---|---|"]
    out.append(f"| circuits drawn | {sum(lv0[i]['result'] == 'drawn' for i in ids)} | {len(drawn)} | {len(ids)} |")
    out.append(f"| seconds, median / max (all sample) | {sec([lv0[i]['seconds'] for i in ids])} | "
               f"{sec([search[i].get('seconds', 0) for i in ids])} (a timeout counts 900) | - |")
    out.append(f"| seconds on the circuits both drew | {sec([lv0[i]['seconds'] for i in drawn])} | "
               f"{sec([search[i]['seconds'] for i in drawn])} | - |")
    out.append(f"| netlist equal to the spec | {sum(bool(lv0[i].get('netlist_ok')) for i in ids)} | "
               f"{sum(bool(search[i].get('netlist_ok')) for i in drawn)} | (the spec is read from it) |")

    def erc0(get):
        rows = [get(i) for i in drawn]
        return sum(1 for r in rows if r and not r.get("erc"))
    out.append(f"| no ERC error (circuits both drew) | {erc0(lambda i: (own_rh.get(i) or {}).get('rule'))} | "
               f"{erc0(lambda i: (own_s.get(i) or {}).get('search'))} | {erc0(lambda i: (own_rh.get(i) or {}).get('human'))} |")
    for k in ("O1", "O2", "O3", "O4", "O5", "O6", "O7"):
        cells = []
        for get in (lambda i: (own_rh.get(i) or {}).get("rule"), lambda i: (own_s.get(i) or {}).get("search"),
                    lambda i: (own_rh.get(i) or {}).get("human")):
            v = [((get(i) or {}).get("rules") or {}).get(k) for i in drawn]
            cells.append(f"{sum(x is True for x in v)}/{sum(x in (True, False) for x in v)}")
        out.append(f"| owner rule {k}, pass / applies (circuits both drew) | " + " | ".join(cells) + " |")
    return out


def main() -> None:
    raw = Path(sys.argv[1])
    lv0 = _rows(raw / "level0.jsonl")
    owner = {r["id"]: r for r in _rows(raw / "owner_rule_human.jsonl")}
    tax = [taxonomy.classify(r, (owner.get(r["id"]) or {}).get("human")) for r in lv0]
    DATA.mkdir(exist_ok=True)
    (DATA / "level0.jsonl").write_text("".join(json.dumps(clean_level(r)) + "\n" for r in lv0))
    (DATA / "taxonomy.jsonl").write_text("".join(json.dumps(clean_tax(t)) + "\n" for t in tax))
    for name in ("level1", "level1r2", "scaleup_rule"):
        rows = _rows(raw / f"{name}.jsonl")
        if rows:
            (DATA / f"{name}.jsonl").write_text("".join(json.dumps(clean_level(r)) + "\n" for r in rows))
    for name in ("human_dev", "scaleup_human"):
        rows = _rows(raw / f"{name}.jsonl")
        if rows:
            (DATA / f"{name}.jsonl").write_text("".join(json.dumps(clean_human(r)) + "\n" for r in rows))
    for name in ("search", "owner_rule_human", "owner_search", "owner_big", "level1_summary"):
        rows = _rows(raw / f"{name}.jsonl")
        if rows:
            (DATA / f"{name}.jsonl").write_text("".join(json.dumps(
                {k: v for k, v in r.items() if k not in ("why",)}) + "\n" for r in rows))
    print(taxonomy.table(tax))
    for name in ("human_dev", "scaleup_human"):
        rows = _rows(raw / f"{name}.jsonl")
        if rows:
            print(f"\n## {name}")
            print("\n".join(group_table(rows)))
            print()
            print("\n".join(span_table(rows)))
            print()
            print("\n".join(agreement(rows)))
    print()
    print("\n".join(search_table(raw)))
    _ = re


if __name__ == "__main__":
    main()
