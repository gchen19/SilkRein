"""Copy a public KiCad project under neutral names, with its origin removed (#643).

    python harness/sanitize.py SRC/root.kicad_pro DEST --terms terms.json

Writes ``DEST/board.kicad_{pro,sch,pcb}`` (and ``sheet1.kicad_sch`` ...), in the
current KiCad format. Removed: title blocks, library tables, 3D model paths, embedded
files, images, project text variables, everything that is not a schematic, board,
project or rules file. Every ``terms.json`` string (upstream project, owner, URLs) is
replaced by ``BOARD`` wherever it is left. The electrical content is untouched:
``check_same`` compares kicad-cli's netlist before and after, and the script fails
if they differ. Prints what a person still has to look at.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

CLI = "kicad-cli"


def _span(text: str, start: int) -> int:
    """End index of the parenthesized form that opens at ``start``."""
    depth, i, quoted = 0, start, False
    while i < len(text):
        c = text[i]
        if quoted:
            if c == "\\":
                i += 1
            elif c == '"':
                quoted = False
        elif c == '"':
            quoted = True
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    raise ValueError("unbalanced")


def drop(text: str, head: str) -> tuple[str, int]:
    """Remove every ``(head ...)`` form."""
    n, rx = 0, re.compile(rf"\s*\({head}(?=[\s)])")
    while m := rx.search(text):
        start = text.index("(", m.start())
        text, n = text[:m.start()] + text[_span(text, start):], n + 1
    return text, n


def netlist(sch: Path) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "n.net"
        subprocess.run([CLI, "sch", "export", "netlist", "--format", "kicadsexpr", "-o", str(out), str(sch)],
                       check=True, capture_output=True, timeout=300)
        text = out.read_text()
    nets = set()
    for m in re.finditer(r'\(net \(code "\d+"\)', re.sub(r"\s+\(", " (", text)):
        body = re.sub(r"\s+\(", " (", text)[m.start():]
        body = body[:_span(body, 0)]
        nets.add(frozenset(re.findall(r'\(node \(ref "([^"]+)"\) \(pin "([^"]+)"\)', body)))
    values = dict(re.findall(r'\(comp \(ref "([^"]+)"\) \(value "((?:[^"\\]|\\.)*)"\)', re.sub(r"\s+\(", " (", text)))
    return {"nets": {n for n in nets if len(n) > 1}, "values": values}


def sanitize(pro: Path, dest: Path, terms: list[str]) -> dict:
    src, stem = pro.parent, pro.stem
    dest.mkdir(parents=True)
    rename, queue, n = {f"{stem}.kicad_sch": "board.kicad_sch"}, [f"{stem}.kicad_sch"], 0
    while queue:
        cur = queue.pop(0)
        text = (src / cur).read_text()
        for f in re.findall(r'\(property "Sheet ?file" "([^"]+)"', text):
            rel = str(Path(cur).parent / f)
            if rel not in rename:
                n += 1
                rename[rel] = f"sheet{n}.kicad_sch"
                queue.append(rel)
    notes: dict = {"sheets": rename, "removed": {}}
    for old, new in rename.items():
        text = (src / old).read_text()
        for f in set(re.findall(r'\(property "Sheet ?file" "([^"]+)"', text)):
            text = re.sub(rf'(\(property "Sheet ?file" "){re.escape(f)}"', rf'\g<1>{rename[str(Path(old).parent / f)]}"', text)
        text = re.sub(r'\(project "[^"]*"', '(project "board"', text)
        for head in ("title_block", "image", "embedded_files", "embedded_fonts"):
            text, k = drop(text, head)
            notes["removed"][f"{new}:{head}"] = k
        (dest / new).write_text(text)
    pcb = (src / f"{stem}.kicad_pcb").read_text()
    for head in ("title_block", "image", "embedded_files", "embedded_fonts", "model"):
        pcb, k = drop(pcb, head)
        notes["removed"][f"pcb:{head}"] = k
    pcb = re.sub(r'\(property "Sheetfile" "[^"]*"', '(property "Sheetfile" "board.kicad_sch"', pcb)
    pcb = re.sub(r'\(sheetfile "([^"]*)"\)', lambda m: f'(sheetfile "{rename.get(m[1], "board.kicad_sch")}")', pcb)
    (dest / "board.kicad_pcb").write_text(pcb)
    cfg = json.loads(pro.read_text())
    cfg.setdefault("meta", {})["filename"] = "board.kicad_pro"
    cfg["text_variables"] = {}
    cfg.pop("cvpcb", None)
    if "pcbnew" in cfg:
        cfg["pcbnew"]["last_paths"] = {}
        cfg["pcbnew"]["page_layout_descr_file"] = ""
    if "schematic" in cfg:
        cfg["schematic"].pop("page_layout_descr_file", None)
    (dest / "board.kicad_pro").write_text(json.dumps(cfg, indent=2))
    if (src / f"{stem}.kicad_dru").is_file():
        shutil.copy(src / f"{stem}.kicad_dru", dest / "board.kicad_dru")
    for f in dest.iterdir():
        text = f.read_text()
        for t in sorted(terms, key=len, reverse=True):
            text, k = re.subn(re.escape(t), "BOARD", text, flags=re.IGNORECASE)
            if k:
                notes["removed"][f"{f.name}:term {t}"] = k
        f.write_text(text)
    # Every schematic, not the root alone: the root upgrade does not rewrite its sheets.
    for f in dest.glob("*.kicad_sch"):
        subprocess.run([CLI, "sch", "upgrade", str(f)], check=True, capture_output=True, timeout=300)
    subprocess.run([CLI, "pcb", "upgrade", str(dest / "board.kicad_pcb")], check=True, capture_output=True, timeout=300)
    (dest / "board.kicad_prl").unlink(missing_ok=True)  # window state the upgrade leaves
    a, b = netlist(src / f"{stem}.kicad_sch"), netlist(dest / "board.kicad_sch")
    if a["nets"] != b["nets"] or a["values"].keys() != b["values"].keys():
        raise SystemExit(f"netlist changed: {len(a['nets'] ^ b['nets'])} nets, {a['values'].keys() ^ b['values'].keys()}")
    urls, texts = set(), set()
    for f in dest.iterdir():
        text = f.read_text()
        urls |= set(re.findall(r"https?://[^\s\"')]+", text))
        texts |= set(re.findall(r'\((?:gr_text|fp_text user|text) "((?:[^"\\]|\\.)*)"', text))
    notes["look_at"] = {"urls": sorted(urls), "drawn_text": sorted(texts)}
    return notes


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pro", type=Path)
    ap.add_argument("dest", type=Path)
    ap.add_argument("--terms", type=Path, required=True, help="JSON list of strings")
    a = ap.parse_args()
    print(json.dumps(sanitize(a.pro, a.dest, json.loads(a.terms.read_text())), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
