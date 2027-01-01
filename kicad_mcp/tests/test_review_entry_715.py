"""#715 — ``design_review`` as the one call a review starts with.

It takes the project folder, runs what the files allow (three checks more than the
#468 table), and says on every row that did not run in full which call and input
would unlock it. The unlocks are not prose: their arguments are bound to the real
tools here, and the ones a figure completes are completed and run.
"""
from __future__ import annotations

import inspect
import shutil
from pathlib import Path

import pytest
from silkrein.analysis import design_records as records
from silkrein.server import design_review as dr
from silkrein.server import review_entry as entry
from silkrein.server.tools import (
    analysis,
    authoring,
    core,
    fab,
    firmware,
    placement,
    signal_integrity,
    spice,
)

from kicad_mcp import tool_profiles as tp

from .util.review_size import table_size

REPO = Path(__file__).resolve().parents[2]
SOLAR = REPO / "solar_charger"
LADDER = Path(__file__).parent / "fixtures/autoroute_2105/decap_ladder.kicad_pcb"
needs_kicad = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")
MODULES = (core, analysis, signal_integrity, placement, firmware, fab, spice, authoring)
#: the parameter that takes the project or the board: ``args`` leaves it out
PATHS = {"project_path", "pcb_path", "pcb"}


def _tool(name: str):
    return next(getattr(m, name) for m in MODULES if hasattr(m, name))


def _unlocks(table: dict) -> dict[str, dict]:
    return {n: row["unlock"] for n, row in table["checks"].items() if "unlock" in row}


@pytest.fixture(scope="module")
def solar(tmp_path_factory):
    """The table for a copy of solar_charger, asked for by its FOLDER and nothing else."""
    if shutil.which("kicad-cli") is None:
        pytest.skip("needs kicad-cli")
    home = tmp_path_factory.mktemp("solar")
    for f in SOLAR.glob("*.kicad_*"):
        shutil.copy(f, home)
    return home, core.design_review(str(home))


# --- the project -------------------------------------------------------------------

def test_a_folder_is_its_one_project_and_an_ambiguous_one_is_refused(tmp_path):
    board = tmp_path / "a.kicad_pcb"
    with pytest.raises(ValueError, match=r"no \.kicad_pro"):
        entry.project_file(str(tmp_path))
    board.write_text("")
    assert entry.project_file(str(tmp_path)) == str(board)
    (tmp_path / "a.kicad_pro").write_text("{}")
    assert entry.project_file(str(tmp_path)) == str(tmp_path / "a.kicad_pro")
    assert entry.project_file(str(board)) == str(board)        # a file is itself
    (tmp_path / "b.kicad_pro").write_text("{}")
    with pytest.raises(ValueError, match=r"a\.kicad_pro, b\.kicad_pro"):
        entry.project_file(str(tmp_path))


def test_recorded_inputs_are_used_only_while_they_exist(tmp_path):
    pro = tmp_path / "p.kicad_pro"
    pro.write_text("{}")
    assert entry.recorded_inputs(str(pro)) == {}
    project = records.project_of(pro)
    manifest = tmp_path / "fab" / "manifest.json"
    manifest.parent.mkdir()
    manifest.write_text("{}")
    key = "jlcpcb_4layer"
    records.put_entry(project, records.entry(
        project, "fab_profile", path=None, written_by="t", value=key,
        sha256=records.fab_profile_sha256(key)))
    records.put_entry(project, records.entry(
        project, "fab_package", path=manifest, written_by="t"))
    assert entry.recorded_inputs(str(pro)) == {"fab_profile": key,
                                               "fab_dir": str(manifest.parent)}
    manifest.unlink()
    assert entry.recorded_inputs(str(pro)) == {"fab_profile": key}


@needs_kicad
def test_a_recorded_fab_profile_runs_its_row_and_an_explicit_one_wins(tmp_path):
    pcb = tmp_path / "p.kicad_pcb"
    shutil.copy(LADDER, pcb)
    (tmp_path / "p.kicad_pro").write_text("{}")
    project = records.project_of(tmp_path / "p.kicad_pro")
    key = "jlcpcb_2layer"
    records.put_entry(project, records.entry(
        project, "fab_profile", path=None, written_by="t", value=key,
        sha256=records.fab_profile_sha256(key)))
    got = core.design_review(str(tmp_path))
    assert got["from_records"] == {"fab_profile": key}
    assert got["checks"]["fab_profile"]["profile"] == key
    # the folder's review is recorded under the project, not under the folder's name
    assert records.read_index(project)[0]["design_review"]["outcome"]["verdict"] \
        == got["verdict"]
    got = core.design_review(str(tmp_path), fab_profile="oshpark_2layer")
    assert "from_records" not in got
    assert got["checks"]["fab_profile"]["profile"] == "oshpark_2layer"


