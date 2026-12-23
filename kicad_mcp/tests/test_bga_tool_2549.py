"""SR-2549 to-do 4: ``generate_footprint_bga``, and :func:`bga` measured against
KiCad's stock ``Package_BGA`` library (paste, courtyard, attr, A1 marks)."""
from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from kicad_mcp import sexpr
from kicad_mcp.authoring.library_footprint import resolve_library_footprint_path
from kicad_mcp.footprints import bga, find_pad_overlaps, run_drc, save_to_pretty
from kicad_mcp.footprints.parse import parse_kicad_mod
from kicad_mcp.footprints.validate import find_silk_over_pads
from kicad_mcp.server import generate_footprint_bga

REPO = Path(__file__).resolve().parents[2]


def _kids(node, head):
    return [c for c in node if isinstance(c, list) and c and str(c[0]) == head]


def _xy(path, layer: str, kinds=("fp_line", "fp_rect", "fp_poly")) -> list[tuple[float, float]]:
    """Line / rect / polygon points drawn on ``layer``."""
    out = []
    for kind in kinds:
        for n in _kids(sexpr.load(path), kind):
            if str(_kids(n, "layer")[0][1]) == layer:
                pts = _kids(n, "start") + _kids(n, "end")
                pts += [p for q in _kids(n, "pts") for p in _kids(q, "xy")]
                out += [(float(p[1]), float(p[2])) for p in pts]
    return out


def _bbox(pts):
    xs, ys = zip(*pts, strict=True)
    return min(xs), min(ys), max(xs), max(ys)


def _pads(path) -> dict[str, tuple]:
    pads = parse_kicad_mod(path).pads
    out = {p.number: (round(p.position_mm[0], 3), round(p.position_mm[1], 3),
                      round(p.size_mm[0], 3), round(p.size_mm[1], 3), p.shape,
                      frozenset(p.layers)) for p in pads}
    assert len(out) == len(pads)          # no ball emitted twice
    return out


def _call(out_dir, **over):
    kw = {"name": "B", "rows": 4, "cols": 4, "pitch_mm": 0.8,
          "ball_diameter_mm": 0.4, "out_dir": str(out_dir)}
    return generate_footprint_bga(**{**kw, **over})


# stock id -> rows, cols, pitch, pad, body X, body Y
STOCK = {
    "LFBGA-100_10x10mm_Layout10x10_P0.8mm": (10, 10, 0.8, 0.5, 10, 10),
    "BGA-256_14.0x14.0mm_Layout16x16_P0.8mm_Ball0.45mm_Pad0.32mm_NSMD":
        (16, 16, 0.8, 0.32, 14, 14),
    "ST_UFBGA-73_5x5mm_Layout9x9_P0.5mm": (9, 9, 0.5, 0.23, 5, 5),
    "TFBGA-48_6x10mm_Layout6x8_P0.75mm": (8, 6, 0.75, 0.36, 6, 10),
    # rows past Y (AA..AF), and corner balls including A1 missing
    "BGA-672_27.0x27.0mm_Layout26x26_P1.0mm_Ball0.6mm_Pad0.5mm_NSMD":
        (26, 26, 1.0, 0.5, 27, 27),
}


@pytest.mark.parametrize("stock_id", STOCK)
def test_matches_the_stock_footprint(stock_id, tmp_path):
    stock = resolve_library_footprint_path(f"Package_BGA:{stock_id}")[0]
    if stock is None:
        pytest.skip("KiCad stock footprint libraries not installed")
    rows, cols, pitch, pad, bx, by = STOCK[stock_id]
    want = _pads(stock)
    full = _call(tmp_path, name="full", rows=rows, cols=cols, pitch_mm=pitch,
                 ball_diameter_mm=pad, pad_diameter_mm=pad)
    missing = sorted(set(_pads(full["path"])) - set(want))
    res = _call(tmp_path, name="G", rows=rows, cols=cols, pitch_mm=pitch,
                ball_diameter_mm=pad, pad_diameter_mm=pad,
                body_length_mm=bx, body_width_mm=by, depopulated_balls=missing)
    assert res["ok"] and res["warnings"] == []
    assert _pads(res["path"]) == want     # name, position, size, shape, layers
    assert res["pad_count"] == len(want)
    assert parse_kicad_mod(res["path"]).attr == parse_kicad_mod(stock).attr == "smd"
    for layer in ("F.CrtYd", "F.Fab", "F.SilkS"):
        got, ref = _bbox(_xy(res["path"], layer)), _bbox(_xy(stock, layer))
        if layer == "F.SilkS":            # the A1 triangle; stock also draws the body
            got, ref = got[:2], ref[:2]
        assert got == pytest.approx(ref, abs=0.05), layer


def test_rows_past_y_double_up_and_skip_letters(tmp_path):
    res = _call(tmp_path, rows=22, cols=1)
    pads = _pads(res["path"])               # top to bottom: KiCad re-sorts the file
    rows = [n[:-1] for n in sorted(pads, key=lambda n: pads[n][1])]
    assert rows == [*"ABCDEFGHJKLMNPRTUVWY", "AA", "AB"]
    assert res["pad_count"] == 22


