"""Item 2 of #741: count the hierarchical projects in the scanned rows and select a DEV set.

    python select_projects.py refacts WORK            # meta_*.jsonl again from the kept rows
    python select_projects.py count   WORK            # links, roots, completeness -> WORK/tree.json
    python select_projects.py licences WORK           # GitHub's licence of each complete project
    cd <SilkRein worktree>/kicad_mcp && python <this> select WORK   # sch_to_spec, rules 6-8
    python select_projects.py fetch   WORK DIR        # DEV projects reassembled in DIR, checked

Rules (README "Rules", fixed before the first run): a root is a KiCad 6+ file with a sheet
block that is no other file's child; a child is linked from the text alone (instance paths of
KiCad 7+, the root's ``symbol_instances`` / ``sheet_instances`` of KiCad 6); a project is
complete when every ``Sheetfile`` referenced from its root, recursively, is linked to a row.
``manifest.json`` (beside this file) is what ``select`` writes: per project the files with
shard / row / SHA-256 and the path each takes, the licence and the sheet tree. No circuit
text is written into this directory.
"""
from __future__ import annotations

import collections
import gzip
import hashlib
import json
import re
import subprocess
import sys
import time
from pathlib import Path, PurePosixPath

HERE = Path(__file__).resolve().parent
MANIFEST = HERE / "manifest.json"
TARGET = 30
OPEN = frozenset({
    "MIT", "MIT-0", "ISC", "0BSD", "Unlicense", "CC0-1.0", "WTFPL", "Zlib", "BSL-1.0",
    "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "BSD-3-Clause-Clear", "MPL-2.0", "EPL-2.0",
    "CC-BY-4.0", "CC-BY-SA-4.0", "CERN-OHL-P-2.0", "CERN-OHL-W-2.0", "CERN-OHL-S-2.0",
    "GPL-2.0", "GPL-3.0", "LGPL-2.1", "LGPL-3.0", "AGPL-3.0"})   # corpus.py's list, as is


def order(text: str) -> str:
    return hashlib.sha256(f"741:{text}".encode()).hexdigest()


def meta(work: Path) -> list[dict]:
    return [json.loads(line) for f in sorted(work.glob("meta_*.jsonl"))
            for line in f.read_text().splitlines()]


def _parts(path: str) -> list[str]:
    return [x for x in path.split("/") if x]


def children_of(parent: dict, sheet_uuid: str, others: list[dict], root: dict,
                pins: bool = True) -> list[dict]:
    """Rows linked to the sheet block ``sheet_uuid`` of ``parent``: by uuid (rule 4), else --
    the amendment of rule 4a -- by pins, when no row links by uuid."""
    found = [c for c in others if _uuid_link(parent, sheet_uuid, c, root)]
    if found or not pins:
        return found
    block = next(b for b in parent["sheets"] if b["uuid"] == sheet_uuid)
    names = set(parent["sheet_pin_names"][parent["sheets"].index(block)])
    return [c for c in others if c is not parent and c.get("readable") and names
            and set(c.get("hier_label_names") or ()) == names]


def _uuid_link(parent: dict, sheet_uuid: str, c: dict, root: dict) -> bool:
    """Rule 4: ``c`` is the file of ``parent``'s sheet block ``sheet_uuid`` by its uuids."""
    if c is parent or not c.get("readable"):
        return False
    for p in c.get("instance_prefixes") or ():              # KiCad 7+
        comps = _parts(p)
        if len(comps) >= 2 and comps[-1] == sheet_uuid:
            return True
    mine = set(c.get("symbol_uuids") or ())                  # KiCad 6: the root's tables
    for p in root.get("symbol_instances") or ():
        comps = _parts(p)
        if len(comps) >= 2 and comps[-2] == sheet_uuid and comps[-1] in mine:
            return True
    blocks = {b["uuid"] for b in c.get("sheets") or ()}
    for p in root.get("sheet_instances") or () if blocks else ():
        comps = _parts(p)
        if len(comps) >= 2 and comps[-2] == sheet_uuid and comps[-1] in blocks:
            return True
    return False


