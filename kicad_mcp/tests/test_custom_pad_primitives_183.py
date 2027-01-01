"""#183 — a ``custom`` pad keeps its primitives on the catalog path.

``footprint_to_catalog_entry`` used to turn every pad into a roundrect of the
pad's ``(size …)``. A custom pad's size is only its anchor, so tps56a37's comb
pad 8 (a 5 µm anchor under a ~2.1 x 0.97 mm ``gr_poly``) reached the board as a
5 µm dot, with no warning.

The oracle here is the library pass-through (``Lib:Footprint``), which writes a
footprint's pads verbatim and applies KiCad's flip: both paths must put every
primitive point at the same BOARD coordinate, front and back, at a quarter turn
and an odd angle, for a pad with an angle of its own. KiCad itself is the
second oracle: the emitted pad is plotted as an outline aperture.
"""
from __future__ import annotations

import math
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from silkrein.parts.authoring.pcb.custom_pad import KEY
from silkrein.parts.authoring.pcb.pad_offsets import local_shape_offset

from kicad_mcp import sexpr
from kicad_mcp.authoring import build_pcb
from kicad_mcp.authoring.footprint_resolver import footprint_to_catalog_entry
from kicad_mcp.authoring.pcb_writer import FOOTPRINT_CATALOG, register_footprint
from kicad_mcp.footprints.parse import parse_kicad_mod

# Pad 2: a comb polygon + a rect + a disc, drawn at a pad angle of 90°.
# Pad 3: a legacy-style polygon (no fill token) at 0°.
# Pad 4: a rect primitive at a pad angle of 30° (becomes a polygon).
_MOD = """\
(footprint "Comb183"
	(version 20241229)
	(generator "test")
	(layer "F.Cu")
	(attr smd)
	(pad "1" smd rect (at -1.2 1.1) (size 0.6 0.3) (layers "F.Cu" "F.Paste" "F.Mask"))
	(pad "2" smd custom (at 0.5 -0.5 90) (size 0.2 0.2) (layers "F.Cu" "F.Paste" "F.Mask")
		(options (clearance outline) (anchor rect))
		(primitives
			(gr_poly (pts (xy -0.8 0.3) (xy 0.8 0.3) (xy 0.8 -0.3) (xy 0.4 -0.3)
				(xy 0.4 0) (xy -0.8 0))
				(width 0) (fill yes))
			(gr_rect (start -0.2 0.3) (end 0.2 0.6) (width 0) (fill yes))
			(gr_circle (center 0.6 -0.35) (end 0.7 -0.35) (width 0) (fill yes))
		)
	)
	(pad "3" smd custom (at 1.2 1.1) (size 0.05 0.05) (layers "F.Cu" "F.Paste" "F.Mask")
		(primitives (gr_poly (pts (xy -0.5 0) (xy 0 0.4) (xy 0.5 0)) (width 0.05)))
	)
	(pad "4" smd custom (at -1.4 -0.6 30) (size 0.1 0.1) (layers "F.Cu" "F.Paste" "F.Mask")
		(primitives (gr_rect (start -0.3 -0.1) (end 0.3 0.1) (width 0) (fill yes)))
	)
)
"""

_TPS56A37 = (Path(__file__).parent / "datasets" / "hand_authored_references" / "tps56a37"
           / "footprints" / "VQFN-HR-10_TPS56A37.kicad_mod")


@pytest.fixture(autouse=True)
def _restore_catalog():
    before = set(FOOTPRINT_CATALOG)
    yield
    for k in list(FOOTPRINT_CATALOG):
        if k not in before:
            del FOOTPRINT_CATALOG[k]


@pytest.fixture
def lib(tmp_path, monkeypatch):
    """A ``.pretty`` holding ``Comb183`` on the library search path."""
    root = tmp_path / "libs"
    (root / "T183.pretty").mkdir(parents=True)
    mod = root / "T183.pretty" / "Comb183.kicad_mod"
    mod.write_text(_MOD)
    monkeypatch.setenv("KICAD_FOOTPRINT_DIR", str(root))
    return mod


def _build(tmp_path: Path, footprint: str, rot: float, side: str, tag: str) -> list:
    spec = {
        "parts": [{"ref": "U1", "value": "X", "footprint": footprint,
                   "pcb_at_mm": [100.0, 80.0], "pcb_rotation_deg": rot,
                   "layer": f"{side}.Cu"}],
        "nets": [{"name": f"N{i}", "nodes": [["U1", str(i)]]} for i in range(1, 5)],
    }
    out = tmp_path / tag / "b.kicad_pcb"
    out.parent.mkdir(parents=True, exist_ok=True)
    build_pcb(spec, out, place_board=False, center_on_page=False)
    return sexpr.load(out)


