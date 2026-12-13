"""SR-1548 — the one switch for the SELECTION / in-pipeline emission frame.

The adoption lane needs to flip the ink-overlap ruler in six scorer calls at once
and measure what moves. What is pinned here is the switch's contract, not the
adoption decision (which is still OFF by default):

* OFF reproduces the pinned pre-SR-1534 pricing exactly — emission byte-identity is
  the corpus goldens' job, this pins the flags they depend on;
* ON turns all three detectors on, so one flag is one measurement;
* an explicit ``overlay_short`` still wins (the visual-short probes ask for it);
* **every pinned call site imports the helper.** The first cut of this change
  edited ``glue.py``'s call without adding its import; the ``except Exception``
  around that scorer call swallowed the ``NameError``, the gate silently returned
  a different lex, and 16 emit goldens moved. A missing import must be a red here,
  not a changed sheet.
"""
from __future__ import annotations

import ast
import importlib
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch_gd import glue, registry, scoring

#: Every module with a pinned selection/emission-frame scorer call (SR-1548).
#: SR-1820 split registry.py into registry_*.py behind a façade whose source holds no call,
#: so scanning ``registry`` alone would skip / pass vacuously: list the siblings too. The
#: same hazard hid glue_stages_labels (a SR-1669 split sibling with a pinned call) — listed.
PINNED_MODULES = ("kicad_mcp.authoring.sch_gd.scoring",
                  "kicad_mcp.authoring.sch_gd.registry",
                  "kicad_mcp.authoring.sch_gd.registry_frames",
                  "kicad_mcp.authoring.sch_gd.registry_levers",
                  "kicad_mcp.authoring.sch_gd.registry_select",
                  "kicad_mcp.authoring.sch_gd.registry_rescue",
                  "kicad_mcp.authoring.sch_gd.glue",
                  "kicad_mcp.authoring.sch_gd.glue_stages_labels")


@pytest.fixture
def ruler_off():
    before = scoring.SELECTOR_INK_RULER
    scoring.SELECTOR_INK_RULER = False
    yield
    scoring.SELECTOR_INK_RULER = before


def test_default_is_the_pinned_frame(ruler_off):
    assert scoring.SELECTOR_INK_RULER is False, "the adoption is a measured decision, not a default"
    # SR-1662: the eclipse half has its own flag and is also OFF — adopting it
    # alone moves tps56a37's pick onto a sheet both blind judges rate worse.
    assert scoring.SELECTOR_TEXT_ECLIPSE is False
    assert scoring.selection_lens_kwargs() == {"detect_ink_overlaps": False,
                                               "detect_text_eclipse": False,
                                               "detect_overlay_short": False}


def test_the_eclipse_half_can_be_flipped_on_its_own(ruler_off):
    """SR-1662 kept the halves separable so the next lane can re-measure the
    eclipse arm after SR-1661 without dragging the ink half (which drops
    ``port_labels``) in with it."""
    before = scoring.SELECTOR_TEXT_ECLIPSE
    try:
        scoring.SELECTOR_TEXT_ECLIPSE = True
        assert scoring.selection_lens_kwargs() == {"detect_ink_overlaps": False,
                                                   "detect_text_eclipse": True,
                                                   "detect_overlay_short": False}
    finally:
        scoring.SELECTOR_TEXT_ECLIPSE = before


def test_the_eclipse_half_is_independent_of_the_ink_switch(ruler_off):
    """Adopting the eclipse half must not drag the ink half in (that flip drops
    ``port_labels`` — SR-1661) and must not be silently undone by it."""
    before = scoring.SELECTOR_TEXT_ECLIPSE
    try:
        scoring.SELECTOR_TEXT_ECLIPSE = True
        kw = scoring.selection_lens_kwargs()
        assert kw["detect_text_eclipse"] is True and kw["detect_ink_overlaps"] is False
        scoring.SELECTOR_INK_RULER = True       # the ink half still turns all on
        assert scoring.selection_lens_kwargs()["detect_text_eclipse"] is True
    finally:
        scoring.SELECTOR_TEXT_ECLIPSE = before


def test_flipping_the_switch_turns_on_all_three(ruler_off):
    scoring.SELECTOR_INK_RULER = True
    assert scoring.selection_lens_kwargs() == {"detect_ink_overlaps": True,
                                               "detect_text_eclipse": True,
                                               "detect_overlay_short": True}


@pytest.mark.parametrize("flip", [False, True])
def test_an_explicit_overlay_short_wins_either_way(ruler_off, flip):
    scoring.SELECTOR_INK_RULER = flip
    assert scoring.selection_lens_kwargs(overlay_short=True)["detect_overlay_short"] is True
    assert scoring.selection_lens_kwargs(overlay_short=False)["detect_overlay_short"] is False


@pytest.mark.parametrize("mod", PINNED_MODULES)
def test_every_pinned_module_imports_the_helper(mod):
    """The SR-1548 defect: glue.py called ``selection_lens_kwargs`` without importing
    it, and the broad ``except`` turned the NameError into a silently different
    emission (16 emit goldens). Calling it must resolve in every module."""
    m = importlib.import_module(mod)
    src = Path(m.__file__).read_text()
    if "selection_lens_kwargs(" not in src:
        pytest.skip(f"{mod} has no pinned call")
    assert hasattr(m, "selection_lens_kwargs"), (
        f"{mod} calls selection_lens_kwargs but does not import it — the call raises "
        f"NameError, which a broad `except` will swallow into a changed sheet")
    assert callable(m.selection_lens_kwargs)


@pytest.mark.parametrize("mod", PINNED_MODULES)
def test_no_pinned_site_hardcodes_the_flags_any_more(mod):
    """A site that spells ``detect_ink_overlaps=False`` again is a site the switch
    cannot move, which is how six call sites drift apart."""
    m = importlib.import_module(mod)
    tree = ast.parse(Path(m.__file__).read_text())
    offenders = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fn = node.func
        name = getattr(fn, "id", None) or getattr(fn, "attr", None)
        if name != "score_schematic":
            continue
        offenders.extend(
            (kw.arg, kw.value.value, node.lineno) for kw in node.keywords
            if kw.arg in ("detect_ink_overlaps", "detect_text_eclipse")
            and isinstance(kw.value, ast.Constant))
    assert not offenders, (
        f"{mod}: score_schematic called with a literal {offenders} — route it through "
        f"scoring.selection_lens_kwargs() so SR-1548's switch reaches it")


def test_the_helper_is_what_the_pipeline_actually_calls(monkeypatch, ruler_off):
    """Not just importable: the modules resolve the SAME helper object, so patching
    it in one place (what the probe does) reaches the whole pipeline."""
    assert glue.selection_lens_kwargs is scoring.selection_lens_kwargs
    assert registry.selection_lens_kwargs is scoring.selection_lens_kwargs
