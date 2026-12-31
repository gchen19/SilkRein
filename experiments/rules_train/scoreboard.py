"""One row per circuit of what the rules engine ships, measured on the sheet file (prototype).

    python ../open_schematics_366/corpus.py fetch CIRCUITS     # the dev half; test stays locked
    python scoreboard.py CIRCUITS OUT --jobs 4 > rows.jsonl

Every circuit goes through ``build_project(sheet_layout="auto")``, the way a user's does, so the
stage's own checks and the caption pass are in it. When the rule layout hands the sheet over, the
search engine is NOT started: the row says ``drawn_by: fallback`` and why. The sheet is then read
by programs that are not the engine: the scorer of #812 (netlist, ERC errors beyond the human
drawing's, crossings, overlaps) and the owner-rule checkers. The engine's own verdict on each rule
is kept beside theirs, to show where the two disagree. ``--again`` builds each sheet once more in a
new process under another hash seed and compares the bytes.

A row holds ids, counts and rule states only. The circuits are strangers' files: no net name, part
value or finding text of theirs goes into a row.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCORER = HERE.parent / "schematic_regen_812" / "scorer.py"
#: Circuits that stay out, and why. A new one needs a reason that lies in the circuit.
EXCLUDED = {"dev008": "two pins of one part share a number, so the spec cannot say which net each is on (#911)"}
#: The stage hands a sheet over with these words when the rule layout raised an exception.
ENGINE_CRASH = "the rule layout failed: "
LIMITS = ("crossings", "wire_overlap", "wire_body", "wire_text", "text_body", "text_text", "body_body")


def _state(said: dict) -> str:
    """``met`` / ``missed`` / ``n/a`` / ``unchecked`` of one file checker verdict."""
    if not said.get("checked"):
        return "unchecked"
    if not said.get("applicable", True):
        return "n/a"
    return "met" if said.get("ok") else "missed"


def _build(folder: Path, home: Path, name: str = "sheet") -> dict:
    """What ``build_project`` ships for one circuit, with the search engine kept out."""
    from kicad_mcp.authoring.project_builder import build_project
    from silkrein.authoring.authoring import rule_sheet_stage as stage

    class HandedOver(Exception):
        pass

    def no_search(*a, **_k):
        raise HandedOver(a[6])

    # A sheet of an earlier run would be kept: no report, and the same bytes for no good reason.
    shutil.rmtree(home / name, ignore_errors=True)
    seen = {}
    checked = stage._checked_sheet

    def watched(*a, **k):
        seen["report"] = a[5].report
        return checked(*a, **k)

    stage._searched, stage._checked_sheet = no_search, watched
    spec = json.loads((folder / "spec.json").read_text())
    row, start = {}, time.monotonic()
    try:
        # The board's own checks (missing footprints, pins without a pad) must not hide a sheet. The
        # rule stage still refuses joined nets, and the netlist is compared below in any case.
        got = build_project(spec, home / name, project_name="sheet", place_board=False,
                            strict_footprints=False, strict_net_merge=False,
                            strict_supply_pins=False)
        block = got["sheet_layout"]
        row = {"drawn_by": block["drawn_by"]}
    except Exception as e:  # noqa: BLE001 - a circuit that crashes is a result too
        chain, why = e, ""
        while chain is not None and not isinstance(chain, HandedOver):
            chain = chain.__cause__ or chain.__context__
        why = str(chain) if chain is not None else f"{type(e).__name__}: {e}"
        gave_up = chain is not None and not why.startswith(ENGINE_CRASH)
        row = {"drawn_by": "fallback" if gave_up else "crashed", "why_raw": why}
    row["seconds"] = round(time.monotonic() - start, 1)
    sheet = home / name / "sheet.kicad_sch"
    if row["drawn_by"] == "rule":
        row["sha"] = hashlib.sha256(sheet.read_bytes()).hexdigest()[:16]
    if report := seen.get("report"):
        row["engine_rules"] = {
            r.id: "undecided" if r.undecided and r.met is None else
            {True: "met", False: "missed", None: "n/a"}[r.met] for r in report.rules}
        row["cut_short"] = report.cut_short or ""
        row["unknown_parts"] = len(report.unknown)
        row["engine_crossings"] = report.faults.get("crossing", 0)
    return row


def _why_code(why: str, *, crashed: bool) -> str:
    """The reason of a fallback, or the type of an exception, without the names in it."""
    if crashed:
        engine, plain = why.startswith(ENGINE_CRASH), why.removeprefix(ENGINE_CRASH)
        return ("engine " if engine else "") + re.match(r"[\w.]*", plain)[0]
    why = re.sub(r"\(.*?\)", "", why)
    known = ("rule O", "ERC has errors", "wire over a body", "wire along a body", "wire on a pin",
             "joined nets", "text over text", "caption over something", "netlist", "wired pins",
             "no arrangement", "wire_through_body", "wire_on_foreign_pin", "glyph_on_body",
             "body_overlap", "bus_through_body", "parts; the rule layout", "no_connect")
    return "+".join(k for k in known if k in why) or "other"


def _same_circuit(sheet: Path, spec: dict, net: dict) -> bool | None:
    """KiCad's netlist of the sheet against the spec, and against the human file by the scorer. A
    human file may show a part twice; the scorer then misses "a part" that the circuit has once."""
    from silkrein.core.authoring.netlist_partition import check_netlist_partition
    if not net.get("checked"):
        return None
    got = check_netlist_partition(sheet, [(n["name"], [tuple(x) for x in n["nodes"]])
                                          for n in spec["nets"]])
    if not got.get("checked"):
        return None
    broken = net["shorts"] or net["opens"] or net["pins_missing"] or net["pins_extra"]
    return bool(got["ok"] and not got.get("unverified_pins") and not broken)


def _anchors(sheet: Path) -> dict[str, set]:
    """Where each symbol with a ``#`` reference stands on the sheet, in mm."""
    out = collections.defaultdict(set)
    for block in re.split(r"\n\s*\(symbol\s", sheet.read_text())[1:]:
        ref = re.search(r'\(property\s+"Reference"\s+"(#[^"]*)"', block)
        at = re.search(r"\(lib_id\s.*?\(at\s+([-\d.]+)\s+([-\d.]+)", block, re.DOTALL)
        if ref and at:
            out[ref[1]].add((float(at[1]), float(at[2])))
    return out


