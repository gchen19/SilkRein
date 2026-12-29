"""SR-2436 — hierarchical emit goldens: the SHIPPED multi-sheet build, page by page.

The 204 files under ``tests/goldens/sch_gd_emit/`` are single sheets. The
multi-sheet path (``sch.hierarchy.build_multi_sheet_project`` behind
``build_project``: the sheet planner, a root sheet of sheet boxes, one sch_gd
run per sub-sheet) was gated on netlist parity alone, and SR-2389 measured what
that misses: between 2026-10-05 and 2026-11-04 the ``flash_debug_p1`` sub-sheet
of the rp2040_min arm regressed (a wire through the QSPI label stack) and no
golden, gate or PR guard carried a sub-sheet to see it.

Each fixture under ``tests/datasets/cross_sheet/`` — the four 3-6-part toys and
the cut-down rp2040 flash+gpio partition — is built with ``build_project``'s
defaults and ``engine="sch_gd"`` (but ``place_captions=False``: the goldens hold the
emit); every emitted page (the planner's ``X_p1, X_p2 …`` included) and the root are committed as
``goldens/sch_gd_emit/hier/<fixture>__<sheet>.canon.sch``. Regenerate like the
rest, ``SCH_GD_UPDATE_GOLDENS=1``; the regen prunes a page the planner no longer
emits. ~1.5 min cold for the five (SR-2436: 4-8 s per toy, 54 s for the rp2040 cut).

The ``<fixture>__<sheet>`` stem is the per-PR judge guard's pairing key
(``harness/render_sheets.py`` renders one PNG per sub-sheet under it,
``compose_pairs.py`` pairs by stem; ``__root`` is never paired). A change to
``kicad_mcp.authoring.sch.hierarchy``, ``sch.cluster_sheet_planner``,
``sch.partition`` or ``authoring.project_builder_stages`` selects this file in the
smoke tier (``.github/ci_affected.py``'s HIERARCHY_CORE arm).

The goldens record what ``main`` ships TODAY; the defects they carry are their
own issues (SR-2434 sub-sheet labels, SR-2435 the root page, SR-2407 the planner) and
those PRs regenerate them with a reviewed diff.
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring import hier_golden
from kicad_mcp.authoring.sch_gd.verification import golden as gh

HIER_FIXTURES = gh.list_hier_fixtures()


@pytest.mark.parametrize("fx", HIER_FIXTURES)
def test_hier_emit_golden(fx):
    """canonicalize(every page of build_project(spec, engine="sch_gd")) == the
    committed ``<fx>__<sheet>.canon.sch`` set, root included — and the SET of pages
    matches, so a planner that splits differently or a renamed sheet is a diff."""
    if not gh.updating():
        # as test_emit_golden_fast: a missing golden is a loud failure, never a
        # silent write that reports PASS.
        assert gh.hier_golden_paths(fx), (
            f"no committed hierarchical golden for {fx} under {gh.HIER_GOLDEN_DIR}; "
            "run SCH_GD_UPDATE_GOLDENS=1")
    r = hier_golden.check_hier_golden(fx)
    assert r.ok, f"{r.detail}\n{r.diff}"


def test_hier_corpus_holds_the_toys_and_the_authored_partition():
    """The four cross_sheet toys plus the rp2040 flash+gpio cut: a fixture that
    disappears takes its gate with it, so the membership is asserted."""
    assert {"two_sheet_signal_clean", "multi_sheet_power_rail",
            "mixed_local_and_global", "cross_sheet_with_local_routing",
            "rp2040_flash_gpio"} <= set(HIER_FIXTURES)


def test_every_hier_golden_pairs_per_sub_sheet():
    """The naming contract the judge guard depends on: every file under ``hier/``
    is ``<fixture>__<sheet>.canon.sch`` for a live fixture, each fixture has one
    ``__root`` and at least two sub-sheets, and no fixture name carries the
    separator itself (``split_hier_golden_name`` splits at the first ``__``)."""
    files = sorted(gh.HIER_GOLDEN_DIR.glob("*.canon.sch"))
    assert files, f"no hierarchical goldens under {gh.HIER_GOLDEN_DIR}"
    sheets_of: dict[str, set[str]] = {}
    for f in files:
        parsed = gh.split_hier_golden_name(f.name)
        assert parsed, f"{f.name}: not <fixture>__<sheet>.canon.sch"
        sheets_of.setdefault(parsed[0], set()).add(parsed[1])
    orphans = sorted(set(sheets_of) - set(HIER_FIXTURES))
    assert not orphans, (
        f"goldens with no fixture under {gh.HIER_CORPUS}: {orphans} — a renamed "
        "fixture leaves its old pages behind and the gate on them is vacuous")
    for fx in HIER_FIXTURES:
        assert "__" not in fx, f"fixture name {fx!r} carries the golden separator"
    for fx, sheets in sheets_of.items():
        assert gh.HIER_ROOT in sheets, f"{fx}: no __root golden"
        assert len(sheets - {gh.HIER_ROOT}) >= 2, f"{fx}: fewer than two sub-sheets {sheets}"


def test_flat_golden_dir_holds_no_hierarchical_name():
    """The two sets stay apart: the flat dir's wholesale consumers
    (``glob("*.canon.sch")``) were calibrated on single sheets, and a
    ``<fixture>__<sheet>`` file there would enter them silently."""
    strays = sorted(p.name for p in gh.GOLDEN_DIR.glob("*__*.canon.sch"))
    assert not strays, f"hierarchical goldens in the flat golden dir: {strays}"
