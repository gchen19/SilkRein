"""SR-2410 — every DRC refuses a board with no project file, and there is a tool
to make one.

Before: ``run_drc(pcb, rules_from=pcb)`` on a bare board (the declaration every
grader and the MCP ``verify`` tool makes) WARNED and graded it under KiCad's
built-in 0.2 mm rules. SR-2386 closed that for ``autoroute`` only. Now the refusal
is universal, and :func:`kicad_mcp.project_file.ensure_project_file` (MCP
``ensure_project_file``) is the way out it names.

Default suite: no refusal here reaches kicad-cli; the one real DRC is guarded by
``_kicad_cli``.
"""
from __future__ import annotations

import ast
import json
import shutil
from pathlib import Path

import pytest

from kicad_mcp.drc import (
    BuiltinDesignRulesWarning,
    DetachedBoardError,
    board_design_rules,
    run_drc,
)
from kicad_mcp.project_file import ensure_project_file
from tests.util.product_tree import product_files

EXAMPLE = Path(__file__).resolve().parents[1] / "examples/phase_4a/voltage_divider.kicad_pcb"
_REFUSAL = "no design rules"
KICAD5 = "(kicad_pcb (version 20171130) (host pcbnew 5.1.9)\n)\n"


class _NoCli:
    """A DRC that gets as far as kicad-cli is a refusal that did not happen."""

    def _drc_raw(self, *a, **k):
        pytest.fail("kicad-cli was invoked on a board that should have been refused")

    _refill_zones_raw = _drc_raw


@pytest.fixture
def bare(tmp_path):
    b = tmp_path / "bare" / "in.kicad_pcb"
    b.parent.mkdir()
    shutil.copy(EXAMPLE, b)
    return b


# --- the refusal ---------------------------------------------------------------


@pytest.mark.parametrize("rules_from", ["self", None])
def test_run_drc_refuses_a_bare_board_even_with_rules_from_itself(bare, rules_from):
    """THE DEFECT: ``rules_from=pcb`` used to be an opt-in to built-in rules."""
    src = bare if rules_from == "self" else None
    with pytest.raises(DetachedBoardError) as exc:
        run_drc(bare, cli=_NoCli(), schematic_parity=False, rules_from=src)
    assert "ensure_project_file" in str(exc.value)
    assert "allow_builtin_rules" in str(exc.value)


def test_refill_refuses_too(bare):
    from kicad_mcp.drc import run_refill_zones
    with pytest.raises(DetachedBoardError):
        run_refill_zones(bare, cli=_NoCli(), rules_from=bare)


def test_allow_builtin_rules_is_still_the_explicit_escape(bare):
    with pytest.warns(BuiltinDesignRulesWarning), \
            board_design_rules(bare, rules_from=bare, allow_builtin_rules=True) as r:
        assert r.builtin


def test_a_kicad5_board_is_not_detached(tmp_path):
    pcb = tmp_path / "old.kicad_pcb"
    pcb.write_text(KICAD5)
    with board_design_rules(pcb, rules_from=pcb) as r:
        assert r.rules_in_board and not r.builtin


def test_the_mcp_boundary_returns_the_2386_shape():
    from kicad_mcp.mcp_app import _tool_error_result
    out = _tool_error_result(DetachedBoardError("DRC on x.kicad_pcb: no design rules"))
    assert out["ok"] is False and out["error"] == "detached_board"
    assert out["stage"] == "design_rules" and "ensure_project_file" in out["fix"]


def test_verify_reports_a_detached_board_without_grading_it(bare, monkeypatch):
    from kicad_mcp.tools import core
    monkeypatch.setattr(core._cli, "_drc_raw", _NoCli._drc_raw.__get__(_NoCli()))
    r = core.verify(str(bare))
    assert r["drc"]["error"] == "detached_board"
    assert "ensure_project_file" in r["drc"]["reason"]


def test_check_placement_no_longer_falls_back_to_builtin_rules(bare, monkeypatch):
    import kicad_mcp.drc as drc_mod
    from kicad_mcp.authoring.pcb import placement_check as pc

    def refuse(*a, **k):
        if k.get("allow_builtin_rules"):
            pytest.fail("placement check re-ran DRC under built-in rules")
        raise DetachedBoardError(_REFUSAL)
    monkeypatch.setattr(drc_mod, "run_drc", refuse)
    out = pc._drc(type("B", (), {"path": bare})(), set())
    assert out == {"ran": False, "error": "detached_board", "reason": _REFUSAL}


# --- the way out -------------------------------------------------------------


def test_ensure_project_file_from_a_fab_profile(bare):
    r = ensure_project_file(bare, fab_profile="jlcpcb_2layer")
    pro = bare.with_suffix(".kicad_pro")
    dru = bare.with_suffix(".kicad_dru")         # SR-2987: JLC's via-hole floor
    assert r["ok"] and r["source"] == "fab_profile"
    assert r["written"] == [str(pro), str(dru)]
    assert r["via_hole_rule"] == {"clearance_mm": 0.2, "dru": str(dru), "action": "created"}
    assert r["fab_profile"] == "jlcpcb_2layer" and r["layers"] == 2
    doc = json.loads(pro.read_text())
    assert doc["meta"]["filename"] == "in.kicad_pro"
    assert doc["board"]["design_settings"]["rules"]["min_clearance"] == pytest.approx(0.127)
    default = doc["net_settings"]["classes"][0]
    assert default["name"] == "Default" and default["clearance"] > 0
    with board_design_rules(bare, rules_from=bare) as rules:   # no longer refused
        assert rules.project == pro and not rules.builtin


