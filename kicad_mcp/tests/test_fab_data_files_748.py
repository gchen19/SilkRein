"""#748 — manufacturer capabilities are data files: a page and a date per figure,
published and design values apart, and a manufacturer added by a file alone."""
from __future__ import annotations

import dataclasses
import importlib.util
import json
from datetime import date, timedelta
from pathlib import Path

import pytest
import tomllib
from silkrein.core.authoring import board_spec_fabs as fabs
from silkrein.core.authoring import fab_capabilities, fab_user_profiles
from silkrein.core.authoring.board_spec import (
    BoardSpec,
    DesignRules,
    MountingHole,
    board_design_rules,
    get_fab_profile,
    resolve_design_rules,
    validate_against_fab,
)
from silkrein.core.authoring.fab_capabilities import data_age, fab_floor, published
from silkrein.core.authoring.fab_data_fields import CHECKED, DERIVED, FIELDS, PACKAGES
from silkrein.core.authoring.fab_profile_data import (
    DATA_DIR,
    FabDataError,
    load_fab_file,
    parse_fab_data,
)
from silkrein.core.authoring.fab_profile_name import resolve_fab_profile_name
from silkrein.core.authoring.fab_stackup_catalog import CATALOG_PATH, get_stackup

import kicad_mcp  # noqa: F401 — puts the silkrein packages on the path
from kicad_mcp.tools import authoring

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_fab_pages.py"
_spec = importlib.util.spec_from_file_location("check_fab_pages", _SCRIPT)
check_fab_pages = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_fab_pages)

TEMPLATE = DATA_DIR / "template.toml"
JLC = [k for k in fabs.FAB_PROFILES if k.startswith("jlcpcb_")]


def _doc(**top) -> dict:
    return {**tomllib.loads(TEMPLATE.read_text(encoding="utf-8")), **top}


def _rules(result: dict, kind: str) -> list[str]:
    return [v["rule"] for v in result[kind]]


@pytest.fixture
def user_dir(tmp_path):
    """A directory for user files; whatever a test registered is taken out again."""
    folder = tmp_path / "fabs"
    folder.mkdir()
    before = list(fabs.FAB_PROFILES)
    yield folder
    fab_user_profiles.register_user_profiles()
    assert list(fabs.FAB_PROFILES) == before


# --- the built-in files ---------------------------------------------------------

def test_every_figure_name_belongs_to_the_model():
    attributes = {f.name for f in dataclasses.fields(fabs.FabProfile)}
    assert {n for n, s in FIELDS.items() if s.attribute} | set(DERIVED) <= attributes
    assert not {n for n, s in FIELDS.items() if not s.attribute} & attributes
    assert set(FIELDS) >= CHECKED
    assert fabs._PASSIVE_SIZE_ORDER == PACKAGES


def test_every_jlcpcb_figure_has_its_page_date_and_wording():
    for key in [*JLC, "flex_2layer"]:
        for name, cap in get_fab_profile(key).capabilities.entries.items():
            if cap.published is None:
                continue
            if name == "test_methods":          # not on the pages, and says so
                assert cap.source_url is None
                assert "Not re-read" in cap.basis
                continue
            assert cap.source_url.startswith("https://jlcpcb.com/"), (key, name)
            assert cap.read is not None and cap.quote, (key, name)


def test_the_two_disagreements_are_one_figure_with_two_sides():
    entries = get_fab_profile("jlcpcb_2layer").capabilities.entries
    ring, drill = entries["min_annular_ring_mm"], entries["min_via_drill_mm"]
    assert (ring.published, ring.design_default) == (0.05, 0.13)
    assert (drill.published, drill.design_default) == (0.20, 0.30)
    rules = board_design_rules(BoardSpec(layers=2, fab_profile="jlcpcb_2layer"))
    assert rules["min_via_annular_width"] == ring.design_default
    assert rules["min_through_hole_diameter"] == drill.design_default