def test_a1_marks_survive_a_depopulated_a1(tmp_path):
    res = _call(tmp_path, depopulated_balls=[" a1 "],
                body_length_mm=4.0, body_width_mm=4.0)
    assert res["pad_count"] == 15 and "A1" not in _pads(res["path"])
    half = 2.0
    fab = _xy(res["path"], "F.Fab")
    assert (-half, -half) not in fab and (half, half) in fab    # chamfered at A1
    # The mark is the polygon; the lines are the body outline (#573).
    silk = _bbox(_xy(res["path"], "F.SilkS", kinds=("fp_poly",)))
    assert silk[2] < -half and silk[3] < -half                  # off the body


@pytest.mark.parametrize("over,needle", [
    ({"rows": 0}, "positive"),
    ({"cols": -1}, "positive"),
    ({"pitch_mm": 0}, "pitch_mm"),
    ({"pitch_mm": float("nan")}, "pitch_mm"),
    ({"ball_diameter_mm": 0}, "ball_diameter_mm"),
    ({"pad_diameter_mm": 0}, "pad_diameter_mm"),
    ({"pad_diameter_mm": 0.8}, "short"),
    ({"body_length_mm": -1}, "body_length_mm"),
    ({"rows": 421, "cols": 1}, "JEDEC"),
    ({"depopulated_balls": ["I1"]}, "I1"),          # no row I
    ({"depopulated_balls": ["A5"]}, "A5"),          # past the last column
    ({"rows": 1, "cols": 1, "depopulated_balls": ["A1"]}, "no balls"),
])
def test_bad_input_is_a_structured_refusal(over, needle, tmp_path):
    res = _call(tmp_path, **over)
    assert res["ok"] is False and needle in res["error"]
    assert res["path"] is None and res["pad_count"] == 0
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("over,needle", [
    ({"ball_diameter_mm": 0.8}, "touch"),
    ({"pad_diameter_mm": 0.45}, "> ball diameter"),
    ({"cols": 8, "body_length_mm": 4.0, "body_width_mm": 8.0}, "order"),
])
def test_suspect_input_warns(over, needle, tmp_path):
    res = _call(tmp_path, **over)
    assert res["ok"] and len(res["warnings"]) == 1 and needle in res["warnings"][0]


def test_resolved_defaults(tmp_path):
    r = _call(tmp_path, cols=6)["resolved"]
    assert r == {"pad_diameter_mm": 0.3, "pad_gap_mm": 0.5, "body_length_mm": 5.0,
                 "body_width_mm": pytest.approx(3.4), "body_defaulted": True}


def test_extraction_refuses_an_off_grid_depopulation():
    """generate_part reports the same refusal instead of populating the ball."""
    from kicad_mcp.extraction import BallGrid, FootprintExtraction
    from kicad_mcp.extraction.generate import _dispatch_bga, _DispatchError
    ext = FootprintExtraction(
        part_number="X", package_family="FBGA-4", pin_count=4, pads=[], pins=[],
        ball_grid=BallGrid(rows="A-B", cols="1-2", pitch_mm=0.5,
                           ball_diameter_mm=0.3, depopulated_balls=["C1"]))
    with pytest.raises(_DispatchError, match="C1"):
        _dispatch_bga(ext, "FBGA-4")


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not installed")
@pytest.mark.parametrize("rows,cols,pitch,pad", [(10, 10, 0.8, 0.5), (9, 9, 0.5, 0.28)])
def test_kicad_loads_it_and_drc_is_clean(rows, cols, pitch, pad, tmp_path):
    pretty = tmp_path / "lib.pretty"
    res = _call(pretty, rows=rows, cols=cols, pitch_mm=pitch, ball_diameter_mm=pad,
                pad_diameter_mm=pad)
    fp = parse_kicad_mod(res["path"])
    assert find_pad_overlaps(fp) == [] and find_silk_over_pads(fp) == []
    drc = run_drc(Path(res["path"]))
    assert drc.ok, drc.violations
    svg = tmp_path / "svg"
    svg.mkdir()
    r = subprocess.run(["kicad-cli", "fp", "export", "svg", str(pretty), "-o", str(svg),
                        "--layers", "F.Cu"], capture_output=True, text=True,
                       stdin=subprocess.DEVNULL, timeout=120, check=False)
    assert r.returncode == 0, r.stderr
    [out] = svg.glob("*.svg")
    assert out.read_text().count("<circle") == rows * cols


def test_generator_alone_carries_paste(tmp_path):
    """The generate_part path goes through :func:`bga`, not the tool."""
    path = save_to_pretty(bga(name="B", rows=2, cols=2, pitch_mm=0.5,
                              ball_diameter_mm=0.3), tmp_path)
    assert {p[5] for p in _pads(path).values()} == {
        frozenset({"F.Cu", "F.Mask", "F.Paste"})}


def test_tool_is_registered_grouped_and_its_description_fits(tmp_path):
    import kicad_mcp.server as server
    tool = {t.name: t for t in asyncio.run(server.mcp.list_tools())}["generate_footprint_bga"]
    assert len(tool.description) <= 1500     # the client cuts at 2048 (SR-2196)
    groups = json.loads((REPO / "evals" / "tool_groups.json").read_text())["groups"]
    assert "generate_footprint_bga" in groups["part_cad"]["tools"]
    out = asyncio.run(server.mcp._tool_manager.call_tool("generate_footprint_bga", {
        "name": "B", "rows": 2, "cols": 2, "pitch_mm": 0.5, "ball_diameter_mm": 0.3,
        "out_dir": str(tmp_path)}))
    assert out["ok"] and out["pad_count"] == 4
