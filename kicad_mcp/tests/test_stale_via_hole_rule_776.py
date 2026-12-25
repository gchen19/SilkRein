"""#776 — the via-only ``hole_clearance`` rule must not outlive the fab profile.

A build on a JLCPCB profile writes ``via_hole_clearance`` (0.20 mm) into the
``.kicad_dru``. Rebuilt in the same directory on a profile that does not publish
the distance, the rule stayed, and KiCad's DRC accepted a via hole 0.22 mm from a
track where the board-wide 0.25 mm applies. ``kicad-cli pcb drc`` is the oracle.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from silkrein.core.authoring import fab_user_profiles
from silkrein.core.authoring.dru_owned_rule import HEADER, OwnedRule, empty_rules_file
from silkrein.core.authoring.fab_profile_data import DATA_DIR
from silkrein.core.authoring.pad_hole_rule import pad_hole_dru_rule
from silkrein.core.authoring.via_hole_rule import (
    VIA_HOLE_CONDITION,
    merge_via_hole_rule,
    read_via_hole_clearance,
    via_hole_clearance_dru_rules,
)

from kicad_mcp.authoring import project_builder as pb
from kicad_mcp.authoring.board_spec import parse_board_spec
from kicad_mcp.cli import KiCadCli

_PROFILES = ("jlcpcb_2layer", "generic_2layer", "oshpark_2layer", "jlcpcb_2layer")
_MINE = '(rule "mine"\n\t(constraint clearance (min 0.3mm)))\n'
_LATER = '(rule "later"\n\t(constraint clearance (min 0.4mm)))\n'
_RULE = OwnedRule("via_hole_clearance", "hole_clearance", VIA_HOLE_CONDITION)


def _board(profile="jlcpcb_2layer", **rules):
    raw = {"layers": 2, "fab_profile": profile}
    return parse_board_spec({**raw, "design_rules": rules} if rules else raw)


def _ours(board=None) -> str:
    (block,) = via_hole_clearance_dru_rules(board or _board())
    return block + "\n"


@pytest.mark.parametrize("other", [_board("generic_2layer"), _board("oshpark_2layer"),
                                   _board(min_hole_clearance_mm=0.3), None])
def test_the_rule_goes_and_the_users_rules_stay(tmp_path, other):
    dru = tmp_path / "b.kicad_dru"
    dru.write_text(HEADER + _MINE + _ours() + _LATER)
    assert merge_via_hole_rule(dru, other) is None
    assert dru.read_text() == HEADER + _MINE + _LATER
    assert merge_via_hole_rule(dru, other) is None          # nothing left to do
    assert dru.read_text() == HEADER + _MINE + _LATER


def test_a_file_with_nothing_else_in_it_keeps_its_header(tmp_path):
    dru = tmp_path / "b.kicad_dru"
    assert empty_rules_file(dru) is None
    assert merge_via_hole_rule(dru, _board())["action"] == "created"
    assert empty_rules_file(dru) is None
    assert merge_via_hole_rule(dru, _board("generic_2layer")) is None
    assert dru.read_text() == HEADER and empty_rules_file(dru) == dru


def test_another_distance_is_rewritten_where_it_stands(tmp_path):
    dru = tmp_path / "b.kicad_dru"
    dru.write_text(HEADER + _MINE + _RULE.block(0.15) + "\n" + _LATER)
    out = merge_via_hole_rule(dru, _board())
    assert out == {"clearance_mm": 0.2, "dru": str(dru), "action": "rewritten"}
    assert dru.read_text() == HEADER + _MINE + _ours() + _LATER
    assert merge_via_hole_rule(dru, _board())["action"] == "kept_existing"


def _variant(name="via_hole_clearance", condition=VIA_HOLE_CONDITION, more="") -> str:
    return (f'(rule "{name}"\n\t(constraint hole_clearance (min 0.2mm))\n'
            f'\t(condition "{condition}"){more})\n')


@pytest.mark.parametrize("theirs", [
    _variant(condition="A.Type == 'Via'"), _variant(more="\n\t(severity warning)"),
    _variant(name="my_vias"), "# " + _variant().replace("\n\t", " ")])
def test_a_users_own_rule_is_never_touched(tmp_path, theirs):
    dru = tmp_path / "b.kicad_dru"
    dru.write_text(HEADER + theirs + _MINE)
    assert merge_via_hole_rule(dru, _board("generic_2layer")) is None
    assert dru.read_text() == HEADER + theirs + _MINE
    merge_via_hole_rule(dru, _board())
    assert dru.read_text().startswith(HEADER + theirs + _MINE)


def test_other_bytes_survive(tmp_path):
    """Windows line endings and a byte that is not UTF-8 are the user's."""
    dru = tmp_path / "b.kicad_dru"
    mine = b"(version 1)\r\n# caf\xe9\r\n" + _MINE.replace("\n", "\r\n").encode()
    dru.write_bytes(mine)
    assert merge_via_hole_rule(dru, _board())["action"] == "appended"
    assert dru.read_bytes().startswith(mine)
    assert merge_via_hole_rule(dru, _board("generic_2layer")) is None
    assert dru.read_bytes() == mine


