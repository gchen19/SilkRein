"""#719 — the outside baseline: `schematizer` (MIT) on the same circuits, under the same checks.

convert: a spec (and, if given, a block plan) becomes schematizer's netlist JSON.
check:   any drawn project gets KiCad's netlist against the spec, ERC, and a crossing count
         taken from the wires in the files, so two tools are counted by one ruler.

    python schematizer_arm.py convert SPEC NET.json [--plan PLAN]
    schematizer NET.json -t kicad10 -o OUT --top-name NAME --seed 42
    python schematizer_arm.py check SPEC OUT/NAME.kicad_sch
"""
from __future__ import annotations

import argparse
import collections
import json
import re
import subprocess
import sys
from pathlib import Path

TOKEN = re.compile(r'"((?:[^"\\]|\\.)*)"|([()])|([^\s()"]+)')


def tree(text: str) -> list:
    """An S-expression as nested lists; numbers become numbers."""
    stack: list = [[]]
    for m in TOKEN.finditer(text):
        quoted, paren, bare = m.groups()
        if paren == "(":
            stack.append([])
        elif paren == ")":
            done = stack.pop()
            stack[-1].append(done)
        elif bare is not None:
            try:
                stack[-1].append(float(bare) if "." in bare or "e" in bare else int(bare))
            except ValueError:
                stack[-1].append(bare)
        else:
            stack[-1].append(re.sub(r"\\(.)", r"\1", quoted))
    return stack[0][0]


def kids(node: list, head: str) -> list:
    return [k for k in node if isinstance(k, list) and k and k[0] == head]


def one(node: list, head: str, default=None):
    return next((k[1] if len(k) > 1 else True for k in kids(node, head)), default)


def symbol_of(text: str) -> dict:
    sym = tree(text)
    draw, units = collections.defaultdict(list), collections.defaultdict(lambda: {"pins": []})
    for sub in kids(sym, "symbol"):
        unit, style = sub[1].rsplit("_", 2)[1:]
        if style not in ("0", "1"):
            continue
        for item in sub[2:]:
            if isinstance(item, list):
                draw[unit].append(item)
        for pin in kids(sub, "pin"):
            at = kids(pin, "at")[0]
            units[unit]["pins"].append({"num": str(one(pin, "number")), "name": str(one(pin, "name", "")),
                                        "x": at[1], "y": at[2], "orient": int(at[3]) if len(at) > 3 else 0,
                                        "_type": pin[1]})
    # pins shared by all units (supply pins of a quad gate): its writer drops them, so unit 1 takes them
    if "0" in units:
        units["1"]["pins"] += units.pop("0")["pins"]
        draw["1"] += kids(["", *draw["0"]], "pin")
        draw["0"] = [k for k in draw["0"] if k[0] != "pin"]
    # the writer drops properties from a numbered unit but copies them from unit 0, where KiCad refuses the file
    for unit in units:
        draw[unit].extend(kids(sym, "property"))
    names = (kids(sym, "pin_names") or [[]])[0]
    prefix = next((p[2] for p in kids(sym, "property") if p[1] == "Reference"), "U")
    return {"name": sym[1].split(":", 1)[-1], "ref_prefix": prefix, "draw_cmds": dict(draw),
            "units": dict(units), "pin_names": {"offset": one(names, "offset", 0.508) if names else 0.508,
                                                "hide": bool(names) and ("hide" in names or one(names, "hide") == "yes")}}


def convert(spec: dict, plan: dict | None) -> dict:
    symbols = {k: symbol_of(v) for k, v in spec["_lib_symbols"].items()}
    block = {(s["name"], r): b["name"] for s in (plan or {}).get("sheets", [])
             for b in s["blocks"] for r in b["parts"]}
    net_of = {tuple(map(str, x)): n["name"] for n in spec["nets"] for x in n["nodes"]}
    kinds, comps, seen = {}, [], {}
    for p in spec["parts"]:
        sheet = p.get("sheet") or "main"
        if p["ref"] in seen:
            if seen[p["ref"]] != sheet:
                print(f"{p['ref']}: units on two sheets, kept on the first", file=sys.stderr)
            continue
        seen[p["ref"]] = sheet
        path = ["", sheet]
        if plan:
            path.append(block[sheet, p["ref"]])
        path = ["", *(re.sub(r"[^A-Za-z0-9]+", "_", x).strip("_") for x in path[1:])]
        pins = [x for u in symbols[p["symbol"]]["units"].values() for x in u["pins"]]
        kinds.update({(p["ref"], x["num"]): x["_type"] for x in pins})
        comps.append({"ref": p["ref"], "value": p.get("value", ""), "footprint": p.get("footprint", ""),
                      "lib_id": p["symbol"], "hiertuple": path,
                      "pins": [{"num": x["num"], "net": net_of.get((p["ref"], x["num"]), "__NC")} for x in pins]})
    nets = [{"name": n["name"], "code": i + 1, "implicit": n["name"].startswith(("Net-(", "unconnected-")),
             "nodes": [{"ref": r, "pin": str(q), "pintype": kinds.get((r, str(q)), "passive")} for r, q in n["nodes"]]}
            for i, n in enumerate(spec["nets"])]
    nets.append({"name": "__NC", "nc": True, "nodes": []})
    return {"format": "skidl-generic-netlist", "version": 1, "symbols": symbols, "components": comps, "nets": nets}


