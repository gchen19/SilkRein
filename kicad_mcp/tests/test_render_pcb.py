"""render_pcb: the composite render plus the slice-5 follow-up options —
``crop`` (auto-trim to the board outline so it's centered/fills the frame) and
``per_layer`` (one PNG per copper layer). Needs kicad-cli + pdftoppm; skips
cleanly otherwise.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_pcb
from kicad_mcp import rendering

pytestmark = pytest.mark.skipif(
    shutil.which("pdftoppm") is None, reason="pdftoppm (poppler) not on PATH")


def _board(tmp_path: Path) -> Path:
    spec = {
        "parts": [
            {"ref": "U1", "value": "MCU", "footprint": "SOIC-8"},
            {"ref": "J1", "value": "USB", "footprint": "SOIC-8", "role": "connector"},
            {"ref": "C1", "value": "100n", "footprint": "0402", "decouples": "U1.8"},
        ],
        "nets": [
            {"name": "+5V", "nodes": [["J1", "1"], ["U1", "1"]]},
            {"name": "GND", "nodes": [["J1", "2"], ["U1", "5"], ["C1", "2"]]},
            {"name": "VDD", "nodes": [["U1", "8"], ["C1", "1"]]},
        ],
        "board": {"layers": 2, "fab_profile": "generic_2layer"},
    }
    pcb = tmp_path / "b.kicad_pcb"
    build_pcb(spec, pcb, place_board=True)
    return pcb


def _dims(png: Path) -> tuple:
    return rendering._read_png_dims(png)


def test_render_pcb_default(tmp_path: Path):
    pcb = _board(tmp_path)
    out = tmp_path / "default.png"
    r = rendering.render_pcb(pcb, out, dpi=100)
    if not r["ok"]:
        pytest.skip(f"kicad-cli pcb export pdf unavailable: {r.get('reason')}")
    assert out.is_file()
    assert "layers" not in r


def test_render_pcb_crop_is_smaller(tmp_path: Path):
    """crop trims the A4 whitespace ⇒ the cropped image is strictly smaller than
    the full-sheet render (the board centered, filling the frame)."""
    pcb = _board(tmp_path)
    full = tmp_path / "full.png"
    cropped = tmp_path / "crop.png"
    rf = rendering.render_pcb(pcb, full, dpi=100)
    if not rf["ok"]:
        pytest.skip(f"kicad-cli unavailable: {rf.get('reason')}")
    rc = rendering.render_pcb(pcb, cropped, dpi=100, crop=True)
    assert rc["ok"] and cropped.is_file()
    fw, fh = _dims(full)
    cw, ch = _dims(cropped)
    assert cw < fw and ch < fh   # whitespace trimmed away


def test_render_pcb_per_layer(tmp_path: Path):
    pcb = _board(tmp_path)
    out = tmp_path / "board.png"
    r = rendering.render_pcb(pcb, out, dpi=100, crop=True, per_layer=True)
    if not r["ok"]:
        pytest.skip(f"kicad-cli unavailable: {r.get('reason')}")
    assert out.is_file()
    # a 2-layer board ⇒ F.Cu + B.Cu, each written as <stem>_<Layer>.png
    assert set(r["layers"]) == {"F.Cu", "B.Cu"}
    for layer, path in r["layers"].items():
        assert Path(path).is_file(), layer
    assert (tmp_path / "board_F_Cu.png").is_file()
    assert (tmp_path / "board_B_Cu.png").is_file()


def test_render_pcb_missing_file(tmp_path: Path):
    r = rendering.render_pcb(tmp_path / "nope.kicad_pcb")
    assert r["ok"] is False


# ---------------------------------------------------------------------------
# SR-2146 — a pour must not hide the routing.
#
# A 40x20 mm two-layer board: two F.Cu tracks and one B.Cu track of the pour's
# own net, all under a solid B.Cu ground pour (the fill is written by hand, so
# no refill is needed and it has no knockouts). That is the round-5 afe4ch
# failure in miniature: KiCad's plot stacks the opaque pour over the F.Cu
# tracks, and a same-net track is the same colour as the fill around it.
# ---------------------------------------------------------------------------
_POUR_BOARD = '''\
(kicad_pcb
	(version 20241229)
	(generator "pytest")
	(generator_version "10.0")
	(general (thickness 1.6) (legacy_teardrops no))
	(paper "A4")
	(layers
		(0 "F.Cu" signal)
		(2 "B.Cu" signal)
		(25 "Edge.Cuts" user)
	)
	(setup (pad_to_mask_clearance 0))
	(net 0 "")
	(net 1 "GND")
	(net 2 "SIG")
	(gr_rect (start 100 100) (end 140 120) (stroke (width 0.1) (type default))
		(fill no) (layer "Edge.Cuts") (uuid "00000000-0000-0000-0000-000000000001"))
	(segment (start 104 106) (end 136 106) (width 0.5) (layer "F.Cu") (net 2)
		(uuid "00000000-0000-0000-0000-000000000002"))
	(segment (start 104 110) (end 136 110) (width 0.5) (layer "F.Cu") (net 2)
		(uuid "00000000-0000-0000-0000-000000000003"))
	(segment (start 104 114) (end 136 114) (width 0.5) (layer "B.Cu") (net 1)
		(uuid "00000000-0000-0000-0000-000000000004"))
	(zone (net 1) (net_name "GND") (layer "B.Cu")
		(uuid "00000000-0000-0000-0000-000000000005") (hatch edge 0.5)
		(connect_pads (clearance 0.2)) (min_thickness 0.2) (filled_areas_thickness no)
		(fill yes (thermal_gap 0.5) (thermal_bridge_width 0.5))
		(polygon (pts (xy 100.5 100.5) (xy 139.5 100.5) (xy 139.5 119.5) (xy 100.5 119.5)))
		(filled_polygon (layer "B.Cu")
			(pts (xy 100.5 100.5) (xy 139.5 100.5) (xy 139.5 119.5) (xy 100.5 119.5)))
	)
)
'''


def _pour_board(tmp_path: Path) -> Path:
    pcb = tmp_path / "pour.kicad_pcb"
    pcb.write_text(_POUR_BOARD, encoding="utf-8")
    return pcb


def test_strip_pcb_items_is_targeted():
    """Fills and top-level track items go; zone outline, graphics arcs, vias,
    footprint-local arcs and a quoted ``(segment`` survive."""
    text = (
        '(kicad_pcb (version 1)\n'
        ' (property "note" "(segment (start 0 0))")\n'
        ' (gr_arc (start 0 0) (mid 1 1) (end 2 0) (layer "F.SilkS"))\n'
        ' (footprint "X" (fp_arc (start 0 0) (mid 1 1) (end 2 0)) (arc (start 9 9)))\n'
        ' (segment (start 0 0) (end 1 0) (width 0.2) (layer "F.Cu") (net 1))\n'
        ' (arc (start 0 0) (mid 1 1) (end 2 0) (width 0.2) (layer "F.Cu") (net 1))\n'
        ' (via (at 1 1) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net 1))\n'
        ' (zone (net 1) (polygon (pts (xy 0 0) (xy 1 0) (xy 1 1)))\n'
        '  (filled_polygon (layer "B.Cu") (pts (xy 0 0) (xy 1 0) (xy 1 1))))\n'
        ')\n')
    no_fill = rendering._strip_pcb_items(text, zone_fills=True)
    assert "filled_polygon" not in no_fill
    assert "(polygon (pts" in no_fill and "(segment (start 0 0) (end 1 0)" in no_fill
    no_trk = rendering._strip_pcb_items(text, tracks=True)
    assert "(segment (start 0 0) (end 1 0)" not in no_trk
    assert "(width 0.2) (layer \"F.Cu\") (net 1))" not in no_trk   # the track arc
    for kept in ('"(segment (start 0 0))"', "(gr_arc", "(fp_arc", "(arc (start 9 9))",
                 "(via (at 1 1)", "filled_polygon"):
        assert kept in no_trk, kept
    assert rendering._strip_pcb_items(text) == text


def test_solid_pour_hides_the_tracks_control(tmp_path: Path):
    """The control the fix is measured against: with the historical solid plot
    the pour paints over every track on this board."""
    pcb = _pour_board(tmp_path)
    r = rendering.render_pcb(pcb, tmp_path / "solid.png", dpi=150, crop=True,
                             track_check=True)
    if not r["ok"]:
        pytest.skip(f"kicad-cli unavailable: {r.get('reason')}")
    tv = r["track_visibility"]
    assert tv["reference_px"] > 1000          # the tracks are there to be seen
    assert tv["fraction"] < 0.2, tv           # ...and the solid pour hides them


def test_translucent_pour_shows_the_tracks(tmp_path: Path):
    """SR-2146: ``pour_alpha`` keeps every track visible through the pour, on the
    composite and on the per-layer PNGs, and the board is still the same size."""
    pcb = _pour_board(tmp_path)
    solid = tmp_path / "solid.png"
    out = tmp_path / "board.png"
    rs = rendering.render_pcb(pcb, solid, dpi=150, crop=True)
    if not rs["ok"]:
        pytest.skip(f"kicad-cli unavailable: {rs.get('reason')}")
    r = rendering.render_pcb(pcb, out, dpi=150, crop=True, per_layer=True,
                             pour_alpha=0.35, track_check=True)
    assert r["ok"], r
    assert r["pour_alpha"] == 0.35
    assert r["track_visibility"]["fraction"] > 0.9, r["track_visibility"]
    assert _dims(out) == _dims(solid)
    assert set(r["layers"]) == {"F.Cu", "B.Cu"}

    from PIL import Image
    # the B.Cu-only checkplot: the same-net track is drawn darker than the
    # tinted pour around it (with a solid pour the two are the same colour).
    with Image.open(r["layers"]["B.Cu"]) as im:
        b = im.convert("RGB")
    w, h = b.size
    column = [sum(b.getpixel((w // 2, y))) for y in range(h // 4, 3 * h // 4)]
    pour = max(set(column), key=column.count)      # the tint fills most of it
    track_rows = [v for v in column if v + 150 < pour]
    assert track_rows, (pour, sorted(set(column)))


def test_pour_alpha_out_of_range_is_refused(tmp_path: Path):
    r = rendering.render_pcb(_pour_board(tmp_path), tmp_path / "x.png", pour_alpha=1.5)
    assert r["ok"] is False and "pour_alpha" in r["reason"]
