"""#842 — a build that stops half way must not make its rules look like the user's.

The ``.kicad_dru`` is written early in the board stage and the list of the build's own
rules at its end. A build that raised or was killed in between left rules nothing knew,
and they stayed in force, unnamed, when a later spec no longer called for them.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from silkrein.authoring.authoring import project_builder, project_builder_stages
from silkrein.core.authoring import dru_build_rules
from silkrein.core.authoring.dru_build_rules import rule_names, write_build_rules
from silkrein.core.authoring.dru_owned_rule import HEADER

from kicad_mcp.authoring import project_builder as pb

_MINE = '(rule "mine"\n\t(constraint clearance (min 0.3mm)))\n'
#: The stages of the window: right after the rules are written, after the nets took the
#: sheet's names, and when the record is due.
_STAGES = {"stamps": (project_builder_stages, "_stamp_recipes_reporting_skips"),
           "pegs": (project_builder_stages, "_merge_own_npth_rules"),
           "record": (project_builder, "settle_and_record")}


class _Stopped(Exception):
    pass


def _spec(*keepouts: str, fab: str = "generic_2layer") -> dict:
    parts = [{"ref": r, "value": "V", "footprint": "PinHeader_1x08",
              "symbol": "Connector_Generic:Conn_01x08", "at_mm": [x, 50], "pcb_at_mm": [x, 50]}
             for r, x in (("J1", 100), ("J2", 130))]
    return {"parts": parts,
            "nets": [{"name": n, "nodes": [["J1", str(i)], ["J2", str(i)]]}
                     for i, n in enumerate("AB", 1)],
            "board": {"layers": 2, "fab_profile": fab, "size_mm": [60, 60],
                      "origin_mm": [80, 20], "keepouts": [
                          {"name": k, "rect_mm": [85, 25, 95, 35], "allow_nets": ["A"]}
                          for k in keepouts]}}


def _build(out: Path, spec: dict, **kw) -> dict:
    res = pb.build_project(copy.deepcopy(spec), out, project_name="p", **{
        "schematic": False, "place_board": False, **kw})
    assert res["ok"], res.get("error")
    return res


def _stop(out: Path, spec: dict, stage: str = "stamps", **kw) -> None:
    def stopped(*_a, **_k):
        raise _Stopped
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(*_STAGES[stage], stopped)
        with pytest.raises(_Stopped):
            _build(out, spec, **kw)


def _dru(out: Path) -> Path:
    return out / "p.kicad_dru"


def _about_ownership(res: dict) -> list[str]:
    return [w for w in res.get("warnings") or () if "cannot prove" in w or "of your own" in w]


@pytest.mark.parametrize("stage", _STAGES)
@pytest.mark.parametrize("before", [None, (), ("OLD",)])
def test_the_rules_of_a_stopped_build_go_with_the_spec(tmp_path, before, stage):
    if before is not None:
        _build(tmp_path, _spec(*before))
    _stop(tmp_path, _spec("ANT"), stage)
    assert rule_names(_dru(tmp_path).read_text()) == ["ko_ANT"]

    res = _build(tmp_path, _spec())
    assert not _dru(tmp_path).exists() and not _about_ownership(res)


def test_builds_stopped_one_after_another_are_all_known(tmp_path):
    _build(tmp_path, _spec("ONE"))
    _stop(tmp_path, _spec("TWO"))
    with pytest.MonkeyPatch.context() as mp:            # stopped before the file is written
        def stopped(*_a):
            raise _Stopped
        mp.setattr(dru_build_rules, "_write", stopped)
        with pytest.raises(_Stopped):
            _build(tmp_path, _spec("THREE"))
    assert rule_names(_dru(tmp_path).read_text()) == ["ko_TWO"]
    _build(tmp_path, _spec())
    assert not _dru(tmp_path).exists()


@pytest.mark.parametrize("stage", ["pegs", "record"])
def test_a_rule_that_took_the_sheets_net_name_is_known_too(tmp_path, stage):
    _stop(tmp_path, _spec("ANT"), stage, schematic=True)
    text = _dru(tmp_path).read_text()
    assert "A.NetName != " in text and "A.NetName != 'A'" not in text
    _build(tmp_path, _spec(), schematic=True)
    assert not _dru(tmp_path).exists()


def test_a_rule_renamed_in_a_file_the_build_had_not_changed(tmp_path):
    """Beside a user's rule, a file that holds the build's rules already is not written
    again; the sheet's net names still come after."""
    _build(tmp_path, _spec("ANT"))
    dru = _dru(tmp_path)
    dru.write_text(dru.read_text() + _MINE)
    _stop(tmp_path, _spec("ANT"), "record", schematic=True)
    assert "A.NetName != 'A'" not in dru.read_text()
    _build(tmp_path, _spec(), schematic=True)
    assert dru.read_text() == HEADER + _MINE


@pytest.mark.parametrize("stage", _STAGES)
def test_the_users_rules_outlive_a_stopped_build(tmp_path, stage):
    _build(tmp_path, _spec("OLD"))
    dru = _dru(tmp_path)
    edited = dru.read_text().replace("disallow track via", "disallow track")
    assert edited != dru.read_text()
    dru.write_text(edited + _MINE)                      # one of ours changed, one added
    _stop(tmp_path, _spec("OLD", "ANT"), stage)
    assert sorted(rule_names(dru.read_text())) == ["ko_ANT", "ko_OLD", "mine"]
    _build(tmp_path, _spec())
    assert dru.read_text() == edited + _MINE


def test_a_rule_edited_after_the_stop_is_the_users(tmp_path):
    _stop(tmp_path, _spec("ANT"))
    dru = _dru(tmp_path)
    edited = dru.read_text().replace("disallow track via", "disallow track")
    dru.write_text(edited)
    _build(tmp_path, _spec())
    assert dru.read_text() == edited


def test_the_fabs_hole_rules_of_a_stopped_build_go(tmp_path):
    _stop(tmp_path, _spec(fab="jlcpcb_2layer"), "record")
    assert set(rule_names(_dru(tmp_path).read_text())) == {
        "via_hole_clearance", "pad_annular_ring", "pad_hole_to_track"}
    _build(tmp_path, _spec())
    assert not _dru(tmp_path).exists()


def test_a_finished_build_leaves_no_trace_of_the_stop(tmp_path):
    for where in ("stopped", "straight"):
        out = tmp_path / where
        if where == "stopped":
            _stop(out, _spec("OLD"))
        _build(out, _spec("ANT"), on_board_edited="overwrite")
    a, b = ({p.name: p.read_bytes() for p in (tmp_path / w).iterdir()
             if p.is_file() and not p.name.endswith("build_status.json")}
            for w in ("stopped", "straight"))
    assert a == b


def test_an_older_record_still_names_what_it_cannot_prove(tmp_path):
    """A record from before it listed rules: a stop must not make it look complete."""
    old, new = (f'(rule "ko_{n}"\n\t(constraint disallow track))' for n in ("OLD", "NEW"))
    pcb, side = tmp_path / "p.kicad_pcb", tmp_path / "p.kicad_mcp.board.json"
    _dru(tmp_path).write_text(HEADER + old + "\n" + _MINE)
    side.write_text(json.dumps({"version": 1, "files": {"p.kicad_dru": "0"}}))
    write_build_rules(pcb, [new])                       # and nothing recorded after it
    result: dict = {}
    write_build_rules(pcb, [], result)
    assert _dru(tmp_path).read_text() == HEADER + old + "\n" + _MINE
    (said,) = result["warnings"]
    assert "cannot prove" in said and "ko_OLD" in said and "ko_NEW" not in said