def _one_mark(hit: dict, anchors: dict[str, set]) -> bool:
    """A supply flag on its supply symbol's anchor, or a mark on the wire that ends at it, is no
    overlap to a reader. Two marks at different places are one, whatever their nets."""
    refs = [m[1] for m in (re.match(r"body (#\S+)", hit[k]) for k in ("a", "b")) if m]
    places = [anchors.get(ref, set()) for ref in refs]
    if hit["kind"] == "body_body":
        return len(places) == 2 and bool(places[0] & places[1])
    ends = {(float(x), float(y)) for x, y in re.findall(r"\(([-\d.]+), ([-\d.]+)\)", hit["a"])}
    return hit["kind"] == "wire_body" and bool(places) and bool(places[0] & ends)


def _named(sheet: Path) -> int:
    """How many nets the sheet joins by name: label texts that stand on it more than once."""
    texts = re.findall(r'\((?:global_|hierarchical_)?label\s+"((?:[^"\\]|\\.)*)"', sheet.read_text())
    return sum(n > 1 for n in collections.Counter(texts).values())


def _measure(folder: Path, sheet: Path) -> dict:
    """The sheet against the human drawing, by programs that are not the engine."""
    sys.path.insert(0, str(HERE.parent / "rule_layout"))
    import owner_rules
    spec = json.loads((folder / "spec.json").read_text())
    human = folder / "human.kicad_sch"

    def scorer(*args):
        ran = subprocess.run([sys.executable, str(SCORER), *map(str, args)], capture_output=True,
                             text=True, timeout=300, check=False)
        return json.loads(ran.stdout)

    said = scorer("compare", human, sheet)
    net, erc, drawing = said["netlist"], said["erc"], said["drawing"]
    if "candidate" not in drawing:  # one of the two could not be read: the other still counts
        drawing = {"original": {"checked": False}, "candidate": scorer("measure", sheet)["drawing"]}

    def counts(side, at):
        d = drawing[side]
        if d.get("checked") is False:
            return None
        out = {k: d[k] for k in LIMITS}
        anchors = _anchors(at)
        for hit in d.get("detail", ()):
            if hit["kind"] in ("body_body", "wire_body") and _one_mark(hit, anchors):
                out[hit["kind"]] -= 1
        return out

    def rules(at):
        got = owner_rules.check(at, spec)
        return {k: _state(v) for k, v in got.items() if k.startswith("O")}

    return {"netlist": _same_circuit(sheet, spec, net), "erc_new": erc.get("new_errors"),
            "erc_new_types": dict(collections.Counter(
                d.get("type", "?") for d in erc.get("new_detail", ())
                if d.get("severity") == "error")),
            "limits": counts("candidate", sheet), "rules": rules(sheet), "named_nets": _named(sheet),
            "human": {"limits": counts("original", human), "rules": rules(human),
                      "named_nets": _named(human)}}


