"""Issue SR-3224 — ``generate_antenna_keepout`` must not save stale fill inside
the keep-out it draws.

The pour's stored ``filled_polygon`` predates the keep-out. Before the fix the
tool wrote the zone and saved the board with that fill untouched, so KiCad DRC
without a refill reported ``items_not_allowed`` — while the tool's own
``drc_delta`` read clean, because it refilled a throwaway copy and graded that.

Two halves, both checked here without KiCad:

* the fill islands that enter the area are dropped from the saved board
  (pure text, so it holds on a box with no kicad-cli);
* when a refill runs, it is the SAVED board that gets it, and the DRC grades
  that board — checked with a fake ``KiCadCli`` that marks what it refilled.

The last test runs the real kicad-cli on the asset-tag board and is skipped
where KiCad is absent; CI is where it runs.
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import ClassVar

import pytest

from kicad_mcp.authoring.antenna_keepout import (
    _poly_hits_rect,
    generate_antenna_keepout,
)

from .test_antenna_rules import ASSET_TAG, _board, _rect


def _fills(text: str) -> list[tuple[str, tuple]]:
    """``(layer, bbox)`` of every ``filled_polygon`` in a board's text."""
    rows = []
    for m in re.finditer(r"\(filled_polygon\s", text):
        depth, i = 0, m.start()
        while True:
            depth += {"(": 1, ")": -1}.get(text[i], 0)
            i += 1
            if depth == 0:
                break
        block = text[m.start():i]
        layer = re.search(r'\(layer "([^"]+)"\)', block).group(1)
        pts = [(float(x), float(y))
               for x, y in re.findall(r"\(xy (-?[\d.]+) (-?[\d.]+)\)", block)]
        xs, ys = zip(*pts, strict=True)
        rows.append((layer, (min(xs), min(ys), max(xs), max(ys))))
    return rows


def _enters(box, rect) -> bool:
    return not (box[2] <= rect[0] or rect[2] <= box[0]
                or box[3] <= rect[1] or rect[3] <= box[1])


# A second GND island on B.Cu well clear of the antenna (rect ≈ 4..16 x 4..10).
_CLEAR_ISLAND = f"""
	(zone (net 2) (net_name "GND") (layer "B.Cu") (uuid "z2")
		(hatch edge 0.5)
		(polygon (pts {_rect(25, 15, 40, 30)}))
		(filled_polygon (layer "B.Cu") (pts {_rect(25, 15, 40, 30)})))"""


def test_the_saved_board_carries_no_fill_inside_the_new_keepout(tmp_path):
    """The defect itself: the fixture's GND pour is filled across the whole
    board, antenna included. Before SR-3224 that fill was saved untouched."""
    pcb = _board(tmp_path)
    assert any(layer == "B.Cu" for layer, _ in _fills(pcb.read_text()))
    out = generate_antenna_keepout(pcb, antenna_ref="AE1", drc=False,
                                   refill=False)
    assert out["ok"], out
    rect = out["rect_mm"]
    saved = Path(out["pcb_out"]).read_text()
    inside = [(ly, b) for ly, b in _fills(saved)
              if ly in out["layers"] and _enters(b, rect)]
    assert inside == [], inside
    assert out["stale_fills_dropped"] == [
        {"net": "GND", "layer": "B.Cu", "bbox": [0.0, 0.0, 40.0, 30.0]}]
    # Not refilled, so the pour is unfilled on that layer — and it says so.
    assert out["zone_refill"] == {"refilled": False, "reason": "refill=False"}
    assert any("NOT refilled" in w for w in out["warnings"]), out["warnings"]
    # The zone outline itself survives: only its stale fill went.
    assert '(uuid "z1")' in saved


def test_a_fill_island_clear_of_the_keepout_is_left_alone(tmp_path):
    pcb = _board(tmp_path, extra_items=_CLEAR_ISLAND)
    out = generate_antenna_keepout(pcb, antenna_ref="AE1", drc=False,
                                   refill=False)
    saved = _fills(Path(out["pcb_out"]).read_text())
    assert saved == [("B.Cu", (25.0, 15.0, 40.0, 30.0))]
    assert len(out["stale_fills_dropped"]) == 1


def test_a_pour_allowing_area_drops_no_fill(tmp_path):
    """``copperpour allowed`` bars no pour, so the stored fill is not stale."""
    pcb = _board(tmp_path)
    out = generate_antenna_keepout(pcb, antenna_ref="AE1", drc=False,
                                   refill=False, copperpour="allowed")
    assert out["stale_fills_dropped"] == []
    assert len(_fills(Path(out["pcb_out"]).read_text())) == 1


def test_the_island_test_is_geometry_not_bbox():
    rect = (4.0, 4.0, 16.0, 10.0)
    # An L around the rectangle's corner: its bbox covers the rect, it doesn't.
    ell = [(0, 0), (30, 0), (30, 3), (3, 3), (3, 30), (0, 30)]
    assert not _poly_hits_rect(ell, rect)
    # The rectangle wholly inside a plane: no vertex inside, no edge crossing.
    assert _poly_hits_rect([(0, 0), (40, 0), (40, 30), (0, 30)], rect)
    # A thin bar crossing it with every vertex outside.
    assert _poly_hits_rect([(0, 6), (40, 6), (40, 7), (0, 7)], rect)
    # Touching the edge is not entering.
    assert not _poly_hits_rect([(16, 0), (20, 0), (20, 30), (16, 30)], rect)