# --- the rows it adds ----------------------------------------------------------------

def test_the_added_rows_are_in_the_one_table():
    assert set(entry.ROWS) <= set(dr.CHECKS)


@needs_kicad
def test_a_part_off_the_board_is_a_placement_finding(tmp_path):
    text = LADDER.read_text()
    row = entry._placement(dr.Review(sch=None, pcb=LADDER))
    assert row["status"] == "pass", row
    at = text.index("(at ", text.index("(footprint "))
    end = text.index(")", at)
    moved = tmp_path / "moved.kicad_pcb"
    moved.write_text(text[:at] + "(at 500 500" + text[end:])
    row = entry._placement(dr.Review(sch=None, pcb=moved))
    assert row["status"] == "findings"
    assert "outside_outline" in {w["type"] for w in row["worst"]}


def test_a_supply_pin_without_a_capacitor_is_found_and_a_switch_node_is_not(monkeypatch):
    from silkrein.layout.authoring.pcb import board_craft
    pin = {"ref": "U1", "finding": "no_capacitor_to_ground_on_this_net"}
    rows = [{**pin, "pad": "1", "net": "/SW_A", "pin_name": "SW"},
            {**pin, "pad": "2", "net": "/SW_A", "pin_name": "PGND2"},
            {**pin, "pad": "3", "net": "+3V3", "pin_name": "VDD"},
            {"ref": "U1", "pad": "4", "net": "+5V", "pin_name": "VIN", "cap": "C1"}]
    monkeypatch.setattr(board_craft, "report_board_craft",
                        lambda *_a, **_k: {"ok": True, "decoupling": {"rows": rows}})
    review = dr.Review(sch=None, pcb=LADDER)
    row = entry._decoupling(review)
    assert (row["status"], row["findings"], row["power_pins"]) == ("findings", 1, 2)
    assert row["worst"][0]["net"] == "+3V3"
    del rows[2:]
    assert entry._decoupling(review)["status"] == "not_assessed"


@pytest.mark.parametrize(("verdict", "checked", "status"), [
    ("violations", 1, "findings"), ("incomplete", 1, "partly_assessed"),
    ("clean", 1, "pass"), ("incomplete", 0, "not_assessed")])
def test_pinmux_verdicts_and_never_the_paid_pass(monkeypatch, verdict, checked, status):
    from silkrein.firmware.firmware import pinmux
    asked = {}

    def fake(_path, **kwargs):
        asked.update(kwargs)
        bad = [{"ref": "U1", "pin": "3", "net": "SDA", "kind": "function_unavailable"}]
        return {"verdict": verdict, "violations": bad if verdict == "violations" else [],
                "unchecked": [] if checked else [{"ref": "U1"}],
                "summary": {"mcus_checked": checked, "mcus_unchecked": 1 - checked,
                            "undetermined": 2, "pins_checked": 3, "not_named": 1}}
    monkeypatch.setattr(pinmux, "check_pinmux", fake)
    row = entry._pinmux(dr.Review(sch=Path("x.kicad_sch"), pcb=None))
    assert row["status"] == status
    assert asked["allow_datasheet_extraction"] is False
    if status in ("partly_assessed", "not_assessed"):
        assert row["reason"]


# --- what unlocks the rest --------------------------------------------------------------

def _table(sch=None, pcb=None, **given) -> dict:
    review = dr.Review(sch=sch, pcb=pcb, **given)
    return entry.with_unlocks(dr.run(review), review)


def test_every_row_that_did_not_run_says_what_unlocks_it():
    got = _table()
    assert set(_unlocks(got)) == set(got["checks"])
    assert "other_checks" not in got
    for name, unlock in _unlocks(got).items():
        assert any(unlock.get(k) for k in ("file", "call", "call_not_served", "input")), name


def test_a_row_this_module_does_not_know_still_says_what_it_waits_for(monkeypatch):
    monkeypatch.setitem(dr.CHECKS, "new_check", ("verify", lambda _r: dr._na("needs a moon")))
    assert _unlocks(_table())["new_check"] == {"input": "needs a moon"}


def test_a_hint_that_fails_does_not_cost_the_table(monkeypatch):
    def boom(_facts):
        raise RuntimeError("kaput")
    monkeypatch.setitem(entry.UNLOCK, "spice", boom)
    unlock = _unlocks(_table())["spice"]
    assert unlock["input"]
    assert "kaput" in unlock["error"]


