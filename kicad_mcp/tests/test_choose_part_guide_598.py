"""#598 — the ``choose-part`` skill does what it says: its calls are run as printed, on
recorded data, and the results it describes are the results."""
from __future__ import annotations

import ast
import asyncio
import inspect
import json
import re
import shutil
from pathlib import Path

import pytest
from silkrein.server import instructions
from silkrein.server.tools import electrical_characteristics, part_selection, parts, spice

REPO = Path(__file__).resolve().parents[2]
SKILL = REPO / ".claude" / "skills" / "choose-part" / "SKILL.md"
TEXT = SKILL.read_text(encoding="utf-8")
#: Every block in order, and the ones that are calls.
PRINTED = re.findall(r"^```(python|bash)\n(.*?)^```", TEXT, re.DOTALL | re.MULTILINE)
BLOCKS = [code for kind, code in PRINTED if kind == "python"]
TOOLS = {name: getattr(module, name) for module, names in (
    (parts, ("find_parts_all", "triage_parts")),
    (part_selection, ("compare_parts", "compare_solutions", "record_part_selection")),
    (spice, ("spice_compare_candidates",)),
    (electrical_characteristics, ("extract_electrical_characteristics",
                                  "save_electrical_characteristics"))) for name in names}


def _needs(block: str, what: str) -> bool:
    return block.startswith(f"# needs {what}")


def test_every_tool_and_argument_it_names_exists():
    from kicad_mcp.server import mcp
    live = {t.name for t in asyncio.run(mcp.list_tools())}
    verbs = "find|triage|compare|record|check|extract|save|spice"
    named = set(re.findall(rf"`((?:{verbs})_[a-z_]+)[`(]", TEXT))
    called = {node.func.id for b in BLOCKS for node in ast.walk(ast.parse(b))
              if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)}
    assert called == set(TOOLS)
    assert named | called <= live
    for block in BLOCKS:                    # the ones not run below included
        for node in ast.walk(ast.parse(block)):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                inspect.signature(TOOLS[node.func.id]).bind(
                    *node.args, **{k.arg: k.value for k in node.keywords})


@pytest.fixture(scope="module")
def ran(tmp_path_factory):
    """The guide's calls and copies, run in order in an empty folder and nothing else:
    ``(names, folder)``."""
    folder = tmp_path_factory.mktemp("project")
    names: dict = dict(TOOLS)
    with pytest.MonkeyPatch.context() as patch:
        patch.chdir(folder)
        for key in ("DIGIKEY_CLIENT_ID", "DIGIKEY_CLIENT_SECRET", "MOUSER_API_KEY"):
            patch.delenv(key, raising=False)
        for kind, block in PRINTED:
            if kind == "bash":
                copied = re.fullmatch(r"cp -r <checkout>/(\S+) (\w+)\n", block)
                shutil.copytree(REPO / copied[1], folder / copied[2])
                continue
            recording = re.match(r"# recording: (\w+)", block)
            if recording:
                patch.setenv("KICAD_MCP_SUPPLY_CASSETTE",
                             f"replay:{REPO / 'evals' / 'cassettes' / recording[1]}")
            if _needs(block, "the datasheet") or (
                    _needs(block, "ngspice") and not shutil.which("ngspice")):
                continue
            before = names.get("triage")
            exec(compile(block, str(SKILL), "exec"), names)      # our own document
            if before is not None and names["triage"] is not before:
                names["first_triage"] = before
    return names, folder


def _failed(result: dict, mpn: str) -> list[str]:
    row = next(x for x in result["fails"] if x["candidate"]["mpn"] == mpn)
    return [c["field"] for c in row["evaluation"]["checks"] if c["status"] == "fails"]


