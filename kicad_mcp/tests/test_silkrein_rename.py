"""The rename from SilkRoute to SilkRein: old settings and files still work."""
import importlib.util
import json
from pathlib import Path

import pytest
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
])
def test_what_the_script_renames_and_keeps(line, want):
    assert _script().rename_line(line) == want


def test_no_old_name_is_left_in_scope():
    s = _script()
    left = [rel for rel in s.tracked(REPO) if s.in_scope(rel) and s.rename_path(rel) != rel]
    assert left == []