def tree_of(root: dict, rows: list[dict], depth: int = 0, seen=None, pins: bool = True) -> dict:
    """``{file, row, children: [{name, file, link, ...}]}``; ``link`` is the linked row's key,
    ``None`` when no row links, ``"ambiguous"`` when two different rows do."""
    seen = set() if seen is None else seen
    node = {"key": root["key"], "children": []}
    if depth > 8:
        node["cut"] = "deeper than 8"
        return node
    for b in root.get("sheets") or ():
        kids_ = {c["sha256"]: c for c in children_of(root, b["uuid"], rows, root, pins)}
        child = {"name": b["name"], "file": b["file"], "uuid": b["uuid"],
                 "how": "uuid" if any(_uuid_link(root, b["uuid"], c, root)
                                      for c in kids_.values()) else "pins"}
        if not kids_:
            child["link"] = None
        elif len(kids_) > 1:
            child["link"] = "ambiguous"
        else:
            c = next(iter(kids_.values()))
            child["link"] = c["key"]
            if c["key"] in seen:
                child["loop"] = True
            else:
                child["tree"] = tree_of(c, rows, depth + 1, seen | {root["key"]}, pins)
        node["children"].append(child)
    return node


def complete(node: dict) -> bool:
    by_file = collections.defaultdict(set)
    def walk(n):
        ok = True
        for c in n["children"]:
            by_file[c["file"]].add(c["link"])
            if c["link"] in (None, "ambiguous") or c.get("loop") or n.get("cut"):
                ok = False
            elif "tree" in c:
                ok = walk(c["tree"]) and ok
        return ok
    ok = walk(node)
    rows_ = collections.defaultdict(set)
    for f, links in by_file.items():
        for k in links:
            rows_[k].add(f)
    # one row per sheet file, and one sheet file per row (a row linked from two different
    # Sheetfile names leaves one of them without its own file)
    return ok and all(len(v) == 1 for v in by_file.values()) and all(
        len(v) == 1 for v in rows_.values()) and node["key"] not in rows_


def refacts(work: Path) -> None:
    """``meta_*.jsonl`` again from the kept rows, with the facts ``sheets.py`` reads today."""
    sys.path.insert(0, str(HERE))
    from sheets import file_facts
    for f in sorted(work.glob("rows_*.jsonl.gz")):
        with gzip.open(f, "rt") as g:
            rows = [json.loads(line) for line in g]
        out = work / f.name.replace("rows_", "meta_").replace(".jsonl.gz", ".jsonl")
        out.write_text("".join(json.dumps({k: r[k] for k in ("shard", "row", "name", "sha256")}
                                          | file_facts(r["sch"])) + "\n" for r in rows))


def _links(node: dict) -> list:
    """Every child link of a tree, depth first."""
    out = []
    for c in node["children"]:
        out.append(c["link"])
        if "tree" in c:
            out += _links(c["tree"])
    return out


