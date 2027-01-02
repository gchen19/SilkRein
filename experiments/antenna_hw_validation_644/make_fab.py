#!/usr/bin/env python3
"""Fab packages for the four boards of #644, from the committed board files.

    PYTHONPATH=... python make_fab.py            # writes fab/<board>/ and fab/<board>.zip

Runs KiCad's DRC under the JLCPCB two-layer rules, plots gerbers and drill, and
compares the plotted set with the board. Zones are plotted from the STORED fill,
which is the copper the gate solved. (KiCad's refill would differ only by rounding the
ground plane's four corners at 0.125 mm.) Orders nothing.
"""
from __future__ import annotations

import csv
import hashlib
import json
import shutil
import tempfile
import zipfile
from pathlib import Path

from silkrein.core.cli import KiCadCli
from silkrein.fab.gerber_inspect import diff_gerbers_vs_pcb

HERE = Path(__file__).resolve().parent
BOARDS = ("ifa_a_tuned", "ifa_b_mid", "ifa_c_untuned", "cal_oslt")
LAYERS = "F.Cu,B.Cu,F.Mask,B.Mask,F.Paste,F.SilkS,Edge.Cuts"
#: value -> (JLCPCB/LCSC part, footprint name)
PARTS = {"U.FL-R-SMT-1": ("C88373", "U.FL_Hirose_U.FL-R-SMT-1_Vertical"),
         "100R 1%": ("C25076", "R_0402_1005Metric")}


def assembly(rows: list[dict], out: Path, name: str) -> None:
    """JLCPCB's BOM and placement layouts, from KiCad's placement export."""
    parts: dict[str, list[str]] = {}
    with (out / f"{name}-cpl-jlcpcb.csv").open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["Designator", "Mid X", "Mid Y", "Layer", "Rotation"])
        for r in rows:
            parts.setdefault(r["Val"], []).append(r["Ref"])
            w.writerow([r["Ref"], f"{float(r['PosX']):.4f}mm", f"{float(r['PosY']):.4f}mm",
                        "Top", f"{float(r['Rot']):g}"])
    with (out / f"{name}-bom-jlcpcb.csv").open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["Comment", "Designator", "Footprint", "LCSC Part #"])
        for value, refs in parts.items():
            w.writerow([value, ",".join(sorted(refs)), PARTS[value][1], PARTS[value][0]])


def export(name: str, cli: KiCadCli) -> dict:
    pcb = HERE / "boards" / f"{name}.kicad_pcb"
    out = HERE / "fab" / name
    shutil.rmtree(out, ignore_errors=True)
    gerbers = out / "gerbers"
    with tempfile.TemporaryDirectory() as tmp:
        drc_file = Path(tmp) / "drc.json"
        cli._run("pcb", "drc", "--severity-all", "--format", "json", "-o", str(drc_file), str(pcb))
        drc = json.loads(drc_file.read_text())
        errors = [v["type"] for v in drc["violations"] if v["severity"] == "error"]
        if errors or drc["unconnected_items"]:
            msg = f"{name}: DRC {errors}, {len(drc['unconnected_items'])} unconnected"
            raise SystemExit(msg)
    gerbers.mkdir(parents=True)
    res = cli._run("pcb", "export", "gerbers", str(pcb), "-o", f"{gerbers}/", "--layers", LAYERS)
    if not res.ok:
        raise SystemExit(res)
    cli.export_drill(pcb, gerbers)
    pos = out / "pos.csv"
    cli.export_pos(pcb, pos, side="front", use_drill_origin=False)
    with pos.open() as fh:
        assembly([r for r in csv.DictReader(fh) if r["Val"] in PARTS], out, name)
    pos.unlink()
    diff = diff_gerbers_vs_pcb(gerbers, pcb)
    if not diff.ok:
        raise SystemExit(diff)
    files = sorted(p for p in gerbers.iterdir() if p.is_file())
    with zipfile.ZipFile(out / f"{name}-gerbers.zip", "w", zipfile.ZIP_DEFLATED) as z:
        for p in files:
            z.writestr(zipfile.ZipInfo(p.name, (2026, 1, 1, 0, 0, 0)), p.read_bytes(),
                       zipfile.ZIP_DEFLATED)
    shutil.rmtree(gerbers)                        # the zip is the package
    return {"board_sha256": hashlib.sha256(pcb.read_bytes()).hexdigest(),
            "drc": {"errors": 0, "unconnected": 0,
                    "warnings": sorted({v["type"] for v in drc["violations"]})},
            "gerbers_vs_board": {c["name"]: c["ok"] for c in diff.checks},
            "files": {str(p.relative_to(out)): hashlib.sha256(p.read_bytes()).hexdigest()
                      for p in sorted(out.rglob("*")) if p.is_file()}}


def main() -> None:
    cli = KiCadCli()
    manifest = {name: export(name, cli) for name in BOARDS}
    (HERE / "fab" / "manifest.json").write_text(json.dumps(manifest, indent=1) + "\n")
    for name, m in manifest.items():
        print(name, m["drc"], m["gerbers_vs_board"])


if __name__ == "__main__":
    main()
