"""`sheet_layout="rule"` is given up for the search engine when the spec has a `clusters` or a `draw` block, and no
warning says so. On a sheet of 17 parts (specs/b2_sensor.json) one `draw` entry turns 15 s into 253 s (2026-12-29);
here a lamp, 3 parts, shows the same decision in seconds.
Fixed is either a warning on the engine, or a sheet drawn by rule whose result says what became of the block (its name in
`sheet_layout.reason` or in a warning, or an answer in `draw`): to drop the block in silence would be the same fault again.
"""
import re

TITLE = "build_project: sheet_layout='rule' is silently dropped when the spec has a clusters or a draw block"
PARTS = [("J1", "5 V in", "Connector_Generic:Conn_01x02", "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical"),
         ("R1", "1k", "Device:R", "Resistor_SMD:R_0603_1608Metric"), ("D1", "LED", "Device:LED", "LED_SMD:LED_0603_1608Metric")]
NETS = {"+5V": "J1.1 R1.1", "LED_A": "R1.2 D1.2", "GND": "J1.2 D1.1"}
BLOCKS = {"clusters": [{"name": "lamp", "title": "Lamp", "parts": ["J1", "R1", "D1"]}],
          "draw": [{"place": "J1", "relative_to": "R1", "side": "left", "gap_mm": 20.32}]}


def ask(run, name, more):
    spec = {"parts": [{**dict(zip(("ref", "value", "symbol", "footprint"), p)), "sheet": "main"} for p in PARTS],
            "nets": [{"name": n, "nodes": [x.split(".") for x in on.split()]} for n, on in NETS.items()], **more}
    r = run.tool("build_project", {"spec": spec, "out_dir": str(run.tmp / name), "project_name": "p", "place_board": True,
                                   "sheet_layout": "rule", "build_budget_seconds": 30})
    if not r.get("sheet_layout"):
        raise RuntimeError(f"no answer about the sheet: {str(r)[:800]}")
    told = [w for w in r.get("warnings") or [] if "sheet_layout" in str(w)]
    block = r["sheet_layout"]
    said = " ".join([str(block.get("reason")), *map(str, r.get("warnings") or [])])
    silent = [k for k in more if not re.search(rf"\b{k}\b", said) and not r.get(k)]
    return {"asked": block["asked"], "drawn_by": block["drawn_by"], "warnings_about_it": len(told),
            **({"dropped_in_silence": silent} if block["drawn_by"] == "rule" and silent else {})}


def judge(run, cases):
    rows = {n: ask(run, n, more) for n, more in cases.items()}
    return {"fixed": all(r["warnings_about_it"] or (r["drawn_by"] == "rule" and "dropped_in_silence" not in r)
                         for r in rows.values()), "measured": rows,
            "want": "the rule layout draws the sheet and says what became of the block, or a warning says that it did not draw it"}


def check(run):
    return judge(run, {k: {k: v} for k, v in BLOCKS.items()})


def control(run):
    return judge(run, {"plain": {}})