def test_the_figures_a_build_may_undercut_are_the_known_ones():
    """A new entry here is a decision, not a side effect of re-reading a page."""
    got = {k: {f["name"] for f in fab_capabilities.looser_than_published(p)}
           for k, p in fabs.FAB_PROFILES.items()}
    std = {"min_panel_tab_mm", "min_silk_text_height_mm"}
    assert {k: v for k, v in got.items() if v} == {
        "jlcpcb_2layer": std, "jlcpcb_multilayer": std,
        "jlcpcb_4layer": std | {"min_microvia_diameter_mm"},
        "jlcpcb_6layer": std | {"min_microvia_diameter_mm"},
        "jlcpcb_hdi_6layer": {"min_board_thickness_mm", "min_hole_to_hole_mm",
                              "min_microvia_diameter_mm", "min_panel_tab_mm"},
        "flex_2layer": {"min_silk_text_height_mm"}}


# --- which side a check reads ----------------------------------------------------

def _board(key="jlcpcb_2layer", layers=2, **kw):
    return BoardSpec(layers=layers, fab_profile=key, **kw)


def test_a_track_the_fab_makes_is_a_warning_until_the_rule_follows():
    fine = _board(design_rules=DesignRules(default_track_width_mm=0.11))
    got = validate_against_fab(fine)
    assert got["ok"] and "trace under DRC rule" in _rules(got, "warnings")
    both = _board(design_rules=DesignRules(default_track_width_mm=0.11,
                                           min_track_width_mm=0.11))
    got = validate_against_fab(both)
    assert got["ok"] and "trace under DRC rule" not in _rules(got, "warnings")
    under = validate_against_fab(_board(design_rules=DesignRules(default_track_width_mm=0.09)))
    assert _rules(under, "violations") == ["trace"]
    assert under["violations"][0]["minimum"] == 0.10


def test_a_rule_may_go_down_to_the_published_figure_and_the_net_classes_follow():
    from silkrein.layout.authoring.net_settings import _netclass_floors
    board = _board("jlcpcb_4layer", 4, design_rules=DesignRules(
        min_track_width_mm=0.09, min_clearance_mm=0.09, min_annular_ring_mm=0.05,
        min_hole_mm=0.2))
    assert validate_against_fab(board)["ok"]
    floors = _netclass_floors(board, resolve_design_rules(board))
    assert (floors.track_width, floors.clearance, floors.annular_ring, floors.via_drill) == (
        0.09, 0.09, 0.05, 0.2)
    plain = _board("jlcpcb_4layer", 4)
    floors = _netclass_floors(plain, resolve_design_rules(plain))
    assert (floors.track_width, floors.annular_ring, floors.via_drill) == (0.127, 0.13, 0.30)


def test_hasl_ends_at_four_layers():
    finish = {"surface_finish": "HAL lead-free"}
    assert validate_against_fab(_board("jlcpcb_4layer", 4, **finish))["ok"]
    assert _rules(validate_against_fab(_board("jlcpcb_6layer", 6, **finish)),
                  "violations") == ["surface finish"]


def test_a_bare_mounting_hole_has_its_own_minimum():
    def holes(key, plated):
        hole = MountingHole(at_mm=(5, 5), diameter_mm=0.4, plated=plated)
        return _rules(validate_against_fab(_board(key, mounting_holes=[hole])), "violations")
    assert holes("jlcpcb_2layer", plated=False) == ["mounting hole"]
    assert holes("jlcpcb_2layer", plated=True) == []
    assert holes("generic_2layer", plated=False) == []


def test_panel_limits_read_the_published_side_where_it_applies():
    from silkrein.fab.authoring.panelize import parse_panel_spec
    raw = {"rows": 2, "cols": 2, "tab_width_mm": 4.0}
    with pytest.raises(ValueError, match="5 mm minimum break tab"):
        parse_panel_spec(raw, fab_profile="jlcpcb_2layer")
    parse_panel_spec({**raw, "break_method": "tab_route"}, fab_profile="jlcpcb_2layer")
    parse_panel_spec(raw, fab_profile="generic_2layer")


# --- a manufacturer that is only a file ------------------------------------------

