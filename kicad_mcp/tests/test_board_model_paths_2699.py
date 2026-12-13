"""SR-2699 — a board's ``(model …)`` paths may not pull files from outside
``KICAD_MCP_WORKSPACE_ROOT`` into a kicad-cli 3D export.

kicad-cli resolves the paths itself, so the server scans the board before
every 3D export (``KiCadCli.export_pcb_3d``, behind ``export_pcb_3d``,
``export_fab_package``'s STEP and ``export(kinds=["step"])``) and refuses by
footprint ref + path. Driven through the MCP seam
(``server.mcp._tool_manager.call_tool``).
"""
from __future__ import annotations

import asyncio
import shutil
from pathlib import Path

import pytest

import kicad_mcp.server as server
from kicad_mcp import workspace
from kicad_mcp.cli import CliResult, KiCadCli
from kicad_mcp.threed.model_scan import (
    ModelPathRefused,
    board_model_refusals,
    refuse_escaping_models,
)

_BOARD = """(kicad_pcb
\t(version 20241229)
\t(generator "test")
\t(layers (0 "F.Cu" signal) (31 "B.Cu" signal) (44 "Edge.Cuts" user))
\t(footprint "Resistor_SMD:R_0603_1608Metric"
\t\t(layer "F.Cu")
\t\t(at 100 50)
\t\t(property "Reference" "R7" (at 0 0 0) (layer "F.SilkS"))
\t\t(pad "1" smd rect (at -0.8 0) (size 0.8 0.9) (layers "F.Cu"))
\t\t(model "{model}" (offset (xyz 0 0 0)) (scale (xyz 1 1 1)) (rotate (xyz 0 0 0)))
\t)
)
"""


def _call(name, args):
    return asyncio.run(server.mcp._tool_manager.call_tool(name, args))


@pytest.fixture
def ws(tmp_path, monkeypatch):
    """``(root, outside)``; ``KiCadCli._run`` records instead of running."""
    root, outside = tmp_path / "ws", tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    (outside / "secret.step").write_text("ISO-10303-21; SECRET")
    runs: list[tuple] = []

    def fake_run(self, *args):
        runs.append(args)
        return CliResult(returncode=0, stdout="", stderr="", command=list(args))
    monkeypatch.setattr(KiCadCli, "_run", fake_run)
    return root, outside, runs


def _board(root: Path, model: str) -> Path:
    pcb = root / "b.kicad_pcb"
    pcb.write_text(_BOARD.format(model=model))
    return pcb


# --- the acceptance: through the MCP seam -----------------------------------

def test_export_pcb_3d_refuses_tmp_model_naming_ref_and_path(ws, monkeypatch):
    root, _, runs = ws
    monkeypatch.setenv(workspace.ENV_VAR, str(root))
    pcb = _board(root, "/tmp/x.step")
    res = _call("export_pcb_3d", {"pcb_path": str(pcb),
                                  "out_file": str(root / "out.step")})
    assert res["ok"] is False and res["error"] == "ModelPathRefused", res
    assert "footprint R7" in res["reason"] and "'/tmp/x.step'" in res["reason"], res
    assert runs == []                     # kicad-cli never ran


def test_without_a_root_the_export_is_unchanged(ws, monkeypatch):
    root, _, runs = ws
    monkeypatch.delenv(workspace.ENV_VAR, raising=False)
    pcb = _board(root, "/tmp/x.step")
    res = _call("export_pcb_3d", {"pcb_path": str(pcb),
                                  "out_file": str(root / "out.step")})
    assert "error" not in res, res
    assert len(runs) == 1 and runs[0][:3] == ("pcb", "export", "step")


def test_export_kinds_step_is_refused_too(ws, monkeypatch):
    root, outside, runs = ws
    monkeypatch.setenv(workspace.ENV_VAR, str(root))
    pcb = _board(root, str(outside / "secret.step"))
    res = _call("export", {"project_path": str(pcb), "out_dir": str(root / "o"),
                           "kinds": ["step"]})
    assert res["ok"] is False and res["error"] == "ModelPathRefused", res
    assert "R7" in res["reason"] and "secret.step" in res["reason"]
    assert runs == []


