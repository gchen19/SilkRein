#!/usr/bin/env python3
"""SR-2549 item 5 — does a dogbone via fit? KiCad DRC on stamped copper is the oracle.

The 2026-11-09 audit computed, for a via at the centre of four balls,

    copper gap = pitch/sqrt(2) - pad/2 - via/2

and predicted the Default netclass via (0.60/0.30, clearance 0.15) does not
fit a 0.8 mm BGA, while the HDI default (0.30/0.15, clearance 0.10) does.
This script does not trust the arithmetic. For each stock footprint it:

1. builds a board-only project (``build_project(schematic=False)``) holding
   the part and a pin header, so the board carries the fab profile's real
   ``.kicad_pro`` rules and net classes;
2. stamps ONE dogbone by hand on an interior ball: a via of the board's
   Default-netclass size at the centre of the four-ball cell, plus the 45 deg
   stub from the ball to the via at the class track width;
3. runs ``kicad-cli pcb drc`` in place and reports every error that names the
   stamped via or stub, with the ``actual`` distance KiCad measured.

    cd kicad_mcp && PYTHONPATH=$PWD .venv/bin/python \
        ../experiments/bga_baseline_2549/dogbone_coupon.py --work /tmp/coupon

Prints one JSON row per (footprint, profile) and a markdown table.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import bench  # noqa: E402  (asserts the worktree is the tree being measured)
from kicad_mcp.authoring import project_builder as pb  # noqa: E402
from kicad_mcp.authoring import symbol_lib  # noqa: E402
from kicad_mcp.cli import KiCadCli  # noqa: E402

# (label, symbol, footprint, pitch mm) — every footprint is stock.
PARTS = [
    ("BGA-256 0.8 pad0.32", "CPLD_Altera:EPM570F256",
     "Package_BGA:BGA-256_14.0x14.0mm_Layout16x16_P0.8mm_Ball0.45mm_Pad0.32mm_NSMD", 0.8),
    ("TFBGA-216 0.8 pad0.40", "MCU_ST_STM32F4:STM32F429NIHx",
     "Package_BGA:TFBGA-216_13x13mm_Layout15x15_P0.8mm", 0.8),
    ("LFBGA-100 0.8 pad0.50", "MCU_ST_STM32F1:STM32F103VBHx",
     "Package_BGA:LFBGA-100_10x10mm_Layout10x10_P0.8mm", 0.8),
    ("UFBGA-81 0.5 pad0.25", "MCU_ST_STM32U0:STM32U073MCIx",
     "Package_BGA:ST_UFBGA-81_5x5mm_Layout9x9_P0.5mm", 0.5),
]
PROFILES = [("jlcpcb_4layer", 4), ("jlcpcb_hdi_6layer", 6)]


def coupon_spec(symbol: str, footprint: str, profile: str, layers: int) -> dict:
    """The part with its first eight bidirectional pins wired to a header."""
    pins = symbol_lib.parse_pins_from_symbol_block(symbol_lib.extract_symbol_block(symbol))
    io = [p["number"] for p in pins if p["type"] == "bidirectional"]
    # prefer interior balls: rows C.. and columns 3.. (two rings in)
    inner = [n for n in io if n[0] not in "AB" and n[1:] not in ("1", "2")]
    chosen = inner[:8]
    nets = [{"name": f"N{i}", "nodes": [["U1", b], ["J1", str(i + 1)]]}
            for i, b in enumerate(chosen)]
    return {"board": {"layers": layers, "fab_profile": profile},
            "parts": [
                {"ref": "U1", "value": "DUT", "symbol": symbol, "footprint": footprint},
                {"ref": "J1", "value": "HDR", "symbol": "Connector_Generic:Conn_01x08",
                 "footprint": "Connector_PinHeader_2.54mm:PinHeader_1x08_P2.54mm_Vertical",
                 "role": "connector"}],
            "nets": nets}


def stamp_dogbone(pcb: Path, ref: str, pitch: float, rules: dict) -> dict:
    """One via at a four-ball centre next to a netted interior ball + its stub."""
    b = bench.read_board(pcb)
    balls = [p for p in b["pads"] if p["ref"] == ref]
    netted = [p for p in balls if bench._has_net(p["net"])]
    target = netted[0]
    # the cell centre must have four balls around it
    for sx, sy in ((1, 1), (1, -1), (-1, 1), (-1, -1)):
        cx, cy = target["x"] + sx * pitch / 2, target["y"] + sy * pitch / 2
        around = [p for p in balls
                  if abs(math.hypot(p["x"] - cx, p["y"] - cy) - pitch / math.sqrt(2)) < 0.01]
        if len(around) == 4:
            break
    else:
        raise RuntimeError("no four-ball cell beside the target ball")
    net = target["net"]
    stub = (f'\t(segment (start {target["x"]:.4f} {target["y"]:.4f}) (end {cx:.4f} {cy:.4f}) '
            f'(width {rules["track_width"]}) (layer "F.Cu") (net "{net}"))\n')
    via = (f'\t(via (at {cx:.4f} {cy:.4f}) (size {rules["via_size"]}) '
           f'(drill {rules["via_drill"]}) (layers "F.Cu" "B.Cu") (net "{net}"))\n')
    text = pcb.read_text()
    idx = text.rstrip().rfind(")")
    pcb.write_text(text[:idx] + stub + via + ")\n")
    return dict(ball=target["pad"], net=net, via_at=[round(cx, 4), round(cy, 4)],
                pad_mm=target["w"], neighbours=[p["pad"] for p in around])


def run(work: Path) -> list[dict]:
    from kicad_mcp.autorouter.fanout_prepass import board_design_rules
    cli = KiCadCli()
    rows = []
    for label, symbol, footprint, pitch in PARTS:
        for profile, layers in PROFILES:
            out = work / re.sub(r"\W+", "_", f"{label}_{profile}")
            spec = coupon_spec(symbol, footprint, profile, layers)
            res = pb.build_project(spec, out, project_name="coupon", schematic=False,
                                   place_board=True)
            row = dict(part=label, profile=profile, built=bool(res.get("ok")))
            if not res.get("ok"):
                row["error"] = str(res.get("error"))[:300]
                rows.append(row)
                continue
            pcb = Path(res["files"]["pcb"])
            rules = board_design_rules(pcb)
            base = cli.drc(pcb, report_path=out / "before.json", schematic_parity=False).report
            st = stamp_dogbone(pcb, "U1", pitch, rules)
            rep = cli.drc(pcb, report_path=out / "after.json", schematic_parity=False).report
            pad = st["pad_mm"]
            gap = pitch / math.sqrt(2) - pad / 2 - rules["via_size"] / 2
            hole_gap = pitch / math.sqrt(2) - pad / 2 - rules["via_drill"] / 2
            pro = json.loads(pcb.with_suffix(".kicad_pro").read_text())
            floors = pro.get("board", {}).get("design_settings", {}).get("rules", {})
            n_before = sum(v["severity"] == "error" for v in base.get("violations", []))
            errs = []
            for v in rep.get("violations", []):
                if v["severity"] != "error":
                    continue
                desc = " | ".join(i.get("description", "") for i in v.get("items", []))
                if "Via" in desc or "Track" in desc:
                    errs.append(dict(type=v["type"], description=v.get("description"),
                                     items=desc))
            row.update(rules=rules, pad_mm=pad, pitch_mm=pitch, stamped=st,
                       arithmetic_copper_gap_mm=round(gap, 4),
                       arithmetic_hole_to_pad_mm=round(hole_gap, 4),
                       min_hole_clearance_rule=floors.get("min_hole_clearance"),
                       drc_errors_before=n_before, drc_errors_on_dogbone=len(errs),
                       by_type={t: sum(e["type"] == t for e in errs)
                                for t in sorted({e["type"] for e in errs})},
                       errors=errs[:12], fits=not errs, board=str(pcb))
            rows.append(row)
            print(json.dumps(row), flush=True)
    return rows


def table(rows: list[dict]) -> str:
    out = ["| footprint | profile | via / drill | clearance | arithmetic copper gap mm "
           "| arithmetic hole-to-pad mm | KiCad DRC errors on the dogbone | fits |",
           "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        if not r.get("built"):
            out.append(f"| {r['part']} | {r['profile']} | build failed: {r.get('error')} |||||| ")
            continue
        ru = r["rules"]
        et = ", ".join(f"{k} x{v}" for k, v in r["by_type"].items()) or "none"
        out.append(f"| {r['part']} | {r['profile']} | {ru['via_size']} / {ru['via_drill']} | "
                   f"{ru['clearance']} | {r['arithmetic_copper_gap_mm']} | "
                   f"{r['arithmetic_hole_to_pad_mm']} (rule {r['min_hole_clearance_rule']}) | "
                   f"{et} | {'yes' if r['fits'] else 'NO'} |")
    return "\n".join(out)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", required=True)
    a = ap.parse_args()
    work = Path(a.work)
    work.mkdir(parents=True, exist_ok=True)
    rows = run(work)
    (work / "dogbone_rows.json").write_text(json.dumps(rows, indent=1))
    print(table(rows))
