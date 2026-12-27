"""#971 — silkscreen text is drawn at the stroke the manufacturer states, or more.

The oracle for what is printed is the silkscreen gerber kicad-cli plots.
"""
from __future__ import annotations

import dataclasses
import re
from pathlib import Path

import pytest
from silkrein.core import sexpr
from silkrein.core.authoring.board_spec import parse_board_spec
from silkrein.core.authoring.board_spec_fabs import FAB_PROFILES, get_fab_profile
from silkrein.core.authoring.silk_stroke import (
    STROKE_PER_HEIGHT,
    drawn_minimum,
    hold_silk_strokes,
    min_text_height_mm,
    silk_texts,
)
from silkrein.parts.authoring.library_footprint import resolve_library_footprint_path

from kicad_mcp.authoring import project_builder as pb
from kicad_mcp.cli import KiCadCli

RIGID = ("jlcpcb_2layer", "jlcpcb_4layer", "jlcpcb_6layer", "jlcpcb_multilayer")
STATED = (*RIGID, "flex_2layer", "jlcpcb_hdi_6layer")      # HDI: the rigid figure
SILENT = [k for k in FAB_PROFILES if k not in STATED]
_HEADER = "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical"
_LED_THIN = "LED_SMD:LED_Kingbright_KPBD-3224"        # its own text: 0.8 mm tall, 0.10
_LED_SMALL = "LED_SMD:LED_SK6812_EC15_1.5x1.5mm"      # its own text: 0.5 mm tall, 0.075


def _stock() -> bool:
    try:
        KiCadCli()
        return all(resolve_library_footprint_path(f) for f in (_HEADER, _LED_THIN, _LED_SMALL))
    except Exception:
        return False


_needs_stock = pytest.mark.skipif(not _stock(), reason="KiCad stock libraries / kicad-cli "
                                                       "not installed")


def _build(out: Path, key: str) -> tuple[Path, dict]:
    parts = [{"ref": ref, "value": ref, "footprint": fp, "pcb_at_mm": [x, 10],
              "symbol": "Connector_Generic:Conn_01x04"}
             for ref, fp, x in (("J1", _HEADER, 8), ("D1", _LED_THIN, 20), ("D2", _LED_SMALL, 30),
                                ("R1", "0603", 38))]
    layers = FAB_PROFILES[key].supported_layers[0]
    spec = {"board": {"layers": layers, "fab_profile": key, "size_mm": [50, 30]}, "parts": parts,
            "nets": [{"name": n, "nodes": [[p["ref"], pin] for p in parts]}
                     for n, pin in (("SIG", "1"), ("GND", "2"))]}
    res = pb.build_project(spec, out, project_name="b", schematic=False, place_board=False,
                           silk_label_pins="connectors")
    assert res["ok"], res.get("reason")
    return Path(res["files"]["pcb"]), res


def _strokes(pcb: Path) -> dict[tuple, float]:
    """``{(ref or None, text): thickness}`` of the shown silk texts, by the s-expression
    parser and not by the reader under test."""
    out: dict[tuple, float] = {}
    doc = sexpr.load(pcb)
    for owner in [doc, *(n for n in doc if sexpr.tag_of(n) == "footprint")]:
        ref = next((n[2] for n in owner if sexpr.tag_of(n) == "property"
                    and n[1] == "Reference"), None)
        for n in owner:
            if sexpr.tag_of(n) in ("property", "fp_text", "gr_text") \
                    and str(sexpr.value_of(n, "layer")).endswith("SilkS") \
                    and str(sexpr.value_of(n, "hide")) != "yes":
                font = sexpr.first(sexpr.first(n, "effects"), "font")
                name = n[1] if sexpr.tag_of(n) == "gr_text" else n[2]
                out[ref, str(name)] = float(sexpr.value_of(font, "thickness"))
    return out