# --- what is refused / allowed ----------------------------------------------

def _refused(root: Path, model: str) -> list[dict]:
    return board_model_refusals(_board(root, model))


@pytest.mark.parametrize("model", [
    "${KICAD10_3DMODEL_DIR}/../../../../../../../../tmp/x.step",
    "${KIPRJMOD}/../outside/secret.step",
    "../outside/secret.step",
    "${SURELY_UNSET_VAR_2699}/x.step",
])
def test_escaping_paths_are_refused(ws, monkeypatch, model):
    root, _, _ = ws
    monkeypatch.setenv(workspace.ENV_VAR, str(root))
    monkeypatch.delenv("SURELY_UNSET_VAR_2699", raising=False)
    bad = _refused(root, model)
    assert [b["ref"] for b in bad] == ["R7"] and bad[0]["path"] == model, bad


def test_symlink_in_the_workspace_pointing_out_is_refused(ws, monkeypatch):
    root, outside, _ = ws
    monkeypatch.setenv(workspace.ENV_VAR, str(root))
    (root / "m.step").symlink_to(outside / "secret.step")
    assert _refused(root, "${KIPRJMOD}/m.step")


@pytest.mark.parametrize("model", [
    "${KIPRJMOD}/models/r.step",
    "models/r.step",
    "${KICAD10_3DMODEL_DIR}/Resistor_SMD.3dshapes/R_0603_1608Metric.step",
    "kicad-embed://r.step",
])
def test_workspace_and_library_models_are_allowed(ws, monkeypatch, model):
    root, _, runs = ws
    monkeypatch.setenv(workspace.ENV_VAR, str(root))
    pcb = _board(root, model)
    assert board_model_refusals(pcb) == []
    KiCadCli.export_pcb_3d(KiCadCli.__new__(KiCadCli), pcb, root / "o.step")
    assert len(runs) == 1


def test_model_dir_var_unresolvable_on_this_box_still_allowed(ws, monkeypatch):
    """No detected 3D dir and the var unset: kicad-cli resolves it from its own
    install, and a plain relative remainder cannot climb out of it."""
    root, _, _ = ws
    monkeypatch.setenv(workspace.ENV_VAR, str(root))
    monkeypatch.delenv("KICAD10_3DMODEL_DIR", raising=False)
    from kicad_mcp import kicad_install
    monkeypatch.setattr(kicad_install, "detect_kicad_3dmodel_dir", lambda: None)
    assert _refused(root, "${KICAD10_3DMODEL_DIR}/Resistor_SMD.3dshapes/R.step") == []
    assert _refused(root, "${KICAD10_3DMODEL_DIR}/../x.step")


def test_unscannable_board_is_refused_under_a_root(ws, monkeypatch):
    root, _, _ = ws
    monkeypatch.setenv(workspace.ENV_VAR, str(root))
    pcb = root / "bad.kicad_pcb"
    pcb.write_text("(kicad_pcb (footprint")
    with pytest.raises(ModelPathRefused, match="could not scan"):
        refuse_escaping_models(pcb)


# --- export_fab_package (real kicad-cli) ------------------------------------

@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")
def test_export_fab_package_reports_the_refused_step(tmp_path, monkeypatch):
    root = tmp_path / "ws"
    root.mkdir()
    monkeypatch.setenv(workspace.ENV_VAR, str(root))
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
    pcb.write_text(head + '(model "/tmp/x.step' + tail[tail.index('"'):])
    res = _call("export_fab_package", {"project": str(root / "p" / "p.kicad_pro"),
                                       "out_dir": str(root / "fab")})
    assert res["ok"] is False, res
    errs = " ".join(res["errors"])
    assert "export_pcb_3d" in errs and "footprint R1" in errs and "/tmp/x.step" in errs
    assert not (root / "fab" / "board.step").exists()