def count(work: Path, pins: bool = True) -> None:
    rows = meta(work)
    for r in rows:
        r["key"] = f"{r['shard']}#{r['row']}"
    out = {"rows": len(rows), "kicad6plus": sum(bool(r.get("kicad6plus")) for r in rows)}
    with_sheet = [r for r in rows if r.get("sheets")]
    out["rows_with_sheet_block"] = len(with_sheet)
    out["projects"] = len({r["name"] for r in rows})
    by_project = collections.defaultdict(list)
    for r in rows:
        if r.get("readable"):
            by_project[r["name"]].append(r)
    projects = {}
    for name, rs in sorted(by_project.items()):
        uniq = {}
        for r in rs:
            uniq.setdefault(r["sha256"], r)
        rs = list(uniq.values())
        if not any(r.get("sheets") for r in rs):
            continue
        linked = set()
        for r in rs:
            for b in r.get("sheets") or ():
                linked |= {c["key"] for c in children_of(r, b["uuid"], rs, r, pins)}
        roots = [r for r in rs if r.get("sheets") and r["key"] not in linked]
        trees = [tree_of(r, rs, pins=pins) for r in roots]
        projects[name] = {"rows": len(rs), "roots": [
            {"key": t["key"], "complete": complete(t), "tree": t,
             "sha256": next(r["sha256"] for r in rs if r["key"] == t["key"]),
             "version": next(r.get("version") for r in rs if r["key"] == t["key"])}
            for t in trees]}
    out["projects_with_a_sheet_block"] = len(projects)
    out["projects_with_a_root"] = sum(bool(p["roots"]) for p in projects.values())
    out["projects_with_a_complete_root"] = sum(any(r["complete"] for r in p["roots"])
                                                 for p in projects.values())
    out["roots"] = sum(len(p["roots"]) for p in projects.values())
    out["complete_roots"] = sum(r["complete"] for p in projects.values() for r in p["roots"])
    why = collections.Counter()
    for p in projects.values():
        for r in p["roots"]:
            if r["complete"]:
                continue
            links = _links(r["tree"])
            why["a sheet file has no row" if None in links else
                "a sheet file matches two rows" if "ambiguous" in links else "other"] += 1
    out["incomplete_roots_why"] = dict(why)
    how = collections.Counter()
    for p in projects.values():
        for r in p["roots"]:
            if r["complete"]:
                def walk(n):
                    for c in n["children"]:
                        how[c["how"]] += 1
                        if "tree" in c:
                            walk(c["tree"])
                walk(r["tree"])
    out["complete_roots_links_by"] = dict(how)
    out["linking"] = "uuid, else sheet pins = hierarchical labels" if pins else "uuid only"
    tag = "" if pins else "_uuid_only"
    (work / f"tree{tag}.json").write_text(json.dumps(projects))
    (work / f"counts{tag}.json").write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))


def licences(work: Path) -> None:
    projects = json.loads((work / "tree_uuid_only.json").read_text())  # rule 4 as fixed
    path = work / "lic.json"
    known = json.loads(path.read_text()) if path.exists() else {}
    todo = sorted(n for n, p in projects.items() if any(r["complete"] for r in p["roots"])
                  and n not in known)
    for i in range(0, len(todo), 6):
        some = todo[i:i + 6]
        done = subprocess.run(
            ["gh", "api", "-X", "GET", "search/repositories", "-f",
             "q=" + " ".join(f"repo:{n}" for n in some), "--jq",
             '.items[]|[.full_name,(.license.spdx_id//"none"),(.fork|tostring)]|@tsv'],
            capture_output=True, text=True, check=False)
        said = [line.split("\t") for line in done.stdout.splitlines()] if not done.returncode else []
        found = {a[0].lower(): a[1:] for a in said}
        known.update({n: found.get(n.lower(), ["not found", "?"]) for n in some})
        path.write_text(json.dumps(known))
        time.sleep(2.2)
    print(len(known), "licences known;", collections.Counter(v[0] for v in known.values()))


def texts(work: Path, keys: set[str]) -> dict[str, str]:
    want = collections.defaultdict(set)
    for k in keys:
        shard, row = k.rsplit("#", 1)
        want[shard].add(int(row))
    out = {}
    for f in sorted(work.glob("rows_*.jsonl.gz")):
        with gzip.open(f, "rt") as g:
            for line in g:
                r = json.loads(line)
                if r["row"] in want.get(r["shard"], ()):
                    out[f"{r['shard']}#{r['row']}"] = r["sch"]
    return out


def _safe(rel: str) -> PurePosixPath | None:
    p = PurePosixPath(rel.replace("\\", "/"))
    if p.is_absolute() or ".." in p.parts or not p.name.endswith(".kicad_sch"):
        return None
    return p


def _project_name(text: str) -> str | None:
    m = re.search(r'\(instances\s*\(project\s+"([^"]*)"', text)
    return m[1] if m else None


