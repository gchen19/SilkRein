"""The rename from SilkRoute to SilkRein: old settings and files still work."""
import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from silkrein.core.legacy_env import adopt_legacy_env
from silkrein.layout.authoring.pcb import placement_plan
from silkrein.parts.footprints import plugins

import kicad_mcp  # noqa: F401 - puts packages/*/src on the path

REPO = Path(__file__).resolve().parents[2]
OLD = "silk" + "route"


def _load(rel):
    spec = importlib.util.spec_from_file_location("_" + Path(rel).stem, REPO / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _script():
    return _load("scripts/rename_to_silkrein.py")


def test_an_old_variable_is_read_under_the_new_name():
    env = {f"{OLD.upper()}_ROUTERS": "a.json", "HOME": "/x"}
    assert adopt_legacy_env(env) == [f"{OLD.upper()}_ROUTERS"]
    assert env["SILKREIN_ROUTERS"] == "a.json"


def test_the_new_variable_wins_and_claim_names_are_left_alone():
    env = {f"{OLD.upper()}_ROUTERS": "old", "SILKREIN_ROUTERS": "new",
           f"{OLD.upper()}_AGENT_ID": "me"}
    assert adopt_legacy_env(env) == []
    assert env["SILKREIN_ROUTERS"] == "new"
    assert "SILKREIN_AGENT_ID" not in env


@pytest.mark.parametrize("name", [OLD, "silkrein"])
def test_a_placement_plan_of_either_name_loads(tmp_path, name):
    f = tmp_path / "p.json"
    f.write_text(json.dumps({"kind": f"{name}.placement_plan",
                             "version": placement_plan.PLAN_VERSION, "parts": {}}))
    assert placement_plan.load_placement_plan(f)["parts"] == {}


def test_plugins_of_both_entry_point_groups_are_asked_for(monkeypatch):
    asked = []
    monkeypatch.setattr(plugins, "entry_points", lambda group: asked.append(group) or [])
    before = plugins.last_plugin_report()
    try:
        plugins.load_supply_plugins(force=True)
    finally:
        plugins._LAST_REPORT = before
    assert asked == [f"{OLD}.supply_backends", "silkrein.supply_backends"]


@pytest.mark.parametrize(("line", "want"), [
    (f"from {OLD}.core import x", "from silkrein.core import x"),
    ("SilkRoute designs boards", "SilkRein designs boards"),
    ("gchen19/KiCadRoutingTools-" + OLD, "gchen19/KiCadRoutingTools-" + OLD),
    ("gchen19/SilkRoute-public", "gchen19/SilkRoute-public"),
    (f"refs/{OLD}-claims/7", f"refs/{OLD}-claims/7"),
    (f"/tmp/{OLD}-openems.lock", f"/tmp/{OLD}-openems.lock"),
    (f"/tmp/{OLD}-openems-solver-job.lock", f"/tmp/{OLD}-openems-solver-job.lock"),
    (f"/tmp/{OLD}-freerouting.lock", f"/tmp/{OLD}-freerouting.lock"),
    (f'b"{OLD} mouser rate window"', f'b"{OLD} mouser rate window"'),
])
def test_what_the_script_renames_and_keeps(line, want):
    assert _script().rename_line(line) == want


def test_no_old_name_is_left_in_scope():
    s = _script()
    left = [rel for rel in s.tracked(REPO) if s.in_scope(rel) and s.rename_path(rel) != rel]
    assert left == []


def test_shared_state_is_found_under_its_old_name():
    """A checkout from before the rename holds the same lock and call count."""
    from silkrein.parts.footprints import mouser_rate

    from kicad_mcp.ci_solver_job import SOLVER_JOB_LOCK
    assert Path(SOLVER_JOB_LOCK).name == f"{OLD}-openems-solver-job.lock"
    # What the code before the rename returned for this key.
    assert mouser_rate._file_id("example-key") == "87eb2019a85de1f92d64d31938f1e2af"


@pytest.mark.parametrize(("rel", "name", "read"), [
    (".github/provision_krt.py", "KRT_CACHE", lambda m: str(m.cache_root())),
    ("kicad_mcp/scripts/router_bench_corpus.py", "PCBENCH_CACHE", lambda m: str(m.cache_root())),
    ("kicad_mcp/kicad_mcp/ci_solver_job.py", "SOLVER_JOB_LOCK", lambda m: m._lock_path()),
])
def test_scripts_that_never_load_the_core_read_the_old_variable(monkeypatch, rel, name, read):
    mod = _load(rel)
    monkeypatch.delenv(f"SILKREIN_{name}", raising=False)
    monkeypatch.setenv(f"{OLD.upper()}_{name}", os.path.join(os.sep, "old"))
    assert read(mod) == os.path.join(os.sep, "old")
    monkeypatch.setenv(f"SILKREIN_{name}", os.path.join(os.sep, "new"))
    assert read(mod) == os.path.join(os.sep, "new")


def test_an_operators_old_pass_cap_choice_is_kept(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(REPO / "evals"))      # it imports its siblings
    m = _load("evals/run_scenario.py")
    monkeypatch.delenv("SILKREIN_FR_PASS_CAPS", raising=False)
    monkeypatch.delenv(f"{OLD.upper()}_FR_PASS_CAPS", raising=False)
    assert list(m._private_pass_caps(tmp_path)) == ["SILKREIN_FR_PASS_CAPS"]
    monkeypatch.setenv(f"{OLD.upper()}_FR_PASS_CAPS", "off")
    assert m._private_pass_caps(tmp_path) == {}


def test_a_two_tree_run_switches_the_pass_cap_off_for_an_old_base():
    """The base tree may predate the rename, and it reads only the old name."""
    text = (REPO / "experiments/bga_fanout_2551/default_identity.py").read_text(encoding="utf-8")
    assert "SILKREIN_FR_PASS_CAPS" in text
    assert f"{OLD.upper()}_FR_PASS_CAPS" in text


def test_the_judged_stimulus_is_read_under_the_old_name(monkeypatch):
    monkeypatch.delenv("SILKREIN_PCB_STIMULUS_KIND", raising=False)
    monkeypatch.setenv(f"{OLD.upper()}_PCB_STIMULUS_KIND", "pcb_stack_v2a")
    m = _load("experiments/authoring_ab_1792/harness/pcb_stimulus.py")
    assert m.STIMULUS_KIND == "pcb_stack_v2a"


def test_the_eval_model_is_read_under_the_old_name(monkeypatch):
    m = _load("evals/paid/claude_models.py")
    monkeypatch.delenv(m.ENV, raising=False)
    monkeypatch.setenv(f"{OLD.upper()}_EVAL_MODEL", "sonnet")
    assert m.resolve_model() == m.MODELS["sonnet"]
    assert m.resolve_model(env="OTHER") == m.MODELS[m.DEFAULT_TIER]
    monkeypatch.setenv(m.ENV, "opus")
    assert m.resolve_model() == m.MODELS["opus"]


@pytest.mark.skipif(sys.platform == "win32", reason="the gate train is a bash script")
@pytest.mark.parametrize(("env", "want"), [
    ({}, "0"), ({f"{OLD.upper()}_NO_NICE": "1"}, "1"),
    ({f"{OLD.upper()}_NO_NICE": "1", "SILKREIN_NO_NICE": "0"}, "0")])
def test_the_gate_train_reads_the_old_no_nice(env, want):
    text = (REPO / "kicad_mcp/scripts/sch_gd_gate_train.sh").read_text(encoding="utf-8")
    line = next(ln for ln in text.splitlines() if ln.startswith("NO_NICE="))
    assert '[ "$NO_NICE" != 1 ]' in text
    out = subprocess.run(["bash", "-c", f'{line}\necho "$NO_NICE"'], capture_output=True, text=True,
                         check=True, env={"PATH": os.environ["PATH"], **env})
    assert out.stdout.strip() == want


def test_no_text_installs_the_other_projects_package():
    """``kicad-mcp`` on PyPI is not this project: install text names the checkout."""
    s = _script()
    bad = re.compile(r"(?:pip3? install|uvx|pipx install|uv (?:add|pip install|tool install))"
                     r"[^\n`]*?[\s'\"]kicad[-_]mcp\b(?<!-e kicad_mcp)")
    hits = [f"{rel}:{n}" for rel in s.tracked(REPO)
            if s.in_scope(rel) and rel.endswith((".py", ".md", ".toml", ".yml", ".sh"))
            and rel != "kicad_mcp/tests/test_silkrein_rename.py" and (REPO / rel).is_file()
            for n, ln in enumerate((REPO / rel).read_text(encoding="utf-8").splitlines(), 1)
            if bad.search(ln)]
    assert hits == []
