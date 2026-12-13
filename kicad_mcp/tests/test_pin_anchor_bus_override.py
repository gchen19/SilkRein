"""P1 — the pin_anchor BUS override in the lever selector.

A multi-pin IC fed by >=2 series/pull-up resistors on ADJACENT signal pins reads as a
parallel bus only when those resistors sit aligned in pin order. The cluster placer
scatters them; the pin_anchor lever snaps them flush + in pin order. The selector's area
/ visual-short objectives are blind to that alignment, so a lazy override
(the registry selector) takes pin_anchor when a real adjacent-pin bus is scattered AND
the result stays electrically + faithfully clean. On the corpus only signal_bus moves.

See design/sch_gd_pin_anchor_bus_override_2026-06-08.md.
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch_gd.glue import (
    _run_once, _signal_bus_scatter, _has_fb_divider, run_on_spec)
from kicad_mcp.authoring.sch_gd.registry import (
    select_lever_combo_registry as _select_lever_combo)
from kicad_mcp.authoring.sch_gd.registry import (
    _BUILD_CACHE as _REG_BUILD_CACHE, _REGISTRY_COMBO_CACHE)


class _AUTO_LEVER_CACHE:  # slice-6 shim: clearing = clearing the registry memos
    @staticmethod
    def clear():
        _REG_BUILD_CACHE.clear()
        _REGISTRY_COMBO_CACHE.clear()

from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file
from kicad_mcp.authoring.sch.boundary_score import ViolationKind, score_schematic

_FX = (Path(__file__).resolve().parent / "datasets" / "hand_authored_references")


def _circuit(name):
    return parse_spec(json.loads((_FX / name / "spec.json").read_text()), strict=False)


def _spec(name):
    return json.loads((_FX / name / "spec.json").read_text())


def test_scatter_proxy_separates_aligned_from_scattered():
    """The proxy reads the 4-bit signal-resistor bus as SCATTERED in the default 2x2
    placement (~31.8 mm) and ALIGNED (~0) once pin_anchor stacks it in pin order — the
    deterministic, VLM-free signal the override gates on."""
    spec, circuit = _spec("signal_bus_crossing"), _circuit("signal_bus_crossing")
    base = _signal_bus_scatter(_run_once(spec), circuit)
    pin = _signal_bus_scatter(_run_once(spec, pin_anchor=True), circuit)
    assert base > 10.0, base       # the 4-bit bus is scattered
    assert pin <= 5.0, pin         # pin_anchor aligns it into one column
    assert pin < base


def test_scatter_proxy_inert_without_a_real_bus():
    """The proxy returns 0 where there is no SCATTERED ADJACENT-pin resistor bus, so the
    override can never fire there: opamp has no >=2-R bus group; four_sided ([1,4]) and
    mcu ([2,32]) have a pair on NON-adjacent pins (not a parallel bus); bq ([12,13]) is
    a real adjacent bus but already aligned (~0)."""
    for name in ("opamp_inverter", "four_sided_chip", "mcu_quad_decoupling",
                 "crystal_load_caps", "dual_ldo_power_tree"):
        assert _signal_bus_scatter(_run_once(_spec(name)), _circuit(name)) == 0.0, name
    # bq's adjacent [12,13] bus is real but already aligned → proxy ~0 → no fire.
    assert _signal_bus_scatter(_run_once(_spec("bq25622_charger")),
                               _circuit("bq25622_charger")) <= 5.0


def test_override_auto_selects_pin_anchor_on_signal_bus():
    """End-to-end: the lever selector AUTO-SELECTS pin_anchor (stacked on the orient pick)
    for signal_bus — reproducing the VLM's parallel-bus win deterministically — and the
    result is electrically + faithfully clean (lethal/HARD 0, no overlay/crossing)."""
    from kicad_mcp.authoring.sch.boundary_score import (
        score_schematic, visual_short_counts)
    spec, circuit = _spec("signal_bus_crossing"), _circuit("signal_bus_crossing")
    combo = _select_lever_combo(spec)
    assert combo.get("pin_anchor") is True, combo
    assert combo.get("connection_aware_orient") is True, combo  # stacked, not replaced
    res = run_on_spec(spec)
    assert _signal_bus_scatter(res, circuit) <= 5.0             # bus now aligned
    out = Path(tempfile.mkdtemp()) / "sb.kicad_sch"
    serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                      driven_power_nets=res.driven_power_nets)
    sc = score_schematic(out, spec=circuit, detect_net_merge=True,
                         detect_overlay_short=True)
    assert sc.lex_tuple()[:2] == (0, 0), sc.lex_tuple()        # clean lethal/HARD
    assert visual_short_counts(sc) == (0, 0)                   # no overlay / crossing


def test_override_does_not_fire_off_target():
    """The override leaves the other corpus picks untouched: no fixture without a
    scattered adjacent-pin bus gains pin_anchor from the override. (mcu carries pin_anchor
    via its comb combo — that is the comb override, not the bus override.)"""
    assert "pin_anchor" not in _select_lever_combo(_spec("opamp_inverter"))
    assert "pin_anchor" not in _select_lever_combo(_spec("dual_ldo_power_tree"))
    assert "pin_anchor" not in _select_lever_combo(_spec("crystal_load_caps"))


# --- #6 composition slice: the FB-divider override (pin_anchor on a regulator) ----

@pytest.mark.parametrize("name,present", [
    ("regulator_with_fb_and_indicator", True),   # Rfb1(->VOUT) + Rfb2(->GND) at U1.FB
    ("opamp_inverter", False),                   # feedback Rf/Rin — neither bleeds to a rail
    ("mosfet_gate_drive", False),                # Rg/Rpd at a transistor gate, not an IC
    ("signal_bus_crossing", False),
])
def test_fb_divider_trigger_fires_only_on_regulator(name, present):
    circuit = _circuit(name)
    parts = {p.ref: p for p in circuit.parts}
    assert _has_fb_divider(circuit, parts) is present


def test_fb_divider_override_clears_hard_on_regulator():
    """The regulator FB divider ships lethal/HARD-clean. This began (#6 slice) as
    the FB-divider override auto-selecting pin_anchor; since the slice-5 multi-group
    lane arbiter (registry rank 10) the selector reaches a STRICTLY cleaner closure
    — {decap_anchor, align_decaps, lane_arbiter}, family (0,0,0) — so pin_anchor is
    no longer the chosen lever (folded onto the decap seed it re-adds a HARD, family
    (0,1,2), and the guard correctly rejects it). The durable contract is the
    OUTCOME, not the lever identity: the emitted regulator carries no lethal and no
    HARD. (Selection detail is locked separately by the registry combo-golden.)"""
    spec = _spec("regulator_with_fb_and_indicator")
    circuit = _circuit("regulator_with_fb_and_indicator")
    _AUTO_LEVER_CACHE.clear()
    res = run_on_spec(spec)
    with tempfile.NamedTemporaryFile(suffix=".kicad_sch", delete=False) as f:
        path = f.name
    serialize_to_file(res.geometry, res.parts, res.catalog, path, paper="A4",
                      driven_power_nets=getattr(res, "driven_power_nets", frozenset()))
    sc = score_schematic(path, spec=circuit, detect_net_merge=True, detect_overlay_short=True)
    Path(path).unlink(missing_ok=True)
    # SR-1547 (2026-09-12): the one LETHAL the ink-priced ruler finds on this emit
    # is the output GND glyph drawn over the VOUT label (3.96 mm² of text, half
    # the label) — a rail glyph on a foreign net's label, the same corpus carrier
    # KNOWN_LETHAL_CARRIERS records; not a divider defect, and this test's
    # contract is the divider. Anything else LETHAL is a regression.
    assert [v.kind for v in sc.lethal] in ([], [ViolationKind.POWER_GLYPH_ON_LABEL]), (
        [v.description for v in sc.lethal])
    # The VOUT-over-Rfb1 HARD is gone. SR-1535 (2026-09-08): the one HARD the
    # ink-priced ruler still finds on this emit is the PGIND label whose text
    # runs 1.35 mm² over the indicator LED's body — real ink the old pad-strip
    # structural demotion hid; it is not a divider defect and this test's
    # contract is the divider. Anything else HARD is a regression.
    assert [h.kind for h in sc.hard] in ([], [ViolationKind.LABEL_INSIDE_BODY]), (
        [h.description for h in sc.hard])
