"""``.github/ci_pr_scope.py`` and the scoped shard plan: what a PR's CI runs (#306).

Under-selection is the failure that matters: a PR goes green having run nothing
that could fail. So these assert that a file is in, or that the answer is FULL.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

GITHUB = Path(__file__).resolve().parents[2] / ".github"
SCH = "packages/silkrein-schematic/src/silkrein/schematic/authoring/"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"{name}_306", GITHUB / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod      # dataclasses look the module up by name
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def scope():
    before = list(sys.path)
    yield _load("ci_pr_scope")
    sys.path[:] = before


@pytest.fixture(scope="module")
def shards():
    return _load("ci_shards")


@pytest.fixture(scope="module")
def routing_pr():
    before = list(sys.path)
    yield _load("ci_routing_pr")
    sys.path[:] = before


@pytest.mark.parametrize("path", [
    "packages/silkrein-route/src/silkrein/route/autorouter/cooperative.py",
    "packages/silkrein-route/src/silkrein/route/autorouter/krt_patches/0001-x.patch",
    "packages/silkrein/src/silkrein/server/tools/routing.py",
    "packages/silkrein/src/silkrein/server/tools/placement.py",       # route_feedback
    "packages/silkrein/src/silkrein/server/tools/deleted.py",
    "references/KiCadRoutingTools", ".github/actions/setup-krt/action.yml",
    "kicad_mcp/tests/test_routing_contract_1008.py", "kicad_mcp/tests/conftest.py",
    "kicad_mcp/tests/test_krt_route_single_module_2896.py",           # the repin tests, #1297
    "kicad_mcp/tests/test_krt_tool_registry_2912.py",
])
def test_these_changes_start_the_live_routing_job(routing_pr, path):
    """#1008: the one pull request job that has KRT."""
    assert routing_pr.why(["README.md", path]) == path


@pytest.mark.parametrize("path", [
    "README.md", SCH + "sch_gd/trunk_destrike.py", "uv.lock",
    "packages/silkrein-route/README.md", "kicad_mcp/tests/test_panelization.py",
    "packages/silkrein/src/silkrein/server/tools/fab.py", "references/OLINUXINO",
])
def test_these_changes_do_not_start_it(routing_pr, path):
    assert routing_pr.why([path]) is None


def test_the_live_routing_job_is_wired_up(shards):
    """The lane has tests in it, the job requires KRT, and a red job fails the check that
    branch rules read."""
    yaml = pytest.importorskip("yaml")
    assert shards.check("routing-pr") == []
    ids = shards.lane_nodeids(shards.LANES["routing-pr"])
    assert {n.split("::")[0] for n in ids} == set(shards.ROUTING_PR)
    jobs = yaml.safe_load((GITHUB / "workflows" / "ci.yml").read_text())["jobs"]
    job = jobs["routing-pr"]
    assert job["env"]["KICAD_MCP_KRT_REQUIRED"] == "1"
    uses = [s.get("uses", "") for s in job["steps"]]
    assert "./.github/actions/setup-krt" in uses
    assert job["steps"][-1]["with"]["lane"] == "routing-pr"
    assert "routing-pr" in jobs["pytest"]["needs"]


def test_the_default_jobs_have_ngspice():
    """#1291: without it every SPICE test skips, and the run is green."""
    yaml = pytest.importorskip("yaml")
    jobs = yaml.safe_load((GITHUB / "workflows" / "ci.yml").read_text())["jobs"]
    [env] = [s for s in jobs["test"]["steps"] if s.get("uses") == "./.github/actions/hosted-env"]
    assert env["with"]["ngspice"] == "true"
    action = yaml.safe_load((GITHUB / "actions" / "hosted-env" / "action.yml").read_text())
    assert "ngspice" in action["inputs"]
    steps = action["runs"]["steps"]
    [install] = [s for s in steps if "inputs.ngspice == 'true'" in s.get("if", "")]
    assert "apt-get install" in install["run"] and "ngspice" in install["run"]
    # the package index is refreshed by the KiCad step
    update = next(s for s in steps if "apt-get update" in s.get("run", ""))
    assert steps.index(update) < steps.index(install)


