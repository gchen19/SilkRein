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

@pytest.mark.parametrize("knob", ["pour_clearance_mm", "pour_thermal",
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
    for knob in ("pour_clearance_mm", "pour_style"):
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
    import re

    def _first_zone_x(text: str) -> float:
        zone = text[text.index("(zone"):]
        return float(re.search(r"\(xy ([-\d.]+) ", zone).group(1))

    tight = _first_zone_x(_build(tmp_path, "tight",
                                 pour_clearance_mm=0.5).read_text())
    wide = _first_zone_x(_build(tmp_path, "wide",
                                pour_clearance_mm=0.9).read_text())
    assert wide > tight, (wide, tight)
    assert wide - tight == pytest.approx(0.4, abs=1e-6)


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
