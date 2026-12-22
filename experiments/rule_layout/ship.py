"""ship.py OUT fixture...: give a committed golden real UUIDs, check netlist and ERC, render it.

The goldens store every UUID as the literal ``<UUID>``, which KiCad and the scorers misread.
"""
import subprocess
import sys
import uuid
from pathlib import Path

from kit import REPO, _erc, deterministic_uuid, load_spec

from silkroute.core.authoring.project_writer import build_pro
from silkroute.schematic.authoring.sch_gd.verification import netlist


def main(argv):
    out = Path(argv[0])
    out.mkdir(parents=True, exist_ok=True)
    for name in argv[1:]:
        text = (REPO / f"kicad_mcp/tests/goldens/sch_gd_emit/{name}.canon.sch").read_text()
        parts = text.split("<UUID>")
        ids = (str(uuid.uuid5(uuid.NAMESPACE_DNS, f"{name}{i}")) for i in range(1, len(parts)))
        text = parts[0] + "".join(u + p for u, p in zip(ids, parts[1:], strict=True))
        sheet = out / f"{name}.kicad_sch"
        sheet.write_text(text)
        build_pro(out / f"{name}.kicad_pro", sheet_uuid=deterministic_uuid("x"), project_name=name)
        exported, _, _ = netlist._run_cli_netlist(sheet)
        ok, _ = netlist.compare(netlist.parse_kicad_netlist(exported), netlist.spec_netlist(load_spec(name)))
        errors = [v["type"] for v in _erc(sheet) if v["severity"] == "error"]
        render = REPO / "experiments/authoring_ab_1792/harness/render_sheets.py"
        subprocess.run([sys.executable, str(render), str(out), str(sheet)], capture_output=True, check=False)
        print(name, "netlist", ok, "erc", errors)


if __name__ == "__main__":
    main(sys.argv[1:])