def test_a_refused_review_is_passed_through():
    refused = {"ok": False, "reason": "no"}
    assert entry.with_unlocks(dict(refused), dr.Review(sch=None, pcb=None)) == refused


def test_statuses_and_verdict_are_design_reviews_own():
    review = dr.Review(sch=None, pcb=None)
    bare = dr.run(review)
    full = entry.with_unlocks(dr.run(review), review)
    assert full["verdict"] == bare["verdict"]
    assert {n: r["status"] for n, r in full["checks"].items()} \
        == {n: r["status"] for n, r in bare["checks"].items()}


def test_from_the_folder_alone_most_checks_run(solar):
    home, got = solar
    ran = {n for n, r in got["checks"].items()
           if r["status"] in ("pass", "findings", "partly_assessed")}
    assert ran >= {"erc", "drc", "bring_up", "legibility", "test_access", "orientation_marks",
                   "reference_plane_crossings", "placement", "decoupling", "pinmux"}
    # a table, not a report: 11,738 without the report paths
    assert table_size(got, home) < 12_300


def test_the_table_size_does_not_depend_on_where_the_reports_are():
    def table(folder: str) -> dict:
        return {"checks": {"erc": {"findings": 1, "full_report": f"{folder}/p.erc.json"},
                           "drc": {"findings": 0}}}
    short, long = table("/tmp/a"), table("/private/var/folders/a/much/longer/one")
    assert table_size(short, Path("/p")) == table_size(long, Path("/p"))
    long["checks"]["drc"]["reason"] = "see /private/var/folders/a/much/longer/one/p.drc.json"
    with pytest.raises(AssertionError, match="is in the table"):
        table_size(long, Path("/p"))
    short["checks"]["drc"]["reason"] = "/project/p.kicad_pcb"
    with pytest.raises(AssertionError, match="is in the table"):
        table_size(short, Path("/project"))


def test_unlocks_bind_to_the_real_tools(solar):
    """Every named tool exists, takes the arguments given, and lacks at most its path."""
    _home, got = solar
    calls = [u for u in (*_unlocks(got).values(), *got["other_checks"].values()) if "call" in u]
    assert len(calls) >= 12
    for unlock in calls:
        signature = inspect.signature(_tool(unlock["call"]))
        assert set(unlock["args"]) <= set(signature.parameters), unlock
        missing = {n for n, p in signature.parameters.items()
                   if p.default is p.empty and n not in unlock["args"]}
        assert missing <= PATHS, unlock
        assert unlock["source"]


def test_a_filled_unlock_runs(solar):
    """The supply-drop, thermal and track-current unlocks name this board's own nets and
    parts: put figures in and the tools accept them."""
    home, got = solar
    unlock = _unlocks(got)
    rails = unlock["pdn_drop"]["args"]["inputs"]["pdn_drop"]["discover"]["rails"]
    assert "+3V0" in [r["net_pattern"] for r in rails]
    heat = unlock["thermal"]["args"]["inputs"]["thermal"]["dissipation"]
    assert "U3" in heat                          # the charger
    given = {"pdn_drop": {"discover": {"rails": [{**rails[0], "total_current_a": 0.1}]}},
             "thermal": {"dissipation": {r: {"power_w": 0.2, "theta_jc_k_w": 10} for r in heat},
                         "max_junction_c": 125}}
    rows = core.design_review(str(home), inputs=given)["checks"]
    assert {rows[n]["status"] for n in given} <= {"pass", "findings", "partly_assessed"}, (
        rows["pdn_drop"], rows["thermal"])
    assert "pdn_drop" in unlock["ampacity"]["args"]["inputs"]    # one set of currents, two rows
    assert rows["ampacity"]["status"] in {"pass", "findings", "partly_assessed"}, rows["ampacity"]


# --- the profile ----------------------------------------------------------------------

def test_the_review_profile_is_small_and_serves_what_a_review_names():
    served = tp.tools_of(("review",), tp.load_map())[1]
    assert len(served) < 51                       # half of the 102 the pilot mounted
    assert "design_review" in served
    named = {tool for tool, _check in dr.CHECKS.values()}
    facts = entry._Facts(dr.Review(sch=None, pcb=None))
    named |= {hint(facts)["call"] for name, hint in entry.UNLOCK.items() if name != "impedance"}
    # those a review names that write a design or a package, and check nothing
    assert named - served <= {"export_fab_package", "build_project"}


def test_an_unlock_says_when_its_tool_is_withheld(monkeypatch):
    monkeypatch.setattr(tp.ACTIVE, "allowed", frozenset({"design_review"}))
    assert entry._call("spice_simulate", {}, "")["call_not_served"] == "spice_simulate"
    assert _unlocks(_table())["derating"]["call"] == "design_review"
