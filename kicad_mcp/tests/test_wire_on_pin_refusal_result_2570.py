"""SR-2570 — a ``strict_wire_on_pin`` refusal is data, not a traceback.

The TFBGA-216 fixture was refused after 104 minutes, and the MCP tool call ended in
the ``ValueError`` alone: no list of the 20 rakes, no coordinates, no word that the
board and the sheet were already on disk. What is held here, none of it needing
KiCad:

* the scan raises :class:`EmitBlockRefusal`, which is still a ``ValueError`` with the
  message it always had (library callers and ``pytest.raises(ValueError)`` unchanged),
  and carries every rake with its location;
* ``build_project`` fills in the files the build left behind before it re-raises;
* the MCP tool turns the refusal into ``{ok: False, refused: True, ...}`` and still
  reports the build's cost on it.
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from kicad_mcp import server
from kicad_mcp.authoring import emit_scans
from kicad_mcp.authoring.emit_scans import EmitBlockRefusal
from kicad_mcp.authoring.project_builder import _files_left


def _rake(n: int) -> SimpleNamespace:
    from kicad_mcp.authoring.sch.boundary_score import ViolationKind
    return SimpleNamespace(kind=ViolationKind.WIRE_OVER_PIN_STUB,
                           description=f"wire '' rakes pin stub 'U1.C{n}'",
                           location=(10.0 + n, 20.0))


@pytest.fixture
def raking_sheet(tmp_path, monkeypatch):
    """A sheet the scorer reads as three rakes, without scoring a real file."""
    (tmp_path / "p.kicad_sch").write_text("(kicad_sch)")
    monkeypatch.setattr(
        "kicad_mcp.authoring.sch.boundary_score.score_schematic",
        lambda path, **kw: SimpleNamespace(lethal=[_rake(n) for n in (1, 2, 3)]))
    return tmp_path


def test_the_scan_refuses_with_every_rake_and_its_location(raking_sheet):
    with pytest.raises(EmitBlockRefusal) as info:
        emit_scans._scan_lethal_wire_on_pin(raking_sheet, strict_wire_on_pin=True)
    exc = info.value
    assert isinstance(exc, ValueError)                      # the old contract holds
    assert "3 LETHAL wire-on-pin" in str(exc) and "U1.C1" in str(exc)
    assert exc.gate == "strict_wire_on_pin" and exc.stage == "lethal_wire_on_pin"
    assert [it["location"] for it in exc.items] == [(11.0, 20.0), (12.0, 20.0),
                                                   (13.0, 20.0)]
    assert {it["sheet"] for it in exc.items} == {"p.kicad_sch"}


def test_report_only_returns_the_same_items(raking_sheet):
    items = emit_scans._scan_lethal_wire_on_pin(raking_sheet, strict_wire_on_pin=False)
    assert len(items) == 3


def test_the_result_shape(raking_sheet):
    with pytest.raises(EmitBlockRefusal) as info:
        emit_scans._scan_lethal_wire_on_pin(raking_sheet, strict_wire_on_pin=True)
    info.value.files = {"sch": str(raking_sheet / "p.kicad_sch")}
    res = info.value.as_result()
    assert res["ok"] is False and res["refused"] is True
    assert res["gate"] == "strict_wire_on_pin" and res["stage"] == "lethal_wire_on_pin"
    assert res["violation_count"] == 3 and len(res["lethal_wire_on_pin"]) == 3
    assert res["error"] == str(info.value)
    assert res["files"] == {"sch": str(raking_sheet / "p.kicad_sch")}


def test_files_left_names_only_what_is_on_disk(tmp_path):
    for name in ("p.kicad_pro", "p.kicad_sch", "p.kicad_pcb"):
        (tmp_path / name).write_text("x")
    board = SimpleNamespace(pro_result={"path": str(tmp_path / "p.kicad_pro")},
                            pcb_result={"path": str(tmp_path / "p.kicad_pcb")},
                            dru_path=tmp_path / "p.kicad_dru")       # never written
    files = _files_left(board, sch=str(tmp_path / "p.kicad_sch"),
                        lock=str(tmp_path / "p.kicad_mcp.lock.json"))
    assert files == {"pro": str(tmp_path / "p.kicad_pro"),
                     "sch": str(tmp_path / "p.kicad_sch"),
                     "pcb": str(tmp_path / "p.kicad_pcb"),
                     "lock": None, "dru": None}
    multi = _files_left(board, sch=str(tmp_path / "p.kicad_sch"),
                        sub_sheets=[str(tmp_path / "p.kicad_sch"), str(tmp_path / "x")])
    assert multi["sub_sheets"] == [str(tmp_path / "p.kicad_sch")]


def test_the_mcp_tool_returns_the_refusal_as_a_result(tmp_path, monkeypatch):
    def _refuse(spec, out_dir, **kwargs):
        exc = EmitBlockRefusal("build_project: 1 LETHAL wire-on-pin ...",
                               gate="strict_wire_on_pin", stage="lethal_wire_on_pin",
                               items=[{"sheet": "p.kicad_sch", "description": "d",
                                       "location": (1.0, 2.0)}])
        exc.files = {"sch": "p.kicad_sch"}
        raise exc

    monkeypatch.setattr("kicad_mcp.tools.authoring._build_project", _refuse)
    res = server.build_project({"parts": [], "nets": []}, str(tmp_path / "p"))
    assert res["ok"] is False and res["refused"] is True
    assert res["lethal_wire_on_pin"][0]["location"] == (1.0, 2.0)
    assert res["files"] == {"sch": "p.kicad_sch"}
    assert "build_s" in res                     # SR-1865's cost rides on a refusal too


def test_the_mcp_tool_still_raises_other_errors(tmp_path, monkeypatch):
    def _boom(spec, out_dir, **kwargs):
        msg = "strict_net_merge refusal stays an exception"
        raise ValueError(msg)

    monkeypatch.setattr("kicad_mcp.tools.authoring._build_project", _boom)
    with pytest.raises(ValueError, match="stays an exception"):
        server.build_project({"parts": [], "nets": []}, str(tmp_path / "p"))


def test_the_tool_docstring_says_a_refusal_is_a_result():
    doc = server.build_project.__doc__ or ""
    assert "``ok: False, refused: True`` is a refusal" in doc


def test_a_real_build_names_the_files_it_left(tmp_path, monkeypatch):
    """The wiring through ``build_project``: a refusal from the real scan seam, on a real
    build, comes back from the tool with the four files the build wrote."""
    import json

    spec_path = (Path(__file__).parent / "datasets" / "hand_authored_references"
                 / "mcu_reset_button" / "spec.json")
    if not spec_path.exists():
        pytest.skip("hand_authored_references corpus not available")

    def _refuse(out, strict):
        msg = "build_project: 1 LETHAL wire-on-pin (test)"
        raise EmitBlockRefusal(msg,
                               gate="strict_wire_on_pin", stage="lethal_wire_on_pin",
                               items=[{"sheet": "p.kicad_sch", "description": "d",
                                       "location": (0.0, 0.0)}])

    monkeypatch.setattr("kicad_mcp.authoring.project_builder_stages."
                        "_scan_lethal_wire_on_pin", _refuse)
    res = server.build_project(json.loads(spec_path.read_text()), str(tmp_path),
                               project_name="p", strict_footprints=False)
    assert res["ok"] is False and res["refused"] is True
    for key, suffix in (("pro", ".kicad_pro"), ("sch", ".kicad_sch"),
                        ("pcb", ".kicad_pcb"), ("lock", ".kicad_mcp.lock.json")):
        assert res["files"][key] == str(tmp_path / f"p{suffix}"), key
        assert Path(res["files"][key]).is_file(), key
