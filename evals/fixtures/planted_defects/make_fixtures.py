"""Regenerate the clean projects the planted-defect test starts from (SR-3258).

Each ``<scenario>/recipe.json`` is a short list of MCP tool calls. This script
replays them in a scratch directory, grades the result with ``evals/grade.py``
under the scenario's own rubric, and copies the project into
``<scenario>/project/`` only when the scorecard passes. It then derives
``<scenario>/reroute.json``: the copper patches that keep the board clean under
the plants that move or remove pads (``derive_reroute``).

    cd kicad_mcp
    pgrep -af 'freerouting|fr_bench'        # must print nothing: one router at a time
    PYTHONPATH=$PWD .venv/bin/python ../evals/fixtures/planted_defects/make_fixtures.py
    PYTHONPATH=$PWD .venv/bin/python ../evals/fixtures/planted_defects/make_fixtures.py mcu_blink_swd
    PYTHONPATH=$PWD .venv/bin/python ../evals/fixtures/planted_defects/make_fixtures.py --reroute-only

It routes with Freerouting, so it is slow (2-10 minutes per scenario) and its
output is not byte-stable: a regenerated board is a different, equally valid,
routed board. ``README.md`` here says what to do after regenerating.
"""
from __future__ import annotations

import json
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
EVALS = HERE.parents[1]
sys.path.insert(0, str(EVALS))

import planted_defects  # evals/ is not a package: imported off sys.path

KEEP_SUFFIXES = (".kicad_pro", ".kicad_sch", ".kicad_pcb", ".kicad_dru")


def _tools() -> dict:
    from kicad_mcp.tools import authoring, board_sync, routing, synthesis

    return {
        "synthesize_from_template": synthesis.synthesize_from_template,
        "build_project": authoring.build_project,
        "move_symbol": authoring.move_symbol,
        "autoroute": routing.autoroute,
        "delete_tracks": routing.delete_tracks,
        "sync_board_to_schematic": board_sync.sync_board_to_schematic,
    }


def _fill(value, work: Path, template_spec):
    if value == "{template_spec}":
        return template_spec
    if isinstance(value, str):
        return value.replace("{dir}", str(work))
    if isinstance(value, dict):
        return {k: _fill(v, work, template_spec) for k, v in value.items()}
    if isinstance(value, list):
        return [_fill(v, work, template_spec) for v in value]
    return value


def regenerate(scenario_id: str) -> bool:
    recipe = json.loads((HERE / scenario_id / "recipe.json").read_text())
    name = recipe["project_name"]
    tools = _tools()
    with tempfile.TemporaryDirectory(prefix=f"planted_{scenario_id}_") as tmp:
        work = Path(tmp) / "build"
        work.mkdir()
        template_spec = None
        for tool, kwargs in recipe["steps"]:
            t0 = time.time()
            result = tools[tool](**_fill(kwargs, work, template_spec))
            if tool == "synthesize_from_template":
                template_spec = result["spec"]
            note = ""
            if isinstance(result, dict):
                note = str({k: result[k] for k in ("ok", "error", "engine_chosen")
                            if k in result})
            print(f"  {tool}: {time.time() - t0:.0f}s {note}", flush=True)

        project = Path(tmp) / "project"
        project.mkdir()
        for suffix in KEEP_SUFFIXES:
            src = work / f"{name}{suffix}"
            if src.is_file():
                shutil.copy(src, project / src.name)

        card = planted_defects.grade_project(scenario_id, project, Path(tmp) / "run")
        red = planted_defects.red_layers(card)
        if red:
            print(f"  NOT written: the regenerated project fails {red}")
            for layer in red:
                print(json.dumps(card["layers"][layer], indent=1)[:2000])
            return False
        dest = HERE / scenario_id / "project"
        if dest.exists():
            shutil.rmtree(dest)
        shutil.copytree(project, dest)
        print(f"  wrote {dest}")
        return True


def _drc(pcb: Path) -> tuple[list[dict], int]:
    from kicad_mcp.cli import KiCadCli

    report = KiCadCli().drc(pcb, report_path=pcb.with_suffix(".drc.json"),
                            rules_from=pcb, refill_zones=True).report
    return report.get("violations", []), len(report.get("unconnected_items", []))


def _key(block: str) -> str:
    """A track's identity without its uuid: the router rewrites uuids."""
    return re.sub(r'\n\t\t\(uuid "[^"]+"\)', "", block)


def _copper(pcb: Path) -> list[str]:
    return [block for _s, _e, block in planted_defects._blocks(pcb.read_text())
            if planted_defects._is_copper(block)]


def _drop_copper(pcb: Path, doomed) -> None:
    planted_defects._edit_blocks(
        pcb, lambda b: None if planted_defects._is_copper(b) and doomed(b) else b)


