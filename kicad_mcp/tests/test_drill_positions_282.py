"""#282 — ``diff_gerbers_vs_pcb`` compares hole POSITIONS, not only counts.

``drill_count_consistent`` counts hits per plating and size, so a drill file
from the wrong origin, a mirrored one, or one from an older revision with the
same census passed. Every bundle below carries the right counts.

``fixtures/drill_positions_282`` is a 4-layer board with a through via, blind,
buried and micro vias, and a rotated footprint with a plated slot, a plated and
a non-plated hole, with KiCad 10.0.9's own exports of it: ``page_origin`` (the
default, metric) and ``place_origin_inch`` (gerbers and drills on the
drill/place origin, drills in inches with routed slots and split PTH / NPTH).
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest
from silkroute.core import sexpr
from silkroute.fab import drill_positions as dp

from kicad_mcp import gerber_inspect as gi

FIX = Path(__file__).parent / "fixtures" / "drill_positions_282"
PCB = FIX / "blind_buried.kicad_pcb"


@pytest.fixture(params=["full", "degraded"])
def mode(request, monkeypatch):
    if request.param == "degraded":
        monkeypatch.setattr(gi, "gerbonara_available", lambda: False)
    elif not gi.gerbonara_available():
        pytest.skip("needs the gerber extra")
    return request.param


@pytest.fixture()
def bundle(tmp_path) -> Path:
    return Path(shutil.copytree(FIX / "page_origin", tmp_path / "fab"))


def _checks(directory, pcb=PCB) -> dict:
    res = gi.diff_gerbers_vs_pcb(directory, pcb).to_dict()
    assert res["errors"] == []
    return {"ok": res["ok"], **{c["name"]: c for c in res["checks"]}}


def _edit_coordinates(directory: Path, fn) -> None:
    """Rewrite every decimal ``X…Y…`` pair of the bundle's drill files."""
    def sub(m: re.Match) -> str:
        x, y = fn(float(m.group(1)), float(m.group(2)))
        return f"X{x:.3f}Y{y:.3f}"
    for drl in directory.glob("*.drl"):
        drl.write_text(re.sub(r"X(-?[\d.]+)Y(-?[\d.]+)", sub, drl.read_text()))


# --- real exports pass ---------------------------------------------------------


@pytest.mark.parametrize("name", ["page_origin", "place_origin_inch"])
def test_blind_and_buried_via_bundle_passes(name, mode):
    res = _checks(FIX / name)
    assert res["ok"], [c for c in res.values() if isinstance(c, dict) and not c["ok"]]
    d = res["drill_positions"]["detail"]
    assert (d["board_holes"], d["drill_hits"], d["matched"]) == (9, 9, 9)
    assert d["gerber_origin"] == {"page_origin": "page origin",
                                  "place_origin_inch": "drill/place origin"}[name]


def test_the_fixture_covers_every_kind_of_hole():
    holes = dp.board_holes(sexpr.load(PCB))
    assert sorted({h.span for h in holes}) == [(1, 2), (1, 4), (2, 3), (3, 4)]
    assert {h.kind for h in holes} == {"plated", "nonplated"}
    slot = next(h for h in holes if h.hx)
    # 0.6 x 1.6 slot at 75 degrees: the file's G85 runs (111.749, 109.737) to
    # (112.715, 109.995).
    assert (slot.x, slot.y) == pytest.approx((112.232, 109.866), abs=1e-3)
    assert (abs(slot.hx), abs(slot.hy)) == pytest.approx((0.483, 0.129), abs=1e-3)


@pytest.mark.parametrize("args", [
    [], ["--excellon-units", "in"], ["--excellon-oval-format", "route"],
    ["--excellon-zeros-format", "suppressleading"],
    ["--excellon-zeros-format", "suppresstrailing"],
    ["--excellon-zeros-format", "keep", "--excellon-units", "in"],
    ["--excellon-min-header"], ["--excellon-separate-th"],
    ["--excellon-zeros-format", "suppresstrailing", "--excellon-units", "in",
     "--drill-origin", "plot"],
], ids=lambda a: " ".join(a) or "default")
def test_every_excellon_dialect_kicad_writes_is_read(args, tmp_path):
    if shutil.which("kicad-cli") is None:
        pytest.skip("kicad-cli not on PATH")
    subprocess.run(["kicad-cli", "pcb", "export", "drill", str(PCB),
                    "-o", f"{tmp_path}/", *args], check=True, capture_output=True,
                   timeout=120)
    files = [dp.read_drill_file(p) for p in sorted(tmp_path.glob("*.drl"))]
    res = dp.drill_position_check(PCB, files, None, None)
    assert res["ok"], res["detail"]
    assert res["detail"]["matched"] == 9