def test_the_two_owned_rules_do_not_disturb_each_other(tmp_path):
    dru = tmp_path / "b.kicad_dru"
    dru.write_text(HEADER + _ours() + pad_hole_dru_rule(0.2) + "\n")
    merge_via_hole_rule(dru, _board("generic_2layer"))
    assert dru.read_text() == HEADER + pad_hole_dru_rule(0.2) + "\n"


def _spec(profile: str) -> dict:
    parts = [{"ref": f"R{i}", "symbol": "Device:R", "value": "1k",
              "footprint": "Resistor_SMD:R_0603_1608Metric", "pcb_at_mm": [10 * i, 20]}
             for i in (1, 2)]
    return {"parts": parts,
            "nets": [{"name": "A", "nodes": [["R1", "1"], ["R2", "1"]]},
                     {"name": "B", "nodes": [["R1", "2"], ["R2", "2"]]}],
            "board": {"layers": 2, "size_mm": [60, 60], "fab_profile": profile}}


def _build(out: Path, profile: str, **kw) -> Path:
    res = pb.build_project(_spec(profile), out, project_name="b", schematic=False, **kw)
    assert res["ok"], res.get("error")
    assert not res.get("board_preserved"), res.get("warnings")
    return Path(res["files"]["pcb"])


def _via_hole_errors(pcb: Path, work: Path) -> list[str]:
    """DRC of a copy of ``pcb`` with a 0.3 mm via hole 0.22 mm from a track."""
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir()
    probe = work / pcb.name
    probe.write_text(pcb.read_text().rstrip()[:-1]
                     + '(via (at 40 40) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net 1))\n'
                       '(segment (start 40.42 38) (end 40.42 42) (width 0.1) (layer "F.Cu") '
                       '(net 2))\n)\n')
    for ext in (".kicad_pro", ".kicad_dru"):
        if pcb.with_suffix(ext).exists():
            shutil.copy(pcb.with_suffix(ext), probe.with_suffix(ext))
    drc = KiCadCli().drc(probe, report_path=work / "drc.json", schematic_parity=False).report
    return [v["description"] for v in drc["violations"] if v["type"] == "hole_clearance"]


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not installed")
def test_a_rebuild_on_another_fab_holds_via_holes_at_the_board_rule(tmp_path):
    seen = []
    for profile in _PROFILES:
        pcb = _build(tmp_path / "b", profile)
        errors = _via_hole_errors(pcb, tmp_path / "probe")
        assert all("0.2500 mm; actual 0.2200" in e for e in errors)
        seen.append((read_via_hole_clearance(pcb), len(errors)))
    assert seen == [(0.2, 0), (None, 1), (None, 1), (0.2, 0)]


def test_a_rebuild_has_the_rules_of_a_first_build(tmp_path):
    """Whatever the directory held before; ``_build`` also asserts that no rebuild
    takes the file it left for one the user edited."""
    fresh = {p: _build(tmp_path / p, p).with_suffix(".kicad_dru") for p in set(_PROFILES)}
    assert not fresh["generic_2layer"].exists()
    for profile in _PROFILES:
        dru = _build(tmp_path / "same", profile).with_suffix(".kicad_dru")
        first = fresh[profile]
        assert dru.read_text() == (first.read_text() if first.exists() else HEADER)


def test_the_design_records_follow_the_change_of_fab(tmp_path):
    from silkrein.analysis import design_records

    from kicad_mcp.tools import authoring

    for profile in ("jlcpcb_2layer", "generic_2layer", "generic_2layer", "jlcpcb_2layer"):
        authoring.build_project(_spec(profile), str(tmp_path), "b", schematic=False)
        report = design_records.check(design_records.project_of(tmp_path / "b.kicad_pcb"))
        assert report["ok"], (profile, report["drift"], report["stale"])


def test_a_users_rule_added_to_a_built_file_survives_the_change_of_fab(tmp_path):
    dru = _build(tmp_path, "jlcpcb_2layer").with_suffix(".kicad_dru")
    dru.write_text(dru.read_text() + _MINE)
    pb.build_project(_spec("generic_2layer"), tmp_path, project_name="b", schematic=False)
    assert dru.read_text() == HEADER + _MINE


def test_the_distance_comes_from_the_fabs_data_file(tmp_path):
    """A manufacturer added as a file of its own, and an edit of its figure."""
    folder, dru = tmp_path / "fabs", tmp_path / "b.kicad_dru"
    folder.mkdir()
    text = (DATA_DIR / "template.toml").read_text(encoding="utf-8")
    seen = []
    try:
        for published in ("0.17", "0.22"):
            (folder / "exampleboards.toml").write_text(
                text + "\n[capabilities.standard.min_hole_clearance_mm]\n"
                f'published = {published}\ndesign_default = 0.25\nunit = "mm"\n'
                'source = "capabilities"\n', encoding="utf-8")
            fab_user_profiles.register_user_profiles(folder)
            rule = merge_via_hole_rule(dru, _board("exampleboards_2layer"))
            seen.append((rule["clearance_mm"], rule["action"]))
    finally:
        fab_user_profiles.register_user_profiles()
    assert seen == [(0.17, "created"), (0.22, "rewritten")]
    assert dru.read_text() == HEADER + _RULE.block(0.22) + "\n"
