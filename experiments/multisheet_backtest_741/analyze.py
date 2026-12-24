"""Tables of #741 from the data files: ``python analyze.py`` prints the markdown in README.md.

Reads ``data/measure_hier.jsonl`` and ``data/measure_hdev.jsonl`` (items 3, 4),
``data/engines_today.jsonl`` (item 1), ``data/sheet_alone_{rule,search}.jsonl`` (item 5).
"""
from __future__ import annotations

import collections
import json
import statistics
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from measure import purity

DATA = HERE / "data"


def rows(name: str) -> list[dict]:
    p = DATA / name
    return [json.loads(x) for x in p.read_text().splitlines() if x.strip()] if p.is_file() else []


def pct(a: int, b: int) -> str:
    return f"{a} ({100 * a / b:.0f} %)" if b else "0"


def q(xs) -> str:
    xs = sorted(xs)
    if not xs:
        return "-"
    def at(f):
        return xs[min(len(xs) - 1, int(f * (len(xs) - 1) + 0.5))]
    return f"{at(0)} / {at(0.25)} / {statistics.median(xs):g} / {at(0.75)} / {at(1)}"


def item3(sets: dict[str, list[dict]]) -> str:
    out = [("| set | projects | sheet instances per project (min/q1/med/q3/max) | depth | "
           "parts per sheet (min/q1/med/q3/max) | ≤ 9 | ≤ 15 | 16-40 | > 40 | "
           "projects with a repeated file | instances that repeat a file |"),
           "|---|---|---|---|---|---|---|---|---|---|---|"]
    for name, ms in sets.items():
        ms = [m for m in ms if m.get("ok")]
        sh = [s for m in ms for s in m["sheets"]]
        n = len(sh)
        parts = [s["parts"] for s in sh]
        rep = sum(bool(m["repeated_files"]) for m in ms)
        rep_inst = sum(c for m in ms for c in m["repeated_files"].values())
        out.append(f"| {name} | {len(ms)} | {q([m['instances'] for m in ms])} | "
                   f"{q([m['depth'] for m in ms])} | {q(parts)} | "
                   f"{pct(sum(p <= 9 for p in parts), n)} | {pct(sum(p <= 15 for p in parts), n)} | "
                   f"{pct(sum(16 <= p <= 40 for p in parts), n)} | {pct(sum(p > 40 for p in parts), n)} | "
                   f"{rep} | {rep_inst} |")
    out += ["", ("Sheet instances counted with parts; an instance with no part (a sheet of only "
            "sheet boxes, or of only labels) is not a row of `measure.py`."), ""]
    out += [("| set | nets (≥ 2 pins) | inside one sheet | crossing | of crossing: power | global | "
            "hierarchical | unnamed | crossing nets per sheet (min/q1/med/q3/max) | "
            "hierarchical labels per sub-sheet file (med) |"),
            "|---|---|---|---|---|---|---|---|---|---|"]
    for name, ms in sets.items():
        ms = [m for m in ms if m.get("ok")]
        nets = sum(m["nets"] for m in ms)
        cross = sum(m["crossing_nets"] for m in ms)
        how = collections.Counter()
        for m in ms:
            how.update(m["crossing_how"])
        sh = [s for m in ms for s in m["sheets"]]
        files = {}
        for m in ms:
            for s in m["sheets"]:
                if s["sheet"] != "/":
                    files[(m["project"], s["file"])] = s["hier_labels"]
        out.append(f"| {name} | {nets} | {pct(nets - cross, nets)} | {pct(cross, nets)} | "
                   f"{pct(how['power'], cross)} | {pct(how['global'], cross)} | "
                   f"{pct(how['hierarchical'], cross)} | {pct(how['unnamed'], cross)} | "
                   f"{q([s['crossing_nets'] for s in sh])} | "
                   f"{statistics.median(files.values()) if files else '-'} |")
    out += ["", ("| set | sheets with 0 chips | 1 chip | 2-3 | ≥ 4 | two-pin parts whose chip "
            "(rule a) is on their own sheet |"), "|---|---|---|---|---|---|"]
    for name, ms in sets.items():
        sh = [s for m in ms if m.get("ok") for s in m["sheets"]]
        n = len(sh)
        two = sum(s["two_pin"] for s in sh)
        here = sum(s["two_pin_owned_here"] for s in sh)
        out.append(f"| {name} | {pct(sum(s['chips'] == 0 for s in sh), n)} | "
                   f"{pct(sum(s['chips'] == 1 for s in sh), n)} | "
                   f"{pct(sum(2 <= s['chips'] <= 3 for s in sh), n)} | "
                   f"{pct(sum(s['chips'] >= 4 for s in sh), n)} | {pct(here, two)} |")
    return "\n".join(out)


PRED = ("a_around_chips", "b0_components_minus_power", "b_components_minus_power_and_crossing",
        "c_annotation_hundreds")


