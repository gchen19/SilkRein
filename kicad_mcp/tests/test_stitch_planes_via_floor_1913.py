"""SR-1913 — KRT ``stitch_planes``' escape via is held to the board's own via rules.

The fine-pitch escape via ``plane_escape`` drops for a stranded plane pad was
the bare fab fine-via floor (0.25 mm / 0.15 mm drill) whatever the board
declared, and the stitch via was a hard-coded 0.45/0.25. On a board whose
Board Setup asks for a 0.6 mm via / 0.3 mm drill / 0.15 mm ring, every via the
stitch laid came back from KiCad's DRC as ``via_diameter`` +
``drill_out_of_range`` + ``annular_width`` (measured on KRT's ``sonde_u``:
3 -> 13 DRC errors, 4 escape vias, 0 unconnected recovered — all four also
``via_dangling``). ``stitch_planes.py`` / ``plane_escape.py`` (SilkRein's
own since #908) raise both vias to the board's ``rules.min_*`` (an explicit size is still
honoured as asked) and report ``via_geometry``; the backend forwards an
explicit ``plane_via_size``/``plane_via_drill``.

Three tiers: fake-checkout command-line tests (always run), a live KRT run on
KRT's own ``lvds_converter_dualclk_gnd`` that reads the vias it wrote (skips
without KRT), and the same board graded by KiCad's DRC in place after a refill
(``slow``).
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from kicad_mcp.autorouter import routability as r
from kicad_mcp.autorouter.routability import KiCadRoutingToolsBackend
from tests.conftest import require_krt

pytestmark = pytest.mark.usefixtures("fake_krt_interpreter_deps_ok")

_GEOM = {"via_size": 0.6, "via_drill": 0.3, "plane_via_size": 0.6,
         "plane_via_drill": 0.3}
_STDOUT = ("Done\nSTITCH_SUMMARY: " + json.dumps(
    {"pours": 1, "plane_nets": ["GND"], "vias": 0, "traces": 0,
     "pads_needing_vias": 0, "escaped_pads": 1, "escape_vias": 1,
     "via_geometry": _GEOM}) + "\n")

#: the board rules the live tests impose: every one ABOVE the fab fine floor.
_RULES = {"min_via_diameter": 0.6, "min_through_hole_diameter": 0.3,
          "min_via_annular_width": 0.15}


def _fake_krt(tmp_path: Path) -> Path:
    d = tmp_path / "krt"
    (d / "rust_router").mkdir(parents=True)
    (d / "route.py").write_text("# stub\n")
    (d / "rust_router/grid_router.so").write_text("")
    return d


def _backend(tmp_path: Path):
    return KiCadRoutingToolsBackend(krt_dir=_fake_krt(tmp_path), python=sys.executable)


def _patch_run(monkeypatch, calls: list):
    def fake_run(cmd, **kw):
        calls.append(cmd)
        return SimpleNamespace(returncode=0, stdout=_STDOUT, stderr="")
    monkeypatch.setattr(r.subprocess, "run", fake_run)


def _src(tmp_path: Path) -> Path:
    src = tmp_path / "in.kicad_pcb"
    src.write_text("(kicad_pcb)")
    return src


# --- the backend's command line ---------------------------------------------

def test_no_plane_via_flag_unless_asked(tmp_path, monkeypatch):
    """Omitted, the tool derives the escape via from the board's rules."""
    calls: list = []
    _patch_run(monkeypatch, calls)
    res = _backend(tmp_path).stitch_planes(_src(tmp_path), tmp_path / "o.kicad_pcb")
    assert res.ok
    (cmd,) = calls
    assert "--plane-via-size" not in cmd and "--plane-via-drill" not in cmd


def test_explicit_plane_via_is_forwarded(tmp_path, monkeypatch):
    calls: list = []
    _patch_run(monkeypatch, calls)
    _backend(tmp_path).stitch_planes(
        _src(tmp_path), tmp_path / "o.kicad_pcb",
        options={"plane_via_size": 0.5, "plane_via_drill": 0.25})
    (cmd,) = calls
    assert cmd[cmd.index("--plane-via-size") + 1] == "0.5"
    assert cmd[cmd.index("--plane-via-drill") + 1] == "0.25"


def test_an_old_copy_in_the_checkout_cannot_drop_the_explicit_via(tmp_path, monkeypatch):
    """A checkout from before SR-1913 has a stitch_planes.py without the flag. It is
    not the one that runs (#908), so the request reaches a tool that takes it."""
    backend = _backend(tmp_path)
    (Path(backend.dir) / "stitch_planes.py").write_text("# no --plane-via-size here\n")
    usage = subprocess.run([sys.executable, str(backend.script("stitch_planes.py")), "--help"],
                           capture_output=True, text=True, check=True).stdout
    assert "--plane-via-size" in usage
    calls: list = []
    _patch_run(monkeypatch, calls)
    res = backend.stitch_planes(_src(tmp_path), tmp_path / "o.kicad_pcb",
                                options={"plane_via_drill": 0.3})
    assert res.ok, res.reason
    (cmd,) = calls
    assert cmd[cmd.index("--plane-via-drill") + 1] == "0.3"


