"""The 5 projects of the schematic-regeneration benchmark (PROTOCOL.md section 2, #812).

    python corpus.py select WORK [--shards 40]   # find them, write manifest.json
    python corpus.py fetch DIR                   # rebuild DIR/<slot>/ from manifest.json, checked

``fetch`` needs only the standard library. ``select`` also needs ``pyarrow``, ``fsspec`` and
``aiohttp`` (to read the dataset), ``git``, ``gh`` and kicad-cli (``--kicad-cli`` or $KICAD_CLI).

Eligibility is decided from KiCad's own netlist XML. No silkrein code is used: a project must not
be chosen, or passed over, because of what the pipeline makes of it. Nothing of a circuit is
committed, and everything downloaded is data from strangers: it is parsed, never run.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import posixpath
import random
import re
import shutil
import subprocess
import tempfile
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
MANIFEST = HERE / "manifest.json"
DATASET = "bshada/open-schematics"
REVISION = "5c74c3648d22e73426bbeb4691397d9cc8053e34"
SEED = 812
KICAD_6 = 20211123                              # the sheet format of the 6.0.0 release
#: slot: (fewest sheets, most sheets, fewest parts, most parts); sheets include the root
SLOTS = {"S": (1, 1, 8, 15), "M1": (1, 1, 16, 40), "M2": (1, 1, 16, 40),
         "L": (1, 1, 41, 100), "H": (3, 10**6, 30, 120)}
PERMISSIVE = frozenset({
    "MIT", "MIT-0", "ISC", "0BSD", "BSD-2-Clause", "BSD-3-Clause", "Apache-2.0", "Zlib",
    "BSL-1.0", "Unlicense", "CC0-1.0", "CC-BY-4.0", "CERN-OHL-P-2.0"})
#: The directories of KiCad's own demos/ tree.
DEMOS = ("cm5_minima", "complex_hierarchy", "constraints", "custom_pads_test", "ecc83", "ecc83-pp",
         "electric", "flat_hierarchy", "interf_u", "jetson-agx-thor-baseboard",
         "kit-dev-coldfire-xilinx_5213", "microwave", "multichannel", "openair-max",
         "pic_programmer", "royalblue54L_feather", "simulation", "sonde xilinx", "stickhub",
         "test_pads_inside_pads", "test_xil_95108", "tiny_tapeout", "video", "vme-wren")
#: What a reading of the licence file, README, title blocks and hardware directory found, where
#: GitHub's word is not enough. ``select`` stops at an otherwise eligible project nobody has read.
READ: dict[str, dict[str, str]] = {
    "johnmgreenwell/demo-drivers": {"evidence":
        "LICENSE: 'MIT License / Copyright (c) 2024 John Greenwell'. README.md: 'The overall "
        "schematic for the test setup and associated CAD files are included', and under License "
        "'MIT \u00a9 2024 John Greenwell'. Title block: company 'John Greenwell', no licence. "
        "No other licence is named in any text file of the repository."},
    "ZhiFun/FunHome": {"evidence":
        "LICENSE: 'MIT License / Copyright (c) 2024 Zhi.Fun'. README.md: 'Offers hardware design for "
        "PCB fabrication', no licence of its own. No title block. The only other licences are those "
        "of firmware libraries under funHomeSwitch/firmware/**/.pio/libdeps (LGPL-2.1, MIT)."},
    "InzynierDomu/PhECMeter": {"evidence":
        "LICENSE: 'MIT License / Copyright (c) 2022 In\u017cynier Domu'. README.md shows GitHub's "
        "licence badge and names no other. No title block. The only other licences are those of "
        "firmware libraries under .pio/libdeps (GPL-3.0, MIT)."},
    "pu2clr/QN8066": {"evidence":
        "LICENSE: 'MIT License / Copyright (c) 2024 Ricardo Lima Caratti'. README.md: 'This library "
        "can be freely distributed using the MIT Free Software model'. Title block: company 'Ricardo "
        "Lima Caratti', no licence. The only other licence is GPL-3.0 on a firmware file, Rotary.cpp, "
        "of other examples."},
    "paeber/led-driver-starfish": {"evidence":
        "LICENSE: 'MIT License / Copyright (c) 2023 Pascal Eberhard'. README.md: 'The pcb is designed "
        "with KiCad', no licence of its own. Title blocks: company 'PaEber Electronics', no licence. "
        "The only other licences are those of scripts inside the generated starfish/bom/*.html."},
    "Andresse2020/NovaDrone-Hardware": {"refuse":
        "README: hardware under CERN-OHL-W v2 (GitHub states no licence it knows)"},
    "upsidedownlabs/Muscle-BioAmp-Candy": {"refuse":
        "README: hardware under CERN-OHL-S-2.0 (GitHub states no licence it knows)"},
    "luchazam/ce-box-outdoor": {"refuse":
        "LICENSE.md in the schematics directories: CC BY-NC-SA 3.0; no licence at the top"},
}


def _order(text: str) -> str:
    """The fixed shuffle key of the protocol."""
    return hashlib.sha256(f"{SEED}:{text}".encode()).hexdigest()


def _plain(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


# --- who is locked ----------------------------------------------------------------------------

def _locks() -> tuple[set[str], set[str], list[str]]:
    """Owners of the locked half of #366, its excluded projects, and the TEST names of #157."""
    old = HERE.parent / "open_schematics_366"
    circuits = json.loads((old / "manifest.json").read_text())["circuits"]
    owners = {c["project"].split("/")[0].lower() for c in circuits if c["split"] == "test"}
    projects = {p.lower() for p in json.loads((old / "excluded.json").read_text())["projects"]}
    split = json.loads((HERE.parent / "hier_corpus_157" / "split.json").read_text())
    return owners, projects, split["test"]