def test_steps_1_to_3_find_the_slow_op_amp(ran):
    names, _ = ran
    first, then = names["first_triage"], names["triage"]
    assert first["best"]["mpn"] == "EVOP11"
    assert first["selection_ok"] is False
    assert "EVOP11" in [x["candidate"]["mpn"] for x in first["marginal"]]
    assert then["selection_ok"] is True
    assert then["best"]["mpn"] == "EVOP37"
    assert _failed(then, "EVOP11") == ["gain_bandwidth_hz"]


def test_step_1_names_what_decides_stock_and_new_designs(ran, monkeypatch):
    names, _ = ran
    assert names["spec"]["build"]["qty_per_board"] == 1
    assert names["spec"]["availability"] == {"lifecycle": "active"}
    # the part whose stock is short, called with and without what step 1 asks for
    monkeypatch.setenv("KICAD_MCP_SUPPLY_CASSETTE",
                       f"replay:{REPO / 'evals' / 'cassettes' / 'part_choice_ldo_stock'}")
    found = parts.find_parts_all("LDO 3.3V 300mA SOT-23-5")["candidates"]
    ldo = {**names["hot"], "constraints": [
        {"field": "output_current", "op": ">=", "value": 250, "unit": "mA"}]}
    del ldo["board"]
    # these regulators give 300 mA; the 500 mA of the guide's step 4 they do not cover (#816)
    ldo["operating_point"] = {**ldo["operating_point"],
                              "load_current": {"value": 250, "unit": "mA"}}

    def best(**more):
        got = parts.triage_parts({**ldo, **more}, found)
        assert got["selection_ok"] is True
        return got["best"]["mpn"]

    two = {"boards": 750, "qty_per_board": 2}
    assert best(build={"boards": 750}) == "EVLR08"          # judged for 750, and 1,500 go in
    assert best(build=two) == "EVLR26"                      # not for new designs, and unsaid
    assert best(build=two, availability={"lifecycle": "active"}) == "EVLR19"


def test_step_2_a_partial_search_shows_where_the_guide_says(ran):
    names, _ = ran
    got = names["found"]                                    # the recording is of one vendor
    assert "errors" not in got
    assert "`error` under a vendor in\n`sources`" in TEXT
    assert got["ok"] is True
    assert any(s.get("error") for s in got["sources"].values()), got["sources"]


def test_step_1_an_operating_point_left_out_lets_the_wrong_figure_pass(ran):
    names, _ = ran
    spec = {k: v for k, v in names["spec"].items() if k != "operating_point"}
    spec["constraints"] = spec["constraints"][:1]
    got = parts.triage_parts(spec, names["found"]["candidates"])
    assert got["best"]["mpn"] == "EVOP11"
    assert got["selection_ok"] is True


def test_step_4_heat_is_judged_with_a_board_and_warned_of_without(ran):
    names, _ = ran
    heat = names["heat"]
    assert heat["best"]["mpn"] == "EVLD33"
    assert _failed(heat, "EVLD05") == ["junction_temperature"]
    hot = next(x for x in heat["fails"] if x["candidate"]["mpn"] == "EVLD05")
    check = next(c for c in hot["evaluation"]["checks"] if c["status"] == "fails")
    assert re.search(r"17\d|18\d", str(check["actual"])), check
    assert "EVLD71" in [x["candidate"]["mpn"] for x in heat["marginal"]]    # no part_thermal
    cold = {**names["hot"], "constraints": names["hot"]["constraints"][:1]}
    del cold["board"]
    naive = parts.triage_parts(cold, names["ldos"]["candidates"])
    assert naive["best"]["mpn"] == "EVLD05"
    assert naive["selection_ok"] is True
    said = [w for w in naive["warnings"] if "junction" in w]
    assert len(said) == 1
    assert "EVLD05 loses about 0.98 W" in said[0]
    assert "a board" in said[0]


def test_step_5_says_what_is_still_wanted_and_assumed(ran):
    names, folder = ran
    whole = names["whole"]
    assert whole["ok"] is True, whole
    for solution in whole["solutions"]:
        wanted = [p for p in solution["parts"] if p.get("state") == "wanted"]
        assert wanted
        assert all(p["search"] for p in wanted)
        assert solution["totals"]["cost_per_board"]["at_least"]
    assert (folder / "solutions" / "solution_comparison.html").is_file()