def test_the_template_is_valid_and_not_a_profile():
    got = load_fab_file(TEMPLATE)
    assert set(got.profiles) == {"exampleboards_2layer", "exampleboards_4layer"}
    assert not set(got.profiles) & set(fabs.FAB_PROFILES)


SPEC = {
    "parts": [{"ref": "J1", "footprint": "PinHeader_1x02", "value": "IN", "pcb_at_mm": [10, 10]},
              {"ref": "R1", "footprint": "0603", "value": "10k", "pcb_at_mm": [20, 10]}],
    "nets": [{"name": "VIN", "nodes": [["J1", "1"], ["R1", "1"]]},
             {"name": "GND", "nodes": [["J1", "2"], ["R1", "2"]]}],
    "board": {"layers": 2, "fab_profile": "exampleboards", "size_mm": [40, 30]},
}


def test_a_manufacturer_file_alone_builds_a_board_and_is_checked(user_dir, tmp_path):
    from silkrein.server.tools.fab import list_fab_profiles
    from silkrein.server.tools.fab import validate_against_fab as tool
    (user_dir / "exampleboards.toml").write_bytes(TEMPLATE.read_bytes())
    assert fab_user_profiles.register_user_profiles(user_dir) == [
        "exampleboards_2layer", "exampleboards_4layer"]

    listed = {p["key"]: p for p in list_fab_profiles()["profiles"]}
    assert listed["exampleboards_2layer"]["published"]["min_track_width_mm"] == 0.10
    assert resolve_fab_profile_name("exampleboards", 4).key == "exampleboards_4layer"

    out = tmp_path / "out"
    built = authoring.build_project(SPEC, str(out), project_name="t", schematic=False)
    assert built["ok"], built
    rules = json.loads((out / "t.kicad_pro").read_text())["board"]["design_settings"]["rules"]
    assert rules["min_track_width"] == 0.15 and rules["min_through_hole_diameter"] == 0.30

    got = tool(routed_pcb=str(out / "t.kicad_pcb"), fab_profile="exampleboards")
    assert got["ok"] and got["profile"] == "exampleboards_2layer"
    assert got["fab_data"]["data_file"] == "exampleboards.toml"
    bad = tool(spec={**SPEC, "board": {**SPEC["board"], "design_rules": {
        "default_track_width_mm": 0.08}}})
    assert [(v["rule"], v["minimum"]) for v in bad["violations"]] == [("trace", 0.10)]


def test_the_environment_variable_names_the_directory(user_dir, monkeypatch):
    (user_dir / "exampleboards.toml").write_bytes(TEMPLATE.read_bytes())
    monkeypatch.setenv(fab_user_profiles.USER_DIR_ENV, str(user_dir))
    assert fab_user_profiles.register_user_profiles()
    monkeypatch.delenv(fab_user_profiles.USER_DIR_ENV)
    assert fab_user_profiles.register_user_profiles() == []


def test_a_bad_file_is_refused_by_name_and_the_good_one_still_loads(user_dir):
    from silkrein.server.tools.fab import list_fab_profiles
    good = TEMPLATE.read_text(encoding="utf-8")
    (user_dir / "exampleboards.toml").write_text(good, encoding="utf-8")
    other = good.replace("exampleboards", "otherfab")
    (user_dir / "otherfab.toml").write_text(
        other.replace("published = 0.09", 'published = "thin"'), encoding="utf-8")
    (user_dir / "broken.toml").write_text("format_version = \n", encoding="utf-8")
    (user_dir / "same.toml").write_text(good, encoding="utf-8")
    fab_user_profiles.register_user_profiles(user_dir)
    assert "exampleboards_2layer" in fabs.FAB_PROFILES
    assert not [k for k in fabs.FAB_PROFILES if k.startswith("otherfab")]    # none of it
    refused = {e["file"]: e["reason"] for e in list_fab_profiles()["refused_files"]}
    assert set(refused) == {"otherfab.toml", "broken.toml", "same.toml"}
    assert "otherfab_4layer.capabilities.min_track_width_mm.published" in refused["otherfab.toml"]
    assert "already taken" in refused["same.toml"]
    with pytest.raises(ValueError, match=r"otherfab\.toml"):
        get_fab_profile("otherfab_2layer")


