"""Grade one finished sheet, whoever drew it: check_one.py SHEET.kicad_sch SPEC.json ROW.json

Runs in the INSTRUMENT tree (one pinned commit for every arm and every candidate), never in the tree under test.
"""
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path


def main():
    sch, spec, row_path = Path(sys.argv[1]), json.loads(Path(sys.argv[2]).read_text()), Path(sys.argv[3])
    row = {"sheet": sch.exists()}
    if not sch.exists():
        row_path.write_text(json.dumps(row) + "\n")
        return
    from silkrein.core.authoring.netlist_partition import check_netlist_partition
    from silkrein.core.cli import find_kicad_cli
    nets = check_netlist_partition(sch, [(n["name"], n["nodes"]) for n in spec["nets"]])
    row["netlist"] = {k: nets.get(k) for k in ("checked", "ok", "merged", "split", "unverified_pins", "reason")}
    erc = row_path.with_suffix(".erc.json")
    subprocess.run([find_kicad_cli(), "sch", "erc", "--format", "json", "--severity-all", "-o", str(erc), str(sch)],
                   capture_output=True, check=False)
    found = [v for s in json.loads(erc.read_text())["sheets"] for v in s["violations"]]
    row["erc_errors"] = dict(Counter(v["type"] for v in found if v["severity"] == "error"))
    row["erc_warnings"] = dict(Counter(v["type"] for v in found if v["severity"] == "warning"))
    try:
        from owner_rules import check
        rules = check(str(sch), spec)
        row["owner_rules"] = {k: {"ok": v.get("ok"), "checked": v.get("checked"), "findings": len(v.get("findings") or [])}
                              for k, v in rules.items() if k.startswith("O")}
    except Exception as e:  # noqa: BLE001 - the ruler failing is not a pass
        row["owner_rules"] = {"error": f"{type(e).__name__}: {str(e)[:300]}"}
    try:
        from silkrein.schematic.schematic_inspect import score_schematic_report
        row["eyeball"] = score_schematic_report(str(sch), spec=spec, lens="eyeball").get("lex")
    except Exception as e:  # noqa: BLE001
        row["eyeball"] = {"error": f"{type(e).__name__}: {str(e)[:300]}"}
    row_path.write_text(json.dumps(row, indent=1, default=str) + "\n")


if __name__ == "__main__":
    main()
