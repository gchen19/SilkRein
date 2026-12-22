"""The rename from SilkRoute to SilkRein: old settings and files still work."""
import importlib.util
import json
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


def _script():
    spec = importlib.util.spec_from_file_location(
        "rename_to_silkrein", REPO / "scripts" / "rename_to_silkrein.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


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
    (f"github.com/gchen19/{OLD}-public/issues/1", f"github.com/gchen19/{OLD}-public/issues/1"),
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