def test_a_missing_directory_is_reported(user_dir):
    fab_user_profiles.register_user_profiles(user_dir / "nowhere")
    assert "not a directory" in fab_user_profiles.LOAD_ERRORS[0]["reason"]


def test_a_user_file_cannot_take_a_built_in_name(user_dir):
    text = TEMPLATE.read_text(encoding="utf-8").replace("exampleboards", "jlcpcb")
    (user_dir / "mine.toml").write_text(text, encoding="utf-8")
    before = fabs.FAB_PROFILES["jlcpcb_2layer"]
    assert fab_user_profiles.register_user_profiles(user_dir) == []
    assert fabs.FAB_PROFILES["jlcpcb_2layer"] is before


def test_a_user_file_can_bring_its_own_published_stackups(user_dir):
    catalog = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    row = next(e for e in catalog["stackups"] if e["name"] == "OSHPark-4L-FR408HR")
    catalog["stackups"] = [{**row, "name": "EXAMPLE-4L"}]
    (user_dir / "exampleboards_stackups.json").write_text(json.dumps(catalog))
    text = TEMPLATE.read_text(encoding="utf-8").replace("# stackups_file", "stackups_file")
    (user_dir / "exampleboards.toml").write_text(
        text + '\n[profiles.exampleboards_4layer.offered_stackups]\n4 = ["EXAMPLE-4L"]\n',
        encoding="utf-8")
    fab_user_profiles.register_user_profiles(user_dir)
    assert fab_user_profiles.LOAD_ERRORS == []
    got = validate_against_fab(_board("exampleboards_4layer", 4))
    assert got["stackup_check"]["spec"]["entry"] == "EXAMPLE-4L"
    fab_user_profiles.register_user_profiles()
    with pytest.raises(KeyError):
        get_stackup("EXAMPLE-4L")


@pytest.mark.parametrize(("where", "change", "says"), [
    (("capabilities", "standard", "min_track_width_mm"), {"unit": "mil"}, r"width_mm\.unit"),
    (("capabilities", "standard", "min_track_width_mm"), {"published": 0}, "must be > 0"),
    (("capabilities", "standard", "min_track_width_mm"), {"source": "gone"}, r"sources\.gone"),
    (("capabilities", "standard", "min_track_width_mm"), {"design_default": 0.05}, "finer work"),
    (("capabilities", "standard", "min_track_width_mm"), {"publised": 0.1}, "unknown key"),
    (("capabilities", "standard", "default_via_drill_mm"), {"design_default": 0.5}, "default via"),
    (("capabilities", "standard"), {"min_trace": {}}, "unknown figure"),
    (("sources", "capabilities"), {"read": "2026-12-24"}, r"capabilities\.read"),
    (("sources", "capabilities"), {"url": "http://example.com"}, "https"),
    (("manufacturer",), {"key": "other"}, "must start with 'other_'"),
    (("profiles", "exampleboards_2layer"), {"supported_layers": [3]}, "supported_layers"),
    (("profiles", "exampleboards_2layer"), {"uses": []}, "missing figure"),
    ((), {"format_version": 2}, "format_version"),
])
def test_the_error_names_the_file_and_the_field(where, change, says):
    doc = _doc()
    at = doc
    for key in where:
        at = at[key]
    at.update(change)
    with pytest.raises(FabDataError, match=says) as err:
        parse_fab_data(doc, file="mine.toml")
    assert "mine.toml" in str(err.value)


def test_a_published_figure_needs_a_page_or_a_reason():
    doc = _doc()
    del doc["capabilities"]["standard"]["min_clearance_mm"]["source"]
    with pytest.raises(FabDataError, match="needs 'source'"):
        parse_fab_data(doc, file="mine.toml")


# --- age ---------------------------------------------------------------------------

