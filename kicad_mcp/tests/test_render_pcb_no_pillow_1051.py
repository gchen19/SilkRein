"""#1051 — without Pillow, ``pour_alpha`` and ``track_check`` refuse as ``crop`` does.

They raised a bare ``ModuleNotFoundError``. The refusal names the extra that brings Pillow and
comes before anything is plotted.
"""
from __future__ import annotations

import inspect
import shutil
import sys
from pathlib import Path

import pytest
from silkrein.core import rendering
from silkrein.server.tools import authoring

ROOT = Path(__file__).resolve().parents[2]
BOARD = ROOT / "evals/fixtures/planted_defects/connector_constrained/project/usb_uart.kicad_pcb"
EXTRA = 'pip install "silkrein[plot]"'
render_pcb = getattr(authoring.render_pcb, "fn", authoring.render_pcb)


@pytest.fixture
def no_pillow(monkeypatch):
    monkeypatch.setitem(sys.modules, "PIL", None)       # `from PIL import …` fails


@pytest.fixture
def no_plot(monkeypatch):
    def plot(*_a, **_k):
        pytest.fail("the board was plotted before the refusal")
    monkeypatch.setattr(rendering._PcbPlotter, "plot", plot)


@pytest.mark.parametrize("option", [{"pour_alpha": 0.35}, {"track_check": True}])
def test_the_tool_names_the_option_and_the_extra(no_pillow, no_plot, tmp_path, option):
    out = tmp_path / "b.png"
    got = render_pcb(str(BOARD), str(out), **option)
    assert got == {"ok": False, "reason": f"{next(iter(option))} requires Pillow ({EXTRA})"}
    assert not out.exists()


@pytest.mark.parametrize("option", ["front_only", "side_check"])
def test_the_options_of_the_function_alone_refuse_too(no_pillow, no_plot, tmp_path, option):
    got = rendering.render_pcb(BOARD, tmp_path / "b.png", **{option: True})
    assert got["ok"] is False and got["reason"] == f"{option} requires Pillow ({EXTRA})"


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")
def test_a_plain_render_needs_no_pillow(no_pillow, tmp_path):
    got = render_pcb(str(BOARD), str(tmp_path / "b.png"))
    assert got["ok"] is True, got


def test_the_help_names_the_extra_for_all_three():
    doc = " ".join(inspect.getdoc(render_pcb).split())
    assert f"``crop``, ``pour_alpha`` and ``track_check`` need Pillow: ``{EXTRA}``" in doc
