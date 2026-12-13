"""SR-2313 — KRT's plane escape lays no via inside KiCad's clearance.

``plane_escape`` (run by ``stitch_planes``) accepted a candidate escape via
when ``check_drc``'s primitives passed it — at their default 5 % GRADING slack,
0.01 mm on a 0.2 mm rule. KiCad's DRC has no slack, so on KRT's
``kit-dev-coldfire-xilinx_5213`` with board rules 0.6/0.3 via and 0.2
clearance the stitch laid a 0.6 mm via at (197.5, 121.2) 0.1948 mm from U301
pad 82: 196 vias, 1 KiCad ``clearance`` error. The fork (branch
``silkroute-0.22.1-2313``) now places at zero tolerance (``PLACE_MARGIN``).
Measured: 1 -> 0 clearance errors, 196 -> 196 vias (that via moves to x=197.4),
349 unconnected either way.

Graded the only way that counts: KiCad's DRC in place after a refill
(``slow``, ~35 s).
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from kicad_mcp.autorouter.routability import KiCadRoutingToolsBackend
from tests.conftest import require_krt

pytestmark = pytest.mark.usefixtures("fake_krt_interpreter_deps_ok")

_RULES = {"min_via_diameter": 0.6, "min_through_hole_diameter": 0.3,
          "min_via_annular_width": 0.15}
_BOARD = "kit-dev-coldfire-xilinx_5213"


def _kit_dev(tmp_path: Path) -> Path:
    """KRT's kit-dev board beside KRT's ``flat_hierarchy`` project trimmed to
    its Default class (clearance 0.2) with via rules above the fab floor —
    the SR-1913 fixture recipe."""
    require_krt()
    backend = KiCadRoutingToolsBackend()
    files = Path(backend.dir) / "kicad_files"
    board, tmpl = files / f"{_BOARD}.kicad_pcb", files / "flat_hierarchy.kicad_pro"
    if not (board.is_file() and tmpl.is_file()):
        pytest.skip(f"KRT checkout {backend.dir} ships no kicad_files fixtures")
    if not backend._script_speaks("stitch_planes.py", "--plane-via-size"):
        pytest.skip(f"KRT checkout {backend.dir} predates SR-1913")
    pcb = tmp_path / f"{_BOARD}.kicad_pcb"
    shutil.copy(board, pcb)
    pro = json.loads(tmpl.read_text())
    pro["board"]["design_settings"]["rules"].update(_RULES)
    ns = pro["net_settings"]
    ns["classes"] = [c for c in ns["classes"] if c.get("name") == "Default"]
    ns["netclass_patterns"] = []
    ns["netclass_assignments"] = None
    pro["meta"]["filename"] = pcb.with_suffix(".kicad_pro").name
    pcb.with_suffix(".kicad_pro").write_text(json.dumps(pro, indent=2))
    return pcb


def _errors(rep, kinds):
    return [v for v in (rep or {}).get("violations", [])
            if v.get("severity") == "error" and v.get("type") in kinds]


@pytest.mark.slow
def test_kit_dev_stitch_adds_no_clearance_error(tmp_path):
    from kicad_mcp.autorouter.planes import stitch_planes
    pcb = _kit_dev(tmp_path)
    res = stitch_planes(pcb, out_pcb=tmp_path / "out.kicad_pcb", timeout_s=600)
    assert res["ok"], res.get("reason")
    st = res["stitch"]
    # The stitch did its job (measured 68 stitch + 128 escape vias) ...
    assert st["vias"] + st["escape_vias"] >= 190, st
    # ... and none of that copper sits inside KiCad's clearance. The board
    # starts with none of these, so "after" must be empty.
    kinds = {"clearance", "hole_clearance"}
    assert _errors(res["drc_before"], kinds) == []
    assert _errors(res["drc_after"], kinds) == [], _errors(res["drc_after"], kinds)
    assert (len(res["drc_after"].get("unconnected_items", []))
            < len(res["drc_before"].get("unconnected_items", [])))