def _plotted(pcb: Path, out: Path) -> str:
    """The front silkscreen gerber of ``pcb``."""
    res = KiCadCli().export_gerbers(pcb, out)
    assert res.returncode == 0, res.stderr
    (gerber,) = [p for p in out.iterdir() if p.suffix == ".gto" or "F_Silk" in p.name]
    return gerber.read_text()


# --- which profiles, and what the figure asks of a height ----------------------------

def test_only_a_stated_figure_counts():
    assert {k: drawn_minimum(p) for k, p in FAB_PROFILES.items()} \
        == {**dict.fromkeys(STATED, 0.15), **dict.fromkeys(SILENT)}
    # the attribute has a default, which nobody published
    assert all(get_fab_profile(k).min_silk_stroke_mm == 0.15 for k in SILENT)


def _wide(stroke: float):
    return dataclasses.replace(get_fab_profile("jlcpcb_2layer"), min_silk_stroke_mm=stroke)


def test_a_chosen_height_can_always_carry_the_stroke():
    for p in FAB_PROFILES.values():
        assert min_text_height_mm(p) == p.min_silk_text_height_mm
    assert min_text_height_mm(_wide(0.3)) == 1.2


def test_the_ladder_does_not_shrink_a_text_under_its_stroke():
    from silkrein.authoring.authoring.silk_ladder import _rungs
    low = dataclasses.replace(_wide(0.22), min_silk_text_height_mm=0.8)
    assert _rungs(low, 1.0) == [
        ("shrink", 0.9), ("shrink", 0.88), ("move", 1.0), ("move", 0.88), ("omit", None)]


# --- the reader ----------------------------------------------------------------------

def _gr(text: str, font: str, layer: str = "F.SilkS", extra: str = "") -> str:
    return f'(gr_text "{text}" (at 1 1) (layer "{layer}"){extra} (effects (font {font})))'


def _seen(*blocks: str) -> list[tuple[str, float]]:
    return [(t.text, round(t.stroke_mm, 5)) for t in silk_texts("\n".join(blocks))]


def test_what_the_reader_takes_for_a_visible_silk_text():
    size = "(size 1 1)"
    assert _seen(_gr("a", size + " (thickness 0.1)"),
                 _gr("back", size + " (thickness 0.1)", "B.SilkS"),
                 _gr("fab", size + " (thickness 0.1)", "F.Fab"),
                 _gr("off", size + " (thickness 0.1)", extra=" (hide yes)"),
                 _gr("ttf", '(face "Arial") ' + size),
                 _gr("please hide me", size + " (thickness 0.2)")) \
        == [("a", 0.1), ("back", 0.1), ("please hide me", 0.2)]
    # a label may read like an s-expression
    odd = r'x) (gr_text \"y\" (layer \"F.SilkS\") (size 9 9'
    assert _seen(_gr(odd, size + " (thickness 0.1)")) == [(sexpr.unescape(odd), 0.1)]


_FONTS = [("(size 1 1) (thickness 0.26)", 0.25), ("(size 1 1) (thickness 0.24)", 0.24),
          ("(size 0.5 0.5) (thickness 0.15)", 0.125), ("(size 1 0.4) (thickness 0.15)", 0.1),
          ("(size 0.8 0.8)", 0.1), ("(size 1 1) (bold yes)", 0.2),
          ("(size 1 1) (thickness 0)", 0.125)]


@_needs_stock
@pytest.mark.parametrize(("font", "want"), _FONTS)
def test_the_reader_agrees_with_the_stroke_kicad_plots(font, want, tmp_path):
    assert _seen(_gr("I", font)) == [("I", want)]
    pcb = tmp_path / "t.kicad_pcb"
    pcb.write_text('(kicad_pcb (version 20241229) (generator "t") (general (thickness 1.6)) '
                   '(paper "A4") (layers (0 "F.Cu" signal) (2 "B.Cu" signal) (5 "F.SilkS" user) '
                   f'(25 "Edge.Cuts" user)) {_gr("I", font)})')
    (aperture,) = re.findall(r"%ADD\d+C,([\d.]+)\*%", _plotted(pcb, tmp_path / "g"))
    assert float(aperture) == pytest.approx(want)


