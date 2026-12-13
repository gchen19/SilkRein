"""SR-2789 — ``on_escaping_models`` reaches the other two 3D export paths:
``export(kinds=["step"])`` and ``export_fab_package``'s STEP (SR-2740 added it to
``export_pcb_3d`` only).

Driven through the MCP seam (``server.mcp._tool_manager.call_tool``). The
``export`` tests record the board kicad-cli would have loaded; the fab tests run
the real kicad-cli on a one-resistor build.
"""
from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path

import pytest

import kicad_mcp.server as server
from kicad_mcp import sexpr, workspace
from kicad_mcp.cli import CliResult, KiCadCli

_BOARD = """(kicad_pcb
\t(version 20241229)
\t(generator "test")
\t(layers (0 "F.Cu" signal) (31 "B.Cu" signal))
\t(footprint "Resistor_SMD:R_0603_1608Metric"
\t\t(layer "F.Cu")
\t\t(at 100 50)
\t\t(property "Reference" "R7" (at 0 0 0) (layer "F.SilkS"))
\t\t(pad "1" smd rect (at -0.8 0) (size 0.8 0.9) (layers "F.Cu"))
\t\t(model "{model}" (offset (xyz 0 0 0)) (scale (xyz 1 1 1)) (rotate (xyz 0 0 0)))
\t)
)
"""
_LIB = "${KICAD10_3DMODEL_DIR}/Resistor_SMD.3dshapes/R_0603_1608Metric.step"


def _call(name, args):
    return asyncio.run(server.mcp._tool_manager.call_tool(name, args))


def _model_paths(board_text: str) -> list[str]:
    return [str(m[1]) for m in sexpr.find_all(sexpr.loads(board_text), "model")]


# --- export(kinds=["step"]) -------------------------------------------------

@pytest.fixture
def ws(tmp_path, monkeypatch):
    """``(root, outside, runs)`` under a workspace root; each run records the
    kicad-cli args and the text of the board it was handed."""
    root, outside = tmp_path / "ws", tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    (outside / "secret.step").write_text("ISO-10303-21; SECRET")
    monkeypatch.setenv(workspace.ENV_VAR, str(root))
    runs: list[dict] = []

    def fake_run(self, *args):
        runs.append({"args": args, "board": Path(args[3]).read_text()})
        return CliResult(returncode=0, stdout="", stderr="", command=list(args))
    monkeypatch.setattr(KiCadCli, "_run", fake_run)
    return root, outside, runs


def _export(root: Path, model: str, **kw) -> dict:
    pcb = root / "b.kicad_pcb"
    pcb.write_text(_BOARD.format(model=model))
    return _call("export", {"project_path": str(pcb), "out_dir": str(root / "o"),
                            "kinds": ["step"], **kw})


def test_export_step_default_still_refuses(ws):
    root, outside, runs = ws
    res = _export(root, str(outside / "secret.step"))
    assert res["ok"] is False and res["error"] == "ModelPathRefused", res
    assert runs == []


def test_export_step_strip_exports_a_copy_without_the_model(ws):
    root, outside, runs = ws
    secret = str(outside / "secret.step")
    res = _export(root, secret, on_escaping_models="strip")["step"]
    assert res["ok"] is True, res
    assert [(s["ref"], s["path"]) for s in res["stripped_models"]] == [("R7", secret)]
    assert len(runs) == 1 and runs[0]["args"][:3] == ("pcb", "export", "step")
    assert Path(runs[0]["args"][3]) != root / "b.kicad_pcb"
    assert _model_paths(runs[0]["board"]) == []
    assert secret in (root / "b.kicad_pcb").read_text()      # user's file intact


def test_export_step_strip_with_nothing_escaping(ws):
    root, _, runs = ws
    res = _export(root, _LIB, on_escaping_models="strip")["step"]
    assert res["ok"] is True and res["stripped_models"] == [], res
    assert Path(runs[0]["args"][3]) == root / "b.kicad_pcb"


def test_export_step_refuse_result_has_no_stripped_key(ws):
    root, _, _ = ws
    res = _export(root, _LIB)["step"]
    assert res["ok"] is True and "stripped_models" not in res, res


def test_export_step_unknown_mode_is_rejected(ws):
    root, _, runs = ws
    res = _export(root, _LIB, on_escaping_models="ignore")
    assert res["ok"] is False and "on_escaping_models" in str(res), res
    assert runs == []


# --- export_fab_package (real kicad-cli) ------------------------------------

def _fab_project(root: Path, model: str) -> Path:
    spec = {"parts": [{"ref": "R1", "value": "1k", "footprint": "0603",
                       "symbol": "Device:R", "at_mm": [100, 50]}],
            "nets": [{"name": "A", "nodes": [["R1", "1"]]},
                     {"name": "B", "nodes": [["R1", "2"]]}]}
    built = _call("build_project", {"spec": spec, "out_dir": str(root / "p"),
                                    "project_name": "p"})
    assert built.get("ok") is not False, built
    pcb = root / "p" / "p.kicad_pcb"
    text = pcb.read_text()
    assert "(model " in text, "fixture expects the emitter to attach a 3D model"
    head, _, tail = text.partition('(model "')
    pcb.write_text(head + f'(model "{model}' + tail[tail.index('"'):])
    return root / "p" / "p.kicad_pro"


def _fab(tmp_path, monkeypatch, model: str, **kw) -> tuple[dict, dict, Path]:
    root = tmp_path / "ws"
    root.mkdir()
    monkeypatch.setenv(workspace.ENV_VAR, str(root))
    pro = _fab_project(root, model)
    res = _call("export_fab_package", {"project": str(pro),
                                       "out_dir": str(root / "fab"), **kw})
    manifest = json.loads((root / "fab" / "manifest.json").read_text())
    return res, manifest, root


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")
def test_fab_strip_ships_the_step_and_reports_the_stripped_model(tmp_path, monkeypatch):
    res, manifest, root = _fab(tmp_path, monkeypatch, "/tmp/x.step",
                               on_escaping_models="strip")
    assert not [e for e in res["errors"] if "export_pcb_3d" in e], res["errors"]
    want = [("R1", "/tmp/x.step")]
    assert [(s["ref"], s["path"]) for s in res["stripped_models"]] == want, res
    assert [(s["ref"], s["path"]) for s in manifest["stripped_models"]] == want
    assert any("stripped_models" in w for w in res["warnings"]), res["warnings"]
    assert (root / "fab" / "board.step").is_file()
    assert any(f["path"].endswith("board.step") and f["category"] == "3d"
               for f in manifest["files"]), manifest["files"]
    assert "/tmp/x.step" in (root / "p" / "p.kicad_pcb").read_text()


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")
def test_fab_default_refuse_carries_no_stripped_key(tmp_path, monkeypatch):
    res, manifest, _ = _fab(tmp_path, monkeypatch, _LIB)
    assert not [e for e in res["errors"] if "export_pcb_3d" in e], res["errors"]
    assert "stripped_models" not in res and "stripped_models" not in manifest
