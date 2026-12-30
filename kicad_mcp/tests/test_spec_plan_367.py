"""#367 — the spec pre-planner (``silkrein.authoring.authoring.spec_plan``).

* across the hand-authored corpus, in both modes: the planned spec parses, carries no
  error finding the input did not, keeps every authored value, and planning it again
  changes nothing; seed poses come back clean on ``poses.body_overlap`` /
  ``poses.stacked`` and on the 1.27 mm grid;
* a planned spec gives the build's own sheet plan back: the same page per part, and
  the root page order;
* each fill's rule on a seeded spec (authored sheets -> block only; no sheets ->
  pages with ``split: never``; subsystem -> cluster; unstyled cross-sheet net ->
  ``global``; a hierarchical net whose pin types say who drives it -> a per-sheet
  direction; a global one is reported, not written);
* the CLI and the ``plan_spec`` MCP tool return what the library call returns.
"""
from __future__ import annotations

import asyncio
import copy
import json
import subprocess
import sys
from pathlib import Path

import pytest
from silkrein.authoring.authoring.spec_check import check_spec
from silkrein.authoring.authoring.spec_plan import plan_spec

from tests._tps56a37_assets import tps56a37_symbol  # noqa: F401  (autouse)
from tests._tps61235_assets import tps61235_symbol  # noqa: F401  (autouse)

HERE = Path(__file__).parent
REPO = HERE.parent.parent
REFS = HERE / "datasets" / "hand_authored_references"
CROSS = HERE / "datasets" / "cross_sheet"
CH340G = REPO / "experiments" / "authoring_ab_1792" / "judging" / "osc4_3000" / "specs" \
    / "ch340g.spec.json"


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


#: Planned in the ``slow`` tier only: tens of seconds each (115 and 47 parts).
BIG = ("solar_charger_full", "solar_mcu_display")


def _corpus(big: bool = False) -> list[Path]:
    paths = sorted(REFS.glob("*/spec.json")) + sorted(CROSS.glob("*.spec.json"))
    return [p for p in paths if (p.parent.name in BIG) == big]