@pytest.mark.parametrize("path", [
    SCH + "sch_gd/trunk_destrike.py",        # broke test_schematic_edit_1537, no import
    SCH + "sch/gd_bridge.py",
    "packages/silkrein-authoring/src/silkrein/authoring/authoring/project_builder.py",
    "packages/silkrein-parts/src/silkrein/parts/footprints/data/x.json",
    "uv.lock", "pyproject.toml", "kicad_mcp/pyproject.toml", "kicad_mcp/tests/conftest.py",
    "references/KiCadRoutingTools", ".github/workflows/ci.yml", ".github/ci_deselect.py",
    ".github/actions/run-shard/action.yml", ".github/provision_freerouting.py",
])
def test_these_changes_run_the_full_suite(scope, path):
    assert scope.full_reason(["docs/agent_claims.md", path])


@pytest.mark.parametrize("path", [
    "packages/silkrein-fab/src/silkrein/fab/fab_bundle.py", "README.md", "evals/grade.py",
    "kicad_mcp/tests/test_panelization.py", ".github/workflows/heavy.yml",
    "packages/silkrein-layout/src/silkrein/layout/authoring/recipes/library/bq25622.json",
    "kicad_mcp/examples/vendor_plugin/pyproject.toml",
])
def test_these_changes_do_not(scope, path):
    assert scope.full_reason([path]) is None


@pytest.mark.parametrize(("path", "runs"), [
    ("packages/silkrein-fab/src/silkrein/fab/fab_bundle.py", True),
    ("packages/silkrein-analysis/src/silkrein/analysis/analysis/power_cycles.py", True),
    ("evals/fixtures/planted_defects/buck_5v_2a/project/buck_5v.kicad_pcb", True),
    ("kicad_mcp/tests/goldens/tool_replay/buck_5v_2a.json", True),
    ("README.md", False),
])
def test_what_can_change_a_recorded_tool_call_runs_the_replay(scope, monkeypatch, path, runs):
    """#903, and the planted faults with it (#857): a re-recorded golden runs them without
    the whole suite."""
    monkeypatch.setattr(scope.ci_affected, "changed_files", lambda *_: [path])
    monkeypatch.setattr(scope, "affected", lambda *_: "")
    chosen = scope.scope("base", "head")
    assert chosen is not None
    for test in (scope.REPLAY, scope.PLANTED):
        assert (test in chosen) is runs
        assert (scope.TESTS_DIR.parent / test).is_file()


AUTHORING = "packages/silkrein-authoring/src/silkrein/authoring/authoring/"


@pytest.mark.parametrize("path", [
    SCH + "rule_layout/channels.py",         # #934: 2 of the engine's test files ran
    SCH + "rule_layout/__init__.py",
    SCH + "part_identity/kinds.py",
    AUTHORING + "rule_sheet_stage.py",
    AUTHORING + "sheet_layout.py",
    AUTHORING + "open_supplies.py",
    AUTHORING + "circuit_erc.py",
])
def test_a_rules_engine_change_runs_every_test_of_the_engine(scope, monkeypatch, path):
    """#1007: also when the import mapping finds none, and without the whole suite."""
    assert (scope.HERE.parent / path).is_file(), "moved: change RULES_ENGINE with it"
    monkeypatch.setattr(scope.ci_affected, "changed_files", lambda *_: [path])
    monkeypatch.setattr(scope, "affected", lambda *_: "")
    chosen = scope.scope("base", "head")
    assert chosen is not None
    patterns = ("rule_layout_*", "rule_sheet_*", "part_identity_*",
                "sheet_layout_366", "open_supplies_366", "circuit_erc_366")
    own = {f"tests/{f.name}" for p in patterns for f in scope.TESTS_DIR.glob(f"test_{p}.py")}
    # Tests of the engine that no name above stands for.
    own |= {f"tests/test_{n}.py" for n in (
        "build_status_498", "plain_crossing_966", "build_checks_spec_rules",
        "stale_lock_rebuild_3357", "sch_pose_keys_404", "build_project_1729_circuit_spec_refusal")}
    assert len(own) > 30
    assert own <= set(chosen)


@pytest.mark.parametrize("path", [
    "packages/silkrein-fab/src/silkrein/fab/fab_bundle.py",
    "design/rule_layout/notes.txt",
    "experiments/rule_layout/authoring/rule_layout/x.py",
])
def test_other_changes_do_not_run_them(scope, path):
    assert scope.rules_tests([path], scope.test_sources()) == set()


