"""#1180 — ``render_pcb(layers=…)``: a picture without the ``F.Fab`` values, which the
composite draws over the silkscreen references. Without the argument nothing changes.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from silkrein.core import rendering
from silkrein.core.cli import CliResult, KiCadCli
from silkrein.server.tools import authoring

ROOT = Path(__file__).resolve().parents[2]
BOARD = ROOT / "evals/fixtures/planted_defects/connector_constrained/project/usb_uart.kicad_pcb"
SILK = "F.Cu,F.Mask,F.SilkS,Edge.Cuts"
render_pcb = getattr(authoring.render_pcb, "fn", authoring.render_pcb)
needs_kicad = pytest.mark.skipif(shutil.which("kicad-cli") is None or
                                 shutil.which("pdftoppm") is None,
                                 reason="needs kicad-cli and pdftoppm")


@pytest.fixture
def exports(monkeypatch):
    """The arguments of each ``pcb export pdf`` call; nothing is plotted."""
    calls: list[list[str]] = []

    def run(_self, *args, **_k):
        if "pdf" in args:
            calls.append([a for a in args if not a.endswith((".pdf", ".kicad_pcb"))])
        return CliResult(1, "", "not run", list(args))
    monkeypatch.setattr(KiCadCli, "_run", run)
    return calls


def _command(layers: str, *, border: bool = True) -> list[str]:
    return ["pcb", "export", "pdf", "-o", "--layers", layers, "--common-layers", "Edge.Cuts",
            "--mode-single", *["--include-border-title"][:border]]


DEFAULT = "F.Cu,B.Cu,F.SilkS,B.SilkS,F.Mask,B.Mask,F.Fab,B.Fab,Edge.Cuts"


@pytest.mark.parametrize("option", [{}, {"layers": None}, {"per_layer": True}])
def test_without_layers_the_command_is_the_one_it_was(exports, tmp_path, option):
    render_pcb(str(BOARD), str(tmp_path / "b.png"), **option)
    assert exports == [_command(DEFAULT)]


def test_layers_go_to_kicad_as_given(exports, tmp_path):
    render_pcb(str(BOARD), str(tmp_path / "b.png"), layers=SILK)
    render_pcb(str(BOARD), str(tmp_path / "b.png"), layers=SILK, crop=True)
    assert exports == [_command(SILK), _command(SILK, border=False)]


@pytest.mark.parametrize("option", [
    {"pour_alpha": 0.35}, {"track_check": True}, {"front_only": True}, {"side_check": True}])
def test_the_blended_paths_take_the_layers_too(exports, tmp_path, option):
    pytest.importorskip("PIL")
    rendering.render_pcb(BOARD, tmp_path / "b.png", layers=SILK, **option)
    assert exports == [_command(SILK)]


def test_front_only_keeps_its_own_layers_without_the_argument(exports, tmp_path):
    pytest.importorskip("PIL")
    rendering.render_pcb(BOARD, tmp_path / "b.png", front_only=True)
    assert exports == [_command("F.Cu,B.Cu,F.SilkS,F.Mask,B.Mask,F.Fab,Edge.Cuts")]


@needs_kicad
@pytest.mark.parametrize("option", [{}, {"pour_alpha": 0.35}])
def test_a_fab_value_is_in_the_plain_picture_and_not_in_the_chosen_one(tmp_path, option):
    image = pytest.importorskip("PIL.Image")
    text = BOARD.read_text(encoding="utf-8")
    bare = tmp_path / "bare.kicad_pcb"
    fab = text.rindex(")")
    marked = tmp_path / "marked.kicad_pcb"
    bare.write_text(text, encoding="utf-8")
    marked.write_text(text[:fab] + (
        '(gr_text "10k" (at 10 10 0) (layer "F.Fab") '
        '(effects (font (size 3 3) (thickness 0.5))))\n)\n'), encoding="utf-8")

    def picture(board: Path, name: str, **more) -> bytes:
        out = tmp_path / f"{name}.png"
        got = render_pcb(str(board), str(out), dpi=100, crop=True, **option, **more)
        assert got["ok"], got
        with image.open(out) as im:
            return im.convert("RGB").tobytes()

    assert picture(bare, "a") != picture(marked, "b")
    assert picture(bare, "c", layers=SILK) == picture(marked, "d", layers=SILK)


@needs_kicad
def test_a_layer_kicad_does_not_know_is_refused(tmp_path):
    """KiCad plots the rest and exits 0, so the picture would lack a layer without a word."""
    out = tmp_path / "b.png"
    got = render_pcb(str(BOARD), str(out), layers="F.Cu,F.Silk,Edge.Cuts")
    assert got["ok"] is False and "F.Silk" in got["reason"]
    assert not out.exists()
