"""#908 — what SilkRein's own KRT tools do on real boards.

These came over from the KiCadRoutingTools (KRT) fork together with the tools, where
they were the tests of SR-1609, SR-1913 and SR-2313. The tools are run here as SilkRein runs them,
on the installed KRT and on boards from its ``kicad_files``. The boards written are
read back with SilkRein's own reader, not with KRT's.

Runs ``silkrein.route.autorouter.krt_tools.stitch_planes`` (with
``silkrein.route.autorouter.krt_tools.plane_escape``),
``silkrein.route.autorouter.krt_tools.prune_orphan_stubs`` (with
``silkrein.route.autorouter.krt_tools.orphan_model``) and
``silkrein.route.autorouter.krt_tools.qfp_dogbone_fanout``, all through
``silkrein.route.autorouter.krt_tools.krt_adapter`` and
``silkrein.route.autorouter.krt_tools.copper_geometry``. The names are written out so
that a change to one of the files selects these tests (``.github/ci_affected.py``).
"""
from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
from pathlib import Path
from typing import NamedTuple

import pytest
from silkrein.route.autorouter import krt_tools
from silkrein.route.autorouter.fanout_prepass import (
    _net_id_to_name,
    _parse_segments,
    _parse_vias,
)

from kicad_mcp.autorouter.routability import KiCadRoutingToolsBackend
from tests.conftest import require_krt

pytestmark = pytest.mark.krt          # every test here runs the real KRT

FOLDER = Path(krt_tools.__file__).resolve().parent
LVDS, KIT_DEV = "lvds_converter_dualclk_gnd", "kit-dev-coldfire-xilinx_5213"


class Copper(NamedTuple):
    segments: dict[str, dict]
    vias: dict[str, dict]
    zones: int


def _read(path: Path) -> Copper:
    text = path.read_text(encoding="utf-8")
    names = _net_id_to_name(text)
    return Copper(_parse_segments(text, names), _parse_vias(text, names),
                  len(re.findall(r"^\s*\(zone\b", text, re.MULTILINE)))


def _new_vias(before: Path, after: Path) -> list[dict]:
    old = _read(before).vias
    return [v for uid, v in _read(after).vias.items() if uid not in old]


@pytest.fixture(scope="module")
def krt() -> KiCadRoutingToolsBackend:
    require_krt()
    return KiCadRoutingToolsBackend()


def _board(krt, name: str) -> Path:
    path = Path(krt.dir) / "kicad_files" / f"{name}.kicad_pcb"
    assert path.is_file(), f"KRT at {krt.dir} has no {path.name}"
    return path


def _python(krt, *args, check: bool = True) -> str:
    proc = subprocess.run([str(krt.python), *map(str, args)], capture_output=True,
                          text=True, timeout=280, check=False, cwd=str(krt.dir),
                          env=krt._tool_env(), stdin=subprocess.DEVNULL)
    if check:
        assert proc.returncode == 0, proc.stdout[-1500:] + proc.stderr[-1500:]
    return proc.stdout


def _tool(krt, name: str, *args) -> str:
    return _python(krt, krt_tools.tool_path(name), *args)


def _summary(stdout: str) -> dict:
    line, = [ln for ln in stdout.splitlines() if ln.startswith("STITCH_SUMMARY: ")]
    return json.loads(line.split(": ", 1)[1])


# --- the installed KRT fits --------------------------------------------------

def test_the_installed_krt_has_everything_the_tools_use(krt):
    """The first check to read after a KRT update: it names what moved."""
    out = _python(krt, FOLDER / "krt_adapter.py", check=False)
    head, *missing = out.splitlines()
    assert missing == [], out
    assert re.search(r": (\d+) of \1 names fit$", head), out


# --- stitch_planes -----------------------------------------------------------

def test_stitch_ties_a_stranded_pad_to_its_pour(krt, tmp_path):
    src, out = tmp_path / "in.kicad_pcb", tmp_path / "out.kicad_pcb"
    shutil.copy(_board(krt, LVDS), src)
    got = _summary(_tool(krt, "stitch_planes.py", src, out))
    assert got["escaped_pads"] >= 1
    assert len(_new_vias(src, out)) == got["vias"] + got["escape_vias"]
    assert _read(out).zones == _read(src).zones                 # no new pour


def test_a_board_without_pours_passes_through_unchanged(krt, tmp_path):
    bare, out = _board(krt, "qfn_diffpair_escape"), tmp_path / "out.kicad_pcb"
    got = _summary(_tool(krt, "stitch_planes.py", bare, out))
    assert got["pours"] == 0
    assert out.read_bytes() == bare.read_bytes()


_RULES = {"min_via_diameter": 0.6, "min_through_hole_diameter": 0.3,
          "min_via_annular_width": 0.15}


