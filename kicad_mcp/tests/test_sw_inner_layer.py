"""Phase 17 T2 — SW dropped to a second inner layer (wide_net inner_layer /
min_vias), on the **real TPS61235PRWLR part**.

T2 realizes the datasheet's "wide SW trace + multiple vias to a second inner
layer": the compiler pours SW as an F.Cu + inner-layer island pair and
``generate_wide_net_vias`` stitches them with a via array (one via per SW pad —
the pad is on the net, so a same-net via-in-pad is DRC-legal), giving the switch
node a parallel low-resistance path.

⚠ The whole TPS61235 recipe is graded on the **genuine part** — the real
``RWL0009A`` land pattern (the UltraLibrarian / solar_charger U2 footprint — a
2.5×2.5 mm **VQFN-HR**, 9-terminal, per datasheet SLVSCK4A; an irregular
high-routing-density no-lead package, NOT a uniform QFN) AND the real
``TPS61235PRWLR`` symbol — because the stated purpose
is to test whether recipe-driven placement matches the *datasheet* layout
recommendations, which a synthetic stand-in footprint cannot. (The old
``QFN9P_ROOMY`` 3×3 grid was retired: its scrambled pinout made it an
illegitimate geometric-grading reference.)

⚠ Getting here needed the pad-rotation fix in ``_net_pad_world_positions``
(island outlines must use KiCad's y-down ``R(-frot)``, like ``_parse_pads``) — a
midpoint via or a CCW-rotated island outline strands the inductor pad.

These tests build the genuine part end-to-end (real symbol via ``extra_lib_symbols``
+ real footprint via the catalog). The recipe schematic carries 3 expected
``power_pin_not_driven`` ERC errors (VIN/SW/VOUT are the real symbol's
``power_in`` pins fed by a minimal hot-loop sub-circuit with no on-sheet external
supply/load/PWR_FLAG); the PCB grades are route-free reads of the placed board
and run DRC with ``schematic_parity=False``, so they are unaffected.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from kicad_mcp.analysis.pdn import analyze_pdn
from kicad_mcp.authoring import build_project, pcb_writer
from kicad_mcp.authoring.footprint_resolver import footprint_to_catalog_entry
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.recipes import (
    bind_recipe, compile_recipes, generate_wide_net_vias,
    grade_pour_compliance, library_recipe,
)
from kicad_mcp.autorouter.fixed_wiring import stamp_fixed_wiring_file
from kicad_mcp.cli import KiCadCli
from kicad_mcp.footprints.parse import parse_kicad_mod
from tests.conftest import seeded_footprints

_DATASET = Path(__file__).parent / "datasets" / "phase17_tps61235"
_FP_FILE = _DATASET / "footprints.pretty" / "RWL0009A.kicad_mod"
_SYM_FILE = _DATASET / "TPS61235PRWLR.kicad_sym"   # vendored UltraLibrarian export
_FP = "RWL0009A"
_LIB_ID = "TPS61235PRWLR:TPS61235PRWLR"


def _extract_symbol_block(text: str, name: str) -> str:
    """Indent-agnostic, paren-balanced extract of ``(symbol "<name>" …)``. The
    UltraLibrarian export is 2-space-indented (not tab-indented like KiCad stock
    libs), so ``symbol_lib._extract_symbol_text`` — which keys on a leading tab —
    misses it. Matching the exact quoted name picks the outer symbol, never the
    nested ``<name>_0_1`` unit."""
    start = text.find(f'(symbol "{name}"')
    assert start != -1, f"{name!r} not found in symbol lib"
    depth, i, in_str, esc = 0, start, False, False
    while i < len(text):
        ch = text[i]
        if esc:
            esc = False
        elif ch == "\\" and in_str:
            esc = True
        elif ch == '"':
            in_str = not in_str
        elif not in_str:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    return text[start:i + 1]
        i += 1
    raise AssertionError("unbalanced symbol block")


def _load_real_symbol() -> dict[str, str]:
    """``{lib_id: block}`` for the real TPS61235PRWLR symbol, header renamed to
    the full lib_id (mirrors ``symbol_lib.extract_symbol_block``)."""
    block = _extract_symbol_block(_SYM_FILE.read_text(), "TPS61235PRWLR")
    block = re.sub(r'\(symbol\s+"TPS61235PRWLR"',
                   f'(symbol "{_LIB_ID}"', block, count=1)
    return {_LIB_ID: block}


LIB_SYMBOLS = _load_real_symbol()


def _spec() -> dict:
    """The TPS61235 boost hot-loop sub-circuit on the real part (real symbol +
    real RWL0009A footprint)."""
    return {
        "board": {"layers": 4, "fab_profile": "jlcpcb_4layer"},
        "parts": [
            {"ref": "U1", "value": "TPS61235PRWLR", "footprint": _FP, "symbol": _LIB_ID},
            {"ref": "L1", "value": "2.2uH", "footprint": "1206"},
            {"ref": "C1", "value": "10uF", "footprint": "0603"},
            {"ref": "C2", "value": "22uF", "footprint": "0805"},
            {"ref": "C3", "value": "22uF", "footprint": "0805"},
            {"ref": "C4", "value": "22uF", "footprint": "0805"},
            {"ref": "R1", "value": "100k", "footprint": "0402"},
            {"ref": "C5", "value": "100pF", "footprint": "0402"},
        ],
        "nets": [
            {"name": "VIN", "nodes": [["U1", "3"], ["U1", "7"], ["C1", "1"], ["L1", "1"]]},
            {"name": "SW", "nodes": [["U1", "2"], ["L1", "2"]]},
            {"name": "VOUT", "nodes": [["U1", "9"], ["U1", "6"],
                                       ["C2", "1"], ["C3", "1"], ["C4", "1"]]},
            {"name": "CC", "nodes": [["U1", "4"], ["R1", "1"], ["C5", "1"]]},
            {"name": "GND", "nodes": [["U1", "1"], ["U1", "5"], ["C1", "2"], ["C2", "2"],
                                      ["C3", "2"], ["C4", "2"], ["R1", "2"], ["C5", "2"]]},
        ],
    }


@pytest.fixture(scope="module", autouse=True)
def _catalog_teardown():
    """SR-960: restore FOOTPRINT_CATALOG/DEFAULT_SYMBOL_FOR_FOOTPRINT[_FP] once
    this module's tests are done — ``_register()`` below has no teardown of
    its own. ``test_route_grader`` imports this module for ``LIB_SYMBOLS`` /
    ``_LIB_ID`` and shares this same key; its own module-scoped teardown
    restores independently, keyed off what it observed at its own setup."""
    with seeded_footprints(_FP):
        yield


def _register():
    """Register the real RWL0009A land pattern in the emitter catalog (idempotent).

    Also seeds a generic ``Conn_01x09`` *default* symbol so the global
    ``FOOTPRINT_CATALOG`` invariant (every multi-pin key has a fallback symbol —
    ``test_default_symbol_covers_every_multipin_family``) holds. It is a pure
    fallback: every TPS61235 spec here sets the explicit real ``TPS61235PRWLR``
    symbol, so this default is never actually emitted."""
    if _FP in pcb_writer.FOOTPRINT_CATALOG:
        return
    entry, warns = footprint_to_catalog_entry(parse_kicad_mod(_FP_FILE))
    assert not warns, warns
    pcb_writer.FOOTPRINT_CATALOG[_FP] = entry
    pcb_writer.DEFAULT_SYMBOL_FOR_FOOTPRINT.setdefault(
        _FP, "Connector_Generic:Conn_01x09")


def _build_with_sw_vias(tmp_path, cli):
    """Build the recipe board on the real part + stamp the DRC-filtered SW via
    array. Returns (pcb_path, bound, circuit, n_vias)."""
    _register()
    spec = _spec()
    circ = parse_spec(spec, strict=True)
    bound = bind_recipe(circ, library_recipe("tps61235"))[0]
    res = build_project(spec, tmp_path / "p", project_name="tps61235",
                        place_board=True, layout_recipes=["tps61235"],
                        extra_lib_symbols=LIB_SYMBOLS)
    pcb = Path(res["files"]["pcb"])
    vias = generate_wide_net_vias(bound, circ, pcb, cli=cli)
    stamp_fixed_wiring_file(pcb, [], vias)
    return pcb, bound, circ, len(vias)


# --- compiler realizes inner_layer -----------------------------------------


def test_compiler_realizes_sw_inner_layer():
    _register()
    comp = compile_recipes(parse_spec(_spec(), strict=True), ["tps61235"])
    # SW poured as an F.Cu + In2 island pair (no longer a deferral warning)...
    sw_layers = {ly for p in comp.pour_specs if p["net"] == "SW" and p["shape"] == "island"
                 for ly in p["layers"]}
    assert sw_layers == {"F.Cu", "In2.Cu"}
    assert not any("inner_layer" in w for w in comp.warnings)
    # ...plus a via-array spec to stitch the two layers.
    sw_via = next(v for v in comp.wide_via_specs if v["net"] == "SW")
    assert sw_via["min_vias"] == 2 and sw_via["inner"] == "In2.Cu"


# --- the SW inner-layer lever lands on the real part -----------------------


def test_sw_via_array_connects_inner_layer(tmp_path):
    cli = KiCadCli()
    pcb, bound, circ, n = _build_with_sw_vias(tmp_path, cli)
    assert n == 2                                   # both SW vias land DRC-clean
    # the IC SW pin reaches the inductor through the F.Cu + In2 islands + vias
    r = analyze_pdn(pcb, {"net": "SW", "source": {"ref": "U1", "pad": "2"},
                          "sinks": [{"ref": "L1", "pad": "2", "current_a": 1.0}]})
    path = r["paths"][0]
    assert path["reachable"]
    assert set(r["mesh"]["layers"]) == {"F.Cu", "In2.Cu"}   # parallel inner path


def test_sw_inner_layer_beats_unconstrained(tmp_path):
    cli = KiCadCli()
    pcb, bound, circ, _ = _build_with_sw_vias(tmp_path, cli)
    g = grade_pour_compliance(pcb, bound, circ)
    sw = next(i for i in g.islands if i.net == "SW")
    assert sw.reachable and sw.over_reference_plane
    assert sw.spreading_ratio > 1.0                 # lower R than a single SW trace
    assert g.beats_unconstrained                    # both SW + VOUT islands win


def test_recipe_board_drc_clean_with_sw_vias(tmp_path):
    cli = KiCadCli()
    pcb, _b, _c, _n = _build_with_sw_vias(tmp_path, cli)
    report = cli.drc(pcb, report_path=tmp_path / "drc.json", schematic_parity=False)
    errors = [v for v in report.report["violations"] if v.get("severity") == "error"]
    assert errors == [], errors


# --- the real part binds the recipe unchanged ------------------------------


def test_real_part_binds_recipe_unchanged():
    """The genuine TPS61235PRWLR (real symbol + RWL0009A) binds the tps61235
    recipe with zero code changes — pin-function keyed — and the recipe pin_map
    matches the datasheet pinout."""
    _register()
    bound = bind_recipe(parse_spec(_spec(), strict=True), library_recipe("tps61235"))[0]
    assert bound.ic_ref == "U1" and bound.ic_value == "TPS61235PRWLR"
    assert not bound.unresolved
    assert bound.hot_loop_nets == ["VOUT", "GND"]