def files_of(tree: dict) -> list[tuple[str, str]]:
    """``[(row key, path in the project)]``; the root first, at ``None``."""
    out, seen = [(tree["key"], None)], {tree["key"]}
    def walk(n):
        for c in n["children"]:
            if c["link"] not in seen:
                seen.add(c["link"])
                out.append((c["link"], c["file"]))
            if "tree" in c:
                walk(c["tree"])
    walk(tree)
    return out


def assemble(tree: dict, text: dict[str, str], into: Path, fallback: str) -> Path | None:
    """The project written under ``into``: the root named for the project its children's
    instances record (else ``fallback``), each child at its ``Sheetfile`` path."""
    files = files_of(tree)
    names = collections.Counter(n for k, _p in files[1:] if (n := _project_name(text[k])))
    stem = names.most_common(1)[0][0] if names else (_project_name(text[files[0][0]]) or fallback)
    stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", stem) or "root"
    into.mkdir(parents=True, exist_ok=True)
    root = into / f"{stem}.kicad_sch"
    root.write_text(text[files[0][0]], encoding="utf-8")
    for k, rel in files[1:]:
        p = _safe(rel)
        if p is None:
            return None
        dest = into / p
        if dest == root:
            return None
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text[k], encoding="utf-8")
    return root


def refusal(got: dict) -> str:
    if not got.get("ok"):
        return "KiCad cannot read it"
    if not (got.get("netlist_check") or {}).get("exact"):
        return "its spec is not exactly KiCad's netlist"
    spec = got["spec"]
    refs = {p["ref"] for p in spec["parts"]}
    if not refs:
        return "no parts"
    if any(not re.search(r"\d$", r) for r in refs):
        return "parts without a number"
    placed = collections.Counter((p["ref"], p.get("unit")) for p in spec["parts"])
    seen = collections.Counter((ref, pad) for n in spec["nets"] for ref, pad in n["nodes"])
    if max(placed.values()) > 1 or max(seen.values(), default=0) > 1:
        return "two parts share a reference"
    if not any(p.get("sheet") is not None for p in spec["parts"]):
        return "no part on a sub-sheet"
    return ""


def shape_of(spec: dict) -> str:
    symbols = sorted(str(p["symbol"]).split(":")[-1] for p in spec["parts"])
    degrees = sorted(len(n["nodes"]) for n in spec["nets"] if len(n["nodes"]) > 1)
    return hashlib.sha256(json.dumps([symbols, degrees]).encode()).hexdigest()


