"""SR-2135 — a label SR-1797's promotion widens must not leave a power glyph under it.

``promote_one_label_per_net`` turns a net's only label into a ``global_label`` after the
solve, 3.35 mm wider than the label every glyph pass sized. On the SR-1814 arm-E
``tinytapeout_demo_root_blk5`` sheet (a 1x24 header, a GND or +3V3 glyph on the pin row
above a label) the default build shipped six ``power_glyph_on_label`` LETHALs, every one
on a promoted label. ``promoted_glyph_restub`` now moves those glyphs, on the file.
"""
from __future__ import annotations

import json
from pathlib import Path

from kicad_mcp.authoring.project_builder import build_project
from kicad_mcp.authoring.sch import one_global_label
from kicad_mcp.authoring.sch.boundary_score import score_schematic

_NAME = "tinytapeout_demo_root_blk5"
_SPEC = (Path(__file__).resolve().parents[2] / "experiments" / "arm_e_1814" / "runs" / "test"
         / _NAME / f"{_NAME}.spec.json")


def _glyphs_on_global_labels(out: Path) -> list[str]:
    """The global labels a power glyph is drawn on, LETHAL, in the default build."""
    res = build_project(json.loads(_SPEC.read_text()), out, project_name=_NAME,
                        preserve_edits=False, strict_footprints=False)
    got = score_schematic(Path(res["files"]["sch"])).to_dict()
    return sorted(v["description"] for vs in got["violations"].values() for v in vs
                  if v["kind"] == "power_glyph_on_label" and "global_label" in v["description"])


def test_no_glyph_left_on_a_promoted_label(tmp_path):
    assert _glyphs_on_global_labels(tmp_path) == []


def test_without_the_restub_the_promotion_ships_the_lethal(tmp_path, monkeypatch):
    """The control: the same build with the pass switched off ships them."""
    monkeypatch.setattr(one_global_label, "restub_glyphs_off_promoted",
                        lambda text, *a, **k: (text, []))
    assert len(_glyphs_on_global_labels(tmp_path)) >= 4
