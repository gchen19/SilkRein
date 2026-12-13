"""The board spec resolves its stackup without importing above core (SR-3087).

A controlled-impedance spec back-solves dielectric heights or track widths from
the closed-form line formulas. Those formulas used to live in
``analysis.impedance`` beside the routed-board analysis, so the spec model (core)
imported the analysis package. They now live in ``analysis.tline`` (core), and
``analysis.impedance`` re-exports every name so existing imports keep working.
The KiCad 3D-model root detection moved to ``kicad_install`` (core) the same way.
"""
from __future__ import annotations

import ast
import importlib.util
import sys
from pathlib import Path

import pytest

from kicad_mcp.analysis import impedance, tline

_REPO = Path(__file__).resolve().parents[2]
_GH = _REPO / ".github"
_PKG = Path(tline.__file__).resolve().parents[1]

# The modules the stackup resolve runs through; none may import above core.
_KNOT = (
    "kicad_mcp.analysis.tline",
    "kicad_mcp.analysis.line_models",
    "kicad_mcp.analysis.single_ended_line",
    "kicad_mcp.analysis.board_stackup",
    "kicad_mcp.authoring.impedance_width",
    "kicad_mcp.authoring.diff_pair_impedance",
    "kicad_mcp.authoring.board_spec_impedance",
    "kicad_mcp.authoring.board_spec_parse",
    "kicad_mcp.authoring.board_spec_rules",
    "kicad_mcp.authoring.board_spec_stackup_check",
    "kicad_mcp.lib_id_policy",
)


def _top_level_names(path: Path) -> set[str]:
    names: set[str] = set()

    def add(target):
        if isinstance(target, ast.Name):
            names.add(target.id)
        elif isinstance(target, (ast.Tuple, ast.List)):
            for elt in target.elts:
                add(elt)

    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                add(target)
        elif isinstance(node, ast.AnnAssign):
            add(node.target)
    return names


def test_impedance_re_exports_every_tline_name():
    names = _top_level_names(Path(tline.__file__))
    assert {"StackLayer", "layer_geometry", "microstrip_z0", "_z0_for"} <= names
    missing = sorted(n for n in names if getattr(impedance, n, None) is not getattr(tline, n))
    assert missing == []


def test_threed_re_exports_the_3d_model_root():
    from kicad_mcp import kicad_install, threed
    from kicad_mcp.threed import index

    assert index.detect_kicad_3dmodel_dir is kicad_install.detect_kicad_3dmodel_dir
    assert threed.detect_kicad_3dmodel_dir is kicad_install.detect_kicad_3dmodel_dir


def test_diff_pair_dru_blocks_lives_beside_the_net_settings():
    from kicad_mcp.authoring import diff_pair_impedance, net_settings

    assert callable(net_settings.diff_pair_dru_blocks)
    assert not hasattr(diff_pair_impedance, "diff_pair_dru_blocks")


@pytest.fixture()
def lr():
    script = _GH / "layer_ratchet.py"
    if not script.exists():
        pytest.skip(f"{script} not present")
    sys.path.insert(0, str(_GH))
    spec = importlib.util.spec_from_file_location("_layer_ratchet_3087", script)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_the_stackup_resolve_stays_in_core(lr):
    meas = lr.Measurement(_PKG)
    out = sorted(f"{src} -> {dst}"
                 for (sp, _dp), edges in meas.crossings.items() if sp == "core"
                 for (src, dst) in edges if src in _KNOT)
    assert out == []
    for mod in _KNOT:
        assert lr.package_of(mod) == "core", mod
