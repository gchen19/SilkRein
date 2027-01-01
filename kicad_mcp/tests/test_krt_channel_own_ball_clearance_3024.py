"""SR-3024 — KRT's channel engine keeps ``--clearance`` to the BGA's own balls.

On fixture a (``bga100_stm32f103``, LFBGA-100, 0.8 mm pitch, 0.5 mm balls),
KRT is given ``--track-width 0.2 --clearance 0.15``. The gap between two ball
rows is 0.3 mm, and a track at that clearance needs 0.5 mm. KRT's channel
engine still laid F.Cu channel runs there, about 0.05 mm from the
neighbouring balls. Its pad guards (SR-123) only checked other components'
pads, so it counted those runs as escapes. Both engine comparisons (channel
vs under-pad, and the SR-129 escape-priority retry) compare those counts, so
the grazing channel result won. SilkRein's oracle then refused 6 escapes
(D5 G2 G5 H2 J2 J3, ``does_not_fit`` against balls), and the board shipped
26 of 35 escapes. The same board with C2 1.2 mm to the left ships 33 (SR-3017).

The fix is in the pinned KRT fork commit (``bga_fanout/own_ball_clearance.py``):
the channel engine drops a run that grazes one of its own balls, so the engine
comparisons count only escapes that pass clearance. Old pin and new pin fan
the default fixture boards to identical copper. The A/B is in the PR.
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

pytestmark = pytest.mark.skipif(not (_stock_libraries() and _has_cli()),
                                reason="KiCad stock libraries / kicad-cli not installed")

#: fixture a's count with the under-pad engine kept (main, and SR-3025 with C2 moved)
FIXTURE_A_FLOOR = 33
#: main's count on the bare ufbga81 build, before and after the fix
UFBGA81_FLOOR = 26


def _moved(text: str, moves: dict[str, tuple[float, float]]) -> str:
    """The named top-level footprints translated by (dx, dy); nothing else moves."""
    out, last = [], 0
    for m in re.finditer(r'\n\t\(footprint "', text):
        depth, j = 0, m.start() + 2
        while True:
            depth += text[j] == "("
            depth -= text[j] == ")"
            if depth == 0:
                break
            j += 1
        blk = text[m.start():j + 1]
        ref = re.search(r'\(property "Reference" "([^"]+)"', blk).group(1)
        if ref in moves:
            dx, dy = moves[ref]
            at = re.search(r"\n\s*\(at ([^)]*)\)", blk)
            f = at.group(1).split()
            new = " ".join([f"{float(f[0]) + dx:.4f}", f"{float(f[1]) + dy:.4f}", *f[2:]])
            blk = blk.replace(f"(at {at.group(1)})", f"(at {new})", 1)
        out += [text[last:m.start()], blk]
        last = j + 1
    return "".join(out) + text[last:]


def _build(tmp: Path, fx: str, plan: str | None) -> Path:
    spec = _spec(fx)
    if plan:
        spec["board"]["backside_decouplers"] = True
        spec["board"]["backside_decoupler_plan"] = plan
    res = pb.build_project(spec, tmp / "build", project_name=fx, schematic=False,
                           generate_pours=True, pour_power_planes=True, pour_thermal=False)
    assert res["ok"], res.get("error")
    return Path(res["files"]["pcb"])


def _fan(pcb: Path, tmp: Path, fab: str, moves=None) -> dict:
    d = tmp / "fan_in"
    (d / "fan").mkdir(parents=True)
    for side in pcb.parent.glob(pcb.stem + ".kicad_*"):
        if side.suffix != ".kicad_pcb":
            shutil.copy(side, d / side.name)
            shutil.copy(side, d / "fan" / side.name)
    (d / pcb.name).write_text(_moved(pcb.read_text(), moves or {}))
    r = fanout_stage.public(fanout_stage.fanout_board(
        d / pcb.name, d / "fan" / pcb.name, allow_via_in_pad=True,
        fab_profile=fab, timeout_s=1200))
    (arr,) = [p for p in r["parts"] if p.get("kind") == "area_array"]
    return arr


def _own_ball_refusals(arr: dict) -> list[tuple[str, str]]:
    """Escapes the oracle refused for running too close to a ball of the array.

    ``against`` names a ball of the array as ``A5`` and a foreign pad as
    ``C9.2``.
    """
    out = []
    for row in arr["rows"]:
        why = row.get("why") or {}
        against = (why.get("binding") or {}).get("against")
        if row.get("refused") and why.get("reason") == "does_not_fit" \
                and against and "." not in against:
            out.append((row["pad"], against))
    return out


def test_move_translates_only_the_named_footprints():
    text = ('(kicad_pcb\n\t(footprint "C"\n\t\t(property "Reference" "C2")\n'
            '\t\t(at 10 20 90)\n\t\t(pad "1" (at 0.5 0))\n\t)\n'
            '\t(footprint "C"\n\t\t(property "Reference" "C3")\n\t\t(at 1 2)\n\t)\n)')
    got = _moved(text, {"C2": (1.2, 0.0)})
    assert "(at 11.2000 20.0000 90)" in got
    assert '(pad "1" (at 0.5 0))' in got and "(at 1 2)" in got


@pytest.mark.krt
def test_fixture_a_cap_move_no_longer_trips_the_grazing_channel_engine(tmp_path):
    require_krt()
    pcb = _build(tmp_path, "bga100_stm32f103", "pitch_first")
    # SR-3025's poses for C2/C3/C4: the row of three under-BGA caps, 1.2 mm right.
    # On the old pin the escape-priority retry kept the channel engine here and
    # the board shipped 26/35, 6 of them refused against balls A5 F1 H5 G1 H1 K2.
    arr = _fan(pcb, tmp_path, "jlcpcb_4layer",
               {"C2": (1.2, 0.0), "C3": (1.2, 0.0), "C4": (1.2, 0.0)})
    assert _own_ball_refusals(arr) == [], arr["rows"]
    assert arr["escaped"] >= FIXTURE_A_FLOOR, (arr["escaped"], arr["balls_to_escape"])


@pytest.mark.krt
def test_ufbga81_ships_no_escape_that_grazes_its_own_balls(tmp_path):
    require_krt()
    # The old pin shipped F6/G2 GND and G7 +3V3 runs against balls E7 F1 F8,
    # and the oracle refused them. KRT now drops them itself: the copper and
    # the count are the same, and the refusal reason is KRT's.
    pcb = _build(tmp_path, "ufbga81_stm32u073_hdi", None)
    arr = _fan(pcb, tmp_path, "jlcpcb_hdi_6layer")
    assert _own_ball_refusals(arr) == [], arr["rows"]
    assert arr["escaped"] >= UFBGA81_FLOOR, (arr["escaped"], arr["balls_to_escape"])
