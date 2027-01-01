"""#157 — whole-project hierarchical specs from human-drawn KiCad projects.

For every KiCad project under ``--src-root`` (one directory per project, a
``<stem>.kicad_pro`` with a same-stem ``.kicad_sch`` root) this writes
``corpus/<name>/spec.json`` + ``provenance.json`` and a results row.

* **The committed spec is read off KiCad's netlist** (``sch_to_spec``,
  ``nets_from="kicad"`` — the SR-1777 ``carve.py`` rule, whole project instead
  of one sheet): parts, sheets and nets are KiCad's, symbols are the sheets'
  embedded ``lib_symbols``. It carries no coordinates, so a build cannot read
  the human's drawing back.
* **The drawing extractor is measured, not trusted.**
  ``extract_multi_sheet_spec`` runs on the same project and its parts and net
  partition are compared with the same netlist; every difference goes into
  ``provenance.json`` (``drawing_extractor``) and the table. Nothing is
  repaired. Its spec is written only with ``--keep-extracted``.
* The sheet tree (every sheet INSTANCE, its file and SHA-256, its part count)
  comes from the netlist too.

The originals are never copied into the repository: everything runs on a
temporary copy of the project's schematic files, and ``provenance.json`` names
each source file by its path inside the project directory plus its SHA-256.

    python build_corpus.py --src-root <dir of KiCad projects> [--try-board]

``--src-root`` falls back to ``$SILKREIN_KICAD_DEMOS``. A project whose
licence is not known to allow redistribution (``LICENCES`` below) gets a
results row and NO ``spec.json``. Run from ``kicad_mcp/`` with its venv.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from kicad_mcp.authoring.sch_extractor import extract_multi_sheet_spec
from kicad_mcp.legacy_schematic import is_legacy_schematic
from silkrein.core.authoring.netlist_partition import export_netlist
from silkrein.schematic.authoring.sch_to_spec import (
    netlist_check,
    sheet_tree,
    spec_from_netlist,
)

HERE = Path(__file__).resolve().parent
SRC_ENV = "SILKREIN_KICAD_DEMOS"
UPSTREAM = "https://gitlab.com/kicad/code/kicad (demos/)"
#: What of a project directory kicad-cli needs to read the schematic.
SCH_FILES = (".kicad_sch", ".kicad_pro", ".kicad_sym")

#: Project directory -> licence of files derived from it. Same table as
#: THIRD_PARTY_NOTICES.md "KiCad demo projects". ``redistributable: False``
#: (or a directory not listed here) means: measure, do not write a spec.
_KICAD_BY_SA = "CC BY-SA 4.0 (KiCad LICENSE.README)"
LICENCES: dict[str, dict] = {
    "complex_hierarchy": {"author": "the KiCad project", "licence": _KICAD_BY_SA},
    "video": {"author": "the KiCad project", "licence": _KICAD_BY_SA},
    "pic_programmer": {"author": "the KiCad project", "licence": _KICAD_BY_SA},
    "kit-dev-coldfire-xilinx_5213": {"author": "the KiCad project", "licence": _KICAD_BY_SA},
    "multichannel": {"author": "the KiCad project", "licence": _KICAD_BY_SA},
    "ecc83": {"author": "the KiCad project", "licence": _KICAD_BY_SA},
    "interf_u": {"author": "the KiCad project", "licence": _KICAD_BY_SA},
    "sonde xilinx": {"author": "the KiCad project", "licence": _KICAD_BY_SA},
    "vme-wren": {"author": "CERN (BE-CEM)", "licence": _KICAD_BY_SA},
    "openair-max": {"author": "AirGradient",
                    "licence": "CC BY-SA 4.0 (demo LICENSE.txt)"},
    "cm5_minima": {"author": "Pierluigi Colangeli",
                   "licence": "CERN-OHL-S v2 (demo LICENSE.txt)"},
    "royalblue54L_feather": {"author": "Lord's Boards",
                             "licence": "CERN-OHL-P v2 (demo LICENSE)"},
    "jetson-agx-thor-baseboard": {"author": "Copyright (c) 2025-2026 Antmicro",
                                  "licence": "Apache-2.0 (demo LICENSE)"},
    "tiny_tapeout": {"author": "(C) 2023 Pat Deegan, Psychogenic Technologies",
                     "licence": "Apache-2.0 (demo LICENSE.txt)"},
    "stickhub": {"author": "see the demo's LICENSE.md",
                 "licence": "CC BY-NC-SA 4.0 with a commercial-use exemption",
                 "redistributable": False},
}


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def kicad_version(netlist) -> str | None:
    """The version of the KiCad that wrote ``netlist``, from the netlist itself (#1296)."""
    said = re.search(r"\d+\.\d+\.\d+", netlist.findtext("design/tool") or "")
    return said.group() if said else None


def with_kept_rows(rows: list[dict], results: Path, only: list[str] | None) -> list[dict]:
    """``rows``, and after an ``--only`` run the recorded rows of every other project."""
    if not only or not results.is_file():
        return rows
    new = {r["project"]: r for r in rows}
    kept = [new.pop(r["project"], r) for r in json.loads(results.read_text())["rows"]]
    return [*kept, *new.values()]


def find_projects(src_root: Path) -> list[Path]:
    """Every ``<dir>/<stem>.kicad_pro`` one level under ``src_root``."""
    return sorted(src_root.glob("*/*.kicad_pro"))


def working_copy(project_dir: Path, into: Path) -> Path:
    """Copy the schematic files of ``project_dir`` (and nothing else) to
    ``into``: kicad-cli drops lock and ``.kicad_prl`` files beside what it
    opens, and the source tree is not ours to write to."""
    def skip(d, names):
        return [n for n in names if not (Path(d, n).is_dir() or n.endswith(SCH_FILES)
                                         or n == "sym-lib-table")]
    shutil.copytree(project_dir, into, ignore=skip)
    return into


def clean_extracted(spec: dict) -> dict:
    """An extractor spec without the human's drawing (kept only on request)."""
    out = {k: v for k, v in spec.items()
           if k not in ("junctions", "annotations", "metadata", "rectangles")}
    out["parts"] = [{k: v for k, v in p.items() if k not in ("at_mm", "rotation_deg")}
                    for p in spec["parts"]]
    return out


def _scrub(text: str) -> str:
    """One line, no absolute paths (a failure message names local files)."""
    return re.sub(r"/(?:[^/\s'\":]+/)+", "<dir>/", re.sub(r"\s+", " ", text))


def board_one(spec_path: Path) -> dict:
    """``build_project(schematic=False)`` on one spec: board path only, no
    schematic engine. The reason is recorded; nothing is retried or fixed."""
    from kicad_mcp.authoring.project_builder import build_project
    spec = json.loads(spec_path.read_text())
    t0 = time.time()
    with tempfile.TemporaryDirectory(prefix="hier_corpus_build_") as td:
        try:
            r = build_project(spec, td, project_name="p", schematic=False)
        except Exception as e:  # noqa: BLE001 — the reason is the result
            return {"accepted": False, "seconds": round(time.time() - t0, 1),
                    "reason": _scrub(f"{type(e).__name__}: {e}")[:300]}
    ok = bool(r.get("ok", True))
    row = {"accepted": ok, "seconds": round(time.time() - t0, 1)}
    if not ok:
        row["reason"] = _scrub(str(r.get("reason") or r.get("error") or ""))[:300]
    return row


def try_board(spec: dict, timeout_s: int) -> dict:
    """:func:`board_one` in a child process, so a board that does not finish
    is a recorded timeout and not a hung run."""
    with tempfile.TemporaryDirectory(prefix="hier_corpus_spec_") as td:
        f = Path(td) / "spec.json"
        f.write_text(json.dumps(spec))
        try:
            p = subprocess.run([sys.executable, __file__, "--board-one", str(f)],
                               capture_output=True, text=True, timeout=timeout_s, check=False)
        except subprocess.TimeoutExpired:
            return {"accepted": False, "seconds": timeout_s,
                    "reason": f"timeout: no result in {timeout_s} s"}
    rows = [ln[4:] for ln in p.stdout.splitlines() if ln.startswith("ROW ")]
    if rows:
        return json.loads(rows[-1])
    return {"accepted": False, "reason": _scrub((p.stderr or "no output")[-300:])}


def one_project(pro: Path, out: Path, split: dict, a) -> dict:
    name, stem = pro.parent.name, pro.stem
    key = name if len(list(pro.parent.glob("*.kicad_pro"))) == 1 else f"{name}/{stem}"
    lic = LICENCES.get(name)
    redistributable = bool(lic) and lic.get("redistributable", True)
    row: dict = {"project": key, "split": split.get(key),
                 "licence": lic["licence"] if lic else "unknown",
                 "redistributable": redistributable}
    root = pro.with_suffix(".kicad_sch")
    if not root.is_file():
        row["extract_ok"] = False
        row["reason"] = ("legacy .sch (KiCad 5): not extractable"
                         if is_legacy_schematic(pro.with_suffix(".sch"))
                         else "no root .kicad_sch beside the .kicad_pro")
        return row
    rel_root = f"{name}/{root.name}"
    prov: dict = {
        "issue": 157, "project": key, "root": rel_root, "source": UPSTREAM,
        "upstream_commit": a.upstream_commit,
        "author": lic["author"] if lic else None, "licence": row["licence"],
        "redistributable": redistributable, "split": row["split"],
    }
    with tempfile.TemporaryDirectory(prefix="hier_corpus_") as td:
        work = working_copy(pro.parent, Path(td) / "p") / root.name
        try:
            nl = export_netlist(work)
        except RuntimeError as e:
            row["extract_ok"] = False
            row["reason"] = _scrub(f"no kicad-cli netlist: {e}")
            return row
        row["kicad_cli_version"] = prov["kicad_cli_version"] = kicad_version(nl)
        tree = sheet_tree(nl, work)
        for s in tree:
            f = pro.parent / s["file"]
            s["file_sha256"] = sha256(f) if f.is_file() else None
        prov["sheet_tree"] = tree
        row.update(sheets=len(tree), sheet_files=len({s["file"] for s in tree}),
                   max_depth=max(s["depth"] for s in tree),
                   parts=sum(s["parts"] for s in tree), hierarchical=len(tree) > 1)

        # the drawing extractor, measured against the same netlist
        try:
            extracted = extract_multi_sheet_spec(work)
        except Exception as e:  # noqa: BLE001 — recorded per project, never raised
            row["extract_ok"] = False
            row["reason"] = _scrub(f"{type(e).__name__}: {e}")[:300]
            prov["drawing_extractor"] = {"ok": False, "reason": row["reason"]}
            extracted = None
        if extracted is not None:
            chk = netlist_check(extracted, nl)
            prov["drawing_extractor"] = {"ok": True, "netlist_check": chk}
            n = chk["nets"]
            row.update(extract_ok=True, extract_exact=chk["exact"],
                       extract_parts=f"{chk['parts']['spec']}/{chk['parts']['kicad']}",
                       extract_dup_refs=chk["parts"]["duplicate_refs"],
                       extract_nets=f"{n['identical']}/{n['kicad']}",
                       extract_shorts=n["spec_shorts"], extract_opens=n["spec_opens"],
                       extract_pins_missing=n["pins_missing"])

        # the committed spec, read off the netlist
        spec = spec_from_netlist(work, nl)
        spec["_meta"]["source"] = rel_root
        chk = netlist_check(spec, nl)
        prov["netlist_check"] = chk
        prov["missing_symbols"] = spec["_meta"]["missing_symbols"]
        prov["symbol_conflicts"] = spec["_meta"]["symbol_conflicts"]
        row.update(spec_parts=len({p["ref"] for p in spec["parts"]}),
                   spec_nets=len(spec["nets"]), netlist_exact=chk["exact"],
                   missing_symbols=len(spec["_meta"]["missing_symbols"]),
                   unresolved_parts=len(spec["_meta"]["unresolved_parts"]),
                   symbol_conflicts=len(spec["_meta"]["symbol_conflicts"]))
    if a.try_board and (row["hierarchical"] or a.all):
        row["board_build"] = prov["board_build"] = try_board(spec, a.board_timeout)
    if redistributable and (row["hierarchical"] or a.all):
        d = out / slug(key)
        d.mkdir(parents=True, exist_ok=True)
        body = json.dumps(spec, indent=1, sort_keys=True) + "\n"
        (d / "spec.json").write_text(body)
        prov["spec_sha256"] = hashlib.sha256(body.encode()).hexdigest()
        (d / "provenance.json").write_text(json.dumps(prov, indent=1) + "\n")
        row["spec"] = f"{out.name}/{slug(key)}/spec.json"
        if a.keep_extracted and extracted is not None:
            ex = clean_extracted(extracted)
            ex.setdefault("_meta", {})["source"] = rel_root
            (d / "spec.extracted.json").write_text(
                json.dumps(ex, indent=1, sort_keys=True) + "\n")
    return row


def _yn(v) -> str:
    return "—" if v is None else ("yes" if v else "NO")


def results_md(rows: list[dict]) -> str:
    head = ("| project | split | kicad-cli | sheets (files, depth) | parts | spec: netlist exact? | "
            "symbols missing / conflicting | extractor ok? | extractor: netlist exact? | extractor parts | "
            "extractor nets identical | extractor shorts / opens / pins missing | "
            "board build accepts? |\n|---|---|---|---|---|---|---|---|---|---|---|---|---|\n")
    body = []
    for r in rows:
        bb = r.get("board_build")
        if bb is None:
            bcell = "not run"
        elif bb["accepted"]:
            bcell = f"yes ({bb['seconds']} s)"
        else:
            bcell = "NO: " + bb.get("reason", "").replace("|", "/")[:200]
        if "sheets" not in r:
            cells = [r["project"], r.get("split") or "—", "—", "—", "—", "—", "—",
                     "NO: " + r.get("reason", ""), "—", "—", "—", "—", "—"]
        else:
            note = "" if r.get("redistributable") else " (no spec written: licence)"
            ex_ok = r.get("extract_ok")
            cells = [
                r["project"] + note, r.get("split") or "—", r.get("kicad_cli_version") or "—",
                f"{r['sheets']} ({r['sheet_files']}, {r['max_depth']})", str(r["parts"]),
                _yn(r.get("netlist_exact")),
                f"{r.get('missing_symbols', '—')} / {r.get('symbol_conflicts', '—')}",
                "yes" if ex_ok else "NO: " + r.get("reason", ""),
                _yn(r.get("extract_exact")),
                f"{r.get('extract_parts', '—')} ({r.get('extract_dup_refs', '—')} dup refs)",
                str(r.get("extract_nets", "—")),
                f"{r.get('extract_shorts', '—')} / {r.get('extract_opens', '—')} / "
                f"{r.get('extract_pins_missing', '—')}", bcell]
        body.append("| " + " | ".join(cells) + " |\n")
    return head + "".join(body)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--src-root", type=Path, default=os.environ.get(SRC_ENV),
                    help=f"directory of KiCad projects (default: ${SRC_ENV})")
    ap.add_argument("--out", type=Path, default=HERE / "corpus")
    ap.add_argument("--results", type=Path, default=HERE / "results.json")
    ap.add_argument("--split", type=Path, default=HERE / "split.json")
    ap.add_argument("--only", action="append", help="project directory name (repeatable)")
    ap.add_argument("--all", action="store_true",
                    help="also write specs for flat (single-sheet) projects")
    ap.add_argument("--keep-extracted", action="store_true",
                    help="also write the drawing extractor's spec (spec.extracted.json)")
    ap.add_argument("--try-board", action="store_true",
                    help="also run build_project(schematic=False) on each spec")
    ap.add_argument("--upstream-commit", default=None,
                    help="commit of the upstream tree the projects were taken from, if known")
    ap.add_argument("--board-timeout", type=int, default=900,
                    help="seconds allowed per --try-board build")
    ap.add_argument("--board-one", type=Path, help=argparse.SUPPRESS)
    a = ap.parse_args()
    if a.board_one:
        print("ROW " + json.dumps(board_one(a.board_one)))
        return
    if not a.src_root:
        ap.error(f"give --src-root or set ${SRC_ENV}")
    split_doc = json.loads(a.split.read_text()) if a.split.is_file() else {}
    split = {p: s for s in ("dev", "test") for p in split_doc.get(s, [])}
    rows = []
    for pro in find_projects(Path(a.src_root)):
        if a.only and pro.parent.name not in a.only:
            continue
        row = one_project(pro, a.out, split, a)
        rows.append(row)
        print(json.dumps(row), flush=True)
    rows = with_kept_rows(rows, a.results, a.only)
    a.results.write_text(json.dumps({"issue": 157, "rows": rows}, indent=1) + "\n")
    hier = [r for r in rows if r.get("hierarchical") or a.all]
    flat = [r for r in rows if r not in hier]
    md = "## Hierarchical projects\n\n" + results_md(hier)
    if flat:
        md += ("\n## Flat or unreadable projects (measured, no spec written)\n\n"
               + results_md(flat))
    a.results.with_suffix(".md").write_text(md)
    print(md)


if __name__ == "__main__":
    main()
