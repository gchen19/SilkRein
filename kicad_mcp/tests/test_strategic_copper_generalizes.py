"""Phase 17 E8 — the strategic-copper ground truth generalises beyond the BQ25622.

E1-E6 built + graded the datasheet's strategic copper (plane stack, under-IC PGND
via field, per-cap returns, hot-loop wiring, SW inner-layer drop) on the genuine
BQ25622. E8 proves the approach is **recipe-driven, not BQ-specific** by running the
same ``build_project`` flags + the E6 completeness grader on two more genuine parts
with different topologies and stacks:

* **TPS25810RVCR** — USB-C power switch, **2-layer** (F.Cu sig + B.Cu GND plane). No
  inner-layer SW drop (sw N/A); the under-IC field lands richly on the part's
  exposed pad. The full strategic stack reads **complete** + DRC error-clean.
* **TPS61235PRWLR** — boost, **4-layer** (PGND In1+B, SW drop In2). Exercises every
  element EXCEPT the under-IC field, which the tiny 9-terminal RWL0009A package
  cannot host (0 clean vias — the package-honest analogue of the BQ's limited-to-3).

Also guards the **E8 keep-out fix**: the hot-loop escape filter + the via filter are
now keep-out-aware. The TPS61235 ``ko_L1_VOUT`` switcher keep-out bars VOUT tracks in
the SW quiet zone; pre-fix the escape trace tunnelled through it and shipped 3
``items_not_allowed`` DRC errors (the ``.kicad_dru`` is now emitted BEFORE the
strategic stamps, and the DRC-oracle probes copy it, so the keep-out is enforced).
"""
from __future__ import annotations

import math
import re
import sys
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.recipes import (
    bind_recipe, generate_hot_loop_escape_wiring, generate_return_vias,
    generate_thermal_via_field, generate_wide_net_vias,
    grade_strategic_completeness, library_recipe,
)
from kicad_mcp.autorouter import FreeroutingJarBackend, autoroute
from kicad_mcp.autorouter.dsn import find_kicad_python
from kicad_mcp.cli import KiCadCli
from tests.conftest import seeded_footprints

sys.path.insert(0, str(Path(__file__).parent))
import test_sw_inner_layer as tps61235        # noqa: E402  genuine 4-layer boost (RWL0009A)
import test_tps25810_genuine as tps25810      # noqa: E402  genuine 2-layer USB switch

# The full strategic-copper ground truth, in one build call.
_STRATEGIC = dict(hot_loop_wiring=True, return_vias=True,
                  thermal_via_field=True, wide_net_vias=True)


@pytest.fixture(scope="module", autouse=True)
def _catalog_teardown():
    with seeded_footprints("RWL0009A", "RVC0020A"):
        yield


def _build_strategic(mod, recipe, tmp_path):
    mod._register()
    res = build_project(mod._spec(), tmp_path / "p", project_name="t", place_board=True,
                        layout_recipes=[recipe], extra_lib_symbols=mod.LIB_SYMBOLS,
                        **_STRATEGIC)
    return Path(res["files"]["pcb"]), res


def _drc_errors(pcb, tmp_path):
    rep = KiCadCli().drc(pcb, report_path=tmp_path / "drc.json",
                         schematic_parity=False).report
    return [v for v in rep.get("violations", []) if v.get("severity") == "error"]


def _require_route():
    ok, reason = FreeroutingJarBackend().available()
    if not ok:
        pytest.skip(f"Freerouting unavailable: {reason}")
    try:
        find_kicad_python()
    except FileNotFoundError as exc:
        pytest.skip(f"DSN export unavailable: {exc}")


def _segment_endpoints(pcb_path: Path) -> list:
    """(start, end) of every segment — net-format-agnostic (the routed board uses
    pcbnew's name-only ``(net "X")`` form)."""
    out = []
    for blk in pcb_path.read_text().split("(segment")[1:]:
        s = blk[:400]
        st = re.search(r"\(start ([-\d.]+) ([-\d.]+)\)", s)
        en = re.search(r"\(end ([-\d.]+) ([-\d.]+)\)", s)
        if st and en:
            out.append(((float(st.group(1)), float(st.group(2))),
                        (float(en.group(1)), float(en.group(2)))))
    return out


# --- TPS25810: 2-layer USB-C power switch -----------------------------------


def test_tps25810_strategic_copper_drc_clean(tmp_path):
    """The full strategic stack emits DRC error-clean on the genuine 2-layer part."""
    pcb, _ = _build_strategic(tps25810, "tps25810", tmp_path)
    assert _drc_errors(pcb, tmp_path) == []


