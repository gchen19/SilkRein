"""R3 SW-drop-via stamping gap — the WQFN-HR multi-via inner stitch lands.

Regression for the 2026-06-17 fix to the bq25622 (WQFN-HR-18) build path: the
SW node's datasheet-intent inner-drop stitch (§11.1 pt5, "via'd down with MULTIPLE
vias to a second internal layer") was reading **0 vias** on a board built with
``inner_links=True`` and only **1 via** with ``wide_net_vias=True``.

Root cause was two-fold:
  1. ``inner_links=True`` ran only ``generate_inner_links``, whose ladder cannot
     seat a via beside the IC's 0.4 mm-pitch SW pad 16 (every rung shorts the
     neighbouring GND copper), so it skipped SW entirely → 0 SW vias.
  2. ``generate_wide_net_vias`` capped its candidate pool at the FIRST ``min_vias``
     net pads (IC pad 16 + L1), so the blocked IC pad consumed a slot and only 1
     via (L1) survived the DRC filter — even though the boot-cap pad (C8) also
     takes a via cleanly.

Fix: the wide-net via array offers EVERY net pad as a candidate (DRC-filtered) so
the dead IC pad doesn't starve the array, and the ``inner_links=True`` build path
composes that array for ``inner_layer`` wide nets. Result: 2 clean SW vias land
(at the inductor + boot-cap pads — the datasheet move) and the rubric's copper-tier
via-stitch check reads ``>= 2``.

These tests build the genuine board and run kicad-cli DRC probes — they are not
fast. They need a working ``kicad-cli`` (the DRC oracle the via filter needs);
skipped cleanly when it is absent.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

# Reuse the genuine BQ25622RYKR spec/registration + symbols from the genuine suite.
sys.path.insert(0, str(Path(__file__).parent))
import test_bq25622_genuine as bq  # noqa: E402

from kicad_mcp.authoring import build_project  # noqa: E402
from kicad_mcp.authoring.pcb_writer import parse_spec  # noqa: E402
from kicad_mcp.authoring.recipes import (  # noqa: E402
    bind_recipe, library_recipe, score_datasheet_intent,
)
from kicad_mcp.authoring.recipes.grader import _parse_vias_by_net  # noqa: E402
from tests.conftest import seeded_footprints

GOLDEN_BQ = {"C1": "N", "C2": "N", "C3": "NW", "C6": "W", "C4": "E",
             "C5": "E", "L1": "E", "C7": "S", "C8": "under"}


@pytest.fixture(scope="module", autouse=True)
def _catalog_teardown():
    with seeded_footprints("WQFN-HR18__RYK_TEX"):
        yield


def _require_cli():
    try:
        from kicad_mcp.cli import KiCadCli
        KiCadCli()
    except Exception as exc:                          # pragma: no cover - env gate
        pytest.skip(f"kicad-cli unavailable (the via DRC oracle): {exc}")


def _build(tmp_path, **flags):
    bq._register()
    spec = bq._spec()
    res = build_project(spec, tmp_path / "p", project_name="bq", place_board=True,
                        layout_recipes=["bq25622"], extra_lib_symbols=bq.LIB_SYMBOLS,
                        **flags)
    return Path(res["files"]["pcb"]), spec, res


def _sw_via_count(pcb: Path) -> int:
    return len(_parse_vias_by_net(pcb.read_text()).get("SW", []))


def test_inner_links_build_stamps_two_sw_vias(tmp_path):
    """``build_project(inner_links=True)`` lands >= 2 SW inner-drop vias on the
    genuine WQFN-HR-18 (the R3 gap: was 0). The IC's fine-pitch SW pad 16 takes no
    via; the inductor + boot-cap pads do (same-net via-in-pad, the datasheet move)."""
    _require_cli()
    pcb, _spec, _res = _build(tmp_path, inner_links=True)
    assert _sw_via_count(pcb) >= 2, (
        f"SW inner-drop vias = {_sw_via_count(pcb)} (< 2): the WQFN-HR stamping "
        "gap regressed")


def test_rubric_copper_tier_reads_two_sw_vias(tmp_path):
    """The datasheet-intent copper-tier via-stitch check reads the stamped SW
    vias (>= the floor) on the inner_links build — the R3 'reported as a miss'
    line is now satisfied."""
    _require_cli()
    pcb, spec, _res = _build(tmp_path, inner_links=True)
    circ = parse_spec(spec, strict=True)
    bound = bind_recipe(circ, library_recipe("bq25622"))[0]
    s = score_datasheet_intent(pcb, bound, circ, side_map=GOLDEN_BQ, part="bq25622")
    via = next(c for c in s.checks
               if c.archetype == "via_stitch" and c.tier == "copper")
    assert via.applicable and via.measured is not None
    assert via.measured >= 2 and via.satisfied, via.line()


def test_inner_links_build_stays_drc_clean(tmp_path):
    """The stamped SW vias keep the emitted board DRC error-clean — they are
    DRC-filtered against the real WQFN-HR geometry (same oracle the return/thermal
    fields use), so a via that would short the IC pad is dropped, not shipped."""
    _require_cli()
    from kicad_mcp.cli import KiCadCli
    pcb, _spec, _res = _build(tmp_path, inner_links=True)
    report = KiCadCli().drc(pcb, report_path=tmp_path / "drc.json",
                            schematic_parity=False)
    errors = [v for v in report.report["violations"]
              if v.get("severity") == "error"]
    assert errors == [], errors