def test_tree_wide_checks_are_recognised(scope):
    for name in ("test_no_issue_refs_in_runtime_strings_3578", "test_docstring_ratchet_ledger",
                 "test_product_tree_3087", "test_kicad_string_unescape_3585"):
        assert scope.reads_the_tree((scope.TESTS_DIR / f"{name}.py").read_text()), name
    assert not scope.reads_the_tree("from kicad_mcp import sexpr\n")


def test_a_data_file_selects_the_tests_that_open_it(scope):
    texts = {"tests/test_a.py": 'P = ROOT / "fixtures" / "board_x.json"',
             "tests/test_b.py": '"""See board_x.json."""',            # prose only
             "tests/test_c.py": 'SETS = sorted((D / "corpus_y").glob("*.json"))',
             "tests/util/pool.py": 'D = "pooled"'}
    def pick(f):
        return scope._data_files([f], texts)
    assert pick("kicad_mcp/tests/fixtures/board_x.json") == {"tests/test_a.py"}
    assert pick("kicad_mcp/tests/datasets/corpus_y/one.json") == {"tests/test_c.py"}
    assert pick("kicad_mcp/tests/datasets/pooled/one.json") is None    # through a helper
    assert pick("kicad_mcp/tests/fixtures/unknown.json") is None       # nobody names it
    assert pick("renders/unknown.png") == set()                        # not test data


def test_an_example_script_selects_its_importers(scope):
    got = scope._data_files(["kicad_mcp/examples/ifa_rig.py"],
                            {"tests/test_a.py": "from examples.ifa_rig import run"})
    assert got == {"tests/test_a.py"}


def test_a_failed_selector_fails_the_plan(scope):
    with pytest.raises(SystemExit, match=r"ci_affected\.py failed"):
        scope.affected("0" * 40, "HEAD")


# --- the shard plan over a scope ------------------------------------------------

def test_no_scope_is_the_whole_lane(shards, monkeypatch):
    monkeypatch.setenv(shards.ONLY_ENV, "")
    assert shards.lane_named("default") is shards.LANES["default"]


def test_a_scope_never_reaches_another_lane(shards, monkeypatch):
    monkeypatch.setenv(shards.ONLY_ENV, "tests/test_a.py")
    assert shards.lane_named("slow") is shards.LANES["slow"]


def test_a_small_scope_gets_one_job_and_a_huge_one_no_more_than_the_lane(shards, monkeypatch):
    monkeypatch.setattr(shards, "collect", lambda *a, **k: pytest.fail("collected"))
    table = {"tests/test_small.py::t": 5.0,
             **{f"tests/test_big.py::t{i}": 1800.0 for i in range(200)}}
    monkeypatch.setattr(shards, "load_durations", lambda: table)
    monkeypatch.setenv(shards.ONLY_ENV, "tests/test_small.py")
    assert len(shards.matrix("default")["include"]) == 1
    monkeypatch.setenv(shards.ONLY_ENV, "tests/test_small.py tests/test_big.py")
    assert len(shards.matrix("default")["include"]) == shards.LANES["default"].shards[0].parts


def test_every_scoped_test_lands_in_one_job(shards, monkeypatch):
    ids = [f"tests/test_big.py::t{i}" for i in range(50)]
    monkeypatch.setattr(shards, "load_durations", lambda: dict.fromkeys(ids, 900.0))
    monkeypatch.setattr(shards, "collect", lambda *a, **k: list(ids))
    monkeypatch.setenv(shards.ONLY_ENV, "tests/test_big.py")
    lane = shards.lane_named("default")
    (shard,) = lane.shards
    assert shard.parts > 1
    got = [n for p in range(1, shard.parts + 1) for n in shards.part_nodeids(lane, shard, p)]
    assert sorted(got) == sorted(ids)


def test_an_empty_part_passes_only_under_a_scope(shards, monkeypatch, capsys):
    monkeypatch.setattr(shards, "collect", lambda *a, **k: [])
    monkeypatch.setenv(shards.ONLY_ENV, "tests/test_small.py")
    assert shards.main(["select", "default", "default", "1"]) == 0
    assert capsys.readouterr().out == ""
    monkeypatch.setenv(shards.ONLY_ENV, "")
    assert shards.main(["select", "default", "default", "1"]) == 1