def item4(sets: dict[str, list[dict]]) -> str:
    out = ["| project | parts | human sheets | " + " | ".join(
        f"{k.split('_')[0]}: ARI / purity / inv. purity / clusters" for k in PRED) + " |",
        "|---|---|---|" + "---|" * len(PRED)]
    for name, ms in sets.items():
        for m in ms:
            if not m.get("ok"):
                continue
            cells = []
            for k in PRED:
                a = m["agreement"][k]
                cells.append(f"{a['ari']:.2f} / {a['purity']:.2f} / {a['inverse_purity']:.2f} / "
                             f"{a['clusters']}" if a["ari"] is not None else "-")
            out.append(f"| {name}:{m['project']} | {m['parts']} | {m['instances']} | "
                       + " | ".join(cells) + " |")
    out += ["", ("Pooled (per set; `hdev018` is an older save of hier157's kit-dev demo and is left "
            "out of `all`). An ARI over the concatenated projects would count every pair of parts "
            "from two projects as an agreement, so the pooled ARI is the part-weighted mean of the "
            "per-project ARIs; purity pools directly."), "",
            "| set | measure | " + " | ".join(k.split("_")[0] for k in PRED) + " |",
            "|---|---|" + "---|" * len(PRED)]
    groups = {"hier157": [m for m in sets["hier157"] if m.get("ok")],
              "hdev": [m for m in sets["hdev"] if m.get("ok")]}
    groups["all"] = groups["hier157"] + [m for m in groups["hdev"] if m["project"] != "hdev018"]
    for g, ms in groups.items():
        w = {k: [] for k in PRED}
        pooled = {k: ({}, {}) for k in PRED}
        for m in ms:
            human = m["partition"]["human"]
            for k in PRED:
                if m["agreement"][k]["ari"] is not None:
                    w[k].append((m["agreement"][k]["ari"], m["parts"]))
                for r, sh in human.items():
                    pooled[k][0][f"{m['project']}:{r}"] = f"{m['project']}:{sh}"
                    pooled[k][1][f"{m['project']}:{r}"] = f"{m['project']}:{m['partition'][k][r]}"
        def wmean(xs):
            return sum(a * n for a, n in xs) / sum(n for _a, n in xs) if xs else float("nan")
        out.append(f"| {g} ({len(ms)}) | part-weighted mean ARI | " + " | ".join(
            f"{wmean(w[k]):.2f}" for k in PRED) + " |")
        out.append(f"| {g} | median ARI | " + " | ".join(
            f"{statistics.median(a for a, _n in w[k]):.2f}" for k in PRED) + " |")
        out.append(f"| {g} | purity | " + " | ".join(
            f"{purity(pooled[k][1], pooled[k][0]):.2f}" for k in PRED) + " |")
        out.append(f"| {g} | inverse purity | " + " | ".join(
            f"{purity(pooled[k][0], pooled[k][1]):.2f}" for k in PRED) + " |")
        out.append(f"| {g} | clusters per human sheet (median) | " + " | ".join(
            f"{statistics.median(m['agreement'][k]['clusters'] / m['instances'] for m in ms):.1f}"
            for k in PRED) + " |")
    return "\n".join(out)


