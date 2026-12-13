"""SR-2550 (c) — ``build_project`` says when an area array's escape does not fit.

``report_bga_escape`` answered a caller that asked; a caller that only ran
``build_project`` got a board with a ball field no dogbone via fits and no word
of it. The build now carries the same report's summary as ``bga_escape`` and its
located messages in ``warnings`` — and emits exactly what it emitted before.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.authoring import project_builder as pb
from kicad_mcp.authoring.pcb import bga_escape_build
from kicad_mcp.authoring.pcb.bga_escape import report_bga_escape, summarize

from .test_bga_escape_2550 import _UFBGA81, _coupon_spec, _stock

_FX = Path(__file__).resolve().parent / "datasets" / "bga_2549"
_needs = pytest.mark.skipif(not _stock(), reason="KiCad stock libraries / kicad-cli not installed")


def _build(spec: dict, tmp: Path, name: str) -> dict:
    res = pb.build_project(spec, tmp, project_name=name, schematic=False)
    assert res["ok"], res.get("error")
    return res


def _escape_warnings(res: dict) -> list[str]:
    return [w for w in res["warnings"] if w.startswith(bga_escape_build.PREFIX)]


@_needs
@pytest.mark.parametrize("name, profile, n_warnings, verdict", [
    ("bga100_stm32f103", "jlcpcb_4layer", 3, "needs_via_in_pad"),
    ("bga216_stm32f429_sdram", "jlcpcb_6layer", None, "needs_via_in_pad"),
    ("ufbga81_stm32u073_hdi", "jlcpcb_hdi_6layer", None, "needs_via_in_pad"),
])
def test_the_2549_fixtures_carry_the_escape_verdict(name, profile, n_warnings, verdict, tmp_path):
    spec = json.loads((_FX / f"{name}.spec.json").read_text())
    res = _build(spec, tmp_path, name)
    esc = res["bga_escape"]
    assert esc["checked"] and esc["fab_profile"] == profile
    (part,) = esc["parts"]
    assert part["ref"] == "U1" and part["verdict"] == verdict
    # the build's copy IS report_bga_escape's, run on the board it emitted
    full = report_bga_escape(res["files"]["pcb"], spec=spec)
    assert esc["warnings"] == full["warnings"] == summarize(full)["warnings"]
    assert esc["counts"] == full["counts"]
    msgs = _escape_warnings(res)
    assert msgs == [bga_escape_build.PREFIX + w["message"] for w in full["warnings"]]
    if n_warnings is not None:
        assert len(msgs) == n_warnings
    assert msgs and all("U1 (" in m for m in msgs)
    json.dumps(esc)


@_needs
def test_the_lfbga100_warning_names_the_rule_and_the_profile_that_fits(tmp_path):
    spec = json.loads((_FX / "bga100_stm32f103.spec.json").read_text())
    res = _build(spec, tmp_path, "bga100")
    (w,) = [w for w in res["bga_escape"]["warnings"] if w.get("net_class") == "Default"]
    assert (w["rule"], w["need_mm"], w["actual_mm"]) == ("clearance", 0.15, 0.0157)
    assert w["fix"]["fab_profile"] == "jlcpcb_hdi_6layer"
    (m,) = [m for m in _escape_warnings(res) if "net class Default" in m]
    assert "clearance needs 0.15" in m and "jlcpcb_hdi_6layer" in m


@_needs
def test_a_synthetic_blocked_field_is_named_and_the_board_is_unchanged(tmp_path, monkeypatch):
    """UFBGA-81 (0.5 mm) on the standard 4-layer profile: neither a dogbone nor a
    via-in-pad fits. The build says so, and the board it writes is the board it
    wrote without the note."""
    spec, balls = _coupon_spec(_UFBGA81, "jlcpcb_4layer", 4, None)
    res = _build(spec, tmp_path / "with", "coupon")
    esc = res["bga_escape"]
    (part,) = esc["parts"]
    assert part["verdict"] == "blocked" and set(balls.values()) <= set(part["blocked"])
    assert esc["counts"]["blocked_parts"] == 1
    msgs = _escape_warnings(res)
    assert any("a dogbone via does not fit" in m and "via-in-pad does not fit either" in m
               for m in msgs), msgs

    monkeypatch.setattr(bga_escape_build, "build_escape_note", lambda *_a, **_k: None)
    bare = _build(spec, tmp_path / "without", "coupon")
    assert "bga_escape" not in bare and not _escape_warnings(bare)
    for kind in ("pcb", "pro"):
        assert (Path(res["files"][kind]).read_bytes()
                == Path(bare["files"][kind]).read_bytes()), kind


def test_a_board_without_an_area_array_gets_no_note(tmp_path):
    from kicad_mcp.authoring.pcb.toys import spec_buck
    res = _build(spec_buck(), tmp_path, "toy")
    assert "bga_escape" not in res and not _escape_warnings(res)


def test_a_report_that_cannot_run_is_said_not_raised(tmp_path, monkeypatch):
    from kicad_mcp.authoring.pcb import bga_escape

    def boom(*_a, **_k):
        raise RuntimeError("synthetic")
    monkeypatch.setattr(bga_escape, "report_bga_escape", boom)
    note = bga_escape_build.build_escape_note(tmp_path / "x.kicad_pcb", None)
    # SR-3328: an exception the report does not expect is a defect in the check,
    # and the record says so beside the reason it always carried.
    assert note.pop("check_error")["type"] == "RuntimeError"
    assert note == {"checked": False, "reason": "RuntimeError: synthetic"}
    pcb_result: dict = {"warnings": ["w0"]}
    monkeypatch.setattr(bga_escape_build, "build_escape_note", lambda *_a, **_k: note)
    bga_escape_build.note_bga_escape(pcb_result, tmp_path / "x.kicad_pcb", None)
    assert pcb_result["bga_escape"] == note
    assert pcb_result["warnings"] == ["w0", "bga_escape: not checked (RuntimeError: synthetic)"]


@_needs
def test_the_mcp_build_project_tool_carries_it(tmp_path):
    from .test_bga_escape_2550 import _call
    spec = json.loads((_FX / "bga100_stm32f103.spec.json").read_text())
    res = _call("build_project", {"spec": spec, "out_dir": str(tmp_path),
                                  "project_name": "bga100", "schematic": False})
    assert res["ok"], res.get("reason")
    assert res["bga_escape"]["parts"][0]["verdict"] == "needs_via_in_pad"
    assert len(_escape_warnings(res)) == len(res["bga_escape"]["warnings"]) == 3