def select(work: Path) -> None:
    sys.path.insert(0, ".")
    import kicad_mcp  # noqa: F401, I001  -- before any silkrein import
    from silkrein.schematic.authoring.sch_to_spec import sch_to_spec
    projects = json.loads((work / "tree_uuid_only.json").read_text())  # rule 4 as fixed
    known = json.loads((work / "lic.json").read_text())
    rows = {f"{m['shard']}#{m['row']}": m for m in meta(work)}
    why = collections.Counter()
    cands = collections.defaultdict(list)
    for name, p in projects.items():
        good = [r for r in p["roots"] if r["complete"]]
        if not good:
            continue
        lic, fork = known.get(name, ["not found", "?"])
        if lic not in OPEN or fork != "false":
            why[f"licence {lic}" if lic not in OPEN else "a fork"] += 1
            continue
        for r in good:
            keys = [k for k, _p in files_of(r["tree"])]
            if not all(rows[k].get("kicad6plus") for k in keys):
                why["a file older than KiCad 6"] += 1
                continue
            cands[name.split("/")[0].lower()].append({"project": name, "licence": lic, **r})
    # every candidate root is read (the census of item 2); then rules 7-8 take the set
    passed = collections.defaultdict(list)        # owner -> [(order, candidate, got, root)]
    census = collections.Counter()
    every = {k for v in cands.values() for c in v for k, _p in files_of(c["tree"])}
    text_all = texts(work, every)                 # one pass over the kept rows
    for owner in sorted(cands, key=order):
        projects_ok = set()
        for c in sorted(cands[owner], key=lambda c: order(c["sha256"])):
            keys = {k for k, _p in files_of(c["tree"])}
            folder = work / "read" / order(c["key"])[:16]
            root = assemble(c["tree"], {k: text_all[k] for k in keys}, folder,
                            c["project"].split("/")[-1])
            if root is None:
                why["a sheet file path is unsafe or clashes"] += 1
                continue
            try:
                got = sch_to_spec(root)
            except Exception as e:  # noqa: BLE001 -- a stranger's file
                got = {"ok": False, "reason": f"{type(e).__name__}: {e}"}
            if reason := refusal(got):
                why[reason] += 1
                continue
            projects_ok.add(c["project"])
            passed[owner].append((c, got, root))
        census["projects passing rule 6"] += len(projects_ok)
        census["owners passing rule 6"] += bool(projects_ok)
    taken, shapes = [], set()
    for owner in sorted(passed, key=order):
        if len(taken) >= TARGET:
            break
        for c, got, root in passed[owner]:
            if (shape := shape_of(got["spec"])) in shapes:
                why["a copy of one already taken"] += 1
                continue
            shapes.add(shape)
            taken.append({"project": c["project"], "licence": c["licence"],
                          "root_file": root.name,
                          "files": [{"shard": k.rsplit("#", 1)[0], "row": int(k.rsplit("#", 1)[1]),
                                     "sha256": rows[k]["sha256"], "path": p or root.name,
                                     "file_version": rows[k].get("version")}
                                    for k, p in files_of(c["tree"])],
                          "sheet_tree": got.get("sheets"),
                          "parts": len({p["ref"] for p in got["spec"]["parts"]}),
                          "nets": len(got["spec"]["nets"])})
            break
    for i, t in enumerate(taken, 1):
        t["id"] = f"hdev{i:03d}"
    counts = json.loads((work / "counts.json").read_text())
    MANIFEST.write_text(json.dumps({
        "issue": 741, "dataset": "bshada/open-schematics",
        "revision": "5c74c3648d22e73426bbeb4691397d9cc8053e34", "shards": "first 240, corpus.py order",
        "split": "dev (all); owners of the #366 test half and its excluded.json dropped unread",
        "counts": counts, "candidate_owners": len(cands),
        "candidate_projects": len({c["project"] for v in cands.values() for c in v}),
        "census": dict(census),
        "refused": dict(why.most_common()),
        "projects": [{"id": t.pop("id"), **t} for t in taken]}, indent=1) + "\n")
    print(len(taken), "taken of", len(cands), "candidate owners; refused", dict(why.most_common()))


def fetch(work: Path, out: Path) -> None:
    """Reassemble the manifest's projects in ``out/<id>/`` from the scanned rows, checked."""
    m = json.loads(MANIFEST.read_text())
    keys = {f"{f['shard']}#{f['row']}" for p in m["projects"] for f in p["files"]}
    text = texts(work, keys)
    roots = []
    for p in m["projects"]:
        for f in p["files"]:
            t = text[f"{f['shard']}#{f['row']}"]
            if hashlib.sha256(t.encode()).hexdigest() != f["sha256"]:
                msg = f"{p['id']}: row {f['shard']}#{f['row']} changed"
                raise ValueError(msg)
            dest = out / p["id"] / f["path"]
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(t, encoding="utf-8")
        roots.append({"project": p["id"], "root": str(out / p["id"] / p["root_file"])})
    (out / "roots.json").write_text(json.dumps(roots, indent=1))
    print(len(roots), "projects in", out)


def main() -> None:
    do, work = sys.argv[1], Path(sys.argv[2])
    if do == "count" and "--uuid-only" in sys.argv:
        count(work, pins=False)
    elif do == "fetch":
        fetch(work, Path(sys.argv[3]))
    else:
        {"refacts": refacts, "count": count, "licences": licences, "select": select}[do](work)


if __name__ == "__main__":
    main()