class _Res:
    def __init__(self, report=None):
        self.returncode, self.stderr, self.report = 0, "", report
        self.zone_fills = {"checked": True, "copper_changed": True}

    @property
    def ok(self):
        return True


class _FakeCli:
    """Refill writes a marker island; DRC records which board text it graded."""
    MARK = '(filled_polygon (layer "F.Cu") (pts (xy 30 20) (xy 31 20) (xy 31 21)))'
    calls: ClassVar[list] = []

    def __init__(self, *a, **k):
        pass

    def refill_zones(self, pcb, rules_from=None):
        text = Path(pcb).read_text()
        Path(pcb).write_text(text.replace('(uuid "z1")',
                                          f'(uuid "z1")\n\t\t{self.MARK}', 1))
        self.calls.append(("refill", Path(pcb).name))
        return _Res()

    def drc(self, pcb, report_path=None, **kw):
        self.calls.append(("drc", Path(pcb).name,
                           self.MARK in Path(pcb).read_text()))
        return _Res({"violations": [], "unconnected_items": []})


def test_the_refill_lands_in_the_saved_board_and_drc_grades_it(
        tmp_path, monkeypatch):
    """Before SR-3224 the refill ran on a staged copy only: the DRC read clean
    and the file on disk kept the stale fill."""
    import kicad_mcp.cli as cli_mod
    monkeypatch.setattr(cli_mod, "KiCadCli", _FakeCli)
    _FakeCli.calls = []
    pcb = _board(tmp_path)
    out = generate_antenna_keepout(pcb, antenna_ref="AE1", drc=True)
    assert out["ok"], out
    assert out["zone_refill"]["refilled"] is True, out["zone_refill"]
    assert _FakeCli.MARK in Path(out["pcb_out"]).read_text()
    refills = [c for c in _FakeCli.calls if c[0] == "refill"]
    assert len(refills) == 1, _FakeCli.calls          # not refilled twice
    graded_after = [c for c in _FakeCli.calls if c[0] == "drc"][-1]
    assert graded_after[2] is True                     # the refilled board
    assert out["drc_after_graded"] == "saved_board"
    assert not any("NOT refilled" in w for w in out["warnings"])


def test_a_failed_refill_never_raises_and_says_why(tmp_path, monkeypatch):
    import kicad_mcp.cli as cli_mod

    def _missing(*a, **k):
        msg = "kicad-cli not found"
        raise FileNotFoundError(msg)
    monkeypatch.setattr(cli_mod, "KiCadCli", _missing)
    out = generate_antenna_keepout(_board(tmp_path), antenna_ref="AE1",
                                   drc=False)
    assert out["ok"]
    assert out["zone_refill"]["refilled"] is False
    assert "kicad-cli not found" in out["zone_refill"]["reason"]
    assert any("NOT refilled" in w for w in out["warnings"])


# --- the real thing, where KiCad is installed --------------------------------

def _kicad_cli():
    from kicad_mcp.cli import find_kicad_cli
    try:
        return find_kicad_cli()
    except FileNotFoundError:
        return None


@pytest.mark.skipif(not ASSET_TAG.exists(), reason="asset tag board absent")
def test_asset_tag_saved_board_is_drc_clean_without_a_refill(tmp_path):
    """The issue's own check: DRC on the SAVED board, with no refill, reports
    no ``items_not_allowed``. Needs kicad-cli; skipped (never passed) without."""
    if _kicad_cli() is None:
        pytest.skip("kicad-cli not found — the refill and DRC need KiCad")
    from kicad_mcp.cli import KiCadCli

    work = tmp_path / "tag.kicad_pcb"
    shutil.copy(ASSET_TAG, work)
    for ext in (".kicad_dru", ".kicad_pro"):
        if ASSET_TAG.with_suffix(ext).exists():
            shutil.copy(ASSET_TAG.with_suffix(ext), work.with_suffix(ext))
    fixed = tmp_path / "fixed.kicad_pcb"
    shutil.copy(work.with_suffix(".kicad_pro"), fixed.with_suffix(".kicad_pro"))

    out = generate_antenna_keepout(work, antenna_ref="E1", out_pcb=fixed)
    assert out["ok"], out
    assert out["zone_refill"]["refilled"] is True, out["zone_refill"]
    assert out["drc_after_graded"] == "saved_board"

    res = KiCadCli().drc(fixed, report_path=tmp_path / "plain.drc.json",
                         schematic_parity=False, rules_from=fixed)
    report = res.report or json.loads((tmp_path / "plain.drc.json").read_text())
    bad = [v for v in report.get("violations", [])
           if v.get("type") == "items_not_allowed"]
    assert bad == [], bad
