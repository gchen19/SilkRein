"""#1061 — ERC and the routers' rule staging on a ``.kicad_pro`` that cannot be read.

The follow-up of #1046. ``kicad-cli sch erc`` takes a cut-off project for an empty one: the
usb_uart sheet has no violation under its own severities and 47 with the file cut in half,
exit code 0, and every ERC surface passed that on. ``autoroute(allow_builtin_rules=True)``
and ``route_with_intent`` stopped there with a bare ``JSONDecodeError``. A missing project
and a good one stand beside every case: a schematic with none is graded, as it was.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
from silkrein.authoring.authoring.build_checks import erc_warnings, schematic_erc
from silkrein.core.cli import KiCadCli
from silkrein.core.drc import BuiltinDesignRulesWarning, UnreadableProjectError
from silkrein.route.autorouter import derived_rules, diff_pair
from silkrein.schematic.schematic_circuit_verify import run_oracles
from silkrein.schematic.schematic_edit_verify import verify_edit
from silkrein.schematic.schematic_rename_power import erc_gate
from silkrein.schematic.schematic_rename_verify import run_both
from silkrein.server.command.verdict import judge
from silkrein.server.tools import routing
from silkrein.server.tools.core import design_review, verify

import kicad_mcp  # noqa: F401  (puts packages/*/src on sys.path)

FIXTURE = (Path(__file__).resolve().parents[2]
           / "evals/fixtures/planted_defects/connector_constrained/project")
needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None,
                               reason="kicad-cli not on PATH")
DAMAGED = r"usb_uart\.kicad_pro is damaged"
BOM = b"\xef\xbb\xbf"


@pytest.fixture
def sch(tmp_path) -> Path:
    shutil.copytree(FIXTURE, tmp_path / "p")
    return tmp_path / "p/usb_uart.kicad_sch"


def _cut(design: Path) -> Path:
    pro = design.with_suffix(".kicad_pro")
    data = pro.read_bytes()
    pro.write_bytes(data[:len(data) // 2])
    return pro


def _count(report: dict) -> int:
    return sum(len(s["violations"]) for s in report["sheets"])


# --- the run itself -------------------------------------------------------------------

@pytest.mark.parametrize("data", [b"", b"{", b"[]", b"dummy", b'{"board": NaN}', b'{"a": 1} x'])
def test_erc_is_refused_before_kicad_runs(sch, data, monkeypatch):
    monkeypatch.setattr(KiCadCli, "_run", lambda *a, **k: pytest.fail("kicad-cli was run"))
    sch.with_suffix(".kicad_pro").write_bytes(data)
    before = {p.name: p.read_bytes() for p in sch.parent.iterdir()}
    with pytest.raises(UnreadableProjectError, match=r"ERC on usb_uart\.kicad_sch: usb_uart\.kic"):
        KiCadCli("kicad-cli").erc(sch)
    assert {p.name: p.read_bytes() for p in sch.parent.iterdir()} == before


@needs_cli
def test_a_missing_and_a_good_project_are_graded_as_before(sch, tmp_path):
    def erc(sheet):
        return _count(KiCadCli().erc(sheet, report_path=tmp_path / "erc.json").report)
    pro = sch.with_suffix(".kicad_pro")
    assert erc(sch) == 0
    pro.write_bytes(BOM + pro.read_bytes())
    assert erc(sch) == 0
    pro.rename(pro.with_name("other.kicad_pro"))
    assert (alone := erc(sch)) > 0
    _cut(sch.with_name("other.kicad_sch"))              # not the project KiCad reads for it
    assert erc(sch) == alone


# --- the surfaces -----------------------------------------------------------------------

@needs_cli
def test_verify_and_its_command_do_not_grade_it(sch):
    good = verify(str(sch))
    assert good["erc_completeness"]["clean"] is True and good["erc"]["ok"] is True
    pro = _cut(sch)
    got = verify(str(sch))
    assert (got["erc"]["ok"], got["erc"]["error"]) == (False, "unreadable_project")
    assert "usb_uart.kicad_pro is damaged" in got["erc"]["reason"]
    assert got["erc"]["fix"].startswith("restore the .kicad_pro")
    comp = got["erc_completeness"]
    assert (comp["clean"], comp["checked"], comp["errors"]) == (False, False, None)
    assert "usb_uart.kicad_pro is damaged" in comp["reason"]
    word, why, code = judge("verify", got)
    assert word not in ("CLEAN", "PASS") and code and "ERC (ERC on usb_uart.kicad_sch" in why
    # the flag is for the board's rules: an ERC has nothing of the kind to fall back on
    with pytest.warns(BuiltinDesignRulesWarning):
        assert verify(str(sch), allow_builtin_rules=True)["erc"]["error"] == "unreadable_project"
    pro.unlink()
    assert _count(verify(str(sch), max_rows=0)["erc"]["report"]) > 0


def test_verify_of_a_kicad_5_sheet_names_it_too(tmp_path):
    old = tmp_path / "old.sch"
    old.write_text("EESchema Schematic File Version 4\n$EndSCHEMATC\n")
    old.with_suffix(".kicad_pro").write_text("{")
    got = verify(str(old))
    assert got["erc"]["error"] == "unreadable_project"
    assert got["erc_completeness"]["checked"] is False


@needs_cli
def test_design_review_does_not_assess_it_and_asks_for_the_file(sch):
    assert design_review(str(sch))["checks"]["erc"]["status"] == "pass"
    pro = _cut(sch)
    row = design_review(str(sch))["checks"]["erc"]
    assert row["status"] == "not_assessed" and "usb_uart.kicad_pro is damaged" in row["reason"]
    assert row["unlock"]["file"].startswith("usb_uart.kicad_pro, whole")
    pro.unlink()
    assert design_review(str(sch))["checks"]["erc"]["status"] == "pass"     # warnings only


@needs_cli
def test_the_builds_own_erc_is_not_checked(sch):
    assert schematic_erc(sch)["checked"] is True
    pro = _cut(sch)
    got = schematic_erc(sch)
    assert got["checked"] is False and got["reason"].startswith("ERC on usb_uart.kicad_sch: ")
    assert "schematic ERC NOT checked" in erc_warnings(got)[0]
    pro.unlink()
    assert schematic_erc(sch)["checked"] is True


@needs_cli
def test_an_edit_has_no_erc_delta_and_a_power_rename_is_not_gated_on_one(sch, tmp_path):
    text = sch.read_text()
    assert verify_edit(sch, text, text)["erc_delta"]["net"] == 0
    _cut(sch)
    got = verify_edit(sch, text, text)
    assert got["erc_delta"]["error"] == "unreadable_project"
    assert "usb_uart.kicad_pro is damaged" in got["erc_delta"]["reason"]
    assert "error" not in got["netlist"]                # that oracle does not need the project
    assert "usb_uart.kicad_pro is damaged" in erc_gate(got["erc_delta"])
    for before, _after in (run_oracles(sch, text, text),
                           run_both(sch, {}, {}, [sch], "production")):
        assert before["erc"]["error"] == "unreadable_project"


def test_a_routed_pair_says_its_schematic_was_not_compared(sch, monkeypatch, tmp_path):
    run = SimpleNamespace(report={"sheets": []}, returncode=0)
    monkeypatch.setattr(KiCadCli, "_run", lambda *a, **k: pytest.fail("kicad-cli was run"))
    _cut(sch)
    got = diff_pair._erc(KiCadCli("kicad-cli"), sch, tmp_path / "erc.json")
    for pair in ((got, got), (run, got), (got, run)):
        delta = diff_pair._erc_count_delta(*pair)
        assert delta["checked"] is False and "usb_uart.kicad_pro is damaged" in delta["reason"]
    assert diff_pair.read_report(got) is None
    assert diff_pair._erc_count_delta(run, run)["net"] == 0


# --- staging a router's rules ------------------------------------------------------------

@pytest.fixture
def routed(monkeypatch):
    """The boards the (stubbed) router was handed."""
    seen: list[Path] = []

    def router(pcb, *_a, **_k):
        seen.append(Path(pcb))
        return {"ok": False, "stage": "stub", "reason": "the router was reached"}
    monkeypatch.setattr(routing, "_autoroute", router)
    monkeypatch.setattr(routing, "FreeroutingJarBackend",
                        lambda: SimpleNamespace(version="2.6.0"))
    return seen


@pytest.fixture
def pcb(sch) -> Path:
    """The board with a mask opening wide enough that a rule is derived for its pads."""
    board = sch.with_suffix(".kicad_pcb")
    text = board.read_text()
    assert text.count("(pad_to_mask_clearance 0)") == 1
    board.write_text(text.replace("(pad_to_mask_clearance 0)", "(pad_to_mask_clearance 0.5)"))
    return board


def _route(board: Path, **kw) -> dict:
    return routing.autoroute(str(board), placement_preflight="off", **kw)


@pytest.mark.parametrize("derived", [True, False])
def test_builtin_rules_route_a_board_with_a_damaged_project_as_one_without(pcb, routed, derived):
    pro = _cut(pcb)
    assert _route(pcb, derived_rules=derived)["error"] == "unreadable_project" and not routed
    with pytest.warns(BuiltinDesignRulesWarning, match=DAMAGED):
        cut = _route(pcb, allow_builtin_rules=True, derived_rules=derived)
    pro.unlink()
    with pytest.warns(BuiltinDesignRulesWarning, match=r"there is no usb_uart\.kicad_pro"):
        none = _route(pcb, allow_builtin_rules=True, derived_rules=derived)
    assert cut["stage"] == none["stage"] == "stub" and len(routed) == 2
    assert cut.get("derived_rules") == none.get("derived_rules")
    assert bool(cut.get("derived_rules")) is derived


def test_the_stage_refuses_unless_builtin_rules_were_asked_for(pcb, tmp_path):
    staged = tmp_path / "s" / pcb.name
    staged.parent.mkdir()
    pro = _cut(pcb)
    with pytest.raises(UnreadableProjectError, match=DAMAGED):
        derived_rules.stage(pcb, staged)
    assert not list(staged.parent.iterdir())
    pro.unlink()
    assert derived_rules.stage(pcb, staged).pad_rules
    assert [p.name for p in staged.parent.iterdir()] == [pcb.name]


@pytest.mark.parametrize("mark", [b"", BOM])
def test_a_good_project_is_staged_with_or_without_a_byte_order_mark(pcb, routed, mark):
    pro = pcb.with_suffix(".kicad_pro")
    pro.write_bytes(mark + pro.read_bytes())
    assert _route(pcb)["derived_rules"]["pad_clearance_overrides"] > 0
    intent = {"net_classes": [{"name": "WIDE", "nets": ["VBUS"], "track_width_mm": 0.6}]}
    got = routing.route_with_intent(str(pcb), intent, placement_preflight="off")
    assert got["stage"] == "stub" and got["intent_applied"]["kicad_pro"]
    classes = json.loads(
        routed[-1].with_suffix(".kicad_pro").read_text())["net_settings"]["classes"]
    assert "WIDE" in [c["name"] for c in classes]


def test_an_intent_on_a_damaged_project_is_refused_before_anything_is_staged(pcb, routed):
    pro = _cut(pcb)
    before = sorted(p.name for p in pcb.parent.iterdir())
    got = routing.route_with_intent(str(pcb), {}, placement_preflight="off")
    assert (got["ok"], got["stage"], got["error"]) == (
        False, "design_rules", "unreadable_project")
    assert "usb_uart.kicad_pro is damaged" in got["reason"] and not routed
    assert sorted(p.name for p in pcb.parent.iterdir()) == before
    pro.unlink()
    got = routing.route_with_intent(str(pcb), {}, placement_preflight="off")
    assert got["error"] == "detached_board"


def test_an_intent_under_builtin_rules_is_routed_without_the_project(pcb, routed):
    from silkrein.route.intent import validate_intent
    from silkrein.route.intent_route import _stage_rules, route_with_intent
    damaged = _cut(pcb).read_bytes()
    with pytest.warns(BuiltinDesignRulesWarning, match=DAMAGED):
        got = route_with_intent(str(pcb), {}, route_fn=routing.autoroute,
                                allow_builtin_rules=True, placement_preflight="off")
    assert got["stage"] == "stub" and "kicad_pro" not in got["intent_applied"]
    applied, left = _stage_rules(validate_intent({})[0], pcb, [], ["krt"])
    assert applied is None and "no readable .kicad_pro" in left["krt"][0]["reason"]
    assert pcb.with_suffix(".kicad_pro").read_bytes() == damaged
