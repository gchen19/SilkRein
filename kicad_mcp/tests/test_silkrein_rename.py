"""The rename from SilkRoute to SilkRein: old settings and files still work."""
import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from silkrein.core import credentials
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
    ("gchen19/SilkRoute-public", "gchen19/SilkRein"),
    ("gchen19/" + "SilkRoute/issues", "gchen19/" + "SilkRoute/issues"),
    (f"refs/{OLD}-claims/7", f"refs/{OLD}-claims/7"),
    (f"/tmp/{OLD}-openems.lock", f"/tmp/{OLD}-openems.lock"),
    (f"/tmp/{OLD}-openems-solver-job.lock", f"/tmp/{OLD}-openems-solver-job.lock"),
    (f"/tmp/{OLD}-freerouting.lock", f"/tmp/{OLD}-freerouting.lock"),
    (f'b"{OLD} mouser rate window"', f'b"{OLD} mouser rate window"'),
    (f"github.com/gchen19/{OLD}-public/issues/1", "github.com/gchen19/SilkRein/issues/1"),
])
def test_what_the_script_renames_and_keeps(line, want):
    assert _script().rename_line(line) == want


def test_no_old_name_is_left_in_scope():
    s = _script()
    left = [rel for rel in s.tracked(REPO) if s.in_scope(rel) and s.rename_path(rel) != rel]
    assert left == []


@pytest.mark.parametrize(("have", "used"), [
    ([], "silkrein"), ([OLD], OLD), ([OLD, "silkrein"], "silkrein")])
def test_a_key_directory_from_before_the_rename_stays_in_use(monkeypatch, tmp_path, have, used):
    monkeypatch.delenv(credentials.DIR_ENV, raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    for name in have:
        (tmp_path / name / "credentials").mkdir(parents=True)
    assert credentials.credentials_dir() == tmp_path / used / "credentials"


class _Repo:
    """A small repository whose ``main`` was renamed while ``work`` was open."""

    def __init__(self, root: Path):
        self.root = root
        root.mkdir()
        self.git("init", "-q", "-b", "main")
        for key, value in (("user.name", "t"), ("user.email", "t@example.com"),
                           ("commit.gpgsign", "false"), ("core.autocrlf", "false")):
            self.git("config", key, value)
        self.write(f"packages/{OLD}-core/a.py", f"from {OLD} import x\n\n\nA = 1\n")
        self.commit("start")
        self.git("branch", "work")

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True,
                              text=True).stdout.strip()

    def write(self, rel, text):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")

    def read(self, rel):
        return (self.root / rel).read_text(encoding="utf-8")

    def commit(self, message):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)

    def script(self, *args):
        return subprocess.run([sys.executable, str(REPO / "scripts" / "rename_to_silkrein.py"),
                               *args], cwd=self.root, capture_output=True, text=True, check=False)

    def land_the_rename(self):
        """main moves on, then takes the rename and a hand-written line as one merge."""
        self.write("later.py", f"import {OLD}\n")
        self.commit("main moves on")
        self.git("switch", "-q", "-c", "rename")
        assert self.script().returncode == 0
        self.write("scripts/rename_to_silkrein.py", "# the script\n")
        self.write("packages/silkrein-core/a.py", "from silkrein import x\n\n\nA = 1\nHAND = 1\n")
        self.commit("rename")
        self.git("switch", "-q", "main")
        self.git("merge", "-q", "--no-ff", "-m", "land", "rename")


def test_carry_brings_an_old_branch_across_without_a_rename_conflict(tmp_path):
    repo = _Repo(tmp_path / "r")
    repo.land_the_rename()
    repo.git("switch", "-q", "work")
    # The import line is one the rename changes too: a plain merge conflicts on it.
    repo.write(f"packages/{OLD}-core/a.py", f"from {OLD} import x, y\n\n\nA = 1\n")
    repo.write(f"packages/{OLD}-core/new.py", f"import {OLD}\n")
    repo.commit("work")
    done = repo.script("--carry", "main")
    assert done.returncode == 0, done.stdout + done.stderr
    assert repo.read("packages/silkrein-core/a.py") == (
        "from silkrein import x, y\n\n\nA = 1\nHAND = 1\n")
    assert repo.read("packages/silkrein-core/new.py") == "import silkrein\n"
    assert repo.script("--check").returncode == 0
    assert repo.git("diff", "--name-only", "main...HEAD").split() == [
        "packages/silkrein-core/a.py", "packages/silkrein-core/new.py"]
    assert repo.git("status", "--porcelain") == ""
    assert len(repo.git("worktree", "list").splitlines()) == 1
    assert "already has the rename" in repo.script("--carry", "main").stdout