def crossings(path: Path) -> tuple[int, int, int]:
    """Wire crossings without a junction, wires and labels of one file, from its text alone."""
    sch = tree(path.read_text())
    wires = []
    for w in kids(sch, "wire"):
        a, b = (tuple(round(v, 3) for v in q[1:3]) for q in kids(kids(w, "pts")[0], "xy"))
        wires.append((min(a, b), max(a, b)))
    dots = {tuple(round(v, 3) for v in kids(j, "at")[0][1:3]) for j in kids(sch, "junction")}
    flat = [(a, b) for a, b in wires if a[1] == b[1] and a != b]
    tall = [(a, b) for a, b in wires if a[0] == b[0] and a != b]
    n = {(t[0][0], f[0][1]) for f in flat for t in tall
         if f[0][0] < t[0][0] < f[1][0] and t[0][1] < f[0][1] < t[1][1]} - dots
    names = sum(len(kids(sch, k)) for k in ("label", "global_label", "hierarchical_label"))
    return len(n), len(wires), names


def pages(root: Path) -> collections.Counter:
    """Every sheet file under a root, with how often it is used."""
    used: collections.Counter = collections.Counter({root: 1})
    for s in kids(tree(root.read_text()), "sheet"):
        name = next(p[2] for p in kids(s, "property") if p[1] in ("Sheetfile", "Sheet file"))
        used.update(pages(root.parent / name))
    return used


def check(spec: dict, root: Path) -> dict:
    from silkrein.core.authoring.netlist_partition import check_netlist_partition

    same = check_netlist_partition(root, [(n["name"], [tuple(x) for x in n["nodes"]]) for n in spec["nets"]])
    used = pages(root)
    drawn = {p[2] for f in used for s in kids(tree(f.read_text()), "symbol")
             for p in kids(s, "property") if p[1] == "Reference"}
    drawn |= {str(one(q, "reference")) for f in used for s in kids(tree(f.read_text()), "symbol")
              for i in kids(s, "instances") for pr in kids(i, "project") for q in kids(pr, "path")}
    refs = {p["ref"] for p in spec["parts"]}
    out = root.with_suffix(".erc.json")
    subprocess.run(["kicad-cli", "sch", "erc", "--format", "json", "-o", str(out), str(root)],
                   capture_output=True, timeout=120, check=False)
    erc = collections.Counter((v["severity"], v["type"]) for s in json.loads(out.read_text())["sheets"]
                              for v in s["violations"])
    count = {f: crossings(f) for f in used}
    unseen = same.get("unverified_pins") or 0
    unseen = unseen if isinstance(unseen, int) else len(unseen)
    # the partition check passes over pins it cannot find, so a file KiCad did not load would pass
    return {"parts": len(refs), "parts_missing": len(refs - drawn), "netlist_ok": bool(same.get("ok")) and not unseen,
            "merged": len(same.get("merged") or []), "split": len(same.get("split") or []),
            "unverified_pins": unseen, "reason": same.get("reason"), "pages": sum(used.values()),
            "crossings": sum(count[f][0] * n for f, n in used.items() if f != root),
            "root_crossings": count[root][0], "labels": sum(count[f][2] * n for f, n in used.items()),
            "erc_errors": {t: n for (s, t), n in erc.items() if s == "error"},
            "erc_warnings": sum(n for (s, _t), n in erc.items() if s == "warning")}


if __name__ == "__main__":
    a = argparse.ArgumentParser(description=__doc__)
    a.add_argument("what", choices=("convert", "check"))
    a.add_argument("spec", type=Path)
    a.add_argument("file", type=Path)
    a.add_argument("--plan", type=Path)
    o = a.parse_args()
    circuit = json.loads(o.spec.read_text())
    if o.what == "check":
        print(json.dumps(check(circuit, o.file)))
    else:
        o.file.write_text(json.dumps(convert(circuit, json.loads(o.plan.read_text()) if o.plan else None)))