def test_tps25810_strategic_copper_is_complete(tmp_path):
    """E8 (2-layer): GND plane, under-IC via field (the exposed pad hosts a real
    field), per-cap returns, and hot-loop wiring all present; the SW inner drop is
    N/A on a 2-layer board (no inner layer). The E6 grader reads COMPLETE."""
    tps25810._register()  # strict parse_spec needs the footprint first (SR-3006)
    circ = parse_spec(tps25810._spec(), strict=True)
    bound = bind_recipe(circ, library_recipe("tps25810"))[0]
    pcb, res = _build_strategic(tps25810, "tps25810", tmp_path)
    sc = grade_strategic_completeness(pcb, bound, circ, expected_layers=2,
                                      via_field_floor=1)
    assert sc.complete, sc.summary()
    assert not sc.sw_drop_applicable                    # 2-layer: no inner-layer SW drop
    assert sc.via_field_applicable and sc.via_field_count >= 1
    assert sc.return_vias_applicable and (sc.return_vias_worst or 0) >= 1
    assert sc.hot_loop_applicable and sc.hot_loop_traces >= 1
    assert res["layout_recipes"]["hot_loop_wiring_stamped"] >= 1


# --- TPS61235: 4-layer boost (RWL0009A) -------------------------------------


def test_tps61235_strategic_copper_drc_clean(tmp_path):
    """E8 keep-out fix: the hot-loop escape filter is now keep-out-aware, so the
    VOUT hot loop truncates out of the ``ko_L1_VOUT`` switcher keep-out instead of
    tunnelling through it — the board is DRC error-clean (was 3 ``items_not_allowed``)."""
    pcb, _ = _build_strategic(tps61235, "tps61235", tmp_path)
    assert _drc_errors(pcb, tmp_path) == []


def test_tps61235_strategic_copper_complete_modulo_package(tmp_path):
    """E8 (4-layer): the PGND In1+B plane stack, the SW inner-layer drop (In2 pour +
    stitch vias), per-cap returns, and the hot-loop wiring are all present.

    The under-IC via field on the tiny 9-terminal RWL0009A is **empty**, and that
    is the honest answer for this package. This test used to assert exactly TWO
    vias with the comment "clear the pads" (SR-1255). SR-1324 measured that they do
    not: with the geometric pad guard bypassed the field stamps 2 vias and BOTH
    pierce a foreign pad —

        ('U1.4', 'CC',  'GND')
        ('U1.7', 'EN',  'GND')

    — shorting the CC and EN pins to the ground plane on a board `kicad-cli pcb
    drc` calls clean, because it does not report a via inside a pad of another
    net. So the old floor of 2 was recording two shorts, exactly as the bq25622
    floor was (that one pierced BTST). The package genuinely has no room: at the
    fab-legal pitch (0.3 mm drill + 0.5 mm hole-to-hole = 0.8 mm) every lattice
    point over this 9-terminal footprint lands on a pad.

    Floor 0, therefore, and the field is absent rather than incomplete. Making
    that an explicit `applicable: False` — "this package admits no under-IC
    field" — instead of a floor the caller has to know to set is SR-1325."""
    tps61235._register()  # strict parse_spec needs the footprint first (SR-3006)
    circ = parse_spec(tps61235._spec(), strict=True)
    bound = bind_recipe(circ, library_recipe("tps61235"))[0]
    pcb, res = _build_strategic(tps61235, "tps61235", tmp_path)
    sc = grade_strategic_completeness(pcb, bound, circ, expected_layers=4,
                                      via_field_floor=0)
    assert sc.complete, sc.summary()
    assert sc.via_field_count == 0                      # no lattice point clears a pad (SR-1324)
    assert sc.sw_drop_applicable and sc.sw_inner_pour_present and sc.sw_drop_vias >= 1
    assert sc.return_vias_applicable and (sc.return_vias_worst or 0) >= 1
    assert sc.hot_loop_applicable and sc.hot_loop_traces >= 1
    assert res["layout_recipes"]["hot_loop_wiring_stamped"] >= 1


def test_tps61235_hot_loop_respects_switcher_keepout(tmp_path):
    """E8 keep-out regression (focused): building TPS61235 with ONLY the hot-loop
    flag is DRC error-clean — the escape filter respects ``ko_L1_VOUT``. Pre-fix this
    shipped 3 ``items_not_allowed`` violations (the VOUT escape trace in the SW quiet
    zone)."""
    tps61235._register()
    res = build_project(tps61235._spec(), tmp_path / "p", project_name="t",
                        place_board=True, layout_recipes=["tps61235"],
                        extra_lib_symbols=tps61235.LIB_SYMBOLS, hot_loop_wiring=True)
    pcb = Path(res["files"]["pcb"])
    assert res["layout_recipes"]["hot_loop_wiring_stamped"] >= 1
    errs = _drc_errors(pcb, tmp_path)
    assert [e for e in errs if e.get("type") == "items_not_allowed"] == [], errs