def test_carry_leaves_a_real_conflict_as_a_merge_to_finish(tmp_path):
    repo = _Repo(tmp_path / "r")
    repo.land_the_rename()
    repo.git("switch", "-q", "work")
    repo.write(f"packages/{OLD}-core/a.py", f"from {OLD} import x\n\n\nA = 1\nMINE = 1\n")
    repo.commit("work")
    done = repo.script("--carry", "main")
    assert done.returncode == 1
    assert "  packages/silkrein-core/a.py" in done.stdout
    assert "<<<<<<<" in repo.read("packages/silkrein-core/a.py")
    repo.write("packages/silkrein-core/a.py", "resolved\n")
    repo.commit("carried")
    assert repo.git("merge-base", "HEAD", "main") == repo.git("rev-parse", "main")


def test_carry_refuses_before_the_rename_has_landed(tmp_path):
    repo = _Repo(tmp_path / "r")
    done = repo.script("--carry", "main")
    assert done.returncode == 1
    assert "not on main yet" in done.stderr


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
    line = next(ln for ln in text.splitlines() if ln.startswith("_NO_NICE="))
    assert '[ "$_NO_NICE" != 1 ]' in text
    out = subprocess.run(["bash", "-c", f'{line}\necho "$_NO_NICE"'], capture_output=True,
                         text=True, check=True, env={"PATH": os.environ["PATH"], **env})
    assert out.stdout.strip() == want


def _old_twins(entry):
    """Each key the rename changed in a report entry, by its suffix: ``(new, old)``."""
    return {k.removeprefix("silkrein_"): (v, entry.get(k.replace("silkrein", OLD, 1)))
            for k, v in entry.items() if k.startswith("silkrein_")}


def test_a_short_carries_its_note_and_nets_under_both_names():
    from silkrein.core import drc_graphic_shorts as gs
    from silkrein.core import drc_nonet_chains as nc
    link = gs._Item("track", "Track", "", "l")
    a, b = (gs._Item("pad", f"Pad 1 [{net}] of U1", net, net) for net in "AB")
    v = nc._violation([link], [0], ("A", "B"), {"A": (0, a, "F.Cu", (1.0, 2.0)),
                                                "B": (0, b, "F.Cu", (3.0, 2.0))})
    twins = _old_twins(json.loads(json.dumps(v)))      # as the report file holds it
    assert set(twins) == {"note", "short"}
    assert all(new == old for new, old in twins.values())
    # ``chain`` is added to the short after it is built, and must reach the old name too
    assert twins["short"][1]["chain"]["links"] == 1


def test_a_hidden_npth_violation_carries_its_note_under_both_names(monkeypatch, tmp_path):
    from types import SimpleNamespace

    from silkrein.core import drc, npth_layers
    hidden = {"type": "hole_clearance", "items": [{"uuid": "p"}]}
    monkeypatch.setattr(npth_layers, "legacy_npth_pads", lambda _pcb: ["p"])
    monkeypatch.setattr(npth_layers, "normalized_copy", lambda pcb, _tmp: pcb)
    monkeypatch.setattr(npth_layers, "hidden_violations", lambda *_a: [hidden])
    cli = SimpleNamespace(_drc_raw=lambda *_a, **_k: SimpleNamespace(report={}, stderr=""))
    saved = tmp_path / "drc.json"
    res = SimpleNamespace(report={"violations": []}, artifacts=[saved])
    with pytest.warns(UserWarning, match="legacy token"):
        drc._legacy_npth_check(tmp_path / "b.kicad_pcb", res, cli, severity="error",
                               refill_zones=False)
    (note, old), = _old_twins(json.loads(saved.read_text())["violations"][0]).values()
    assert note and note == old


def test_a_collapsed_repeat_is_counted_under_both_names():
    from silkrein.core.drc_duplicates import collapse_duplicates
    report = {"violations": [{"type": "x", "items": []} for _ in range(3)]}
    assert collapse_duplicates(report)["collapsed"] == 2
    assert _old_twins(report["violations"][0]) == {"duplicates": (2, 2)}


@pytest.mark.parametrize("name", [OLD, "silkrein"])
def test_a_short_we_added_is_not_taken_for_kicads(name):
    """A report saved before the rename holds the old key alone."""
    from silkrein.core import drc_graphic_shorts as gs
    v = {"type": "shorting_items", "items": [{"uuid": "a"}, {"uuid": "b"}]}
    assert gs._kicad_pairs({"violations": [v]}) == {frozenset("ab")}
    assert gs._kicad_pairs({"violations": [{**v, f"{name}_note": "ours"}]}) == set()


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