def _stitched(krt, tmp_path, rules: dict | None, *flags) -> tuple[list, dict]:
    """The new vias as ``(size, drill)``, and the summary, of a stitch under ``rules``."""
    src, out = tmp_path / "in.kicad_pcb", tmp_path / "out.kicad_pcb"
    shutil.copy(_board(krt, LVDS), src)
    if rules is not None:
        src.with_suffix(".kicad_pro").write_text(
            json.dumps({"board": {"design_settings": {"rules": rules}}}))
    got = _summary(_tool(krt, "stitch_planes.py", src, out, *flags))
    vias = [(v["size"], v["drill"]) for v in _new_vias(src, out)]
    assert vias, got
    return vias, got


def test_the_vias_meet_the_boards_rules(krt, tmp_path):
    vias, got = _stitched(krt, tmp_path, _RULES)
    assert all(d >= 0.3 - 1e-9 and s >= 0.6 - 1e-9 and (s - d) / 2 >= 0.15 - 1e-9
               for s, d in vias), vias
    geom = got["via_geometry"]
    assert (geom["plane_via_size"], geom["plane_via_drill"]) in vias


def test_a_ring_rule_alone_widens_the_via(krt, tmp_path):
    vias, _ = _stitched(krt, tmp_path, {"min_via_annular_width": 0.2})
    assert all((s - d) / 2 >= 0.2 - 1e-9 for s, d in vias), vias


def test_a_board_that_declares_nothing_keeps_the_fab_floor_via(krt, tmp_path):
    vias, _ = _stitched(krt, tmp_path, None)
    assert all(s < 0.45 for s, _d in vias), vias


def test_an_explicit_escape_via_is_laid_as_asked(krt, tmp_path):
    vias, _ = _stitched(krt, tmp_path, _RULES, "--plane-via-size", "0.5",
                        "--plane-via-drill", "0.25")
    assert set(vias) == {(0.5, 0.25)}


# --- plane_escape ------------------------------------------------------------

#: U301 pad 82 of KRT's kit-dev board and a via the escape once laid 0.1948 mm from
#: it: clean to KRT's check with its 5 % tolerance, an error to KiCad, which has none.
_STRICT = """
import json, sys
sys.path.insert(0, sys.argv[1])
import krt_adapter as krt
import plane_escape
krt.need()
from kicad_parser import Pad
import check_drc as drc

LAYERS, CLEAR = ["F.Cu", "B.Cu"], 0.2
pad = Pad(component_ref="U301", pad_number="82", global_x=197.68, global_y=122.4225,
          local_x=0.0, local_y=0.0, size_x=0.3, size_y=1.475, shape="roundrect",
          layers=["F.Cu"], net_id=7, net_name="unconnected-(U301-E14-Pad82)",
          rotation=270.0, roundrect_rratio=0.25)
via = lambda x: krt.Via(x=x, y=121.2, size=0.6, drill=0.3, layers=LAYERS, net_id=3)
gap = lambda x: drc.point_to_pad_distance(x, 121.2, pad) - 0.3
clean = lambda x: plane_escape._via_clean(via(x), CLEAR, 0.25, LAYERS, [pad], [], [])
# The pad's left edge is at 197.53: this 0.2 mm track passes it 0.195 mm away.
x = 197.53 - 0.1 - 0.195
stub = krt.Segment(start_x=x, start_y=122.0, end_x=x, end_y=122.8, width=0.2,
                   layer="F.Cu", net_id=3)
print(json.dumps({
    "margin": plane_escape.PLACE_MARGIN,
    "near": [gap(197.5), clean(197.5)], "far": [gap(197.4), clean(197.4)],
    "krt_flags_via": bool(drc.check_pad_via_overlap(pad, via(197.5), CLEAR, LAYERS)[0]),
    "krt_flags_stub": bool(drc.check_pad_segment_overlap(pad, stub, CLEAR, LAYERS)[0]),
    "stub_clean": plane_escape._stub_clean(stub, CLEAR, LAYERS, [pad], [], [])}))
"""


def test_escape_keeps_the_whole_clearance(krt, tmp_path):
    probe = tmp_path / "probe.py"
    probe.write_text(_STRICT)
    got = json.loads(_python(krt, probe, FOLDER).splitlines()[-1])
    assert got["margin"] == 0.0
    # The premise: KRT's own check, with its tolerance, passes both of these.
    assert 0.194 < got["near"][0] < 0.2
    assert not got["krt_flags_via"]
    assert not got["krt_flags_stub"]
    # The escape does not lay them, and does lay the next place on its grid.
    assert got["near"][1] is False
    assert got["stub_clean"] is False
    assert got["far"][0] >= 0.2
    assert got["far"][1] is True


