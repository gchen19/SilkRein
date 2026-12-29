"""#1004 — without Pillow, ``crop`` names the extra that brings it.

Pillow is optional (``silkrein[plot]``). The error said ``pip install Pillow`` and
the help of the two render tools said nothing.
"""
from __future__ import annotations

import inspect
import sys

import pytest
from silkrein.core import rendering
from silkrein.server.tools import authoring

EXTRA = 'pip install "silkrein[plot]"'


@pytest.fixture
def no_pillow(monkeypatch):
    monkeypatch.setitem(sys.modules, "PIL", None)       # `from PIL import …` fails
    monkeypatch.setattr(rendering.shutil, "which", lambda name: None)       # nor sips


def test_both_crop_errors_name_the_extra(no_pillow, tmp_path):
    src, dst = tmp_path / "a.png", tmp_path / "b.png"
    for got in (rendering._autocrop_png(src, dst),
                rendering._crop_png(src, dst, (0, 0, 1, 1))):
        assert got["ok"] is False
        assert EXTRA in got["reason"]
        assert "pip install Pillow" not in got["reason"]


@pytest.mark.parametrize("tool", ["render_schematic", "render_pcb"])
def test_the_help_of_crop_names_the_extra(tool):
    fn = getattr(authoring, tool)
    assert EXTRA in inspect.getdoc(getattr(fn, "fn", fn))
