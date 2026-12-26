"""Demo 8 — five real op-amps compared from their datasheets, ties and gaps included.

    kicad_mcp/.venv/bin/python docs/demos/record_part_choice.py

Needs nothing beyond the ``kicad_mcp/.venv``: no KiCad call, no supplier key, no network.
Writes ``docs/demos/part_choice/``. The parts are real TI op-amps, judged on the tables
that were read from their datasheets for #592 (``ec_bench_592``); no person has checked
those tables, and the tool says so. The result is shown as it is:

1. at 5 V three parts meet the brief and none is best at everything;
2. the person says that supply current matters most, and that decides;
3. at 1.8 V no part is shown to meet the brief, because the datasheets give the offset and
   the bandwidth at 5 V.

No live supplier search is recorded. A transcript is published word for word; Mouser's API
terms forbid storing its answers and DigiKey's forbid passing them on. The recorder hands no
key to the server, and the first call shows what the search tools could reach. Do not add
prices or stock from a supplier's API to this demo.
"""
from __future__ import annotations

import asyncio
import shutil
import tempfile
from pathlib import Path

from mcp_recorder import Recorder

HERE = Path(__file__).resolve().parent
OUT = HERE / "part_choice"
TABLES = HERE.parents[1] / "kicad_mcp" / "tests" / "datasets" / "ec_bench_592"
PARTS = ["LM358B", "OPA2350", "OPA333", "TLV9001", "TLV9062"]
CURRENT, NOISE = "quiescent_current_per_channel", "input_noise_density_nv_sqrthz"
LIMITS = [{"field": "input_offset_voltage", "op": "<=", "value": 2, "unit": "mV"},
          {"field": "gain_bandwidth_hz", "op": ">=", "value": 0.5, "unit": "MHz"}]


def brief(volts: float, priorities: list[str], *more: dict) -> dict:
    return {"part_class": "opamp", "constraints": [*LIMITS, *more], "priorities": priorities,
            "operating_point": {"supply": {"value": volts, "unit": "V"},
                                "ambient": {"value": 25, "unit": "C"}}}


async def main() -> None:
    shutil.rmtree(OUT, ignore_errors=True)
    OUT.mkdir(parents=True)
    work = Path(tempfile.mkdtemp(prefix="silkrein-demo-"))
    tables = work / "tables"
    tables.mkdir()
    for part in PARTS:
        shutil.copy(TABLES / f"{part}.electrical_characteristics.json", tables)
    runs = [("tie", brief(5, [CURRENT, NOISE]), "pareto"),
            ("low_current", brief(5, [CURRENT]), "lexicographic"),
            ("at_1v8", brief(1.8, [CURRENT], {"field": "supply_voltage_v", "op": "==",
                                              "value": 1.8, "unit": "V"}), "lexicographic")]
    async with Recorder(OUT, work) as r:
        await r.call("list_supply_backends", {})
        for name, spec, ranking in runs:
            res = await r.call("compare_parts", {
                "spec": spec, "candidates": PARTS, "out_dir": str(work / "compare"),
                "name": name, "ranking": ranking,
                "electrical_characteristics_dir": str(tables)}, files=("files.json",))
            assert res.get("ok"), res
    shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    asyncio.run(main())