def _prune_dangling(pcb: Path) -> tuple[list[dict], int]:
    """Drop the tracks and vias KiCad's DRC calls dangling until none is left;
    returns the last DRC verdict."""
    for _ in range(12):
        violations, unconnected = _drc(pcb)
        gone = {item["uuid"] for v in violations
                if v.get("type") in ("track_dangling", "via_dangling")
                for item in v.get("items", [])}
        if not gone:
            break
        _drop_copper(pcb, lambda b, gone=gone: planted_defects._uuid(b) in gone)
    return violations, unconnected


def _reroute(scenario_id: str, pcb: Path, edited_text: str, nets: list[str] | None,
             tmp: Path) -> tuple[list[dict], int]:
    """Strip ``nets`` (``None``: every net the recipe's own route laid) from the
    edited board and route them afresh; returns the DRC verdict."""
    recipe = json.loads((HERE / scenario_id / "recipe.json").read_text())
    route_nets = nets or next(
        kw for tool, kw in recipe["steps"] if tool == "autoroute").get("route_nets")
    kept = [f'(net "{n[1:]}")' for n in route_nets or [] if n.startswith("!")]
    marks = [f'(net "{n}")' for n in nets or []]
    pcb.write_text(edited_text)
    _drop_copper(pcb, lambda b: any(m in b for m in marks) if nets
                 else not any(k in b for k in kept))
    routed = tmp / ("routed_all" if nets is None else "routed") / pcb.name
    routed.parent.mkdir()
    result = _tools()["autoroute"](pcb_path=str(pcb), out_pcb=str(routed),
                                   route_nets=route_nets, timeout_s=180)
    print(f"    routed {nets or 'every net'}: drc_clean={result.get('drc_clean')}",
          flush=True)
    shutil.copy(routed, pcb)
    return _prune_dangling(pcb)


def derive_reroute(scenario_id: str, defect: str) -> dict | None:
    """The copper patch that keeps the board clean after ``defect``'s edit.

    Plant the edit with no patch and prune what it left dangling. If a
    connection is then open, start again from the edited board: strip the
    copper of the part's nets (a net with a pour keeps its copper and is left
    to the pour) and let the router lay those nets afresh. Either way the
    result must have zero DRC violations and zero unconnected items; the patch
    is the difference in tracks and vias against the board as edited.
    """
    target = planted_defects.TARGETS[scenario_id][defect]
    project = planted_defects.fixture_project(scenario_id)
    with tempfile.TemporaryDirectory(prefix=f"reroute_{scenario_id}_") as tmp:
        work = Path(tmp) / "project"
        shutil.copytree(project, work)
        sch, pcb = planted_defects._project_files(work)
        blocks = [block for _s, _e, block in planted_defects._blocks(pcb.read_text())]
        part = next(b for b in blocks if planted_defects._is_footprint(b, target["ref"]))
        poured = {net for b in blocks if b.startswith("\t(zone")
                  for net in re.findall(r'\(net "([^"]+)"\)', b)}
        nets = sorted(set(re.findall(r'\(net "([^"]+)"\)', part)) - poured)
        planted_defects.DEFECTS[defect](sch, pcb, target, None)
        edited_text = pcb.read_text()
        edited = _copper(pcb)
        violations, unconnected = _prune_dangling(pcb)
        if unconnected:
            # The part's own nets first; if the router cannot close them around
            # the copper that stays, every net the recipe routed.
            for wanted in (nets, None):
                violations, unconnected = _reroute(
                    scenario_id, pcb, edited_text, wanted, Path(tmp))
                if not violations and not unconnected:
                    break
        if violations or unconnected:
            kinds = sorted({v.get("type") for v in violations})
            print(f"    {defect}: NOT clean after the edit: {kinds}, "
                  f"{unconnected} unconnected")
            return None
        final = _copper(pcb)
        before, after = {_key(b) for b in edited}, {_key(b) for b in final}
        return {"remove": sorted(planted_defects._uuid(b) for b in edited
                                 if _key(b) not in after),
                "add": [b for b in final if _key(b) not in before]}


def regenerate_reroutes(scenario_id: str, defects=planted_defects.REROUTED) -> bool:
    path = HERE / scenario_id / "reroute.json"
    patches = json.loads(path.read_text()) if path.is_file() else {}
    ok = True
    for defect in defects:
        print(f"  reroute {defect}", flush=True)
        patch = derive_reroute(scenario_id, defect)
        if patch is None:
            ok = False
            continue
        print(f"    -{len(patch['remove'])} +{len(patch['add'])} tracks/vias")
        patches[defect] = patch
    path.write_text(json.dumps(patches, indent=1) + "\n")
    return ok


def main(argv: list[str]) -> int:
    reroute_only = "--reroute-only" in argv
    argv = [a for a in argv if a != "--reroute-only"]
    wanted = argv or sorted(p.parent.name for p in HERE.glob("*/recipe.json"))
    ok = True
    for scenario_id in wanted:
        print(scenario_id, flush=True)
        if not reroute_only and not regenerate(scenario_id):
            ok = False
            continue
        ok = regenerate_reroutes(scenario_id) and ok
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
