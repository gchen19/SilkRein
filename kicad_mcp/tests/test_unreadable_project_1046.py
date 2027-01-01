"""#1046 — a ``.kicad_pro`` that is there and cannot be read is no empty project.

kicad-cli reads a cut-off project as an empty one and says nothing: the usb_uart board has
no violation under its own rules and 68 (57 errors) with the file cut in half, rc 0, and
our DRC reported it with ``builtin_rules: false``. Two readers of the project's own records
answered "nothing declared". Every case here has a missing and a good project beside it.
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest
from silkrein.analysis.analysis.ac_pdn import analyze_ac_pdn
from silkrein.analysis.analysis.declared_nets import board_rail_voltages
from silkrein.analysis.analysis.pdn_analyze import analyze_all_power_rails, analyze_pdn
from silkrein.analysis.analysis.pdn_inputs import FROM_NAME, STATED, rail_voltage
from silkrein.authoring.project_file import ensure_project_file
from silkrein.core import kicad_files as kf
from silkrein.core.authoring.net_constraints import CONSTRAINTS_VAR, project_net_constraints
from silkrein.core.drc import (
    BuiltinDesignRulesWarning,
    DetachedBoardError,
    UnreadableProjectError,
    board_design_rules,
    detached_board_result,
    require_design_rules,
    run_drc,
    run_refill_zones,
)
from silkrein.fab.authoring.spacing_evidence import build_spacing_evidence
from silkrein.server.mcp_app import _tool_error_result

import kicad_mcp  # noqa: F401  (puts packages/*/src on sys.path)

sys.path.insert(0, str(Path(__file__).parent))

FIXTURE = (Path(__file__).resolve().parents[2]
           / "evals/fixtures/planted_defects/connector_constrained/project")
needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None,
                               reason="kicad-cli not on PATH")
#: KiCad 10 grades a board beside each of these under its built-in rules.
UNREADABLE = [b"", b"{", b"[]", b"null", b"dummy", b'{"board": NaN}', b'{"a": 1} x',
              b'{"a": "\xe9"}']


class _NoCli:
    def _drc_raw(self, *a, **k):
        pytest.fail("kicad-cli was invoked on a board that should have been refused")

    _refill_zones_raw = _drc_raw


@pytest.fixture
def board(tmp_path) -> Path:
    shutil.copytree(FIXTURE, tmp_path / "p")
    return tmp_path / "p/usb_uart.kicad_pcb"


def _cut(pcb: Path) -> Path:
    """The project as an interrupted copy leaves it."""
    pro = pcb.with_suffix(".kicad_pro")
    data = pro.read_bytes()
    pro.write_bytes(data[:len(data) // 2])
    return pro


# --- DRC ----------------------------------------------------------------------------

@pytest.mark.parametrize("data", UNREADABLE)
def test_every_kind_of_unreadable_project_is_refused_before_kicad(board, data):
    pro = board.with_suffix(".kicad_pro")
    pro.write_bytes(data)
    before = {p.name: p.read_bytes() for p in board.parent.iterdir()}
    for call in (lambda: run_drc(board, cli=_NoCli(), rules_from=board),
                 lambda: run_refill_zones(board, cli=_NoCli(), rules_from=board),
                 lambda: require_design_rules(board)):        # autoroute's first step
        with pytest.raises(UnreadableProjectError, match=r"usb_uart\.kicad_pro is") as exc:
            call()
        assert "no usb_uart.kicad_pro beside it" not in str(exc.value)
        assert "there is no" not in str(exc.value)
    assert {p.name: p.read_bytes() for p in board.parent.iterdir()} == before


def test_the_refusal_is_the_detached_boards_with_its_own_name(board):
    _cut(board)
    with pytest.raises(DetachedBoardError) as exc:
        run_drc(board, cli=_NoCli(), rules_from=board)
    out = detached_board_result(board, exc.value)
    assert (out["ok"], out["stage"], out["error"]) == (
        False, "design_rules", "unreadable_project")
    assert out["fix"].startswith("restore the .kicad_pro")
    assert "allow_builtin_rules=True" in out["reason"]
    assert _tool_error_result(exc.value)["error"] == "unreadable_project"


def test_allow_builtin_rules_is_still_the_way_past_and_the_result_says_so(board):
    _cut(board)
    with pytest.warns(BuiltinDesignRulesWarning, match=r"usb_uart\.kicad_pro is damaged"), \
            board_design_rules(board, rules_from=board, allow_builtin_rules=True) as rules:
        assert rules.to_dict()["builtin_rules"] is True and rules.project is None


def test_a_project_copied_in_damaged_is_refused_and_taken_away_again(board, tmp_path):
    copy = tmp_path / "copy" / board.name
    copy.parent.mkdir()
    shutil.copy(board, copy)
    _cut(board)
    with pytest.raises(UnreadableProjectError, match="copied from"):
        run_drc(copy, cli=_NoCli(), rules_from=board)
    with pytest.raises(UnreadableProjectError):
        require_design_rules(copy, rules_from=board)
    out = ensure_project_file(copy, rules_from=board)
    assert (out["ok"], out["error"], out["written"]) == (False, "unreadable_project", [])
    assert [p.name for p in copy.parent.iterdir()] == [copy.name]


def test_a_missing_and_a_good_project_are_as_before(board):
    with board_design_rules(board, rules_from=board) as rules:
        assert rules.project == board.with_suffix(".kicad_pro") and not rules.builtin
    pro = board.with_suffix(".kicad_pro")
    pro.write_bytes(b"\xef\xbb\xbf" + pro.read_bytes())       # KiCad reads past the mark
    assert kf.project_error(pro) is None
    pro.unlink()
    assert kf.project_error(pro) is None
    with pytest.raises(DetachedBoardError, match=r"there is no usb_uart\.kicad_pro") as exc:
        run_drc(board, cli=_NoCli(), rules_from=board)
    assert type(exc.value) is DetachedBoardError


def test_ensure_project_file_does_not_call_a_damaged_one_a_project(board):
    pro = _cut(board)
    damaged = pro.read_bytes()
    out = ensure_project_file(board, fab_profile="jlcpcb_2layer")
    assert (out["ok"], out["error"], out["written"]) == (False, "unreadable_project", [])
    assert pro.read_bytes() == damaged and "move it away" in out["reason"]
    pro.unlink()
    assert ensure_project_file(board, fab_profile="jlcpcb_2layer")["ok"] is True


@needs_cli
def test_the_tools_name_it(board):
    from silkrein.core.cli import KiCadCli
    from silkrein.fab.fab_drc import board_drc_record, findings
    from silkrein.server.tools.core import design_review, verify
    from silkrein.server.tools.placement import check_placement
    from silkrein.server.tools.routing import autoroute

    assert verify(str(board))["drc"]["ok"] is True
    _cut(board)
    drc = verify(str(board))["drc"]
    assert (drc["ok"], drc["error"]) == (False, "unreadable_project")
    row = design_review(str(board))["checks"]["drc"]
    assert row["status"] == "not_assessed" and "usb_uart.kicad_pro is damaged" in row["reason"]
    assert row["unlock"]["file"].startswith("usb_uart.kicad_pro, whole")
    assert check_placement(str(board))["drc"]["error"] == "unreadable_project"
    routed = autoroute(str(board))
    assert (routed["ok"], routed["error"]) == (False, "unreadable_project")
    rec = board_drc_record(KiCadCli(), board, None, board.parent / "drc.json")
    assert (rec["verdict"], rec["error"]) == ("unchecked", "unreadable_project")
    assert "usb_uart.kicad_pro is damaged" in findings(rec)[0]


@needs_cli
def test_an_export_is_not_ok_there_and_strict_refuses_the_drc(board, tmp_path):
    from silkrein.fab.manufacturing import export_fab_package
    _cut(board)
    pkg = export_fab_package(board, tmp_path / "out", strict_drc=True, include_3d=False)
    assert pkg.ok is False
    assert any(e.startswith("DRC: ") and "(strict_drc=True)" in e for e in pkg.errors)
    # it may declare isolation net classes: no silent "none declared", and no defect either
    (said,) = [e for e in pkg.errors if e.startswith("safety_spacing_evidence")]
    assert "usb_uart.kicad_pro is damaged" in said


@needs_cli
@pytest.mark.parametrize("strict", [True, False])
def test_a_strict_export_refuses_a_board_with_no_project_too(board, tmp_path, strict):
    """#1293, the owner's decision on #1046: under ``strict_drc`` a missing project is the
    error an unreadable one is. Without it both stay a warning."""
    from silkrein.fab.manufacturing import export_fab_package
    board.with_suffix(".kicad_pro").unlink()
    pkg = export_fab_package(board, tmp_path / "out", strict_drc=strict, include_3d=False)
    assert (pkg.drc["verdict"], pkg.drc["error"]) == ("unchecked", "detached_board")
    errors = [e for e in pkg.errors if e.startswith("DRC: ")]
    assert len(errors) == strict
    assert all("could not be checked" in e and "(strict_drc=True)" in e for e in errors)
    assert any(w.startswith("DRC: ") for w in pkg.warnings) is not strict
    assert pkg.ok is not strict


def test_a_strict_export_without_kicad_still_only_warns(board, tmp_path, monkeypatch):
    """A tool that is missing is no fault of the design."""
    from types import SimpleNamespace

    from silkrein.fab import fab_drc, manufacturing
    monkeypatch.setattr(fab_drc, "board_drc_record", lambda *a, **k: {
        "checked": False, "verdict": "unchecked", "reason": "kicad-cli not found"})
    pkg = SimpleNamespace(errors=[], warnings=[], drc=None, files=[])
    manufacturing._export_drc_record(pkg, None, board, None, tmp_path, strict=True)
    assert pkg.errors == []
    assert any("could not be checked" in w for w in pkg.warnings)


# --- what the spec declared about its nets ----------------------------------------------

def _declare(pcb: Path, rows: dict) -> Path:
    pro = pcb.with_suffix(".kicad_pro")
    doc = json.loads(pro.read_text())
    doc.setdefault("text_variables", {})[CONSTRAINTS_VAR] = json.dumps(rows)
    pro.write_text(json.dumps(doc))
    return pro


def test_declared_nets_are_not_none_when_the_project_cannot_be_read(board):
    pro = _declare(board, {"+5V": {"voltage_v": 9.0}})
    assert project_net_constraints(board) == {"+5V": {"voltage_v": 9.0}}
    assert rail_voltage(board, "+5V") == (9.0, STATED)
    pro.write_bytes(b"\xef\xbb\xbf" + pro.read_bytes())
    assert project_net_constraints(board) == {"+5V": {"voltage_v": 9.0}}

    _cut(board)
    for call in (lambda: project_net_constraints(board),
                 lambda: board_rail_voltages(board, ["+5V"]),
                 lambda: rail_voltage(board, "+5V")):
        with pytest.raises(kf.KiCadFileError, match=r"usb_uart\.kicad_pro is damaged") as exc:
            call()
        assert "voltages" in str(exc.value)
    assert rail_voltage(board, "+5V", {"+5V": 4.5}) == (4.5, STATED)   # the caller's word

    pro.unlink()
    assert project_net_constraints(board) == {}
    assert rail_voltage(board, "+5V") == (5.0, FROM_NAME)


def test_a_drop_is_not_judged_by_a_guess_from_the_name(board):
    _cut(board)
    currents = {"VBUS": [{"ref": "U2", "pad": "1", "current_a": 0.1}]}
    with pytest.raises(kf.KiCadFileError, match=r"usb_uart\.kicad_pro is damaged"):
        analyze_all_power_rails(board, currents)
    with pytest.raises(kf.KiCadFileError, match=r"usb_uart\.kicad_pro is damaged"):
        analyze_pdn(board, discover={"net_pattern": "VBUS", "total_current_a": 0.1})
    # the AC solve uses the voltage for one plausibility note only: it runs, and says so
    ac = analyze_ac_pdn(board, "VBUS", v_ripple_v=0.05, i_transient_a=0.1)
    assert ac["ok"] and any("usb_uart.kicad_pro is damaged" in w for w in ac["warnings"])


@needs_cli
def test_the_net_graph_tools_name_it(board):
    from silkrein.core.schematic import describe_project
    from silkrein.server.tools.core import design_review, verify

    sch = board.with_suffix(".kicad_sch")
    assert describe_project(sch)["components"]
    _cut(board)
    with pytest.raises(kf.KiCadFileError, match=r"usb_uart\.kicad_pro is damaged"):
        describe_project(sch)
    bring_up = verify(str(sch))["bring_up"]
    assert bring_up["status"] == "failed" and "usb_uart.kicad_pro" in bring_up["error"]
    row = design_review(str(sch))["checks"]["bring_up"]
    assert row["status"] == "failed" and "usb_uart.kicad_pro" in row["error"]


# --- isolation spacing -----------------------------------------------------------------

def test_a_board_that_may_declare_isolation_is_not_one_without(board):
    assert build_spacing_evidence(board) is None
    pro = _cut(board)
    with pytest.raises(kf.KiCadFileError, match=r"usb_uart\.kicad_pro is damaged"):
        build_spacing_evidence(board)
    pro.unlink()
    assert build_spacing_evidence(board) is None


@needs_cli
def test_a_declared_pair_is_reported_unmeasured_not_compliant(tmp_path):
    from silkrein.authoring.authoring.project_builder import build_project
    from test_isolation_rules import _opto_spec

    res = build_project(_opto_spec(), tmp_path, project_name="iso", strict_footprints=False)
    pcb = Path(res["files"]["pcb"])
    _cut(pcb)
    got = build_spacing_evidence(pcb).as_dict()
    assert got["ok"] is False and "iso.kicad_pro is damaged" in got["errors"][0]
    cells = [m for p in got["pairs"] for m in p["measurements"]]
    assert cells and {m["status"] for m in cells} == {"unmeasured"}
    assert not any("compliant" in m["note"] for m in cells)
