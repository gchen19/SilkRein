"""SR-2740 — ``on_escaping_models="strip"``: export a 3D copy with the
workspace-escaping ``(model …)`` nodes removed instead of refusing (SR-2699).

Driven through the MCP seam (``server.mcp._tool_manager.call_tool``) with
``KiCadCli._run`` recording the board kicad-cli would have loaded, so each test
can read the exact copy that was exported.
"""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

import kicad_mcp.server as server
from kicad_mcp import sexpr, workspace
from kicad_mcp.cli import CliResult, KiCadCli
from kicad_mcp.threed.model_strip import strip_model_nodes

_FP = """\t(footprint "Resistor_SMD:R_0603_1608Metric"
\t\t(layer "F.Cu")
\t\t(at {x} 50)
\t\t(property "Reference" "{ref}" (at 0 0 0) (layer "F.SilkS"))
\t\t(pad "1" smd rect (at -0.8 0) (size 0.8 0.9) (layers "F.Cu"))
\t\t(model "{model}" (offset (xyz 0 0 0)) (scale (xyz 1 1 1)) (rotate (xyz 0 0 0)))
\t)
"""

_LIB = "${KICAD10_3DMODEL_DIR}/Resistor_SMD.3dshapes/R_0603_1608Metric.step"


def _call(name, args):
    return asyncio.run(server.mcp._tool_manager.call_tool(name, args))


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


def _board(root: Path, models: dict[str, str]) -> Path:
    pcb = root / "b.kicad_pcb"
    fps = "".join(_FP.format(ref=r, model=m, x=100 + 5 * i)
                  for i, (r, m) in enumerate(models.items()))
    pcb.write_text("(kicad_pcb\n\t(version 20241229)\n\t(generator \"test\")\n"
                   "\t(layers (0 \"F.Cu\" signal) (31 \"B.Cu\" signal))\n"
                   + fps + ")\n")
    return pcb


def _models(board_text: str) -> dict[str, list[str]]:
    out = {}
    for fp in sexpr.find_all(sexpr.loads(board_text), "footprint"):
        ref = next(p[2] for p in sexpr.find_all(fp, "property") if p[1] == "Reference")
        out[ref] = [str(m[1]) for m in sexpr.find_all(fp, "model")]
    return out


def _export(pcb: Path, root: Path, **kw) -> dict:
    return _call("export_pcb_3d", {"pcb_path": str(pcb),
                                   "out_file": str(root / "out.step"), **kw})


# --- default stays the refusal ----------------------------------------------

def test_default_still_refuses(ws):
    root, outside, runs = ws
    pcb = _board(root, {"R1": str(outside / "secret.step")})
    res = _export(pcb, root)
    assert res["ok"] is False and res["error"] == "ModelPathRefused", res
    assert "footprint R1" in res["reason"], res
    assert runs == []


def test_explicit_refuse_is_the_default(ws):
    root, _, runs = ws
    pcb = _board(root, {"R1": "/tmp/x.step"})
    res = _export(pcb, root, on_escaping_models="refuse")
    assert res["error"] == "ModelPathRefused" and runs == [], res


def test_unknown_mode_is_rejected(ws):
    root, _, runs = ws
    pcb = _board(root, {"R1": "/tmp/x.step"})
    res = _export(pcb, root, on_escaping_models="ignore")
    assert res["ok"] is False and "on_escaping_models" in str(res), res
    assert runs == []


# --- the opt-in -------------------------------------------------------------

def test_strip_exports_a_copy_and_lists_every_stripped_model(ws):
    root, outside, runs = ws
    pcb = _board(root, {
        "R1": str(outside / "secret.step"),
        "R2": "${KIPRJMOD}/../outside/secret.step",
        "R3": _LIB,
        "R4": "/tmp/x.step",
    })
    original = pcb.read_text()
    res = _export(pcb, root, on_escaping_models="strip")
    assert res["ok"] is True, res
    stripped = res["stripped_models"]
    assert sorted(s["ref"] for s in stripped) == ["R1", "R2", "R4"], stripped
    assert {s["path"] for s in stripped} == {
        str(outside / "secret.step"), "${KIPRJMOD}/../outside/secret.step",
        "/tmp/x.step"}
    assert all(s["reason"] for s in stripped)
    # kicad-cli was handed a temp copy, never the user's board ...
    assert len(runs) == 1
    exported = Path(runs[0]["args"][3])
    assert exported != pcb and root not in exported.parents
    assert not exported.exists()                 # temp dir cleaned up
    # ... with exactly the escaping models gone and the library model kept
    assert _models(runs[0]["board"]) == {"R1": [], "R2": [], "R3": [_LIB], "R4": []}
    # the user's file is untouched
    assert pcb.read_text() == original


def test_strip_keeps_in_workspace_models_pinned_to_the_board_dir(ws):
    root, outside, runs = ws
    pcb = _board(root, {
        "R1": "${KIPRJMOD}/models/r.step",
        "R2": "models/r.step",
        "R3": "kicad-embed://r.step",
        "R4": str(outside / "secret.step"),
    })
    res = _export(pcb, root, on_escaping_models="strip")
    assert res["ok"] is True, res
    assert [s["ref"] for s in res["stripped_models"]] == ["R4"]
    kept = _models(runs[0]["board"])
    # board-relative paths now name the same file from the temp dir
    assert kept["R1"] == [str(root / "models" / "r.step")]
    assert kept["R2"] == [str(root / "models" / "r.step")]
    assert kept["R3"] == ["kicad-embed://r.step"]
    assert kept["R4"] == []


def test_strip_with_nothing_escaping_exports_the_original(ws):
    root, _, runs = ws
    pcb = _board(root, {"R1": "${KIPRJMOD}/models/r.step", "R2": _LIB})
    res = _export(pcb, root, on_escaping_models="strip")
    assert res["ok"] is True and res["stripped_models"] == [], res
    assert Path(runs[0]["args"][3]) == pcb


def test_strip_without_a_root_strips_nothing(ws, monkeypatch):
    root, _, runs = ws
    monkeypatch.delenv(workspace.ENV_VAR)
    pcb = _board(root, {"R1": "/tmp/x.step"})
    res = _export(pcb, root, on_escaping_models="strip")
    assert res["ok"] is True and res["stripped_models"] == [], res
    assert Path(runs[0]["args"][3]) == pcb


def test_refuse_result_carries_no_stripped_key(ws):
    root, _, _ = ws
    pcb = _board(root, {"R1": _LIB})
    res = _export(pcb, root)
    assert res["ok"] is True and "stripped_models" not in res, res


# --- the text-level strip ---------------------------------------------------

def test_strip_ignores_model_text_inside_strings(tmp_path):
    text = ('(footprint "x" (property "Note" "(model \\"/tmp/x.step\\")")\n'
            '\t\t(model "/tmp/x.step" (offset (xyz 0 0 0)))\n)')
    out, removed = strip_model_nodes(text, {"/tmp/x.step"}, tmp_path)
    assert removed == 1
    assert out == '(footprint "x" (property "Note" "(model \\"/tmp/x.step\\")")\n)'