# --- right counts, wrong places --------------------------------------------------


def test_a_drill_file_shifted_by_1_mm_fails_and_names_the_offset(bundle, mode):
    _edit_coordinates(bundle, lambda x, y: (x + 1.0, y))
    res = _checks(bundle)
    assert res["drill_count_consistent"]["ok"]      # the counts cannot see it
    pos = res["drill_positions"]
    assert not pos["ok"] and not res["ok"]
    assert pos["detail"]["displacement"] == {
        "mirror": None, "offset_mm": [1.0, 0.0], "explains": "all holes"}
    assert any("offset by (+1, +0) mm" in p for p in pos["detail"]["problems"])


def test_drills_on_another_origin_than_the_gerbers_fail(bundle, mode):
    for p in bundle.glob("*.drl"):
        p.unlink()
    for p in (FIX / "place_origin_inch").glob("*.drl"):
        shutil.copy(p, bundle)
    res = _checks(bundle)
    assert res["drill_count_consistent"]["ok"], res["drill_count_consistent"]
    d = res["drill_positions"]["detail"]
    assert not res["drill_positions"]["ok"]
    # The board's drill/place origin is (100, 120).
    assert d["displacement"]["offset_mm"] == pytest.approx([-100.0, -120.0], abs=2e-3)


def test_a_mirrored_drill_file_is_named(bundle):
    _edit_coordinates(bundle, lambda x, y: (x, -y))    # --excellon-mirror-y
    d = _checks(bundle)["drill_positions"]["detail"]
    assert d["displacement"] == {"mirror": "top-bottom (Y)", "offset_mm": [0.0, 0.0],
                                 "explains": "all holes"}


def test_a_stale_drill_file_fails_on_the_hole_that_moved(tmp_path, mode):
    board = tmp_path / PCB.name
    old = PCB.read_text()
    board.write_text(old.replace("(via (at 120 105)", "(via (at 120 106)"))
    assert board.read_text() != old
    res = _checks(FIX / "page_origin", board)
    assert res["drill_count_consistent"]["ok"]
    d = res["drill_positions"]["detail"]
    assert not res["drill_positions"]["ok"]
    assert [h["at_mm"] for h in d["holes_without_hit"]] == [[120.0, 106.0]]
    assert [h["at_mm"] for h in d["hits_without_hole"]] == [[120.0, 105.0]]


def test_a_blind_via_drilled_through_another_layer_pair_fails(tmp_path):
    board = tmp_path / PCB.name
    board.write_text(PCB.read_text().replace(
        '(via blind (at 124 105) (size 0.6) (drill 0.25) (layers "In1.Cu" "In2.Cu")',
        '(via blind (at 124 105) (size 0.6) (drill 0.25) (layers "F.Cu" "In1.Cu")'))
    d = _checks(FIX / "page_origin", board)["drill_positions"]["detail"]
    assert [h["layers"] for h in d["holes_without_hit"]] == [[1, 2]]
    assert [h["layers"] for h in d["hits_without_hole"]] == [[2, 3]]


def test_a_slot_cut_the_wrong_way_fails(tmp_path):
    board = tmp_path / PCB.name
    board.write_text(PCB.read_text().replace("(at 2 1 75)", "(at 2 1 165)"))
    d = _checks(FIX / "page_origin", board)["drill_positions"]["detail"]
    assert [h["from"] for h in d["holes_without_hit"]] == ["J1.1"]


def test_a_drill_line_that_cannot_be_read_fails(bundle):
    drl = bundle / "blind_buried.drl"
    drl.write_text(drl.read_text().replace("X120.0Y-105.0", "X120.0Y-105.0\nR2X1.0"))
    pos = _checks(bundle)["drill_positions"]
    assert not pos["ok"]
    assert pos["detail"]["unreadable_lines"] == ["blind_buried.drl: R2X1.0"]


# --- outline ---------------------------------------------------------------------


def test_a_bundle_without_edge_cuts_says_the_outline_is_missing(bundle, mode):
    (bundle / "blind_buried-Edge_Cuts.gm1").unlink()
    res = _checks(bundle)
    oc = res["board_outline_size"]
    assert not oc["ok"] and not res["ok"]
    assert oc["detail"]["checked"] is False
    assert "outline missing" in oc["detail"]["error"]