def _leaves(obj, path=()):
    """Every scalar leaf of a spec, keyed by a path that names list items by their
    ``ref`` / ``name`` (so a part's fields are compared part by part)."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from _leaves(v, (*path, k))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            key = (v.get("ref"), v.get("unit"), v.get("name")) if isinstance(v, dict) else i
            yield from _leaves(v, (*path, key))
    else:
        yield path, obj


def _errors(spec: dict) -> set:
    return {(f["rule"], tuple(f["refs"]), tuple(f["nets"]))
            for f in check_spec(spec, forecast=False)["findings"] if f["severity"] == "error"}


def _check_planned(path: Path, seed_poses: bool) -> dict:
    spec = _load(path)
    before = copy.deepcopy(spec)
    res = plan_spec(spec, seed_poses=seed_poses)
    assert spec == before, "plan_spec modified its input"
    planned, report = res["spec"], res["report"]
    assert "error" not in report, report.get("error")
    # never overwrites: every authored leaf is still there, unchanged
    got = dict(_leaves(planned))
    lost = {p: v for p, v in _leaves(spec) if got.get(p, object()) != v}
    assert not lost, f"{path}: authored values changed: {list(lost.items())[:5]}"
    assert _errors(planned) <= _errors(spec), f"{path}: new error finding"
    again = plan_spec(planned, seed_poses=seed_poses)
    assert again["spec"] == planned, f"{path}: planning a planned spec changed it"
    assert again["report"]["changed"] is False
    if seed_poses:
        rules = [f["rule"] for f in check_spec(planned, forecast=False)["findings"]]
        rules0 = [f["rule"] for f in check_spec(spec, forecast=False)["findings"]]
        for rule in ("poses.body_overlap", "poses.stacked"):
            assert rules.count(rule) <= rules0.count(rule), f"{path}: {rule}"
        for row in report["poses"]["filled"]:
            for v in row["value"]["at_mm"]:
                assert abs(v / 1.27 - round(v / 1.27)) < 1e-6, row
    return report


def _plan_corpus(paths: list[Path], seed_poses: bool) -> None:
    filled = 0
    for path in paths:
        report = _check_planned(path, seed_poses)
        filled += sum(len(report[s]["filled"]) for s in ("sheets", "clusters", "nets", "poses"))
    print(f"\n#367 corpus ({'seed poses' if seed_poses else 'plan'}): {len(paths)} specs, "
          f"{filled} fields filled")
    assert filled > 0


@pytest.mark.parametrize("seed_poses", [False, True], ids=["plan", "seed_poses"])
def test_the_corpus_plans_clean_and_idempotent(seed_poses):
    paths = _corpus()
    assert len(paths) > 100
    _plan_corpus(paths, seed_poses)


@pytest.mark.slow
@pytest.mark.parametrize("seed_poses", [False, True], ids=["plan", "seed_poses"])
def test_the_big_corpus_specs_plan_clean_and_idempotent(seed_poses):
    _plan_corpus(_corpus(big=True), seed_poses)


def _pages(spec: dict) -> tuple[dict, list]:
    from silkrein.authoring.authoring import spec_check as sc
    circuit, _spec, _lib = sc._parse(spec, None)
    planned, _hier, _info, _err = sc._plan(circuit)
    order = list(dict.fromkeys(p.sheet for p in planned.parts))
    return {p.ref: p.sheet for p in planned.parts}, order


@pytest.mark.parametrize("path", [CROSS / "rp2040_flash_gpio.spec.json",
                                  REFS / "solar_mcu_display" / "spec.json"],
                         ids=["authored_sheets", "planner_pages"])
def test_a_planned_spec_gets_the_builds_own_sheet_plan(path):
    spec = _load(path)
    planned = plan_spec(spec)["spec"]
    assert _pages(planned) == _pages(spec)
    assert [e["name"] for e in planned["sheets"]] == list(
        dict.fromkeys(p.get("sheet") for p in planned["parts"]))


def test_authored_sheets_get_the_block_only():
    spec = _load(CROSS / "rp2040_flash_gpio.spec.json")
    res = plan_spec(spec)
    assert res["spec"]["sheets"] == [{"name": "flash_debug"}, {"name": "gpio_headers"}]
    assert [p["sheet"] for p in res["spec"]["parts"]] == [p["sheet"] for p in spec["parts"]]
    assert "SR-2460" in res["report"]["sheets"]["filled"][0]["reason"]


def test_planner_pages_are_written_with_split_never():
    spec = _load(REFS / "solar_mcu_display" / "spec.json")
    assert all(p.get("sheet") is None for p in spec["parts"])
    planned = plan_spec(spec)["spec"]
    assert {e.get("split") for e in planned["sheets"]} == {"never"}
    assert all(p.get("sheet") for p in planned["parts"])


def test_a_flat_spec_is_left_flat_and_its_inferred_grouping_only_reported():
    res = plan_spec(_load(CH340G))
    assert res["report"]["changed"] is False
    assert res["spec"] == _load(CH340G)
    skipped = res["report"]["clusters"]["skipped"]
    assert skipped and "partitioner" in skipped[0]["reason"]
    assert res["report"]["clusters"]["inferred_grouping"]


def test_subsystems_become_clusters_on_their_authored_sheet():
    res = plan_spec(_load(CROSS / "rp2040_flash_gpio.spec.json"))
    clusters = {c["name"]: c for c in res["spec"]["clusters"]}
    assert clusters["flash"] == {"name": "flash", "parts": ["U2", "SW1", "R6", "R7", "C17"],
                                 "sheet": "flash_debug"}
    assert set(clusters) == {"flash", "debug", "gpio", "ui"}
    # no motif is forecast as 'matched' on any of them: a decoupler alone is neutral
    assert not any("motif" in c for c in clusters.values())


def _two_sheet(style=None, direction=None) -> dict:
    """Regulator U1 (pin 2 VO, power_out) on sheet a drives net SIG into U2 pin 3
    (VI, power_in) on sheet b."""
    net = {"name": "SIG", "nodes": [["U1", "2"], ["U2", "3"]]}
    if style:
        net["net_style"] = style
    if direction:
        net["direction"] = direction
    reg = {"symbol": "Regulator_Linear:AMS1117-3.3", "value": "AMS1117",
           "footprint": "Package_TO_SOT_SMD:SOT-223-3_TabPin2"}
    res = {"symbol": "Device:R", "value": "10k", "footprint": "Resistor_SMD:R_0603_1608Metric"}
    return {"parts": [{"ref": "U1", **reg, "sheet": "a"}, {"ref": "U2", **reg, "sheet": "b"},
                      {"ref": "R1", **res, "sheet": "a"}, {"ref": "R2", **res, "sheet": "b"}],
            "nets": [net, {"name": "GND", "nodes": [["U1", "1"], ["U2", "1"],
                                                    ["R1", "1"], ["R2", "1"]]},
                     {"name": "N1", "nodes": [["R1", "2"], ["U1", "3"]]},
                     {"name": "N2", "nodes": [["R2", "2"], ["U2", "2"]]}]}


def _net(spec, name):
    return next(n for n in spec["nets"] if n["name"] == name)


def test_an_unstyled_cross_sheet_net_is_styled_global_and_its_driver_reported():
    res = plan_spec(_two_sheet())
    assert _net(res["spec"], "SIG")["net_style"] == "global"
    assert "direction" not in _net(res["spec"], "SIG")
    said = [r for r in res["report"]["nets"]["skipped"] if r["field"] == "nets[SIG].direction"]
    assert said and said[0]["value"] == {"a": "output", "b": "input"}


def test_a_hierarchical_net_gets_the_pin_type_direction_the_build_draws():
    res = plan_spec(_two_sheet(style="hierarchical"))
    assert _net(res["spec"], "SIG")["direction"] == {"a": "out", "b": "in"}
    plan = check_spec(res["spec"])["net_plan"]["SIG"]
    assert plan["direction"] == check_spec(_two_sheet(style="hierarchical"))[
        "net_plan"]["SIG"]["direction"]
    assert set(plan["direction_source"].values()) == {"spec_sheet"}


def test_an_authored_direction_or_style_is_kept():
    spec = _two_sheet(style="hierarchical", direction="bidir")
    res = plan_spec(spec)
    assert _net(res["spec"], "SIG") == _net(spec, "SIG")
    kept = {r["field"] for r in res["report"]["nets"]["kept"]}
    assert {"nets[SIG].net_style", "nets[SIG].direction"} <= kept


def test_seed_poses_keep_an_authored_pose_and_clear_it():
    spec = _load(CH340G)
    spec["parts"][0]["at_mm"] = [100.0, 50.0]
    spec["parts"][0]["rotation_deg"] = 90
    res = plan_spec(spec, seed_poses=True)
    u1 = res["spec"]["parts"][0]
    assert u1["at_mm"] == [100.0, 50.0] and u1["rotation_deg"] == 90
    assert all(p.get("at_mm") for p in res["spec"]["parts"])
    rules = {f["rule"] for f in check_spec(res["spec"], forecast=False)["findings"]}
    assert not rules & {"poses.body_overlap", "poses.stacked", "poses.no_at_mm"}


def test_seed_poses_say_which_sheets_read_them_and_that_they_move_the_board():
    res = plan_spec(_load(CH340G), seed_poses=True)
    pages = res["report"]["poses"]["pages"]
    assert pages["<root>"]["sch_gd_reads_positions"] is (len(pages["<root>"]["blocks"]) <= 1)
    assert any("BOARD" in w for w in res["report"]["warnings"])


def test_a_spec_that_does_not_parse_comes_back_unchanged():
    spec = {"parts": [{"ref": "R1", "symbol": "Device:R", "value": "10k", "sheet": "a",
                       "footprint": "Resistor_SMD:R_0603_1608Metric"}], "nets": [],
            "sheets": [{"name": "b"}]}
    res = plan_spec(spec)
    assert res["spec"] == spec and "error" in res["report"]


def test_cli_writes_the_planned_spec_and_prints_the_report(tmp_path):
    out = tmp_path / "planned.json"
    path = CROSS / "rp2040_flash_gpio.spec.json"
    proc = subprocess.run([sys.executable, str(REPO / "kicad_mcp" / "scripts" / "plan_spec.py"),
                           str(path), "-o", str(out)], capture_output=True, text=True,
                          check=True)
    want = plan_spec(_load(path))
    assert json.loads(out.read_text()) == want["spec"]
    got = json.loads(proc.stdout)
    assert {k: v for k, v in got.items() if k != "seconds"} == {
        k: v for k, v in want["report"].items() if k != "seconds"}


def test_mcp_tool_returns_the_library_result():
    from kicad_mcp.server import mcp

    spec = _load(CROSS / "rp2040_flash_gpio.spec.json")
    res = asyncio.run(mcp.call_tool("plan_spec", {"spec": spec}))
    got = res[1] if isinstance(res, tuple) else json.loads(res[0].text)
    want = plan_spec(spec)
    assert got["spec"] == want["spec"]
    tool = next(t for t in asyncio.run(mcp.list_tools()) if t.name == "plan_spec")
    assert len(tool.description) <= 2000


def test_a_motif_is_declared_where_the_forecast_says_matched():
    """rc_lowpass: one subsystem, one motif owning all of it (built on #367: the
    declaration came back ``matched``, as on opamp_summing and push_pull_output)."""
    res = plan_spec(_load(REFS / "rc_lowpass" / "spec.json"))
    assert res["spec"]["clusters"] == [{"name": "afe", "parts": ["R1", "C1", "U1"],
                                        "motif": "rc_lowpass", "anchor": "U1"}]


def test_a_motif_the_build_cannot_steer_is_not_declared():
    """#403: led_indicator is forecast on every part of the cluster, but the build refuses
    its declaration (``motif_not_applicable``), so a planned spec did not build."""
    res = plan_spec(_load(REFS / "led_single_sink" / "spec.json"))
    assert not any("motif" in c for c in res["spec"]["clusters"])
    assert any("cannot steer led_indicator" in r["reason"]
               for r in res["report"]["clusters"]["skipped"])


def test_an_authored_cluster_is_kept_and_the_other_subsystems_added():
    spec = _load(CROSS / "rp2040_flash_gpio.spec.json")
    spec["clusters"] = [{"name": "flash", "parts": ["U2", "SW1", "R6", "R7", "C17"]}]
    res = plan_spec(spec)
    assert res["spec"]["clusters"][0] == spec["clusters"][0]
    assert [c["name"] for c in res["spec"]["clusters"]] == ["flash", "debug", "gpio", "ui"]
    assert [r["field"] for r in res["report"]["clusters"]["kept"]] == ["clusters[flash]"]