#: A via with a 0.05 mm ring, 0.15 mm copper clearance and 0.25 mm to a hole.
_THIN_RING = """
import json, sys
sys.path.insert(0, sys.argv[1])
import krt_adapter as krt
import plane_escape as pe
krt.need()
from kicad_parser import Pad

LAYERS, CLEAR, GAP = ["F.Cu", "B.Cu"], 0.15, 0.25
def pad(at, side, drill=0.0, net=7):
    return Pad(component_ref="J1", pad_number="1", global_x=at, global_y=0.0, local_x=0.0,
               local_y=0.0, size_x=side, size_y=side, shape="circle" if drill else "rect",
               layers=["*.Cu"] if drill else ["F.Cu"], net_id=net, net_name="N", drill=drill)
def via(x, net=3):
    return krt.Via(x=x, y=0.0, size=0.25, drill=0.15, layers=LAYERS, net_id=net)
def track(x, net):
    return krt.Segment(start_x=x, start_y=-1.0, end_x=x, end_y=1.0, width=0.15,
                       layer="F.Cu", net_id=net)
mine = via(0.0)
def both(pads=(), vias=(), segs=()):
    return [pe._via_clean(mine, CLEAR, 0.25, LAYERS, pads, vias, segs),
            pe._holes_clean(mine, GAP, LAYERS, pads, vias, segs)]
def stub(pads=(), vias=()):
    return [pe._stub_clean(track(0.0, 3), CLEAR, LAYERS, pads, vias, []),
            pe._stub_clears_holes(track(0.0, 3), GAP, pads, vias)]
print(json.dumps({
    "pad": [both([pad(d + 0.5, 1.0)]) for d in (0.30, 0.33)],
    "track": [both(segs=[track(d + 0.075, 7)]) for d in (0.30, 0.33)],
    "via": [both(vias=[via(d, 7)]) for d in (0.42, 0.46)],
    "hole": [both([pad(d, 1.0, 1.0)]) for d in (0.85, 0.88)],
    "stub, via": [stub(vias=[via(d, 7)]) for d in (0.36, 0.41)],
    "stub, hole": [stub([pad(d, 1.0, 1.0)]) for d in (0.78, 0.83)],
    "own net": [[True, pe._holes_clean(mine, GAP, LAYERS, [pad(0.3, 1.0, net=3)],
                                       [via(0.3)], [track(0.1, 3)])]] * 2}))
"""


def test_the_escape_keeps_holes_and_copper_apart(krt, tmp_path):
    """Around a narrow ring KiCad's hole clearance asks for more than the copper's."""
    probe = tmp_path / "probe.py"
    probe.write_text(_THIN_RING)
    got = json.loads(_python(krt, probe, FOLDER).splitlines()[-1])
    assert got.pop("own net") == [[True, True]] * 2
    # In each case the copper is far enough both times, and the hole only the second.
    assert got == {k: [[True, False], [True, True]] for k in got}


#: A GND pad on the front with GND poured on the back, and 10 x 10 mm of another
#: net's copper in between: the centre and the outline are far from the pad.
_SW_PAD = """
  (footprint "t:sw" (layer "B.Cu") (at 100 100)
    (property "Reference" "J1" (at 0 0 0) (layer "B.SilkS"))
    (pad "1" smd rect (at 0 0) (size 10 10) (layers "B.Cu") (net 2 "SW")))"""
_SW_DRAWING = """
  (gr_poly (pts (xy 95 95) (xy 105 95) (xy 105 105) (xy 95 105))
    (stroke (width 0) (type solid)) (fill yes) (layer "B.Cu") (net 2)
    (uuid "00000000-0000-4000-8000-000000000001"))"""
_LARGE_COPPER = """(kicad_pcb (version 20241229) (generator "test")
  (general (thickness 1.6)) (paper "A4")
  (layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user))
  (net 0 "") (net 1 "GND") (net 2 "SW")
  (gr_rect (start 80 80) (end 120 120) (stroke (width 0.1) (type solid)) (fill no)
    (layer "Edge.Cuts") (uuid "00000000-0000-4000-8000-000000000002"))%s
  (footprint "t:gnd" (layer "F.Cu") (at 104 100)
    (property "Reference" "U1" (at 0 0 0) (layer "F.SilkS"))
    (pad "1" smd rect (at 12 0) (size 0.4 0.4) (layers "F.Cu") (net 1 "GND"))
    (pad "2" smd rect (at 0 0) (size 0.4 0.4) (layers "F.Cu") (net 1 "GND")))
  (zone (net 1) (net_name "GND") (layer "B.Cu")
    (uuid "00000000-0000-4000-8000-000000000003") (hatch edge 0.5)
    (connect_pads (clearance 0.2)) (min_thickness 0.2) (fill yes)
    (polygon (pts (xy 81 81) (xy 119 81) (xy 119 119) (xy 81 119)))))
"""