def _size(spec: dict) -> dict:
    parts = {p["ref"] for p in spec["parts"]}
    joined = sum(len(n["nodes"]) for n in spec["nets"] if len(n["nodes"]) > 1)
    return {"parts": len(parts), "joined_pins": joined}


def one(folder: Path, out: Path, only_build: bool) -> dict:
    home = out / folder.name
    home.mkdir(parents=True, exist_ok=True)
    row = {"id": folder.name, **_size(json.loads((folder / "spec.json").read_text())),
           **_build(folder, home, "again" if only_build else "sheet")}
    why = row.pop("why_raw", "")
    (home / ("why2.txt" if only_build else "why.txt")).write_text(why)  # with names: stays outside
    if row["drawn_by"] != "rule":
        row["why"] = _why_code(why, crashed=row["drawn_by"] == "crashed")
    elif not only_build:
        row |= _measure(folder, home / "sheet" / "sheet.kicad_sch")
    return row


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("circuits", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--jobs", type=int, default=4)
    p.add_argument("--only", nargs="+", metavar="ID")
    p.add_argument("--again", action="store_true", help="build twice and compare the bytes")
    p.add_argument("--one", metavar="ID", help=argparse.SUPPRESS)
    p.add_argument("--build-only", action="store_true", help=argparse.SUPPRESS)
    a = p.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    if a.one:
        print(json.dumps(one(a.circuits / a.one, a.out, a.build_only)))
        return
    ids = sorted(f.parent.name for f in a.circuits.glob("*/spec.json")
                 if f.parent.name not in EXCLUDED and (not a.only or f.parent.name in a.only))
    if any(i.startswith("test") for i in ids):
        sys.exit("the test half is for registered tests only")

    def run(name: str, seed: str, *more: str) -> dict:
        got = subprocess.run(
            [sys.executable, __file__, str(a.circuits), str(a.out), "--one", name, *more],
            capture_output=True, text=True, check=False, env={**os.environ, "PYTHONHASHSEED": seed})
        lines = got.stdout.strip().splitlines()
        if got.returncode == 0 and lines:
            return json.loads(lines[-1])
        (a.out / f"{name}.stderr.txt").write_text(got.stderr)
        kind = re.match(r"[\w.]*", (got.stderr.strip().splitlines() or ["?"])[-1])[0]
        return {"id": name, **_size(json.loads((a.circuits / name / "spec.json").read_text())),
                "drawn_by": "crashed", "why": f"measuring {kind}"}

    def both(name: str) -> dict:
        row = run(name, "1")
        if a.again and row["drawn_by"] != "crashed":
            twin = run(name, "2", "--build-only")
            row["repeat"] = (twin["drawn_by"], twin.get("sha")) == (row["drawn_by"], row.get("sha"))
        return row

    with ThreadPoolExecutor(a.jobs) as pool:
        for row in pool.map(both, ids):
            print(json.dumps(row), flush=True)


if __name__ == "__main__":
    main()