@pytest.mark.skipif(not shutil.which("ngspice"), reason="needs ngspice")
def test_step_6_gives_both_parts_figures_of_one_fidelity(ran):
    names, _ = ran
    sim = names["sim"]
    assert sim["ok"] is True, sim
    text = json.dumps(sim)
    assert "EVOP37" in text and "EVOP52" in text
    assert "from_datasheet" in text
    assert "`ranking` puts in an `order`" in TEXT
    by_metric = sim["ranking"]["by_metric"]
    for metric in ("overshoot_v", "settling_s"):        # what the step is run for
        [group] = by_metric[metric]
        assert sorted(x["name"] for x in group["order"]) == ["EVOP37", "EVOP52"], group


def test_steps_7_and_8_leave_a_record_that_names_no_person(ran):
    names, folder = ran
    assert names["page"]["verdict"]["best"] == ["EVOP37"]
    assert (folder / "compare" / "U3.html").is_file()
    assert names["record"]["ok"] is True, names["record"]
    saved = json.loads((folder / "sensor.part_selection.U3.json").read_text())
    assert saved["decided_by"].startswith("agent")


def test_it_is_a_skill_short_enough_to_read_and_every_step_has_its_limit():
    assert TEXT.startswith("---\nname: choose-part\ndescription: ")
    steps = re.split(r"^## (?=\d)", TEXT, flags=re.MULTILINE)[1:]
    assert [s[0] for s in steps] == list("12345678")
    for step in steps[1:7]:                 # the two that ask or record are the ends
        assert "*Cannot tell:*" in step, step[:40]
    prose = re.sub(r"^```.*?^```", "", TEXT, flags=re.DOTALL | re.MULTILINE)
    assert len(prose.split()) < 1100
    assert "a person decides" in prose
    assert "names a person only after that person chose" in prose


def test_the_server_instructions_name_the_comparison_tools():
    from kicad_mcp.server import mcp
    sent = instructions.render(t.name for t in asyncio.run(mcp.list_tools()))
    line = next(x for x in sent.splitlines() if "Which part to use" in x)
    order = [line.index(f"`{t}`") for t in ("find_parts_all", "triage_parts", "compare_solutions",
                                            "compare_parts", "record_part_selection")]
    assert order == sorted(order)
    assert "person decides" in line


COMPONENTS = sorted(p for p in (SKILL.parent / "components").glob("*.md") if p.name != "README.md")


@pytest.mark.parametrize("path", COMPONENTS, ids=lambda p: p.stem)
def test_a_component_file_rests_its_rules_on_rows_it_has(path):
    """The files are filled in by hand: a rule names evidence that is there, once."""
    text = path.read_text(encoding="utf-8")
    assert [int(n) for n in re.findall(r"^## (\d+)\.", text, re.MULTILINE)] == list(range(1, 11))
    rows = [[c.strip() for c in x.strip("|").split("|")] for x in text.splitlines()
            if re.match(r"\| ~{0,2}[A-Z]{2}-[ERD]\d\d", x)]
    ids = [r[0].strip("~") for r in rows]
    assert len(ids) == len(set(ids))
    for r in rows:
        if "-R" in r[0]:
            assert r[-1] in ("draft", "accepted"), r[0]
            assert r[-1] == "draft" or re.search(r"-E\d\d|-D\d\d", r[4]), f"{r[0]} rests on nothing"
            assert set(re.findall(r"[A-Z]{2}-[ED]\d\d", r[4])) <= set(ids), r[0]


def test_every_component_file_is_in_the_index():
    index = (SKILL.parent / "components" / "README.md").read_text(encoding="utf-8")
    assert len(COMPONENTS) >= 4
    assert all(f"({p.name})" in index for p in COMPONENTS)
