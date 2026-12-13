"""SR-2655 — a library id may not walk out of its library under
``KICAD_MCP_WORKSPACE_ROOT``.

Every resolver string-joins ``Lib:Name`` into ``<root>/<Lib>.pretty/<Name>
.kicad_mod`` (or ``.kicad_sym`` / ``.kicad_symdir``), and a spec is a dict
that SR-2605's argument table does not walk: ``footprint: "X:/tmp/evil"`` read
``/tmp/evil.kicad_mod`` and emitted it into the board. Driven through the MCP
seam (``server.mcp._tool_manager.call_tool``) and the resolvers directly.
"""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

import kicad_mcp.server as server
from kicad_mcp import workspace
from kicad_mcp.authoring import library_footprint, symbol_lib
from kicad_mcp.lib_id_policy import (
    LibIdRefused,
    check_lib_id,
    model_path_refusal,
    within_library,
)

MARK = "EVIL_SECRET_FP"
_KICAD_MOD = f"""(footprint "R_X"
\t(version 20241229)
\t(generator "test")
\t(layer "F.Cu")
\t(descr "{MARK}")
\t(attr smd)
\t(pad "1" smd roundrect (at -0.8 0) (size 0.8 0.9) (layers "F.Cu" "F.Paste" "F.Mask")
\t\t(roundrect_rratio 0.25))
\t(pad "2" smd roundrect (at 0.8 0) (size 0.8 0.9) (layers "F.Cu" "F.Paste" "F.Mask")
\t\t(roundrect_rratio 0.25))
)
"""


def _call(name, args):
    return asyncio.run(server.mcp._tool_manager.call_tool(name, args))


@pytest.fixture
def layout(tmp_path, monkeypatch):
    """``(root, outside, libroot)``: a workspace root; a sibling dir with
    ``evil.kicad_mod``; a footprint search root holding ``Good.pretty``."""
    root, outside, libroot = (tmp_path / n for n in ("ws", "outside", "libs"))
    for d in (root, outside, libroot / "Good.pretty"):
        d.mkdir(parents=True)
    (outside / "evil.kicad_mod").write_text(_KICAD_MOD)
    (libroot / "Good.pretty" / "R_X.kicad_mod").write_text(_KICAD_MOD.replace(MARK, "ok"))
    monkeypatch.setattr(library_footprint, "footprint_search_roots", lambda: [libroot])
    return root, outside, libroot


def _spec(fp, symbol="Device:R"):
    return {"parts": [{"ref": "R1", "value": "1k", "footprint": fp, "symbol": symbol,
                       "at_mm": [100, 50]},
                      {"ref": "R2", "value": "1k", "footprint": "0402",
                       "symbol": "Device:R", "at_mm": [110, 50]}],
            "nets": [{"name": "A", "nodes": [["R1", "1"], ["R2", "1"]]},
                     {"name": "GND", "nodes": [["R1", "2"], ["R2", "2"]]}]}


def _traversals(outside: Path) -> list[str]:
    evil = outside / "evil"
    return [f"X:{evil}",                                   # absolute item name
            "Good:" + "../" * 16 + str(evil).lstrip("/"),  # dotted traversal
            f"{outside}/evil:R_X"]                         # absolute library name


# --- through the MCP seam ---------------------------------------------------

@pytest.mark.parametrize("which", [0, 1, 2])
def test_build_project_refuses_a_traversing_footprint(layout, monkeypatch, which):
    root, outside, _ = layout
    monkeypatch.setenv(workspace.ENV_VAR, str(root))
    fp = _traversals(outside)[which]
    res = _call("build_project", {"spec": _spec(fp), "out_dir": str(root / "p"),
                                  "project_name": "p", "schematic": False})
    assert res["ok"] is False, res
    reason = str(res.get("reason") or res.get("error") or res)
    assert "parts[0] (R1) footprint" in reason and "footprint id" in reason, reason
    assert not (root / "p" / "p.kicad_pcb").exists() or \
        MARK not in (root / "p" / "p.kicad_pcb").read_text()


def test_without_a_root_the_resolution_is_unchanged(layout, monkeypatch):
    """Unset, ``X:/abs/evil`` still resolves where it always did (the fix is
    opt-in with the root, as SR-240's confinement is)."""
    _, outside, _ = layout
    monkeypatch.delenv(workspace.ENV_VAR, raising=False)
    path, _ = library_footprint.resolve_library_footprint_path(_traversals(outside)[0])
    assert path == outside / "evil.kicad_mod"


def test_a_plain_library_id_still_resolves_under_a_root(layout, monkeypatch):
    root, _, libroot = layout
    monkeypatch.setenv(workspace.ENV_VAR, str(root))
    path, _ = library_footprint.resolve_library_footprint_path("Good:R_X")
    assert path == libroot / "Good.pretty" / "R_X.kicad_mod"


def test_check_mount_agreement_refuses_too(layout, monkeypatch):
    root, outside, _ = layout
    monkeypatch.setenv(workspace.ENV_VAR, str(root))
    res = _call("check_mount_agreement", {"spec_or_project": _spec(_traversals(outside)[0])})
    assert res["ok"] is False and res["error"] == "LibIdRefused", res
    assert "footprint id" in res["reason"] and "absolute path" in res["reason"]