def test_via_geometry_reaches_the_result(tmp_path, monkeypatch):
    _patch_run(monkeypatch, [])
    res = _backend(tmp_path).stitch_planes(_src(tmp_path), tmp_path / "o.kicad_pcb")
    assert res.stats["via_geometry"] == _GEOM


# --- on the live KRT -------------------------------------------------------

def _live_board(tmp_path: Path) -> tuple[KiCadRoutingToolsBackend, Path]:
    """KRT's own ``lvds_converter_dualclk_gnd`` (a /GND pour with one stranded
    fine-pitch pad) beside a REAL KiCad project whose via rules sit above the
    fab fine floor. A stub ``.kicad_pro`` is half-ignored by kicad-cli, so the
    project is KRT's ``flat_hierarchy`` one trimmed to its Default class."""
    require_krt()
    backend = KiCadRoutingToolsBackend()
    files = Path(backend.dir) / "kicad_files"
    board = files / "lvds_converter_dualclk_gnd.kicad_pcb"
    tmpl = files / "flat_hierarchy.kicad_pro"
    if not (board.is_file() and tmpl.is_file()):
        pytest.skip(f"KRT checkout {backend.dir} ships no kicad_files fixtures")
    pcb = tmp_path / "lvds.kicad_pcb"
    shutil.copy(board, pcb)
    pro = json.loads(tmpl.read_text())
    pro["board"]["design_settings"]["rules"].update(_RULES)
    ns = pro["net_settings"]
    ns["classes"] = [c for c in ns["classes"] if c.get("name") == "Default"]
    ns["netclass_patterns"] = []
    ns["netclass_assignments"] = None
    pro["meta"]["filename"] = pcb.with_suffix(".kicad_pro").name
    pcb.with_suffix(".kicad_pro").write_text(json.dumps(pro, indent=2))
    return backend, pcb


_VIA = re.compile(r"\(via\s+\(at [^)]*\)\s*\(size ([\d.]+)\)\s*\(drill ([\d.]+)\)")


@pytest.mark.krt
def test_live_stitch_vias_meet_the_board_floor(tmp_path):
    backend, pcb = _live_board(tmp_path)
    before = len(_VIA.findall(pcb.read_text()))
    res = backend.stitch_planes(pcb, tmp_path / "out.kicad_pcb", timeout_s=300)
    assert res.ok, res.reason
    assert res.stats["escape_vias"] >= 1          # the stranded pad was escaped
    geom = res.stats["via_geometry"]
    assert geom["plane_via_drill"] >= 0.3 and geom["plane_via_size"] >= 0.6
    assert geom["via_drill"] >= 0.3 and geom["via_size"] >= 0.6
    vias = _VIA.findall((tmp_path / "out.kicad_pcb").read_text())
    new = vias[before:] if len(vias) > before else []
    assert len(vias) - before == res.stats["vias"] + res.stats["escape_vias"]
    for size, drill in new:
        assert float(drill) >= 0.3 - 1e-9 and float(size) >= 0.6 - 1e-9
        assert (float(size) - float(drill)) / 2 >= 0.15 - 1e-9


@pytest.mark.krt
@pytest.mark.slow
def test_live_stitch_is_drc_clean_on_via_rules_after_refill(tmp_path):
    """The verification signal: KiCad's DRC in place after a refill. Measured
    on this board: origin/main 18 -> 21 errors (the escape via's
    via_diameter + drill_out_of_range + annular_width); SR-1913 18 -> 18."""
    from kicad_mcp.autorouter.planes import stitch_planes
    _, pcb = _live_board(tmp_path)
    res = stitch_planes(pcb, out_pcb=tmp_path / "out.kicad_pcb", timeout_s=300)
    assert res["ok"], res.get("reason")

    def _errors(rep):
        return [v for v in (rep or {}).get("violations", [])
                if v.get("severity") == "error"]
    before, after = _errors(res["drc_before"]), _errors(res["drc_after"])
    # The board's own 9 vias already break the 0.15 mm ring rule; the stitch
    # must add none.
    via_rules = {"via_diameter", "drill_out_of_range", "annular_width"}

    def _via_rule(errs):
        return sorted(v["type"] for v in errs if v.get("type") in via_rules)
    assert _via_rule(after) == _via_rule(before)
    assert len(after) <= len(before)
    assert (len(res["drc_after"].get("unconnected_items", []))
            < len(res["drc_before"].get("unconnected_items", [])))