# --- raising and leaving out ---------------------------------------------------------

def test_only_what_is_too_thin_is_edited():
    p = get_fab_profile("jlcpcb_2layer")
    fine = _gr("fine", "(size 1 1) (thickness 0.18)")
    thin = _gr("thin", "(size 1 1) (thickness 0.1)")
    bare = _gr("bare", "(size 0.8 0.8)")
    text, dropped = hold_silk_strokes("\n".join((fine, thin, bare)), p)
    assert dropped == []
    assert text == "\n".join((fine, thin.replace("0.1)", "0.15)"),
                              bare.replace("(size 0.8 0.8)", "(size 0.8 0.8) (thickness 0.15)")))
    assert hold_silk_strokes(text, p) == (text, [])
    for key in SILENT:
        assert hold_silk_strokes(thin, get_fab_profile(key)) == (thin, [])


def test_a_text_too_small_for_the_stroke_is_not_drawn():
    small = "(size 0.5 0.5) (thickness 0.15)"
    fp = ('(footprint "x:y" (layer "F.Cu") (property "Reference" "U1" (at 0 0) (layer "F.Fab")) '
          f'(fp_text user "1" (at 0 0) (layer "F.SilkS") (effects (font {small}))))')
    text, (left_out,) = hold_silk_strokes(fp + _gr("board", "(size 1 1) (thickness 0.15)"),
                                          get_fab_profile("jlcpcb_2layer"))
    assert (left_out.ref, left_out.footprint, left_out.text) == ("U1", "x:y", "1")
    assert '(layer "F.SilkS") (hide yes) (effects' in text and _seen(text) == [("board", 0.15)]
    # KiCad cannot hide a board text, so one is left out
    text, dropped = hold_silk_strokes(_gr("tiny", small), get_fab_profile("jlcpcb_2layer"))
    assert text == "" and len(dropped) == 1


# --- a built board -------------------------------------------------------------------

@_needs_stock
@pytest.mark.parametrize("key", STATED)
def test_every_text_of_a_build_has_the_stated_stroke(key, tmp_path):
    pcb, res = _build(tmp_path, key)
    got = _strokes(pcb)
    assert {(None, "SIG"), (None, "GND"), ("J1", "J1"), ("R1", "R1"), ("D1", "D1")} <= set(got)
    assert set(got.values()) == {0.15}
    assert [t for t in got if t[0] == "D1" and t[1] != "D1"]      # the footprint's own text
    assert [t for t in got if t[0] == "D2"] == [("D2", "D2")]     # its own is too small
    (said,) = [w for w in res["warnings"] if "is not drawn" in w]
    assert "of D2" in said and "0.125 mm" in said and f"{key}'s 0.15 mm" in said


@_needs_stock
@pytest.mark.parametrize("key", ["generic_2layer", "oshpark_2layer"])
def test_a_profile_without_a_figure_keeps_its_board(key, tmp_path, monkeypatch):
    from silkrein.core.authoring import silk_stroke
    pcb, res = _build(tmp_path / "with", key)
    assert _strokes(pcb)[None, "SIG"] == 0.1
    assert not [w for w in res.get("warnings", []) if "is not drawn" in w]
    monkeypatch.setattr(silk_stroke, "hold_board_lines", lambda *a: None)
    without, _ = _build(tmp_path / "without", key)
    assert pcb.read_bytes() == without.read_bytes()