def locked(project: str) -> str:
    """Why a project may not be looked at, judged by its name alone, or an empty text."""
    owners, projects, tests = _locks()
    owner, repo = project.lower().split("/", 1)
    if owner in owners:
        return "locked: its owner is in the test half of open_schematics_366"
    if project.lower() in projects:
        return "locked: in excluded.json of open_schematics_366"
    if owner == "kicad" or _plain(repo) in {_plain(d) for d in DEMOS}:
        return "locked: a KiCad demo, by name"
    if any(len(_plain(t)) > 7 and _plain(t) in _plain(project) for t in tests):
        return "locked: a TEST project of hier_corpus_157, by name"
    return ""


# --- the dataset ------------------------------------------------------------------------------

def _web():
    import fsspec
    return fsspec.filesystem("https", client_kwargs={"trust_env": True})


def _shards() -> list[str]:
    """All shards of the pinned revision, shuffled with the protocol's seed."""
    url = f"https://huggingface.co/api/datasets/{DATASET}/revision/{REVISION}"
    found = json.loads(_web().cat(url))["siblings"]
    names = sorted(s["rfilename"] for s in found if s["rfilename"].endswith(".parquet"))
    random.Random(SEED).shuffle(names)
    return names


def _blob(data: bytes) -> str:
    """Git's name for a file with this content, which finds the file in a repository."""
    return hashlib.sha1(b"blob %d\0" % len(data) + data, usedforsecurity=False).hexdigest()


def _scan(shard: str, work: Path) -> list[dict]:
    """What identifies each sheet of a shard. The names are read first, and the text of a locked
    project is never looked at."""
    kept = work / "scan" / (Path(shard).stem + ".json")
    if kept.is_file():
        return json.loads(kept.read_text())
    import pyarrow.parquet as pq
    url = f"https://huggingface.co/datasets/{DATASET}/resolve/{REVISION}/{shard}"
    for wait in (5, 20, 60, 120, None):          # the site answers 429 when it is asked too fast
        try:
            with _web().open(url, block_size=2**20) as f:
                table = pq.ParquetFile(f)
                names = table.read(columns=["name"])["name"].to_pylist()
                texts = table.read(columns=["schematic"])["schematic"]
            break
        except Exception:
            if wait is None:
                raise
            time.sleep(wait)
    rows = []
    for i, name in enumerate(names):
        row = {"shard": shard, "row": i, "project": name, "version": 0, "blobs": []}
        if not locked(name):
            text = texts[i].as_py() or ""
            stated = re.match(r"\s*\(kicad_sch\s*\(version\s+(\d+)", text)
            row["version"] = int(stated[1]) if stated else 0
            # The dataset holds text; the file may have had Windows line ends.
            row["blobs"] = [_blob(t.encode()) for t in (text, text.replace("\n", "\r\n"))]
        rows.append(row)
    kept.parent.mkdir(parents=True, exist_ok=True)
    kept.write_text(json.dumps(rows))
    return rows


