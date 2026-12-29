"""SR-3016 — KRT's BGA escape no longer depends on where the board sits.

On ``bga216_stm32f429_sdram`` (TFBGA-216, 0.8 mm), KRT's ``bga_fanout``
escaped 55 of 57 nets in place, but only 48 or 49 when the whole board moved
+0.2, +0.3 or -0.3 mm in x. Those moves are whole multiples of KRT's 0.1 mm
grid step, and the outline, zones and rules all stayed put. The same 6 SD
nets were lost each time. The cause was exact ties broken by the last ULP of
absolute coordinates:

* in the under-pad engine, a ball centre sits exactly on an ``_Occ`` lattice
  point, so ``int((x - x0) / res)`` put it in cell k or k-1;
* in ``find_escape_channel``, left == right for a middle-column ball, and
  every ball is equidistant from its two neighbouring channels.

The fix is in the pinned KRT fork commit. This test fans the built board at
several x offsets and asserts that KRT's escape count is identical at each
one, and no lower than main's in-place 55. The fine sweep (±0.5 mm in 0.05
steps, plus 0.8, 1.7 and -2.35 mm) is in
``design/router_bench/2026-11-27-3016-krt-translation-invariant.md``.
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from kicad_mcp.authoring import project_builder as pb
from kicad_mcp.autorouter import fanout_stage
from tests.conftest import require_krt

from .test_bga_fixtures_2549 import _spec, _stock_libraries
from .test_fanout_stage_2551 import _has_cli

FX = "bga216_stm32f429_sdram"
#: main's in-place count before the fix (SR-3001 record), and the floor here
MAIN_BEST = 55

pytestmark = pytest.mark.skipif(not (_stock_libraries() and _has_cli()),
                                reason="KiCad stock libraries / kicad-cli not installed")


def _shifted(text: str, dx: float) -> str:
    """Every top-level footprint moved by ``dx`` in x; outline and zones stay."""
    out, last = [], 0
    for m in re.finditer(r'\n\t\(footprint "', text):
        depth, j = 0, m.start() + 2          # the "(" of "(footprint"
        while True:
            depth += text[j] == "("
            depth -= text[j] == ")"
            if depth == 0:
                break
            j += 1
        blk = text[m.start():j + 1]
        at = re.search(r"\n\s*\(at ([^)]*)\)", blk)
        f = at.group(1).split()
        new = " ".join([f"{float(f[0]) + dx:.4f}", *f[1:]])
        out += [text[last:m.start()], blk.replace(f"(at {at.group(1)})", f"(at {new})", 1)]
        last = j + 1
    return "".join(out) + text[last:]


@pytest.fixture(scope="module")
def board(tmp_path_factory) -> Path:
    require_krt()
    spec = _spec(FX)
    spec["board"]["backside_decouplers"] = True
    res = pb.build_project(spec, tmp_path_factory.mktemp("b3016") / "build", project_name=FX,
                           schematic=False, generate_pours=True, pour_power_planes=True,
                           pour_thermal=False)
    assert res["ok"], res.get("error")
    return Path(res["files"]["pcb"])


def _fan(pcb: Path, tmp: Path, dx: float) -> dict:
    d = tmp / f"dx{dx:+.2f}"
    (d / "fan").mkdir(parents=True)
    for side in pcb.parent.glob(pcb.stem + ".kicad_*"):
        if side.suffix != ".kicad_pcb":
            shutil.copy(side, d / side.name)
            shutil.copy(side, d / "fan" / side.name)
    (d / pcb.name).write_text(_shifted(pcb.read_text(), dx))
    r = fanout_stage.public(fanout_stage.fanout_board(
        d / pcb.name, d / "fan" / pcb.name, allow_via_in_pad=True,
        fab_profile="jlcpcb_6layer", timeout_s=1200))
    (arr,) = [p for p in r["parts"] if p.get("kind") == "area_array"]
    return arr.get("krt") or {}


def test_shift_moves_footprints_and_nothing_else():
    text = ('(kicad_pcb\n\t(gr_line (start 1 2) (end 3 4))\n'
            '\t(footprint "R"\n\t\t(at 10 20 90)\n\t\t(pad "1" (at 0.5 0))\n\t)\n)')
    got = _shifted(text, 0.2)
    assert "(at 10.2000 20 90)" in got
    assert "(pad \"1\" (at 0.5 0))" in got and "(start 1 2) (end 3 4)" in got


def _assert_invariant(board: Path, tmp: Path, offsets) -> None:
    rows = {dx: _fan(board, tmp, dx) for dx in offsets}
    got = {dx: (k.get("requested"), k.get("escaped"), tuple(k.get("unescaped_nets") or ()))
           for dx, k in rows.items()}
    assert len(set(got.values())) == 1, got
    (req, esc, _), = set(got.values())
    assert esc >= MAIN_BEST, got
    assert req == 57, got


@pytest.mark.krt
def test_krt_escape_count_is_the_same_wherever_the_board_sits(board, tmp_path):
    # 0 is main's lucky phase; +0.2 and -0.3 lost SD_A10 SD_BA0 SD_DQ0 SD_DQ2
    # SD_NCAS + SD_DQ6/PA5 before the fix (48/57)
    _assert_invariant(board, tmp_path, (0.0, 0.2, -0.3))


@pytest.mark.krt
@pytest.mark.slow
def test_krt_escape_count_is_the_same_across_a_fine_sweep(board, tmp_path):
    _assert_invariant(board, tmp_path, (-0.5, -0.1, 0.05, 0.1, 0.3, 0.45, 0.5, 0.8, 0.123))
