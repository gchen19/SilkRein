"""SR-495 — ``build_project`` forwards the remaining ``build_pcb`` pour knobs.

``build_pcb`` has always taken ``pour_clearance_mm`` / ``pour_thermal`` /
``pour_style``; the one-call authoring path did not, so a spec built through
``build_project`` was stuck with thermal-relief pad-to-zone connections. On a
board whose ground pads are 0402/0603 that is a guaranteed ``starved_thermal``
DRC error: KiCad wants a minimum of 2 thermal spokes and a chip land cannot fit
them. The other defaults are unchanged. ``pour_thermal`` is the exception:
unset, a 2-layer board's ground pour is solid (#163 for the default pour, #324
for one that was asked for), so the spoked board now needs ``pour_thermal=True``.
"""
from __future__ import annotations

import inspect
import re
import shutil
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb_writer import PourStyle


def _spec():
    parts = [{"ref": "R1", "value": "10k", "footprint": "0805",
              "symbol": "Device:R", "at_mm": [100.0, 100.0],
              "pcb_at_mm": [20.0, 12.0]}]
    for i in range(6):
        parts.append({"ref": f"C{i + 1}", "value": "100nF", "footprint": "0402",
                      "symbol": "Device:C",
                      "at_mm": [100.0 + 5 * i, 110.0],
                      "pcb_at_mm": [8.0 + 5.0 * i, 24.0]})
    nets = [
        {"name": "VCC",
         "nodes": [["R1", "1"]] + [[f"C{i + 1}", "1"] for i in range(6)]},
        {"name": "GND",
         "nodes": [["R1", "2"]] + [[f"C{i + 1}", "2"] for i in range(6)]},
    ]
    return {"parts": parts, "nets": nets,
            "board": {"layers": 2, "size_mm": [40.0, 40.0],
                      "origin_mm": [0.0, 0.0]}}


def _build(tmp_path: Path, name: str, **kw) -> Path:
    out = tmp_path / name
    res = build_project(spec=_spec(), out_dir=out, project_name=name,
                        generate_pours=True, **kw)
    assert res["ok"], res
    return Path(res["files"]["pcb"])


# --- the knobs exist on the one-call path -----------------------------------

@pytest.mark.parametrize("knob", ["pour_clearance_mm", "pour_copper_clearance_mm", "pour_thermal",
                                  "pour_style"])
def test_build_project_accepts_pour_knob(knob):
    assert knob in inspect.signature(build_project).parameters


def test_pour_knob_defaults_match_build_pcb():
    """Defaults must mirror ``build_pcb``'s or an existing spec would drift.

    ``pour_thermal`` is unset (``None``) on ``build_project`` since #163: a
    2-layer board's ground pour resolves to solid, asked for or not (#324), and
    an asked-for pour on a board with more layers resolves to ``build_pcb``'s
    default."""
    from silkroute.authoring.authoring import ground_pour_default as gpd
    from silkroute.authoring.authoring.project_builder_options import _BuildOptions

    from kicad_mcp.authoring.pcb_writer import build_pcb, parse_spec
    proj = inspect.signature(build_project).parameters
    pcb = inspect.signature(build_pcb).parameters
    for knob in ("pour_clearance_mm", "pour_copper_clearance_mm", "pour_style"):
        assert proj[knob].default == pcb[knob].default, knob
    assert proj["pour_thermal"].default is None
    asked, _ = gpd.resolve(_BuildOptions(generate_pours=True), parse_spec(_spec()))
    assert asked.pour_thermal is False
    four = _spec()
    four["board"]["layers"] = 4
    planes, _ = gpd.resolve(_BuildOptions(generate_pours=True), parse_spec(four))
    assert planes.pour_thermal is pcb["pour_thermal"].default is True


# --- and actually reach the emitter -----------------------------------------

def test_pour_thermal_false_emits_solid_connection(tmp_path: Path):
    """``pour_thermal=False`` is the knob that clears ``starved_thermal`` on a
    chip-passive ground: it connects pads to the zone with solid copper."""
    thermal = _build(tmp_path, "thermal", pour_thermal=True).read_text()
    solid = _build(tmp_path, "solid", pour_thermal=False).read_text()
    assert thermal != solid, "pour_thermal never reached the emitter"
    assert "(connect_pads yes" in solid
    assert "(connect_pads yes" not in thermal


def test_pour_clearance_reaches_the_zone(tmp_path: Path):
    """``pour_clearance_mm`` insets the zone outline from the board edge."""
    def _first_zone_x(text: str) -> float:
        zone = text[text.index("(zone"):]
        return float(re.search(r"\(xy ([-\d.]+) ", zone).group(1))

    tight = _first_zone_x(_build(tmp_path, "tight",
                                 pour_clearance_mm=0.5).read_text())
    wide = _first_zone_x(_build(tmp_path, "wide",
                                pour_clearance_mm=0.9).read_text())
    assert wide > tight, (wide, tight)
    assert wide - tight == pytest.approx(0.4, abs=1e-6)


