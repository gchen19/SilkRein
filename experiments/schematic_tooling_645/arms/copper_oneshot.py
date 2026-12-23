"""#645 — arm K: Copper draws the sheet from the spec's parts and nets, with no coordinates given.

usage: copper_oneshot.py <copper checkout> <spec.json> <out_dir> <name>

One ``sch_apply`` call: every part placed without ``at``, every net connected by pin. Copper then
arranges the sheet itself (``layout="auto"``). It runs from a source checkout with its settings,
KiCad settings and temporary files under ``<out_dir>/_home``; nothing is installed and no key is
given to it.
"""
import json
import os
import shutil
import sys
import time
from pathlib import Path


def ops_of(spec):
    units = {}
    for p in spec["parts"]:
        units.setdefault(p["ref"], p)
    ops = [{"op": "place", "lib_id": p["symbol"], "id": f"x{ref}", "ref": ref, "unit": "all",
            "value": str(p.get("value", "")),
            # a cut-out of a real design names footprints that are not installed; only the drawing is under test
            "footprint": "" if spec.get("_lib_symbols") else p.get("footprint", "")}
           for ref, p in units.items()]
    ops += [{"op": "connect", "net": n["name"], "pins": [f"x{r}.{pin}" for r, pin in n["nodes"]]}
            for n in spec["nets"]]
    joined = {(r, str(pin)) for n in spec["nets"] for r, pin in n["nodes"]}
    return ops, joined


def attach_symbols(spec, out):
    """A spec cut from a real design carries its symbols; Copper reads them from project libraries."""
    libs = {}
    for name, block in (spec.get("_lib_symbols") or {}).items():
        lib, _, sym = name.partition(":")
        libs.setdefault(lib, []).append(block.replace(f'(symbol "{name}"', f'(symbol "{sym}"', 1))
    if not libs:
        return
    rows = []
    for i, (lib, blocks) in enumerate(sorted(libs.items())):
        (out / f"lib{i}.kicad_sym").write_text(
            '(kicad_symbol_lib (version 20241209) (generator "spec") (generator_version "1")\n' + "\n".join(blocks) + "\n)\n")
        rows.append(f'  (lib (name "{lib}")(type "KiCad")(uri "${{KIPRJMOD}}/lib{i}.kicad_sym")(options "")(descr ""))')
    (out / "sym-lib-table").write_text("(sym_lib_table\n  (version 7)\n" + "\n".join(rows) + "\n)\n")


def main():
    checkout, spec_path, out, name = sys.argv[1], sys.argv[2], Path(sys.argv[3]).resolve(), sys.argv[4]
    home = out / "_home"
    for var, sub in (("COPPER_HOME", "home"), ("COPPER_CONFIG_HOME_OVERRIDE", "cfg"),
                     ("KICAD_CONFIG_HOME", "kicad"), ("COPPER_STAGE_DIR", "stage"), ("TMPDIR", "tmp")):
        (home / sub).mkdir(parents=True, exist_ok=True)
        os.environ[var] = str(home / sub)
    os.environ["COPPER_NO_UPDATE_CHECK"] = "1"
    cli = shutil.which("kicad-cli")  # Copper finds KiCad's libraries beside the real program
    if cli:
        os.environ.setdefault("KICAD_CLI", str(Path(cli).resolve()))
    sys.path.insert(0, str(Path(checkout, "src")))
    from copper_kicad.tools import sch_tools

    spec = json.loads(Path(spec_path).read_text())
    ops, _ = ops_of(spec)
    project = out / f"{name}.kicad_pro"
    if not project.exists():
        project.write_text(json.dumps({"meta": {"filename": project.name, "version": 3}}))
    attach_symbols(spec, out)
    start = time.perf_counter()
    try:
        result = sch_tools.sch_apply(ops, project=str(out), preview=False)
        data = getattr(result, "data", None) or {"result": str(result)}
        row = {"ok": True, "summary": getattr(result, "summary", ""), "data": data}
    except Exception as exc:  # noqa: BLE001 - a refusal is the arm's result
        row = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    row["wall_s"] = round(time.perf_counter() - start, 1)
    (out / "arm.json").write_text(json.dumps(row, indent=1, default=str) + "\n")
    print(json.dumps({k: row[k] for k in ("ok", "wall_s")}), row.get("summary") or row.get("error"))


if __name__ == "__main__":
    main()
