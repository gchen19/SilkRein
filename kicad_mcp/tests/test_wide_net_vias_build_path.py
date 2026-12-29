"""Phase 17 F2 — the inner-layer wide-net via array ships from the one-call build.

T2 poured the SW F.Cu + In2 islands in ``build_project(layout_recipes=…)`` but
left the In2 island *empty* until a separate ``generate_wide_net_vias`` +
``stamp_fixed_wiring`` ran — a usage cliff. F2 folds the bridging vias into the
same emit when ``wide_net_vias=True``: one call → In2 island filled, DRC-clean,
``grade_pour_compliance`` SW reachable. Default-off ⇒ byte-identical (the old
two-step path still works unchanged).
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.analysis.pdn import _parse_pcb, analyze_pdn
from kicad_mcp.authoring import build_project, pcb_writer
from kicad_mcp.authoring.footprint_resolver import footprint_to_catalog_entry
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.recipes import (
    bind_recipe, generate_wide_net_vias, grade_pour_compliance, library_recipe,
)
from kicad_mcp.autorouter.fixed_wiring import stamp_fixed_wiring_file
from kicad_mcp.cli import KiCadCli

# Reuse the TPS61235 boost spec/registration from the T2 tests. (C0 migrated these
# from a multi-fixture dict to the single genuine RWL0009A part — both are no-arg, and
# the real TPS61235PRWLR symbol is injected via ``extra_lib_symbols=LIB_SYMBOLS``.)
from .test_sw_inner_layer import LIB_SYMBOLS, _register, _spec
from tests.conftest import seeded_footprints


@pytest.fixture(scope="module", autouse=True)
def _catalog_teardown():
    """Restore the RWL0009A catalog entry ``_register()`` seeds once this
    module is done, so it cannot leak into later tests in the same worker
    (#445: it moved the switcher keep-out corpus hash)."""
    with seeded_footprints("RWL0009A"):
        yield


def _sw_via_xy(pcb_path: Path) -> list:
    """Sorted (x, y) of every via on the SW net (the wide-net bridge vias),
    ignoring the recipe's GND stitch-via grid."""
    pcb = _parse_pcb(pcb_path)
    name_to_id = {n: i for i, n in pcb["net_names"].items()}
    sw = name_to_id.get("SW")
    return sorted((round(v.at[0], 3), round(v.at[1], 3))
                  for v in pcb["vias"] if v.net_id == sw)


def _build(tmp_path, *, wide_net_vias):
    res = build_project(_spec(), tmp_path / "p", project_name="tps61235",
                        place_board=True, layout_recipes=["tps61235"],
                        extra_lib_symbols=LIB_SYMBOLS, wide_net_vias=wide_net_vias,
                        schematic=False)   # board only: it keeps the spec's net names
    return Path(res["files"]["pcb"])


# --- the one-call path fills + stitches the In2 island ----------------------


def test_one_call_fills_and_reaches_inner_layer(tmp_path):
    _register()
    pcb = _build(tmp_path, wide_net_vias=True)
    assert len(_sw_via_xy(pcb)) == 2      # both SW bridge vias emitted inline
    # the IC SW pin reaches the inductor through the F.Cu + In2 islands + vias
    r = analyze_pdn(pcb, {"net": "SW", "source": {"ref": "U1", "pad": "2"},
                          "sinks": [{"ref": "L1", "pad": "2", "current_a": 1.0}]})
    assert r["paths"][0]["reachable"]
    assert set(r["mesh"]["layers"]) == {"F.Cu", "In2.Cu"}


def test_one_call_pour_grade_sw_reachable(tmp_path):
    _register()
    pcb = _build(tmp_path, wide_net_vias=True)
    bound = bind_recipe(parse_spec(_spec(), strict=True),
                        library_recipe("tps61235"))[0]
    g = grade_pour_compliance(pcb, bound, parse_spec(_spec(), strict=True))
    sw = next(i for i in g.islands if i.net == "SW")
    assert sw.reachable and sw.over_reference_plane
    assert sw.spreading_ratio > 1.0
    assert g.beats_unconstrained


def test_one_call_drc_clean(tmp_path):
    _register()
    cli = KiCadCli()
    pcb = _build(tmp_path, wide_net_vias=True)
    report = cli.drc(pcb, report_path=tmp_path / "drc.json", schematic_parity=False)
    errors = [v for v in report.report["violations"] if v.get("severity") == "error"]
    assert errors == [], errors


# --- default-off byte-identical + parity with the two-step path -------------


def test_default_off_byte_identical(tmp_path):
    """No ``wide_net_vias`` ⇒ no bridging vias, and the bytes match a second
    recipe build that also omits the flag (the old two-step cliff, unchanged)."""
    _register()
    a = _build(tmp_path / "a", wide_net_vias=False)
    b = _build(tmp_path / "b", wide_net_vias=False)
    assert _sw_via_xy(a) == []            # no SW bridge vias without the flag
    assert a.read_text() == b.read_text()


def test_one_call_matches_two_step_via_positions(tmp_path):
    """The vias the inline path emits land at the same positions the post-build
    ``generate_wide_net_vias`` + stamp would place (same geometry, one call)."""
    _register()
    cli = KiCadCli()
    # two-step: build without the flag, then generate + stamp
    two = _build(tmp_path / "two", wide_net_vias=False)
    circ = parse_spec(_spec(), strict=True)
    bound = bind_recipe(circ, library_recipe("tps61235"))[0]
    vias = generate_wide_net_vias(bound, circ, two, cli=cli)
    stamp_fixed_wiring_file(two, [], vias)
    # one-call
    one = _build(tmp_path / "one", wide_net_vias=True)

    assert _sw_via_xy(one) == _sw_via_xy(two)
    assert len(_sw_via_xy(one)) == 2
