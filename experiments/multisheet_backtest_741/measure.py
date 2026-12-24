"""Items 3 and 4 of #741: what human sheet splits look like, and whether they can be predicted.

    cd <a SilkRein worktree>/kicad_mcp
    python <this> PROJECTS.json OUT.jsonl

``PROJECTS.json`` is ``[{"project": id, "root": path to the root .kicad_sch}, ...]`` of
working copies (DEV only). For each project: ``sch_to_spec`` of the root (KiCad's own netlist,
following the hierarchy), then per sheet INSTANCE the measures below, and the agreement of
three predicted partitions with the human one. One JSON line per project.

Definitions (fixed before the first run, see README "Rules"):

* a *part* is a reference with a number (power symbols and flags are not parts); a multi-unit
  part is one part on the sheet of its first unit;
* *pins of a part* = pins of its symbol over all units (``_lib_symbols``), or, when the symbol
  is not there, its pads on nets;
* a *chip* is a part with >= 5 pins;
* a *power net* is a net whose name (without its sheet path) is the value of a power symbol in any
  file of the project, or matches ``POWER_RE``;
* a net *crosses* when its pins are on parts of two or more sheet instances; nets of one pin
  are not counted;
* how a crossing net is expressed, by what its touching sheets' files hold with the net's
  name (without its sheet path): ``power`` (a power symbol of that value), ``global`` (a global
  label), ``hierarchical`` (a hierarchical label or sheet pin; a bus label ``AN[0..7]`` names
  its members), else ``unnamed`` (no label of that name on a touching sheet: KiCad named it
  itself, e.g. ``Net-(R1-Pad2)``, or a label of another name carries it) -- the first that
  applies, in that order.
"""
from __future__ import annotations

import collections
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from sheets import is_power, kids, prop, root_of

POWER_RE = re.compile(r"^([+-]?\d+(\.\d+)?V\d*|[+-]?\d+V\d+|V?CC\w*|V?DD\w*|VSS\w*|VEE\w*|"
                      r"\w*GND\w*|VBAT\w*|VIN|VBUS|3V3|5V|12V|\+\w+|-\w+)$", re.IGNORECASE)
CHIP_PINS = 5


# --- the files ----------------------------------------------------------------------------

def file_labels(path: Path) -> dict:
    """Names a file's own drawing gives nets: hierarchical labels, global labels, power symbol
    values, sheet pins of its sheet blocks, local labels."""
    sch = root_of(path.read_text(encoding="utf-8", errors="replace"))
    if sch is None:
        return {"hier": set(), "global": set(), "power": set(), "sheet_pins": set(),
                "local": set()}
    power = set()
    for s in kids(sch, "symbol"):
        lib = (kids(s, "lib_id") or [[None, ""]])[0][1]
        if is_power(lib, prop(s, "Reference")):
            v = prop(s, "Value")
            if v:
                power.add(v)
    return {"hier": with_bus_members({k[1] for k in kids(sch, "hierarchical_label")
                                      if len(k) > 1}),
            "global": with_bus_members({k[1] for k in kids(sch, "global_label") if len(k) > 1}),
            "local": with_bus_members({k[1] for k in kids(sch, "label") if len(k) > 1}),
            "power": power,
            "sheet_pins": with_bus_members({p[1] for b in kids(sch, "sheet")
                                            for p in kids(b, "pin") if len(p) > 1})}


_BUS = re.compile(r"^(.*?)\[(\d+)\.\.(\d+)\]$")


def with_bus_members(names: set[str]) -> set[str]:
    """``names`` and, for a bus label ``AN[0..7]``, its members ``AN0`` .. ``AN7``."""
    out = set(names)
    for n in names:
        m = _BUS.match(n)
        if m:
            lo, hi = sorted((int(m[2]), int(m[3])))
            out |= {f"{m[1]}{i}" for i in range(lo, hi + 1)}
    return out


def symbol_pins(lib_text: str) -> int:
    return len(re.findall(r"\(pin\s", lib_text or ""))


def short_name(name: str, paths) -> str:
    """KiCad's net name without its sheet path: ``/CH1/IN`` or ``CH1/IN`` -> ``IN``;
    ``/VPP/MCLR``, a root net, -> ``VPP/MCLR``. ``paths``: the instance paths of the design."""
    for pre in sorted(paths, key=len, reverse=True):
        for form in (pre, pre.lstrip("/")):      # sch_to_spec may drop the leading "/"
            if pre != "/" and name.startswith(form):
                return name[len(form):]
    return name.removeprefix("/")


# --- partitions ---------------------------------------------------------------------------