def item1() -> str:
    out = [("| project | variant | asked | drawn by | why (result[\"sheet_layout\"].reason) | sheets "
           "written (parts each) | netlist ok | ERC errors | wall s (budget 900) | search cut short | "
           "load before/after |"), "|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows("engines_today.jsonl"):
        if not r.get("ok"):
            out.append(f"| {r['project']} | {r['variant']} | {r['mode']} | - | build failed: "
                       f"{r.get('error', '')[:120]} | - | - | - | {r['seconds']} | - | - |")
            continue
        sl = r["sheet_layout"]
        files = ", ".join(f"{k.removesuffix('.kicad_sch')} ({v['parts']})"
                          for k, v in r["files"].items())
        bb = r.get("build_budget") or {}
        erc = r["erc"].get("errors", "not run")
        out.append(f"| {r['project']} | {r['variant']} | {sl['asked']} | {sl['drawn_by']} | "
                   f"{sl['reason']} | {files} | {r['netlist']['ok']} | {erc} | {r['seconds']} | "
                   f"{bb.get('search_cut_short')} | {r['load_before'][0]:.1f} / "
                   f"{r['load_after'][0]:.1f} |")
    return "\n".join(out)


#: ``rule_sheet_stage.MUST_RULES`` / ``_FAULTS`` on the #366 branch: what makes ``build_project``
#: drop a rule-drawn sheet for the search engine.
MUST_RULES = {"O1", "O3", "O4", "O5", "O11", "O12"}
FAULTS = {"unplaced", "body_overlap", "wire_through_body", "wire_on_foreign_pin", "glyph_on_body",
          "bus_through_body"}


def kept(r: dict) -> bool:
    """Would ``build_project`` keep this rule-drawn sheet (before its own netlist / ERC checks)?"""
    return (r.get("result") == "drawn" and not set(r.get("missed") or ()) & MUST_RULES
            and not set(r.get("faults") or {}) & FAULTS)


def _cut(r: dict):
    return r.get("cut_short") or (r.get("build_budget") or {}).get("search_cut_short")


def _erc_n(e) -> int | None:
    return sum(v for v in e.values() if isinstance(v, int)) if isinstance(e, dict) else None


def item5() -> str:
    by = {e: {r["id"]: r for r in rows(f"sheet_alone_{e}.jsonl")} for e in ("rule", "search")}
    ids = sorted(set(by["rule"]) | set(by["search"]))
    out = [("| engine | sheets | drawn | declined | crashed | cut off at the 720 s wall | netlist ok | ERC clean | "
           "owner checks O16-O20 clean | kept by build_project's drop checks | rules missed (any) | undecided (any) | unknown parts (any) | "
           "cut short | seconds (median / max) |"), "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for e in ("rule", "search"):
        rs = list(by[e].values())
        d = [r for r in rs if r.get("result") == "drawn"]
        secs = [r["seconds"] for r in rs if r.get("seconds") is not None]
        out.append(
            f"| {e} | {len(rs)} | {len(d)} | {sum(r.get('result') == 'declined' for r in rs)} | "
            f"{sum(r.get('result') == 'crashed' for r in rs)} | "
            f"{sum(r.get('result') == 'cut off' for r in rs)} | "
            f"{sum(bool(r.get('netlist_ok')) for r in d)} | {sum(_erc_n(r.get('erc')) == 0 for r in d)} | "
            f"{sum(not r.get('owner_faults') for r in d)} | "
            f"{sum(kept(r) for r in d) if e == 'rule' else 'n/a'} | "
            f"{sum(bool(r.get('missed')) for r in d) if e == 'rule' else 'n/a'} | "
            f"{sum(bool(r.get('undecided')) for r in d) if e == 'rule' else 'n/a'} | "
            f"{sum(bool(r.get('unknown_parts')) for r in d) if e == 'rule' else 'n/a'} | "
            f"{sum(bool(_cut(r)) for r in d)} | "
            f"{statistics.median(secs) if secs else '-'} / {max(secs) if secs else '-'} |")
    out += ["", ("| sheet | parts | rule: result | netlist | ERC | missed | faults | kept | "
            "undecided | unknown | cut short | s | search: result | netlist | ERC | cut short | s |"),
            "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for i in ids:
        r, s_ = by["rule"].get(i, {}), by["search"].get(i, {})
        out.append(
            f"| {r.get('project', s_.get('project'))}{r.get('sheet', s_.get('sheet'))} | "
            f"{r.get('parts', s_.get('parts'))} | {r.get('result')}"
            f"{': ' + str(r.get('why'))[:60] if r.get('result') != 'drawn' else ''} | "
            f"{r.get('netlist_ok')} | {_erc_n(r.get('erc'))} | "
            f"{','.join(r.get('missed') or ()) or '-'} | "
            f"{','.join(f'{k}x{v}' for k, v in (r.get('faults') or {}).items()) or '-'} | "
            f"{'yes' if kept(r) else 'no'} | {len(r.get('undecided') or ())} | "
            f"{r.get('unknown_parts')} | {_cut(r) or '-'} | "
            f"{r.get('seconds')} | {s_.get('result')} | {s_.get('netlist_ok')} | "
            f"{_erc_n(s_.get('erc'))} | {_cut(s_) or '-'} | {s_.get('seconds')} |")
    out += ["", ("Interface nets (crossing nets of the human design) on the drawn sheets: what names "
            "them, and where (x across the drawing, 0 = left, 1 = right), against the shape of "
            "the human sheet's hierarchical label of that name."), "",
            ("| engine | interface nets | named by local label | global label | hierarchical label | "
            "power symbol | not named | human input: median x | human output: median x | "
            "human bidir/passive: median x |"), "|---|---|---|---|---|---|---|---|---|---|"]
    for e in ("rule", "search"):
        kinds, xs = collections.Counter(), collections.defaultdict(list)
        for r in by[e].values():
            for net, found in (r.get("interface") or {}).items():
                kinds[found[0][0] if found else "none"] += 1
                shape = (r.get("human_shapes") or {}).get(net)
                for _k, x in found:
                    if x is not None and shape:
                        xs["in" if shape == "input" else "out" if shape == "output"
                           else "other"].append(x)
        n = sum(kinds.values())
        def med(k, xs=xs):
            return f"{statistics.median(xs[k]):.2f} (n={len(xs[k])})" if xs[k] else "-"
        out.append(f"| {e} | {n} | {kinds['label']} | {kinds['global_label']} | "
                   f"{kinds['hierarchical_label']} | {kinds['power']} | {kinds['none']} | "
                   f"{med('in')} | {med('out')} | {med('other')} |")
    return "\n".join(out)


def main() -> None:
    print("## Item 1\n")
    print(item1())
    sets = {"hier157": rows("measure_hier.jsonl"), "hdev": rows("measure_hdev.jsonl")}
    print("## Item 3\n")
    print(item3(sets))
    print("\n## Item 4\n")
    print(item4(sets))
    print("\n## Item 5\n")
    print(item5())


if __name__ == "__main__":
    main()
