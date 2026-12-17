"""#107 — the tools that hand a written board back ask KiCad to load it.

The board load check (SR-3512: one ``kicad-cli pcb export pos``, remembered per
file content) moved from ``silkroute-authoring`` to ``silkroute-core`` so the
fab and layout packages can use it. Three more call sites now carry its verdict
as ``board_load``:

* ``export_fab_package(panel=…)`` — on the ``panel`` report; a refused panel is
  also an error of the package;
* ``generate_impedance_coupons`` (``emit_impedance_coupons``);
* the test-point writer (``insert_test_points``).

Each is checked against KiCad itself both ways: a good board is ``ok: True``,
and a board KiCad refuses is ``ok: False``. The refusal is made the SR-3512 way:
a quoted string holding a raw line break, which our own reader accepts and
KiCad answers ``Failed to load board``.
"""
from __future__ import annotations

import importlib
import shutil
from pathlib import Path

import pytest
from silkroute.core import board_load_check
from silkroute.core.cli import find_kicad_cli

from tests.test_impedance_coupon_2631 import _source


def _have_kicad_cli() -> bool:
    try:
        find_kicad_cli()
    except FileNotFoundError:
        return False
    return True


needs_kicad = pytest.mark.skipif(not _have_kicad_cli(), reason="kicad-cli not installed")

JLC = "jlcpcb_2layer"
TOY = {
    "parts": [
        {"ref": "R1", "value": "10k", "footprint": "0603", "at_mm": [5, 5]},
        {"ref": "R2", "value": "10k", "footprint": "0603", "at_mm": [5, 10]},
    ],
    "nets": [
        {"name": "VIN", "nodes": [["R1", "1"]]},
        {"name": "MID", "nodes": [["R1", "2"], ["R2", "1"]]},
        {"name": "GND", "nodes": [["R2", "2"]]},
    ],
    "board": {"layers": 2, "size_mm": [20, 20], "origin_mm": [0, 0],
              "fab_profile": JLC},
}
PANEL_2X2 = {"rows": 2, "cols": 2, "rail_mm": 5.0, "fab_profile": JLC}

# A raw line break inside a quoted string: our reader takes it, KiCad does not.
_POISON = ('  (gr_text "two\nlines" (at 1 1) (layer "F.SilkS")\n'
           '    (effects (font (size 1 1) (thickness 0.15))))\n')


def _poison_text(text: str) -> str:
    idx = text.rstrip().rfind(")")
    return text[:idx] + _POISON + text[idx:]


def _poison(pcb: Path) -> None:
    pcb.write_text(_poison_text(pcb.read_text()))


@pytest.fixture(autouse=True)
def _fresh_verdicts(monkeypatch):
    monkeypatch.setattr(board_load_check, "_SEEN", {})


def _toy_project(tmp_path: Path, name: str) -> Path:
    from kicad_mcp.authoring.project_builder import build_project
    proj = tmp_path / name
    build_project(TOY, proj, project_name=name)
    return proj


# --- the move -----------------------------------------------------------------------


def test_the_check_lives_in_core_and_the_old_name_still_resolves():
    impl = Path(board_load_check.__file__).resolve()
    assert impl.parts[-4:] == ("src", "silkroute", "core", "board_load_check.py")
    assert "silkroute-core" in impl.parts
    old = importlib.import_module("silkroute.authoring.authoring.board_load_check")
    assert old is board_load_check            # one module: a monkeypatch reaches both
    from silkroute.authoring.authoring.board_load_check import with_board_load
    assert with_board_load is board_load_check.with_board_load


def test_the_callers_use_the_core_module():
    """build_project, build_pcb and panelize_board kept their check: they call the
    very same function from its new home."""
    from silkroute.authoring.authoring import project_builder
    from silkroute.server.tools import authoring as authoring_tools
    assert project_builder.with_board_load is board_load_check.with_board_load
    assert authoring_tools.with_board_load is board_load_check.with_board_load


# --- export_fab_package(panel=…) ----------------------------------------------------


@needs_kicad
def test_fab_package_panel_carries_board_load(tmp_path):
    from kicad_mcp.manufacturing import export_fab_package
    proj = _toy_project(tmp_path, "toyok")
    pkg = export_fab_package(proj / "toyok.kicad_pro", tmp_path / "fab", name="toyok",
                             include_3d=False, panel={**PANEL_2X2})
    assert pkg.panel is not None
    load = pkg.panel["board_load"]
    assert load["checked"] is True and load["ok"] is True, load
    assert pkg.to_dict()["panel"]["board_load"] == load
    assert not any("KiCad cannot load" in e for e in pkg.errors), pkg.errors