def ari(a: dict, b: dict) -> float | None:
    """Adjusted Rand index of two labelings over the keys they share."""
    keys = sorted(set(a) & set(b))
    n = len(keys)
    if n < 2:
        return None
    table = collections.Counter((a[k], b[k]) for k in keys)
    ra = collections.Counter(a[k] for k in keys)
    rb = collections.Counter(b[k] for k in keys)
    def c2(x):
        return x * (x - 1) / 2
    idx = sum(c2(v) for v in table.values())
    sa, sb = sum(c2(v) for v in ra.values()), sum(c2(v) for v in rb.values())
    expected = sa * sb / c2(n)
    top = (sa + sb) / 2
    if top == expected:
        return 1.0 if idx == expected else 0.0
    return (idx - expected) / (top - expected)


def purity(pred: dict, truth: dict) -> float | None:
    """Share of parts whose predicted cluster's majority human sheet is their own."""
    keys = sorted(set(pred) & set(truth))
    if not keys:
        return None
    by = collections.defaultdict(collections.Counter)
    for k in keys:
        by[pred[k]][truth[k]] += 1
    return sum(c.most_common(1)[0][1] for c in by.values()) / len(keys)


def around_chips(parts, pins, nets, power) -> dict:
    """Partition (a): every chip is a cluster; every other part joins the chip it reaches in
    the fewest hops over non-power nets through non-chip parts (a tie: the chip with more pins
    on the part's own nets, then the lower reference); a part that reaches no chip is a
    cluster of its own component of non-chip parts."""
    chips = sorted(r for r in parts if pins.get(r, 0) >= CHIP_PINS)
    on = collections.defaultdict(set)      # part -> non-power nets
    members = {}
    for n in nets:
        if n["name"] in power or len(n["nodes"]) < 2:
            continue
        refs = {r for r, _p in n["nodes"] if r in parts}
        members[n["name"]] = refs
        for r in refs:
            on[r].add(n["name"])
    label = {c: c for c in chips}
    dist = {c: 0 for c in chips}
    frontier = list(chips)
    hop = 0
    while frontier:
        hop += 1
        nxt = collections.defaultdict(list)
        for r in frontier:
            for net in sorted(on[r]):
                for q in members[net]:
                    if q not in dist:
                        nxt[q].append(label[r])
        frontier = []
        for q, cands in sorted(nxt.items()):
            def score(c, q=q):
                shared = sum(1 for net in on[q] if c in members[net])
                return (-shared, -pins.get(c, 0), c)
            label[q] = min(set(cands), key=score)
            dist[q] = hop
            if pins.get(q, 0) < CHIP_PINS:
                frontier.append(q)
    rest = [r for r in sorted(parts) if r not in label]
    seen = set()
    for r in rest:
        if r in seen:
            continue
        comp, todo = set(), [r]
        while todo:
            x = todo.pop()
            if x in comp:
                continue
            comp.add(x)
            todo += [q for net in on[x] for q in members[net] if q not in label]
        for x in comp:
            label[x] = f"orphan:{min(comp)}"
        seen |= comp
    return label


def components(parts, nets, drop) -> dict:
    """Connected components of the parts over the nets not in ``drop``."""
    parent = {r: r for r in parts}
    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    for n in nets:
        if n["name"] in drop:
            continue
        refs = sorted({r for r, _p in n["nodes"] if r in parts})
        for r in refs[1:]:
            parent[find(r)] = find(refs[0])
    return {r: find(r) for r in parts}