def _footprint(board: list) -> list:
    return next(c for c in board if isinstance(c, list) and sexpr.tag_of(c) == "footprint")


def _pad(fp: list, number: str) -> list:
    return next(c for c in fp if isinstance(c, list) and sexpr.tag_of(c) == "pad"
                and str(c[1]) == number)


def _shape_points(prim: list) -> list[tuple[float, float]]:
    """A primitive's defining points in the pad frame (a rect as its corners)."""
    tag = sexpr.tag_of(prim)
    if tag == "gr_rect":
        s, e = sexpr.first(prim, "start"), sexpr.first(prim, "end")
        return [(s[1], s[2]), (e[1], s[2]), (e[1], e[2]), (s[1], e[2])]
    if tag == "gr_poly":
        return [(p[1], p[2]) for p in sexpr.first(prim, "pts")[1:]]
    return [(c[1], c[2]) for c in prim[1:]
            if isinstance(c, list) and sexpr.tag_of(c) in ("center", "end")]


def _world(board: list, number: str) -> list[float]:
    """Every primitive point of pad ``number`` in board coordinates, sorted and
    flattened to ``[x0, y0, x1, y1, …]``."""
    fp = _footprint(board)
    at = sexpr.first(fp, "at")
    fx, fy, frot = at[1], at[2], (at[3] if len(at) > 3 else 0.0)
    pad = _pad(fp, number)
    pat = sexpr.first(pad, "at")
    px, py = local_shape_offset((pat[1], pat[2]), frot)
    pang = pat[3] if len(pat) > 3 else 0.0
    out = []
    for prim in sexpr.first(pad, "primitives")[1:]:
        for q in _shape_points(prim):
            qx, qy = local_shape_offset(q, pang)
            out.append((round(fx + px + qx, 4), round(fy + py + qy, 4)))
    return [v for pt in sorted(out) for v in pt]


@pytest.mark.parametrize("side", ["F", "B"])
@pytest.mark.parametrize("rot", [0.0, 90.0, 33.0])
def test_catalog_custom_pad_matches_library_passthrough(lib, tmp_path, rot, side):
    entry, _warnings = footprint_to_catalog_entry(parse_kicad_mod(lib))
    register_footprint("Comb183_cat", entry)
    cat = _build(tmp_path, "Comb183_cat", rot, side, "cat")
    ref = _build(tmp_path, "T183:Comb183", rot, side, "lib")
    for number in ("2", "3", "4"):
        pad = _pad(_footprint(cat), number)
        assert str(pad[3]) == "custom", f"pad {number} lost its custom shape"
        layers = [str(x) for x in sexpr.first(pad, "layers")[1:]]
        assert layers[0] == f"{side}.Cu"
        assert _world(cat, number) == pytest.approx(_world(ref, number), abs=2e-4)


def test_entry_carries_rows_and_turns_own_angle_into_points(lib):
    entry, warnings = footprint_to_catalog_entry(parse_kicad_mod(lib))
    assert warnings == []
    rows = entry[KEY]
    assert set(rows) == {"2", "3", "4"}
    x, y, options, prims = rows["2"][0]
    assert (x, y) == (0.5, -0.5)
    assert "(anchor rect)" in options
    node = sexpr.loads(prims)
    first = next((p[1], p[2]) for p in sexpr.first(node[1], "pts")[1:])
    # (-0.8, 0.3) at a 90° pad: R(-90)·p = (y, -x).
    assert first == pytest.approx((0.3, 0.8))
    # Pad 3's legacy polygon gets an explicit fill; pad 4's 30° rect is a polygon.
    assert "(fill yes)" in rows["3"][0][3]
    assert sexpr.tag_of(sexpr.loads(rows["4"][0][3])[1]) == "gr_poly"
    # The anchor stays the pad's row (size swapped at a quarter turn).
    pads = {n: (pos, size) for n, pos, size in entry["pads"]}
    assert pads["2"] == ((0.5, -0.5), (0.2, 0.2))


def test_plain_footprint_is_unchanged(tmp_path):
    mod = tmp_path / "Plain.kicad_mod"
    mod.write_text(re.sub(r'\t\(pad "[234]".*?\n\t\)\n', "", _MOD, flags=re.DOTALL))
    entry, warnings = footprint_to_catalog_entry(parse_kicad_mod(mod))
    assert KEY not in entry and warnings == []
    register_footprint("Plain183", entry)
    board = tmp_path / "p.kicad_pcb"
    build_pcb({"parts": [{"ref": "U1", "value": "X", "footprint": "Plain183",
                          "pcb_at_mm": [100.0, 80.0]}],
               "nets": [{"name": "N1", "nodes": [["U1", "1"]]}]},
              board, place_board=False, center_on_page=False)
    text = board.read_text()
    assert "custom" not in text and "primitives" not in text
    assert '(pad "1" smd roundrect' in text