def test_pin_labels_grow_with_a_stroke_their_height_cannot_carry(monkeypatch):
    from silkrein.core.authoring import board_spec_fabs
    from silkrein.layout.authoring.pcb.silk_labels import pin_label_size_mm
    monkeypatch.setitem(board_spec_fabs.FAB_PROFILES, "jlcpcb_2layer", _wide(0.3))
    size = pin_label_size_mm(parse_board_spec({"layers": 2, "fab_profile": "jlcpcb_2layer"}))
    assert size * STROKE_PER_HEIGHT == pytest.approx(0.3)


@_needs_stock
def test_a_panel_draws_its_own_text_at_it_and_leaves_the_boards(tmp_path, monkeypatch):
    from silkrein.core.authoring import board_spec_fabs

    from kicad_mcp.authoring.panelize import panelize
    pcb, _ = _build(tmp_path, "jlcpcb_2layer")
    spec = {"rows": 1, "cols": 2, "rail_mm": 5.0}

    def strokes(name: str) -> dict:
        panelize(pcb, tmp_path / name, spec, fab_profile="jlcpcb_2layer")
        return _strokes(tmp_path / name)

    assert set(strokes("a.kicad_pcb").values()) == {0.15}
    monkeypatch.setitem(board_spec_fabs.FAB_PROFILES, "jlcpcb_2layer", _wide(0.2))
    got = strokes("b.kicad_pcb")
    assert got["FID1", "FID1"] == 0.2 and got[None, "SIG"] == 0.15


@_needs_stock
def test_a_panel_says_which_of_its_own_texts_it_left_out(tmp_path, monkeypatch):
    """As a board does: text too small for the stroke goes, and a warning names it."""
    from silkrein.core.authoring import board_spec_fabs

    from kicad_mcp.authoring.panelize import panelize
    pcb, _ = _build(tmp_path, "jlcpcb_2layer")
    spec = {"rows": 1, "cols": 2, "rail_mm": 5.0}
    fine = panelize(pcb, tmp_path / "a.kicad_pcb", spec, fab_profile="jlcpcb_2layer")
    assert not [w for w in fine["warnings"] if "is not drawn" in w]

    monkeypatch.setitem(board_spec_fabs.FAB_PROFILES, "jlcpcb_2layer", _wide(0.6))
    got = panelize(pcb, tmp_path / "b.kicad_pcb", spec, fab_profile="jlcpcb_2layer")
    left_out = [w for w in got["warnings"] if "is not drawn" in w]
    assert left_out and all("FID" in w for w in left_out)
    assert ("FID1", "FID1") not in _strokes(tmp_path / "b.kicad_pcb")


# --- the check -----------------------------------------------------------------------

@_needs_stock
def test_validate_against_fab_reports_a_hand_edited_stroke(tmp_path):
    from kicad_mcp.tools.fab import validate_against_fab
    pcb, _ = _build(tmp_path, "jlcpcb_2layer")

    def found(path: Path, key: str = "jlcpcb_2layer") -> list[dict]:
        res = validate_against_fab(routed_pcb=str(path), fab_profile=key)
        assert not [v for v in res["violations"] if "silk" in v["rule"]]
        stated = [n for n in res["not_checked"] if n["rule"] == "silkscreen line width"]
        assert len(stated) == (key in STATED)
        return [w for w in res["warnings"] if w["rule"] == "silkscreen text stroke"]

    assert found(pcb) == []
    text = pcb.read_text()
    i = text.index("(thickness 0.15)", text.index('(gr_text "SIG"'))
    thin = pcb.with_name("thin.kicad_pcb")
    thin.write_text(text[:i] + "(thickness 0.1)" + text[i + len("(thickness 0.15)"):])
    (w,) = found(thin)
    assert (w["requested"], w["minimum"], w["count"], w["severity"]) == (0.1, 0.15, 1, "warning")
    assert w["texts"] == [{"text": "SIG", "ref": None, "height_mm": 1.0, "stroke_mm": 0.1}]
    assert "'SIG'" in w["message"]
    assert found(thin, "oshpark_2layer") == found(thin, "generic_2layer") == []