@pytest.mark.parametrize("copper", [_SW_PAD, _SW_DRAWING], ids=["pad", "drawing"])
def test_escape_lays_no_via_inside_large_foreign_copper(krt, tmp_path, copper):
    """#937: only pads with a centre within 3 mm, and only a drawing's outline,
    were looked at, so the via in U1.2 shorted GND to SW."""
    src, out = tmp_path / "a.kicad_pcb", tmp_path / "b.kicad_pcb"
    src.write_text(_LARGE_COPPER % copper)
    # Nothing is on the pour yet, so both pads need a via (#1056: U1.1 did not count).
    assert "attempted_pads\": 2" in _tool(krt, "plane_escape.py", src, out)
    vias = _new_vias(src, out)
    assert vias                                 # it is laid beside the large copper
    assert not [v for v in vias if 94.8 < v["at"][0] < 105.2 and 94.8 < v["at"][1] < 105.2]


@pytest.mark.parametrize(("rule", "flags", "gap"), [
    (None, [], 0.25), (0.5, [], 0.5), (0.1, [], 0.25),
    (0.5, ["--hole-to-hole-clearance", "0.3"], 0.3)])
def test_the_escape_vias_keep_the_boards_hole_spacing(krt, tmp_path, rule, flags, gap):
    """#937: 0.25 mm was used whatever the board asked for. Two pads 0.3 mm apart:
    their two drills fit side by side at 0.25 and not at 0.5."""
    src, out = tmp_path / "a.kicad_pcb", tmp_path / "b.kicad_pcb"
    pad = '(pad "%d" smd rect (at %s 0) (size 0.3 1.2) (layers "F.Cu") (net 1 "GND"))'
    pads = "\n".join(pad % at for at in ((1, 12), (2, -8), (3, -7.55)))
    text = _LARGE_COPPER % ""
    i = text.index('    (pad "1" smd rect (at 12 0)')
    src.write_text(text[:i] + pads + ")\n" + text[text.index("  (zone (net 1)"):])
    if rule is not None:
        src.with_suffix(".kicad_pro").write_text(json.dumps(
            {"board": {"design_settings": {"rules": {"min_hole_to_hole": rule}}}}))
    _tool(krt, "plane_escape.py", src, out, *flags)
    a, b = (v for v in _new_vias(src, out) if v["at"][0] < 100)     # not U1.1's
    apart = math.dist(a["at"], b["at"]) - (a["drill"] + b["drill"]) / 2
    assert gap - 1e-6 <= apart < gap + 0.2, (a, b)


# --- prune_orphan_stubs ------------------------------------------------------

def test_prune_removes_the_dead_end_and_nothing_else(krt, tmp_path):
    text = _board(krt, LVDS).read_text(encoding="utf-8")
    uid = "deadbeef-0000-4000-8000-000000001609"
    net = next(iter(_read(_board(krt, LVDS)).segments.values()))["net"]
    number = {name: n for n, name in _net_id_to_name(text).items()}.get(net)
    token = f"(net {number})" if re.search(r"\(net \d+\)", text) else f'(net "{net}")'
    # Far outside the board, so it touches nothing.
    stub = (f'\t(segment (start 1 1) (end 2 1) (width 0.2) (layer "F.Cu") {token} '
            f'(uuid "{uid}"))\n')
    end = text.rstrip().rfind(")")
    src, out = tmp_path / "in.kicad_pcb", tmp_path / "out.kicad_pcb"
    src.write_text(text[:end] + stub + text[end:], encoding="utf-8")

    said = _tool(krt, "prune_orphan_stubs.py", src, out)
    assert re.search(r"removable stubs:\s*1\b", said), said
    assert "Removed 1 segment" in said
    assert set(_read(src).segments) - set(_read(out).segments) == {uid}

    dry = tmp_path / "dry.kicad_pcb"
    _tool(krt, "prune_orphan_stubs.py", src, dry, "--dry-run")
    assert not dry.exists()


# --- qfp_dogbone_fanout ------------------------------------------------------

def test_dogbones_give_fine_pitch_pads_a_stub_and_a_through_via(krt, tmp_path):
    src, out = _board(krt, KIT_DEV), tmp_path / "fan.kicad_pcb"
    _tool(krt, "qfp_dogbone_fanout.py", src, out, "--components", "U102",
          "--via-size", 0.4, "--via-drill", 0.2, "--stub-width", 0.15,
          "--clearance", 0.2, "--exclude-nets", "GND", "+3.3V")
    vias = _new_vias(src, out)
    stubs = set(_read(out).segments) - set(_read(src).segments)
    assert len(vias) >= 20
    assert len(vias) == len(stubs)
    assert all(set(v["layers"]) == {"F.Cu", "B.Cu"} for v in vias)
    assert not {v["net"] for v in vias} & {"GND", "+3.3V", None}