def test_build_project_refuses_a_traversing_symbol_id(tmp_path, monkeypatch):
    root = tmp_path / "ws"
    root.mkdir()
    monkeypatch.setenv(workspace.ENV_VAR, str(root))
    res = _call("build_project", {"spec": _spec("0402", symbol=f"{tmp_path}/evilsym:R"),
                                  "out_dir": str(root / "s"), "project_name": "s"})
    assert res["ok"] is False, res
    assert res.get("error") == "LibIdRefused", res
    assert "symbol id" in res["reason"] and "library name" in res["reason"]


# --- the resolvers directly ---------------------------------------------------

def test_symlinked_item_cannot_escape_its_library(layout, monkeypatch):
    root, outside, libroot = layout
    (libroot / "Good.pretty" / "link.kicad_mod").symlink_to(outside / "evil.kicad_mod")
    monkeypatch.setenv(workspace.ENV_VAR, str(root))
    with pytest.raises(LibIdRefused, match="outside its library"):
        library_footprint.resolve_library_footprint_path("Good:link")


def test_symbol_symdir_item_cannot_escape_its_library(tmp_path, monkeypatch):
    root = tmp_path / "ws"
    root.mkdir()
    symroot = tmp_path / "syms"
    (symroot / "L.kicad_symdir").mkdir(parents=True)
    (tmp_path / "secret.kicad_sym").write_text('(kicad_symbol_lib (symbol "S"))')
    (symroot / "L.kicad_symdir" / "S.kicad_sym").symlink_to(tmp_path / "secret.kicad_sym")
    monkeypatch.setenv(workspace.ENV_VAR, str(root))
    with pytest.raises(LibIdRefused, match="outside its library"):
        symbol_lib.extract_symbol_block("L:S", stock_library_root=symroot)
    with pytest.raises(LibIdRefused, match="carries a path separator"):
        symbol_lib.extract_symbol_block("L:../x", stock_library_root=symroot)


def test_kicad_builtin_backend_resolver_refuses(tmp_path, monkeypatch):
    from kicad_mcp.footprints.kicad_builtin import KicadBuiltinBackend
    monkeypatch.setenv(workspace.ENV_VAR, str(tmp_path))
    backend = KicadBuiltinBackend.__new__(KicadBuiltinBackend)
    backend._footprint_roots = [tmp_path]
    with pytest.raises(LibIdRefused):
        backend._resolve_footprint("X:/etc/passwd")


@pytest.mark.parametrize("lib_id,needle", [
    ("X:/abs/evil", "absolute path"),
    ("/abs:name", "absolute path"),
    ("Lib:a/b", "path separator"),
    ("Lib:a\\b", "path separator"),
    ("Lib:..", "is '..'"),
    ("..:x", "is '..'"),
    ("Lib:C:\\x", "absolute path"),
    ("Lib:x\x00y", "NUL"),
])
def test_check_lib_id_refuses(tmp_path, monkeypatch, lib_id, needle):
    monkeypatch.setenv(workspace.ENV_VAR, str(tmp_path))
    with pytest.raises(LibIdRefused, match=None) as ei:
        check_lib_id(lib_id, what="footprint id")
    assert needle in str(ei.value)


@pytest.mark.parametrize("lib_id", [
    "Resistor_SMD:R_0603_1608Metric", "Package_SO:MSOP-8_3x3mm_P0.65mm",
    "TerminalBlock_Phoenix:TerminalBlock_Phoenix_MKDS-1,5-2-5.08_1x02_P5.08mm_Horizontal",
    "Device:R", "power:+3V3", "Lib:name.with.dots",
])
def test_check_lib_id_accepts_real_ids(tmp_path, monkeypatch, lib_id):
    monkeypatch.setenv(workspace.ENV_VAR, str(tmp_path))
    check_lib_id(lib_id)


def test_policy_is_a_noop_without_a_root(tmp_path, monkeypatch):
    monkeypatch.delenv(workspace.ENV_VAR, raising=False)
    check_lib_id("X:/etc/passwd")
    assert within_library(Path("/etc/passwd"), tmp_path, lib_id="X") == Path("/etc/passwd")
    assert model_path_refusal("/etc/passwd", Path("/etc/passwd")) is None


def test_3d_model_outside_the_root_is_not_read(tmp_path, monkeypatch):
    """``component_heights`` reads STEP files named by the board; under a root
    a ``${KICAD…}/../..`` or absolute model path outside it is noted, not
    read."""
    from kicad_mcp.threed import heights
    root = tmp_path / "ws"
    root.mkdir()
    step = tmp_path / "outside.step"
    step.write_text("ISO-10303-21;\nEND-ISO-10303-21;\n")
    monkeypatch.setenv(workspace.ENV_VAR, str(root))
    (tmp_path / "models").mkdir()
    monkeypatch.setenv("KICAD10_3DMODEL_DIR", str(tmp_path / "models"))
    raw = "${KICAD10_3DMODEL_DIR}/../outside.step"
    rec = heights.FootprintRecord(ref="U1", footprint="X:Y", at_mm=(0, 0),
                                  rotation_deg=0.0, layer="F.Cu",
                                  models=[heights.ModelRef(path_raw=raw)])
    _h, _below, source, _path, notes = heights._height_from_models(rec, root)
    assert source is None
    assert any("outside the workspace" in n and raw in n for n in notes), notes
    inside = root / "m.step"
    inside.write_text("x")
    assert model_path_refusal("m.step", inside) is None