# --- a project's repository -------------------------------------------------------------------

def _about(project: str, work: Path) -> dict:
    """GitHub's word on a repository: its present name, whether it is a fork, its licence."""
    kept = work / "about" / (project.replace("/", "__") + ".json")
    if not kept.is_file():
        done = subprocess.run(["gh", "api", f"repos/{project}"], capture_output=True, text=True,
                              check=False)
        said = json.loads(done.stdout or "{}")
        if done.returncode and str(said.get("status")) not in {"404", "451"}:
            raise RuntimeError(done.stderr)
        kept.parent.mkdir(parents=True, exist_ok=True)
        kept.write_text(json.dumps(
            {"name": said.get("full_name"), "fork": said.get("fork"),
             "licence": (said.get("license") or {}).get("spdx_id") or "none"}))
    return json.loads(kept.read_text())


class Repo:
    """A bare clone that fetches file contents only when they are asked for."""

    def __init__(self, name: str, work: Path) -> None:
        self.folder = work / "repos" / (name.replace("/", "__") + ".git")
        if not self.folder.is_dir():
            part = self.folder.with_suffix(".part")
            shutil.rmtree(part, ignore_errors=True)
            part.parent.mkdir(parents=True, exist_ok=True)
            self._run("clone", "-q", "--bare", "--depth", "1", "--filter=blob:none",
                      f"https://github.com/{name}.git", str(part), at=part.parent)
            part.rename(self.folder)
        self.head = self.git("rev-parse", "HEAD").decode().strip()

    @staticmethod
    def _run(*args: str, at: Path, feed: bytes | None = None) -> bytes:
        return subprocess.run(
            ["git", "-c", "credential.helper=", "-c", "core.hooksPath=/dev/null", *args], cwd=at,
            input=feed, stdout=subprocess.PIPE, check=True, timeout=900,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"}).stdout

    def git(self, *args: str, feed: bytes | None = None) -> bytes:
        return self._run(*args, at=self.folder, feed=feed)

    def files(self, commit: str) -> dict[str, str]:
        """``{path: blob}`` of the ordinary files of a commit; no links, no submodules."""
        lines = self.git("ls-tree", "-r", "-z", commit).decode(errors="surrogateescape").split("\0")
        parts = [line.split("\t", 1) for line in lines if line]
        return {path: meta.split()[2] for meta, path in parts if meta.startswith("100")}

    def read(self, blobs: list[str]) -> dict[str, bytes]:
        """The contents, fetched together: one request, not one per file."""
        if blobs:
            self.git("-c", "fetch.negotiationAlgorithm=noop", "fetch", "-q", "origin", "--no-tags",
                     "--no-write-fetch-head", "--recurse-submodules=no", "--filter=blob:none",
                     "--stdin", feed="\n".join(sorted(set(blobs))).encode())
        return {b: self.git("cat-file", "blob", b) for b in set(blobs)}

    def commit_with(self, blob: str) -> str | None:
        """The newest commit that still holds a file which is gone from the head."""
        if (self.folder / "shallow").exists():
            self.git("fetch", "-q", "--unshallow", "--filter=blob:none", "origin")
        found = self.git("log", "--all", "--no-renames", "--format=%H %P", f"--find-object={blob}")
        for line in found.decode().splitlines():
            for commit in line.split():                      # it was added here, or removed here
                if blob in self.files(commit).values():
                    return commit
        return None


def _sheet_files(text: bytes) -> list[str]:
    """The sheet files a sheet names (KiCad 6 wrote ``Sheet file``, later versions ``Sheetfile``)."""
    found = re.findall(rb'\(property\s+"Sheet ?file"\s+"((?:[^"\\]|\\.)*)"', text)
    return [f.decode(errors="replace") for f in found]


def _root_of(path: str, parents: dict[str, list[str]]) -> str:
    """The top of the project a sheet belongs to. The dataset also lists sub-sheets."""
    seen = {path}
    while up := sorted(set(parents.get(path, [])) - seen):
        path = up[0]
        seen.add(path)
    return path


def _project_files(root: str, files: dict[str, str], texts: dict[str, bytes],
                   repo: Repo) -> tuple[list[str], list[str]]:
    """The sheets of a project (root first) and the names of sheets that are missing."""
    sheets, missing = [root], []
    for sheet in sheets:
        for name in _sheet_files(texts[files[sheet]]):
            path = posixpath.normpath(posixpath.join(posixpath.dirname(sheet), name))
            if path not in files:
                missing.append(name)
            elif path not in sheets:
                if files[path] not in texts:                 # a sheet without the usual suffix
                    texts.update(repo.read([files[path]]))
                sheets.append(path)
    return sheets, missing


def _beside(root: str, files: dict[str, str], repo: Repo) -> list[str]:
    """The project file, the library tables and the libraries in the repository that they name:
    what a person who opens the project in KiCad would have."""
    folder = posixpath.dirname(root)
    tables = [t for n in ("sym-lib-table", "fp-lib-table")
              if (t := posixpath.join(folder, n)) in files]
    found = [p for p in [posixpath.splitext(root)[0] + ".kicad_pro"] if p in files] + tables
    for text in repo.read([files[t] for t in tables]).values():
        for uri in re.findall(r'\(uri\s+"?\$\{KIPRJMOD\}/([^")]+)', text.decode(errors="replace")):
            lib = posixpath.normpath(posixpath.join(folder, uri))
            found += [p for p in sorted(files) if p == lib
                      or (p.startswith(lib + "/") and p.endswith(".kicad_mod"))]
    return list(dict.fromkeys(found))


# --- is it eligible ---------------------------------------------------------------------------

def netlist(sheet: Path, cli: str) -> tuple[ET.Element | None, str]:
    """KiCad's netlist of a root sheet, and what kicad-cli said."""
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "netlist.xml"
        try:
            done = subprocess.run(
                [cli, "sch", "export", "netlist", "--format", "kicadxml", "-o", out, sheet],
                capture_output=True, text=True, check=False, timeout=300)
        except subprocess.TimeoutExpired:
            return None, "no answer in 300 s"
        said = (done.stdout + done.stderr).strip()
        return (ET.parse(out).getroot() if out.is_file() and not done.returncode else None), said


def facts(tree: ET.Element) -> dict:
    """Part, sheet and pin counts of a netlist."""
    parts = {c.get("ref"): c for c in tree.iter("comp") if not c.get("ref").startswith("#")}
    nets = [[(n.get("ref"), n.get("pin")) for n in net.iter("node") if n.get("ref") in parts]
            for net in tree.iter("net")]
    nodes = Counter(node for net in nets for node in net)
    joined = {ref for net in nets if len({r for r, _ in net}) > 1 for ref, _ in net}
    # KiCad lists two symbols with one reference as one part with two time stamps, which is also
    # how it lists the units of one part. A single symbol may have one pin number twice; that is
    # an odd symbol, not two parts, so it is noted and not refused.
    stamps = {ref: len((c.findtext("tstamps") or "").split()) for ref, c in parts.items()}
    repeated = {ref: pin for (ref, pin), n in nodes.items() if n > 1}
    double = {ref for ref, c in parts.items() if stamps[ref] > max(1, len(list(c.iter("unit"))))}
    double |= {ref for ref in repeated if stamps[ref] > 1}
    return {"parts": len(parts), "sheets": len(list(tree.iter("sheet"))),
            "most_pins": max(Counter(ref for ref, _ in nodes).values(), default=0),
            "joined": len(joined), "unnumbered": sorted(r for r in parts if not r[-1:].isdigit()),
            "double": sorted(double), "repeated_pins": {r: p for r, p in sorted(repeated.items()) if r not in double},
            "notes": []}


def unfit(f: dict, said: str) -> str:
    """Which part of rule 4 a circuit breaks, or an empty text."""
    if f["unnumbered"]:
        return f"parts are not annotated: {', '.join(f['unnumbered'][:5])}"
    if f["double"]:
        return f"parts share a reference: {', '.join(f['double'][:5])}"
    if f["most_pins"] < 5:
        return "no part has 5 or more pins"
    if 3 * f["joined"] < 2 * f["parts"]:
        return f"only {f['joined']} of {f['parts']} parts are on a net with another part"
    if "annotation errors" in said:
        # KiCad says this of power symbols too, and they are not parts.
        f["notes"].append("kicad-cli warns of annotation errors, but no part without a number and "
                          "no shared reference was found in the netlist")
    for ref, pin in f["repeated_pins"].items():
        f["notes"].append(f"{ref}: several pins of this one symbol have the number {pin!r}, on "
                          "different nets; (reference, pin number) does not name one pin")
    return ""


def _examine(project: str, row: dict, repo: Repo, work: Path, cli: str) -> dict:
    """One dataset row: the project it belongs to, and either ``refuse`` or what was measured."""
    commit, files = repo.head, repo.files(repo.head)
    if not set(row["blobs"]) & set(files.values()):
        commit = next((c for b in row["blobs"] if (c := repo.commit_with(b))), None)
        if commit is None:
            return {"refuse": "the dataset's sheet is in no commit of the repository"}
        files = repo.files(commit)
    path = min(p for p, b in files.items() if b in row["blobs"])
    drawn = [p for p in files if p.endswith(".kicad_sch")]
    texts = repo.read([files[p] for p in drawn + [path]])
    parents = defaultdict(list)
    for p in drawn:
        for name in _sheet_files(texts[files[p]]):
            parents[posixpath.normpath(posixpath.join(posixpath.dirname(p), name))].append(p)
    root = _root_of(path, parents)
    if _plain(posixpath.basename(root).rsplit(".", 1)[0]) in {_plain(d) for d in DEMOS}:
        return {"refuse": f"{root}: a KiCad demo, by name"}
    sheets, missing = _project_files(root, files, texts, repo)
    if missing:
        return {"refuse": f"{root}: sheet files are missing: {', '.join(sorted(set(missing))[:5])}"}
    for sheet in sheets:
        stated = re.match(rb"\s*\(kicad_sch\s*\(version\s+(\d+)", texts[files[sheet]])
        if not stated or int(stated[1]) < KICAD_6:
            return {"refuse": f"{sheet}: older than KiCad 6"}
    wanted = sheets + _beside(root, files, repo)
    texts.update(repo.read([files[p] for p in wanted]))
    copy = work / "copies" / project.replace("/", "__") / row["blobs"][0][:12]
    shutil.rmtree(copy, ignore_errors=True)
    for p in wanted:
        (copy / p).parent.mkdir(parents=True, exist_ok=True)
        (copy / p).write_bytes(texts[files[p]])
    tree, said = netlist(copy / root, cli)
    if tree is None:
        return {"refuse": f"{root}: kicad-cli exports no netlist: {said[-200:]}"}
    f = facts(tree)
    if why := unfit(f, said):
        return {"refuse": f"{root}: {why}"}
    fits = [s for s, (a, b, c, d) in SLOTS.items() if a <= f["sheets"] <= b and c <= f["parts"] <= d]
    if not fits:
        return {"refuse": f"{root}: {f['parts']} parts on {f['sheets']} sheet(s) fit no slot"}
    if posixpath.basename(root).startswith("_autosave-"):
        f["notes"].append("the dataset's sheet is an autosave copy that KiCad left in the repository")
    return {"slots": fits, "commit": commit, "root": root, "matched": path, "facts": f,
            "files": {p: hashlib.sha256(texts[files[p]]).hexdigest() for p in wanted},
            "from_head": commit == repo.head}


def _licence_words(repo: Repo, found: dict, out: Path) -> None:
    """Everything in a repository that may state a licence, in one file for a person to read."""
    files = repo.files(found["commit"])
    folder = posixpath.dirname(found["root"])
    named = [p for p in files if re.search(r"licen[cs]e|copying|notice|readme",
                                           posixpath.basename(p), re.IGNORECASE)]
    near = [p for p in files if p.endswith((".md", ".txt", ".kicad_sch", ".kicad_pcb", ".kicad_pro"))
            and (posixpath.dirname(p) == "" or p.startswith(folder + "/") or not folder)]
    word = re.compile(rb"licen[cs]|copyright|\bGPL|\bCERN|OHL|creative ?commons|\bCC.?BY|TAPR|"
                      rb"share.?alike|non.?commercial|all rights|\bMIT\b|open.?source hardware", re.IGNORECASE)
    texts = repo.read([files[p] for p in [*named, *near]])
    lines = [f"{found['commit']} {found['root']}"]
    for p in sorted({*named, *near}):
        hits = [line.strip()[:300].decode(errors="replace")
                for line in texts[files[p]].splitlines() if word.search(line)]
        lines += [f"--- {p} ({len(texts[files[p]])} bytes)", *hits[:25]]
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n")


def _licence_file(repo: Repo, commit: str) -> str | None:
    names = [p for p in repo.files(commit) if re.fullmatch(r"(un)?licen[cs]e.*|copying.*", p, re.IGNORECASE)]
    return min(names, default=None, key=lambda p: (len(p), p))


# --- the two commands -------------------------------------------------------------------------

def _candidate(project: str, rows: list[dict], room: list[str], work: Path, cli: str) -> dict:
    """``refuse`` with a reason, or the slot a project takes and all that the manifest needs."""
    if why := locked(project):
        return {"refuse": why}
    rows = [r for r in rows if r["version"] >= KICAD_6]
    if not rows:
        return {"refuse": "not a KiCad 6 or later schematic"}
    about = _about(project, work)
    if not about["name"]:
        return {"refuse": "the repository is gone"}
    if why := locked(about["name"]):
        return {"refuse": f"{why} (now {about['name']})"}
    if about["fork"]:
        return {"refuse": "a fork"}
    read = READ.get(project, {})
    if "refuse" in read:
        return read
    if about["licence"] not in PERMISSIVE:
        return {"refuse": f"licence, as GitHub states it: {about['licence']}"}
    repo, reasons = Repo(about["name"], work), []
    for row in sorted(rows, key=lambda r: _order(r["blobs"][0])):
        found = _examine(project, row, repo, work, cli)
        if "refuse" in found:
            reasons.append(found["refuse"])
            continue
        slot = next((s for s in found["slots"] if s in room), None)
        if slot is None:
            reasons.append(f"{found['root']}: eligible, but slot {'/'.join(found['slots'])} is taken")
            continue
        licence_file = _licence_file(repo, found["commit"])
        if licence_file is None:
            reasons.append(f"no licence file at the top of commit {found['commit'][:12]}")
            continue
        text = repo.git("cat-file", "blob", f"{found['commit']}:{licence_file}")
        found["files"][licence_file] = hashlib.sha256(text).hexdigest()
        _licence_words(repo, found, work / "reading" / (project.replace("/", "__") + ".txt"))
        return {**found, "slot": slot, "name": about["name"], "licence": about["licence"],
                "licence_file": licence_file, "row": row, "evidence": read.get("evidence"),
                "passed_over": list(dict.fromkeys(reasons))}
    return {"refuse": "; ".join(dict.fromkeys(reasons))}


def select(work: Path, shards: int, cli: str) -> None:
    """Take the first eligible project per slot, in the order of the protocol."""
    with ThreadPoolExecutor(4) as pool:
        rows = [r for part in pool.map(lambda s: _scan(s, work), _shards()[:shards]) for r in part]
    projects = defaultdict(list)
    for r in rows:
        projects[r["project"]].append(r)
    print(f"{shards} shards, {len(rows)} sheets, {len(projects)} projects")
    taken, refused, owners, unread = {}, [], set(), []
    for project in sorted(projects, key=_order):
        room = [s for s in SLOTS if s not in taken]
        if not room:
            break
        if project.split("/")[0].lower() in owners:
            refused.append({"project": project, "reason": "its owner already has a slot"})
            continue
        got = _candidate(project, projects[project], room, work, cli)
        if "refuse" in got:
            refused.append({"project": project, "reason": got["refuse"]})
            continue
        if not got["evidence"]:
            unread.append(project)
        owners.add(project.split("/")[0].lower())
        taken[got["slot"]] = {
            "slot": got["slot"], "project": project, "repo": got["name"], "commit": got["commit"],
            "commit_is_head_at_selection": got["from_head"], "root": got["root"],
            "parts": got["facts"]["parts"], "sheets": got["facts"]["sheets"],
            "licence": got["licence"], "licence_file": got["licence_file"],
            "licence_evidence": got["evidence"], "order": _order(project),
            "dataset": {"shard": got["row"]["shard"], "row": got["row"]["row"],
                        "path": got["matched"]},
            "notes": got["facts"]["notes"], "other_sheets_refused": got["passed_over"],
            "files": [{"path": p, "sha256": h} for p, h in got["files"].items()]}
        print(got["slot"], project, got["root"], got["facts"], flush=True)
    result = {"dataset": DATASET, "revision": REVISION, "seed": SEED, "shards_scanned": shards,
              "sheets_scanned": len(rows), "projects_scanned": len(projects),
              "candidates_examined": len(refused) + len(taken),
              "projects": [taken[s] for s in SLOTS if s in taken], "refused": refused}
    (work / "result.json").write_text(json.dumps(result, indent=1) + "\n")
    print(Counter(re.sub(r"^[^:]*\.kicad_sch: ", "", r["reason"])[:45] for r in refused).most_common())
    if empty := [s for s in SLOTS if s not in taken]:
        raise SystemExit(f"slots still empty: {empty}; scan more shards")
    if unread:
        raise SystemExit(f"read the licences in {work / 'reading'} and fill in READ: {unread}")
    MANIFEST.write_text(json.dumps(result, indent=1) + "\n")


def _download(url: str) -> bytes:
    """A file from GitHub, which now and then answers 503 and is then asked again."""
    for wait in (2, 5, 10, 20, 40, 60, 90, None):
        try:
            with urllib.request.urlopen(url, timeout=60) as answer:
                return answer.read()
        except OSError as e:
            if wait is None or getattr(e, "code", 503) == 404:
                raise
            time.sleep(wait)
    raise AssertionError(url)


def fetch(out: Path) -> None:
    """``out/<slot>/<path in the repository>`` for every file of the manifest. Nothing is written
    that does not have the SHA-256 of the manifest."""
    for p in json.loads(MANIFEST.read_text())["projects"]:
        top = (out / p["slot"]).resolve()
        for f in p["files"]:
            target = (top / f["path"]).resolve()
            if not target.is_relative_to(top):
                raise ValueError(f["path"])
            url = (f"https://raw.githubusercontent.com/{p['repo']}/{p['commit']}/"
                   + urllib.parse.quote(f["path"]))
            data = target.read_bytes() if target.is_file() else _download(url)
            if hashlib.sha256(data).hexdigest() != f["sha256"]:
                msg = f"{p['slot']}: {f['path']} is not the file that was selected"
                raise ValueError(msg)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        print(f"{p['slot']}: {p['repo']}, {len(p['files'])} files, root {p['slot']}/{p['root']}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="do", required=True)
    p = sub.add_parser("select")
    p.add_argument("folder", type=Path, metavar="WORK")
    p.add_argument("--shards", type=int, default=40)
    p.add_argument("--kicad-cli", default=os.environ.get("KICAD_CLI", "kicad-cli"))
    sub.add_parser("fetch").add_argument("folder", type=Path, metavar="DIR")
    a = parser.parse_args()
    a.folder.mkdir(parents=True, exist_ok=True)
    if a.do == "fetch":
        fetch(a.folder)
    else:
        select(a.folder.resolve(), a.shards, a.kicad_cli)


if __name__ == "__main__":
    main()