@needs_kicad
def test_fab_package_refused_panel_is_ok_false_and_an_error(tmp_path, monkeypatch):
    from silkroute.fab.authoring import panelize as panelize_mod

    from kicad_mcp.manufacturing import export_fab_package
    real = panelize_mod.panelize

    def _poisoned(pcb, out_pcb, *a, **kw):
        res = real(pcb, out_pcb, *a, **kw)
        _poison(Path(out_pcb))
        return res

    monkeypatch.setattr(panelize_mod, "panelize", _poisoned)
    proj = _toy_project(tmp_path, "toybad")
    pkg = export_fab_package(proj / "toybad.kicad_pro", tmp_path / "fab", name="toybad",
                             include_3d=False, panel={**PANEL_2X2})
    load = pkg.panel["board_load"]
    assert load["checked"] is True and load["ok"] is False, load
    assert "Failed to load board" in load["message"]
    assert pkg.panel["ok"] is False
    assert any(e.startswith("panel: KiCad cannot load toybad-panel.kicad_pcb")
               for e in pkg.errors), pkg.errors
    assert not pkg.ok
    assert any("BOARD UNLOADABLE" in w for w in pkg.warnings), pkg.warnings


# --- generate_impedance_coupons -----------------------------------------------------


def _coupon(tmp_path):
    from kicad_mcp.authoring.impedance_coupon import emit_impedance_coupons
    return emit_impedance_coupons(
        _source(tmp_path), tmp_path / "out" / "coupon.kicad_pcb", run_drc=False,
        classes=[{"name": "RF50", "z0_ohm": 50, "layer": "F.Cu"}])


@needs_kicad
def test_impedance_coupon_carries_board_load(tmp_path):
    r = _coupon(tmp_path)
    assert r["ok"] is True, r
    assert r["board_load"]["checked"] is True and r["board_load"]["ok"] is True, r["board_load"]


@needs_kicad
def test_refused_impedance_coupon_is_ok_false(tmp_path, monkeypatch):
    from silkroute.fab.authoring import impedance_coupon as ic
    real = ic.render_coupon

    def _poisoned(*a, **kw):
        text, lanes, board = real(*a, **kw)
        return _poison_text(text), lanes, board

    monkeypatch.setattr(ic, "render_coupon", _poisoned)
    r = _coupon(tmp_path)
    assert r["board_load"]["checked"] is True and r["board_load"]["ok"] is False, r["board_load"]
    assert r["ok"] is False and "KiCad cannot load" in r["reason"]
    assert any("BOARD UNLOADABLE" in w for w in r["warnings"])


# --- the test-point writer ----------------------------------------------------------


@pytest.fixture(scope="module")
def _toy_board(tmp_path_factory) -> Path:
    proj = _toy_project(tmp_path_factory.mktemp("tp_proj"), "toytp")
    return proj / "toytp.kicad_pcb"


def _copy_board(pcb: Path, dest: Path) -> Path:
    dest.mkdir(parents=True)
    out = dest / pcb.name
    shutil.copy(pcb, out)
    shutil.copy(pcb.with_suffix(".kicad_pro"), out.with_suffix(".kicad_pro"))
    return out


@needs_kicad
def test_insert_test_points_carries_board_load(tmp_path, _toy_board):
    from kicad_mcp.authoring.pcb.dft import insert_test_points
    res = insert_test_points(_toy_board, tmp_path / "out" / "tp.kicad_pcb",
                             nets=["MID", "VIN"])
    assert res["inserted"] >= 1, res                      # it really wrote pads
    load = res["board_load"]
    assert load["checked"] is True and load["ok"] is True, load
    assert res.get("ok", True) is True


@needs_kicad
def test_insert_test_points_refused_board_is_ok_false(tmp_path, _toy_board):
    from kicad_mcp.authoring.pcb.dft import insert_test_points
    src = _copy_board(_toy_board, tmp_path / "src")
    _poison(src)                                          # carried into the output verbatim
    res = insert_test_points(src, tmp_path / "out" / "tp.kicad_pcb", nets=["MID", "VIN"])
    load = res["board_load"]
    assert load["checked"] is True and load["ok"] is False, load
    assert res["ok"] is False and "KiCad cannot load" in res["reason"]