def test_old_figures_warn_and_new_ones_do_not(monkeypatch):
    p = get_fab_profile("jlcpcb_2layer")
    read = date.fromisoformat(data_age(p)["read_oldest"])
    limit = fab_capabilities.MAX_AGE_DAYS
    for days, stale in ((limit, False), (limit + 1, True)):
        monkeypatch.setattr(fab_capabilities, "today", lambda d=days: read + timedelta(days=d))
        got = validate_against_fab(_board())
        assert (got["fab_data"]["age_days"], got["fab_data"]["stale"]) == (days, stale)
        assert ("fab data age" in _rules(got, "warnings")) is stale
        assert got["ok"]


def test_an_unrecorded_date_warns_and_a_profile_without_figures_does_not():
    age = data_age(get_fab_profile("pcbway_hdi_multilayer"))
    assert age["age_days"] is None and "no recorded reading date" in age["warning"]
    assert data_age(get_fab_profile("generic_2layer"))["warning"] is None


def test_the_listing_is_the_same_every_day(monkeypatch):
    """Design records hash it, so an age in it would read as a changed profile."""
    before = fabs.list_fab_profiles("jlcpcb_2layer")
    monkeypatch.setattr(fab_capabilities, "today", lambda: date(2030, 1, 1))
    assert fabs.list_fab_profiles("jlcpcb_2layer") == before


def test_a_profile_made_in_code_falls_back_to_its_attributes():
    bare = dataclasses.replace(get_fab_profile("jlcpcb_2layer"), capabilities=None)
    assert published(bare, "min_track_width_mm") is None
    assert fab_floor(bare, "min_track_width_mm") == 0.127
    assert data_age(bare) is None


# --- the page comparison -------------------------------------------------------------

def test_the_page_check_names_a_quote_that_is_gone_and_edits_nothing(tmp_path, capsys):
    folder, pages = tmp_path / "fabs", tmp_path / "pages"
    folder.mkdir()
    pages.mkdir()
    fab: Path = folder / "exampleboards.toml"
    fab.write_bytes(TEMPLATE.read_bytes())
    page = pages / "capabilities.html"
    args = ["--dir", str(folder), "--pages", str(pages)]
    assert check_fab_pages.main(args) == 2                      # no page: not a pass
    page.write_text("<table><tr><td>Minimum trace  width<td>0.10 mm (1 oz)</table>")
    assert check_fab_pages.main(args) == 0
    page.write_text("<script>Minimum trace width 0.10 mm (1 oz)</script>"
                    "<p>Minimum trace width 0.12 mm (1 oz)</p>")
    capsys.readouterr()
    assert check_fab_pages.main(args) == 1
    assert "GONE: standard.min_track_width_mm = 0.1" in capsys.readouterr().out
    assert fab.read_bytes() == TEMPLATE.read_bytes()


def test_reading_a_page_again_does_not_change_the_recorded_profile(monkeypatch):
    from silkrein.analysis.design_records import fab_profile_sha256
    before = fab_profile_sha256("jlcpcb_2layer")
    p = get_fab_profile("jlcpcb_2layer")
    again = {n: dataclasses.replace(c, read=date(2030, 1, 1))
             for n, c in p.capabilities.entries.items()}
    monkeypatch.setitem(fabs.FAB_PROFILES, p.key, dataclasses.replace(
        p, capabilities=dataclasses.replace(p.capabilities, entries=again)))
    assert fab_profile_sha256("jlcpcb_2layer") == before


def test_a_stackup_read_too_long_ago_is_an_order_warning(monkeypatch):
    from silkrein.fab.fab_stackup import order_warnings
    monkeypatch.setattr(fab_capabilities, "today", lambda: date(2030, 1, 1))
    entry = get_stackup("JLC-2L-1.6")
    rec = {"determined": True, "select_at_order": False, "name": entry.name,
           "fab_name": "JLCPCB", "catalog_age": fab_capabilities.reading_age(entry.retrieved)}
    [msg] = order_warnings(rec)
    assert entry.retrieved in msg