def test_ensure_project_file_defaults_to_the_generic_profile(bare):
    r = ensure_project_file(bare)
    assert r["ok"] and r["fab_profile"] == "generic_2layer"
    assert r["via_hole_rule"] is None and r["written"] == [str(bare.with_suffix(".kicad_pro"))]
    assert not bare.with_suffix(".kicad_dru").exists()


def test_ensure_project_file_never_overwrites(bare):
    pro = bare.with_suffix(".kicad_pro")
    pro.write_text('{"mine": true}\n')
    r = ensure_project_file(bare, fab_profile="jlcpcb_2layer")
    assert r == {"pcb": str(bare), "project": str(pro), "source": "existing",
                 "written": [], "ok": True}
    assert pro.read_text() == '{"mine": true}\n'


def test_ensure_project_file_copies_from_the_origin(bare, tmp_path):
    home = tmp_path / "home" / "vd.kicad_pcb"
    home.parent.mkdir()
    shutil.copy(EXAMPLE, home)
    home.with_suffix(".kicad_pro").write_text('{"origin": 1}\n')
    home.with_suffix(".kicad_dru").write_text("(version 1)\n")
    r = ensure_project_file(bare, rules_from=home)
    assert r["ok"] and r["source"] == "rules_from"
    assert sorted(Path(p).name for p in r["written"]) == ["in.kicad_dru", "in.kicad_pro"]
    assert bare.with_suffix(".kicad_pro").read_text() == '{"origin": 1}\n'


def test_ensure_project_file_refuses_an_origin_with_no_project(bare, tmp_path):
    half = tmp_path / "half" / "vd.kicad_pcb"
    half.parent.mkdir()
    shutil.copy(EXAMPLE, half)
    half.with_suffix(".kicad_dru").write_text("(version 1)\n")
    r = ensure_project_file(bare, rules_from=half)
    assert not r["ok"] and r["error"] == "rules_from_has_no_project"
    assert not bare.with_suffix(".kicad_dru").exists(), "a lone .kicad_dru was left behind"


@pytest.mark.parametrize(("kw", "error"), [
    ({"fab_profile": "no_such_fab"}, "unknown_fab_profile"),
    ({"fab_profile": "jlcpcb_2layer", "rules_from": "/x"}, "conflicting_sources"),
])
def test_ensure_project_file_bad_inputs(bare, kw, error):
    r = ensure_project_file(bare, **kw)
    assert not r["ok"] and r["error"] == error
    assert not bare.with_suffix(".kicad_pro").exists()


def test_ensure_project_file_on_a_missing_board(tmp_path):
    r = ensure_project_file(tmp_path / "nope.kicad_pcb")
    assert r["error"] == "no_board"


def test_ensure_project_file_leaves_a_kicad5_board_alone(tmp_path):
    pcb = tmp_path / "old.kicad_pcb"
    pcb.write_text(KICAD5)
    r = ensure_project_file(pcb)
    assert r["ok"] and r["source"] == "rules_in_board" and r["written"] == []


def test_the_mcp_tool_is_registered_and_delegates(bare):
    from kicad_mcp.tools import core
    r = core.ensure_project_file(str(bare), fab_profile="jlcpcb_2layer")
    assert r["ok"] and r["source"] == "fab_profile"


def test_a_generated_project_grades_under_the_fab_not_builtin(bare):
    """End to end on kicad-cli: the generated project is one DRC reads."""
    from kicad_mcp.cli import find_kicad_cli
    try:
        find_kicad_cli()
    except FileNotFoundError:
        pytest.skip("kicad-cli not installed")
    ensure_project_file(bare, fab_profile="jlcpcb_2layer")
    res = run_drc(bare, schematic_parity=False, rules_from=bare)
    assert res.design_rules["builtin_rules"] is False
    assert res.report is not None


# --- the audit, as a gate -------------------------------------------------------

#: Every ``allow_builtin_rules=True`` in the package, and why it is legitimate.
#: A new one is a NEW decision to grade under rules nobody chose: add it here,
#: with the reason, in the PR that adds it (SR-2410).
BUILTIN_OPT_INS = {
    "footprints/drc_runner.py": "synthetic footprint-compliance board built in-call; no project",
    "authoring/spacing_evidence.py": "synthetic two-pad probe board built in-call; no project",
}


def test_every_builtin_rules_opt_in_is_ledgered():
    seen: dict[str, int] = {}
    for rel, path in product_files().items():
        if path.name == "drc.py":
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.keyword) and node.arg == "allow_builtin_rules" \
                    and isinstance(node.value, ast.Constant) and node.value.value is True:
                seen[rel] = seen.get(rel, 0) + 1
    unledgered = sorted(set(seen) - set(BUILTIN_OPT_INS))
    assert not unledgered, (
        f"allow_builtin_rules=True with no ledger entry (SR-2410): {unledgered} — make "
        "the project (ensure_project_file) instead, or add the site and its reason")
    stale = sorted(set(BUILTIN_OPT_INS) - set(seen))
    assert not stale, f"ledger names opt-ins that no longer exist: {stale}"
