"""#1301 — a part left out of every net on purpose says why, and the spec check reads
``pass_with_waivers``: for it and for the pins ``no_connect`` lists.

An empty reason waives nothing, and a part that says so and is in a net is refused.
"""
from __future__ import annotations

import json
import shutil

import pytest
from silkrein.authoring.authoring.spec_check import check_spec, main
from silkrein.server import assessment
from silkrein.server.command import verdict

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb_writer import parse_spec
from tests._spec_faults_854 import cut, put, sensor

needs_kicad = pytest.mark.skipif(
    shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")
WHY = "fitted by hand for the second revision"


def _loose(**more) -> dict:
    """The sensor board with its chip in no net."""
    spec = sensor(put("U1", **more))
    for row in spec["nets"]:
        row["nodes"] = [n for n in row["nodes"] if n[0] != "U1"]
    return spec


def _check(spec: dict) -> dict:
    return check_spec(spec, forecast=False)


def _of(got: dict, rule: str) -> list[dict]:
    return [f for f in got["findings"] if f["rule"] == rule]


def test_without_the_field_the_part_keeps_its_warning():
    got = _check(_loose())
    assert (got["ok"], got["verdict"], got["waivers"]) == (True, "pass", [])
    (row,) = _of(got, "structure.part_in_no_net")
    assert row["severity"] == "warning" and '"unwired"' in row["message"]


def test_a_reason_makes_it_a_waiver():
    got = _check(_loose(unwired=WHY))
    assert got["ok"] is True and got["verdict"] == "pass_with_waivers"
    assert got["waivers"] == [{"field": "unwired", "ref": "U1", "pin": None, "reason": WHY}]
    assert not _of(got, "structure.part_in_no_net")


def test_the_other_loose_parts_are_still_named():
    spec = _loose(unwired=WHY)
    spec["parts"].append({**next(p for p in spec["parts"] if p["ref"] == "U1"), "ref": "U9"})
    del spec["parts"][-1]["unwired"]
    (row,) = _of(_check(spec), "structure.part_in_no_net")
    assert row["refs"] == ["U9"]


@pytest.mark.parametrize("blank", ["", "  \t"])
def test_an_empty_reason_waives_nothing(blank):
    got = _check(_loose(unwired=blank))
    assert (got["verdict"], got["waivers"]) == ("pass", [])
    (row,) = _of(got, "structure.part_in_no_net")
    assert "gives no reason" in row["message"]


@pytest.mark.parametrize("value", [True, 1, ["a spare"]])
def test_a_reason_is_a_text(value):
    with pytest.raises(ValueError, match="unwired must be a text"):
        parse_spec(_loose(unwired=value))
    assert _check(_loose(unwired=value))["verdict"] == "fail"


@pytest.mark.parametrize("why", [WHY, ""])
def test_a_part_that_is_in_a_net_cannot_say_so(why):
    spec = sensor(put("U1", unwired=why))
    with pytest.raises(ValueError, match='U1 says "unwired" and is in net'):
        parse_spec(spec)
    got = _check(spec)
    (row,) = _of(got, "structure.unwired_part_in_net")
    assert row["severity"] == "error" and row["refs"] == ["U1"] and "GND" in row["nets"]
    assert (got["verdict"], got["waivers"]) == ("fail", [])


def test_a_pin_declared_open_is_a_waiver_too():
    got = _check(sensor(cut("U1", "8"), put("U1", no_connect={"8": WHY})))
    assert got["verdict"] == "pass_with_waivers"
    assert got["waivers"] == [{"field": "no_connect", "ref": "U1", "pin": "8", "reason": WHY}]
    bare = _check(sensor(cut("U1", "8"), put("U1", no_connect=["8"])))
    assert bare["verdict"] == "pass_with_waivers" and bare["waivers"][0]["reason"] == ""


def test_an_error_outweighs_a_waiver():
    got = _check(sensor(cut("U1", "8", "1"), put("U1", no_connect={"8": WHY})))
    assert got["ok"] is False and got["verdict"] == "fail" and len(got["waivers"]) == 1


def test_who_reads_the_verdict_says_so_and_not_clean():
    """The line of the command, its exit code and the ``assessment`` block."""
    plain, waived = _check(sensor()), _check(_loose(unwired=WHY))
    assert verdict.judge("check_spec", plain)[0] == "CLEAN"
    assert assessment.assess("check_spec", plain)["verdict"] == "clean"
    word, why, code = verdict.judge("check_spec", waived)
    assert (word, code) == ("PASS WITH WAIVERS", verdict.CLEAN)
    assert "U1" in why and WHY in why
    assert assessment.assess("check_spec", waived)["verdict"] == "pass_with_waivers"
    failed = _check(sensor(cut("U1", "1"), put("U1", no_connect={"1x": WHY})))
    assert verdict.judge("check_spec", failed)[0] == "FINDINGS"


def test_the_script_still_exits_0(tmp_path, capsys):
    path = tmp_path / "s.json"
    path.write_text(json.dumps(_loose(unwired=WHY)))
    assert main([str(path)]) == 0
    assert json.loads(capsys.readouterr().out)["verdict"] == "pass_with_waivers"


@needs_kicad
@pytest.mark.parametrize("why", [None, WHY])
def test_the_build_lists_the_waiver_and_drops_the_warning(why, tmp_path):
    res = build_project(_loose(**({"unwired": why} if why else {})), tmp_path, project_name="p")
    assert res["ok"] is True and res["sheet_layout"]["drawn_by"] == "rule"
    told = [w for w in res["warnings"] if "no supply" in w]
    if why is None:
        assert len(told) == 1 and "waivers" not in res["spec_check"]
        return
    assert told == [] and res["spec_check"]["verdict"] == "pass_with_waivers"
    assert res["spec_check"]["waivers"][0]["reason"] == WHY
    assert "waivers: 1" in verdict.judge("build_project", res)[1]