def by_annotation(parts) -> dict:
    """Partition (c): the reference number's hundreds (``R213`` -> 2); numbers under 100 are
    one group."""
    out = {}
    for r in parts:
        m = re.search(r"(\d+)$", r)
        out[r] = (int(m[1]) // 100) if m else -1
    return out


# --- one project --------------------------------------------------------------------------

def measure(project: str, root: Path) -> dict:
    from silkrein.schematic.authoring.sch_to_spec import sch_to_spec
    got = sch_to_spec(root)
    if not got.get("ok"):
        return {"project": project, "ok": False, "why": got.get("reason")}
    spec, tree = got["spec"], got.get("sheets") or []
    exact = bool((got.get("netlist_check") or {}).get("exact"))
    path_of = {}                          # spec's sheet key -> instance path
    for s in tree:
        key = None if s["path"] == "/" else "__".join(x for x in s["path"].split("/") if x)
        path_of[key] = s["path"]
    file_of = {s["path"]: s["file"] for s in tree}
    labels = {f: file_labels(root.parent / f) for f in sorted(set(file_of.values()))}
    power_vals = set().union(*(lab["power"] for lab in labels.values()))
    first = {}
    for p in spec["parts"]:
        first.setdefault(p["ref"], p)
    parts = {r: path_of.get(p.get("sheet"), str(p.get("sheet"))) for r, p in first.items()}
    pads = collections.Counter(r for n in spec["nets"] for r, _p in n["nodes"])
    libs = spec.get("_lib_symbols") or {}
    pins = {r: (symbol_pins(libs.get(p.get("symbol"), "")) or pads.get(r, 0))
            for r, p in first.items()}
    nets = [n for n in spec["nets"] if len(n["nodes"]) >= 2]
    paths = [s["path"] for s in tree]

    def short(name):
        return short_name(name, paths)
    power = {n["name"] for n in nets if short(n["name"]) in power_vals
             or POWER_RE.match(short(n["name"]))}

    sheets = collections.defaultdict(lambda: {"parts": [], "nets_inside": 0,
                                              "crossing_touched": 0})
    for r, s in parts.items():
        sheets[s]["parts"].append(r)
    crossing, how, kinds = [], collections.Counter(), {}
    for n in nets:
        on = {parts[r] for r, _p in n["nodes"] if r in parts}
        if len(on) == 1:
            sheets[next(iter(on))]["nets_inside"] += 1
            continue
        if len(on) < 2:
            continue
        name = short(n["name"])
        files = [labels[file_of[s]] for s in on if s in file_of]
        if name in power_vals or any(name in f["power"] for f in files):
            kind = "power"
        elif any(name in f["global"] for f in files):
            kind = "global"
        elif any(name in f["hier"] or name in f["sheet_pins"] for f in files):
            kind = "hierarchical"
        else:
            kind = "unnamed"
        how[kind] += 1
        kinds[n["name"]] = kind
        crossing.append(n["name"])
        for s in on:
            sheets[s]["crossing_touched"] += 1
    # what a sheet is
    owner_of = around_chips(set(parts), pins, nets, power)
    rows = []
    for s, d in sorted(sheets.items()):
        refs = d["parts"]
        two = [r for r in refs if pins.get(r, 0) == 2]
        mine = [r for r in two if owner_of.get(r) in refs]
        f = labels.get(file_of.get(s, ""), {})
        rows.append({"sheet": s, "file": file_of.get(s), "depth": s.count("/") - 1,
                     "parts": len(refs), "chips": sum(pins.get(r, 0) >= CHIP_PINS for r in refs),
                     "two_pin": len(two), "two_pin_owned_here": len(mine),
                     "hier_labels": len(f.get("hier", ())), "global_labels": len(f.get("global", ())),
                     "nets_inside": d["nets_inside"], "crossing_nets": d["crossing_touched"]})
    files = collections.Counter(file_of[s] for s in file_of)
    preds = {
        "a_around_chips": owner_of,
        "b0_components_minus_power": components(set(parts), nets, power),
        "b_components_minus_power_and_crossing": components(set(parts), nets,
                                                             power | set(crossing)),
        "c_annotation_hundreds": by_annotation(parts),
    }
    agree = {k: {"ari": ari(v, parts), "purity": purity(v, parts),
                 "inverse_purity": purity(parts, v), "clusters": len(set(v.values()))}
             for k, v in preds.items()}
    return {"project": project, "ok": True, "netlist_exact": exact,
            "instances": len(tree), "files": len(files),
            "repeated_files": {f: c for f, c in files.items() if c > 1},
            "depth": max((s["depth"] for s in tree), default=0),
            "parts": len(parts), "nets": len(nets), "power_nets": len(power),
            "crossing_nets": len(crossing), "crossing_how": dict(how),
            "crossing_names": sorted(crossing), "paths": paths, "crossing_kind": kinds,
            "sheets": rows, "agreement": agree,
            "partition": {"human": parts, **preds}}


def main() -> None:
    projects = json.loads(Path(sys.argv[1]).read_text())
    out = Path(sys.argv[2])
    sys.path.insert(0, ".")
    import kicad_mcp  # noqa: F401
    with out.open("w") as f:
        for p in projects:
            try:
                row = measure(p["project"], Path(p["root"]))
            except Exception as e:  # noqa: BLE001 -- a failed project is a row
                row = {"project": p["project"], "ok": False, "why": f"{type(e).__name__}: {e}"}
            f.write(json.dumps(row, default=sorted) + "\n")
            print(p["project"], row.get("ok"), row.get("agreement", row.get("why")), flush=True)


if __name__ == "__main__":
    main()