# --- E7 + E8 capstone: router fulfils only the remainder --------------------


@pytest.mark.freerouting
def test_tps61235_strategic_board_routes_and_hot_loop_survives(tmp_path):
    """⭐ E7 + E8 capstone: the genuine 4-layer TPS61235 boost, built with the full
    strategic-copper ground truth (hot loop + per-cap returns + SW inner drop +
    under-IC field where the package allows), routes DRC-error-clean with the
    upstream-refusal unconnected floor held (see the floor comment below) and the
    deterministic hot-loop traces **survive** on the final board — Freerouting
    fulfils only the remainder. Proves the ground-truth → router-fills-the-rest
    pipeline is recipe-driven, not BQ-specific."""
    _require_route()
    tps61235._register()
    spec = tps61235._spec()
    circ = parse_spec(spec, strict=True)
    bound = bind_recipe(circ, library_recipe("tps61235"))[0]
    cli = KiCadCli()
    res = build_project(spec, tmp_path / "p", project_name="t", place_board=True,
                        layout_recipes=["tps61235"], extra_lib_symbols=tps61235.LIB_SYMBOLS,
                        **_STRATEGIC)
    pcb = Path(res["files"]["pcb"])
    hot, _ = generate_hot_loop_escape_wiring(bound, circ, pcb, cli=cli, width_mm=0.3)
    assert hot, "no DRC-clean hot-loop escape traces generated"

    field = generate_thermal_via_field(bound, circ, pcb, cli=cli)
    rvias = generate_return_vias(bound, circ, pcb, cli=cli)
    svias = generate_wide_net_vias(bound, circ, pcb, cli=cli)
    routed = tmp_path / "t.routed.kicad_pcb"
    out = autoroute(pcb, FreeroutingJarBackend(), options={"threads": 1, "passes": 25},
                    timeout_s=540.0, out_pcb=routed,
                    fixed_vias=list(field) + list(rvias) + list(svias), stamp_fixed=True)
    assert out.get("ok"), f"autoroute failed: {out.get('stage')} {out.get('reason')}"

    cli.refill_zones(routed)
    rep = cli.drc(routed, report_path=tmp_path / "drc.json",
                  schematic_parity=False).report
    viol = rep.get("violations", [])
    # kicad-cli reports unconnected items under a TOP-LEVEL key, NOT inside
    # violations[] — reading violations[type=="unconnected_items"] is vacuous
    # (always empty). Found 2026-06-09; see phase17_datasheet_fidelity_experiments.
    # Session 12 honest floor: 2, jar-independent — one VIN escape refusal +
    # the VOUT island fill split whose pinch the ko_L1_VOUT keep-out guards
    # (a spine leg there is items_not_allowed — measured, see the FR-closure
    # plan doc). No-regression ceiling, not zero.
    #
    # SR-1906: measured 1 on every commit from e548242b to 06cabef2 -- the VOUT
    # island split alone; the VIN escape closes. SR-1824 (ddc3b04c) took it to 3
    # by handing Freerouting the In1 GND plane as ``(type power)``: 2.2.4
    # discards a connection that ENDS on an inactive layer, so the two GND taps
    # it used to lay (a via beside U1.1, one beside U1.5/C5.2/R1.2) were thrown
    # away and those pads stayed open. The restriction is a per-class
    # ``use_layer`` now (plane_layers.restrict_dsn_plane_layers) and the count
    # is 1 again, with no track on In1. The floor is ratcheted 2 -> 1 and names
    # its items, so the next move says which net.
    unconnected = rep.get("unconnected_items", []) or []
    assert len(unconnected) <= 1, f"{len(unconnected)} unconnected items: " + str(
        [[i.get("description") for i in u.get("items", [])] for u in unconnected[:5]])
    # SR-1906: every GND pad reaches the plane -- no open item names GND.
    assert not [u for u in unconnected
                if any("[GND]" in (i.get("description") or "") for i in u.get("items", []))]
    assert (out.get("plane_layers") or {}).get("signal_segments_on_plane_layers") == 0
    assert [v for v in viol if v.get("severity") == "error"] == []

    # the hot-loop ground truth survives the route (built-with-flag → on the board
    # pre-export; match by endpoint proximity, both directions, refill re-serializes).
    routed_segs = _segment_endpoints(routed)

    def _close(p, q):
        return math.hypot(p[0] - q[0], p[1] - q[1]) < 0.02

    def _present(w):
        a, b = w.points[0], w.points[-1]
        return any((_close(a, s[0]) and _close(b, s[1]))
                   or (_close(a, s[1]) and _close(b, s[0])) for s in routed_segs)
    assert all(_present(w) for w in hot), "hot-loop ground truth lost in the route"