def test_custom_pad_without_primitives_warns(tmp_path):
    mod = tmp_path / "Bare.kicad_mod"
    mod.write_text(_MOD.replace(
        "(primitives (gr_poly (pts (xy -0.5 0) (xy 0 0.4) (xy 0.5 0)) (width 0.05)))",
        "(primitives)"))
    entry, warnings = footprint_to_catalog_entry(parse_kicad_mod(mod))
    assert "3" not in entry[KEY]
    assert any("pad 3" in w and "anchor alone" in w for w in warnings)


def test_unknown_primitive_kind_warns(tmp_path):
    mod = tmp_path / "Odd.kicad_mod"
    mod.write_text(_MOD.replace("(gr_circle", "(gr_blob", 1))
    _entry, warnings = footprint_to_catalog_entry(parse_kicad_mod(mod))
    assert any("pad 2" in w and "gr_blob" in w for w in warnings)


def test_generated_hotrod_comb_reaches_the_board(tmp_path):
    """The bundled VQFN-HR-10 generator draws pad 8 as a custom comb: a bar with three
    fingers, 16 corners. Extent from TI SLVSHC9 page 27: the bar's 0.4 mm left edge at
    0.945 - 0.2, the finger tips at 1.42 + 0.56 / 2, 2.1 mm tall."""
    from silkrein.parts.footprints.land_patterns_ti import vqfn_hr10_rpa0010a

    mod = tmp_path / "VQFN-HR-10_RPA.kicad_mod"
    vqfn_hr10_rpa0010a().write(mod)
    entry, _ = footprint_to_catalog_entry(parse_kicad_mod(mod))
    (_x, _y, _opts, prims), = entry[KEY]["8"]
    pts = sexpr.first(sexpr.loads(prims)[1], "pts")[1:]
    assert len(pts) == 16
    xs, ys = [p[1] for p in pts], [p[2] for p in pts]
    assert max(xs) - min(xs) == pytest.approx(0.955, abs=1e-6)
    assert max(ys) - min(ys) == pytest.approx(2.1, abs=1e-6)


def test_tps56a37_pad8_is_the_comb(tmp_path):
    """The issue's case, pad 8 of the corpus part. It was read on a vendor file; the
    committed land is made here from TI's drawing (#942)."""
    entry, _ = footprint_to_catalog_entry(parse_kicad_mod(_TPS56A37))
    register_footprint("VQFN-HR-10_TPS56A37_183", entry)
    board = _build(tmp_path, "VQFN-HR-10_TPS56A37_183", 0.0, "F", "v")
    pad = _pad(_footprint(board), "8")
    assert str(pad[3]) == "custom"
    pts = sexpr.first(sexpr.first(sexpr.first(pad, "primitives"), "gr_poly"), "pts")[1:]
    xs, ys = [p[1] for p in pts], [p[2] for p in pts]
    assert max(xs) - min(xs) == pytest.approx(0.955, abs=0.01)
    assert max(ys) - min(ys) == pytest.approx(2.1, abs=0.01)


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not installed")
def test_kicad_plots_the_custom_land(lib, tmp_path):
    """KiCad's own reading: the custom pad is plotted as an outline aperture
    whose extent is the polygon's, not the 0.2 mm anchor's."""
    entry, _ = footprint_to_catalog_entry(parse_kicad_mod(lib))
    register_footprint("Comb183_cat", entry)
    _build(tmp_path, "Comb183_cat", 0.0, "F", "k")
    pcb = tmp_path / "k" / "b.kicad_pcb"
    res = subprocess.run(["kicad-cli", "pcb", "export", "gerbers", "-l", "F.Cu",
                          "-o", str(tmp_path / "g") + "/", str(pcb)],
                         capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stderr
    gbr = next((tmp_path / "g").glob("*.gtl")).read_text()
    macros = re.findall(r"%AMFreePoly\d+\*\n4,1,\d+,([^$]*)\$", gbr)
    assert macros, "no outline aperture: the custom pad was plotted as its anchor"
    spans = []
    for body in macros:
        nums = [float(v) for v in re.findall(r"-?\d+\.\d+", body)]
        xs, ys = nums[0::2], nums[1::2]
        spans.append((round(max(xs) - min(xs), 3), round(max(ys) - min(ys), 3)))
    # Pad 2's union (comb 1.6 x 0.6, rect to y=0.6, disc r=0.1 at (0.6,-0.35))
    # spans 1.6 x 1.05 in its own frame; turned 90° it is 1.05 wide, 1.6 tall.
    assert any(math.isclose(w, 1.05, abs_tol=0.02) and math.isclose(h, 1.6, abs_tol=0.02)
               for w, h in spans), spans