def _zone_clearances(text: str) -> set[float]:
    return {float(v) for v in re.findall(
        r"\(connect_pads(?: yes)?\n\t\t\t\(clearance ([\d.]+)\)", text)}


def test_edge_inset_is_not_the_copper_clearance(tmp_path: Path):
    """#267: the inset moved the outline alone while the docstring called it the
    clearance. It still does, and the build now says so."""
    res = build_project(spec=_spec(), out_dir=tmp_path / "a", project_name="a",
                        generate_pours=True, pour_clearance_mm=1.5)
    default = _zone_clearances(_build(tmp_path, "d").read_text())
    assert _zone_clearances(Path(res["files"]["pcb"]).read_text()) == default
    assert any("pour_clearance_mm=1.5 insets" in w and "pour_copper_clearance_mm" in w
               for w in res["warnings"])


def test_copper_clearance_reaches_every_pour(tmp_path: Path):
    """#267: ``pour_copper_clearance_mm`` is the zone's clearance, and moves nothing else."""
    plain = _build(tmp_path / "p", "p").read_text()
    wide = _build(tmp_path / "w", "p", pour_copper_clearance_mm=0.6).read_text()
    assert _zone_clearances(wide) == {0.6}
    was, = _zone_clearances(plain)
    assert wide.replace("(clearance 0.6)", f"(clearance {was:g})") == plain


def test_copper_clearance_below_the_board_rule_is_said(tmp_path: Path):
    res = build_project(spec=_spec(), out_dir=tmp_path / "n", project_name="n",
                        generate_pours=True, pour_copper_clearance_mm=0.01)
    assert any("KiCad keeps the larger" in w for w in res["warnings"])
    with pytest.raises(ValueError, match="pour_copper_clearance_mm"):
        _build(tmp_path, "neg", pour_copper_clearance_mm=-0.1)


@pytest.mark.parametrize("shape", ["plane", "island"])
def test_copper_clearance_reaches_recipe_pours(tmp_path: Path, shape):
    from kicad_mcp.authoring.pcb_writer import build_pcb
    out = tmp_path / "r.kicad_pcb"
    build_pcb(_spec(), out, pour_copper_clearance_mm=0.7,
              pour_specs=[{"net": "GND", "layers": ["B.Cu", "F.Cu"], "shape": shape}])
    assert _zone_clearances(out.read_text()) == {0.7}


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")
def test_the_filled_pour_keeps_the_gap_asked_for(tmp_path: Path):
    """The oracle: after KiCad's refill, no GND fill is nearer than that to a VCC pad."""
    from silkroute.authoring.authoring.return_path_sites import SiteChecker
    from silkroute.core.cli import KiCadCli

    def gap(name, **kw) -> float:
        pcb = _build(tmp_path / name, name, generate_stitching=True, **kw)
        assert KiCadCli().refill_zones(pcb).ok
        sites = SiteChecker(pcb, "VCC", via_size_mm=0.6, via_drill_mm=0.3)
        zones = [c for c in sites.copper if c.what == "zone GND on F.Cu"]
        assert zones
        # C1 pad 1 is on VCC at its centre plus half of the 0402 pad's height
        pads = [c for c in sites.copper if c.net == "VCC" and c.what.startswith("pad C")]
        return min(z.dist(x, y) for p in pads for z in zones
                   for x, y in (((p.bbox[0] + p.bbox[2]) / 2, p.bbox[1]),
                                ((p.bbox[0] + p.bbox[2]) / 2, p.bbox[3])))

    assert gap("plain") < 0.5
    assert gap("wide", pour_copper_clearance_mm=0.6) == pytest.approx(0.6, abs=0.01)


def test_pour_style_reaches_the_zone(tmp_path: Path):
    hatched = _build(tmp_path, "hatched",
                     pour_style=PourStyle(fill_mode="hatched")).read_text()
    assert "(fill yes\n\t\t\t(mode hatch)" in hatched or "(mode hatch)" in hatched


def test_defaults_are_byte_identical(tmp_path: Path):
    """Passing the knobs explicitly at their defaults changes nothing — the
    contract that keeps every existing spec emitting the same bytes."""
    implicit = _build(tmp_path / "implicit", "p").read_bytes()
    explicit = _build(tmp_path / "explicit", "p", pour_clearance_mm=0.5,
                      pour_thermal=False, pour_style=None).read_bytes()
    assert implicit == explicit
    # #324: on this 2-layer board the default is the solid connection, and
    # thermal relief is the opt-in.
    assert b"(connect_pads yes" in implicit
    spoked = _build(tmp_path / "spoked", "p", pour_thermal=True).read_bytes()
    assert b"(connect_pads yes" not in spoked
