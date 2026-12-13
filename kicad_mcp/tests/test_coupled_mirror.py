"""Scope E — coupled-system mirror (face two ICs that are one coupled pair).

Validates the deterministic E1 trigger (_coupled_pair_for_mirror), the E2 mirror +
adjacent-place lever (_apply_coupled_mirror / coupled_mirror), and the E3 internal-bus
label suppression that falls out of it — on signal_bus_crossing, the only corpus fixture
with a genuine point-to-point coupled pair. See
design/sch_gd_scope_E_coupled_system_mirroring_2026-06-08.md.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch_gd.glue import (
    _apply_coupled_mirror,
    _catalog_for,
    _coupled_pair_for_mirror,
    _coupled_pair_internal_nets,
    _run_once,
    parse_spec,
    run_on_spec,
)
from kicad_mcp.authoring.sch_gd.registry import (
    select_lever_combo_registry as _select_lever_combo)
from kicad_mcp.authoring.sch_gd.registry import (
    _BUILD_CACHE as _REG_BUILD_CACHE, _REGISTRY_COMBO_CACHE)


class _AUTO_LEVER_CACHE:  # slice-6 shim: clearing = clearing the registry memos
    @staticmethod
    def clear():
        _REG_BUILD_CACHE.clear()
        _REGISTRY_COMBO_CACHE.clear()
from kicad_mcp.authoring.sch_gd.serialize import serialize, serialize_to_file
from kicad_mcp.authoring.sch.boundary_score import score_schematic, visual_short_counts
from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_hygiene import detect_wire_hygiene

_FX = Path(__file__).parent / "datasets" / "hand_authored_references"
_ALL = [
    "bq25622_charger", "crystal_load_caps", "crystal_rotated",
    "dual_ldo_power_tree", "four_sided_chip", "mcu_quad_decoupling",
    "opamp_inverter", "signal_bus_crossing", "signal_chain_3block",
]


def _spec(name):
    p = _FX / name / "spec.json"
    if not p.exists():
        pytest.skip(f"fixture {name} not present")
    return json.loads(p.read_text())


# --- E1: strict coupled-pair detection --------------------------------------

def test_e1_detects_signal_bus_pair():
    """The detector finds the MCU<->DAC point-to-point 4-bit bus and names the
    driving MCU as upstream, in pin order."""
    spec = _spec("signal_bus_crossing")
    circuit = parse_spec(spec, strict=False)
    parts = {p.ref: p for p in circuit.parts}
    pair = _coupled_pair_for_mirror(circuit, parts)
    assert pair is not None
    upstream, downstream, ordered = pair
    assert upstream == "U1" and downstream == "U2"          # U1 drives (net.driver)
    # four links, each U1.pin_i -> R_i -> U2.pin_i, sorted by upstream pin.
    assert [o[0] for o in ordered] == [1, 2, 3, 4]
    assert [o[1] for o in ordered] == ["R1", "R2", "R3", "R4"]
    assert [o[2] for o in ordered] == [1, 2, 3, 4]


@pytest.mark.parametrize("name", [n for n in _ALL if n != "signal_bus_crossing"])
def test_e1_does_not_fire_on_non_coupled(name):
    """STRICT: no other corpus fixture has a >=2-wide point-to-point coupled bus."""
    spec = _spec(name)
    circuit = parse_spec(spec, strict=False)
    parts = {p.ref: p for p in circuit.parts}
    assert _coupled_pair_for_mirror(circuit, parts) is None


# --- E2: mirror + face, lex-monotone (no rake / crossing / wire-on-body) -----

def test_e2_mirrors_upstream_and_faces(tmp_path):
    """The upstream IC is mirrored (bus pins face the downstream IC) and the bus
    becomes short + clean — no pin-rake, wire-on-body, or wire-through-body."""
    spec = _spec("signal_bus_crossing")
    res = _run_once(spec, connection_aware_orient=True, pin_anchor=True,
                    coupled_mirror=True)
    parts = res.parts
    assert getattr(parts["U1"], "mirror", None) == "y"      # upstream mirrored
    assert getattr(parts["U2"], "mirror", None) is None     # downstream not
    # U1's bus pins now point toward U2 (downstream is to the RIGHT of U1).
    assert parts["U1"].at_mm[0] < parts["U2"].at_mm[0]

    path = tmp_path / "c.kicad_sch"
    serialize_to_file(res.geometry, res.parts, res.catalog, path, paper="A4")
    h = detect_wire_hygiene(path)
    assert h.wire_through_body == 0
    assert h.wire_on_body == 0
    assert h.wire_over_pin_stub == 0
    assert h.wire_over_foreign_pin == 0
    assert h.wire_cross == 0                                 # the bus does NOT cross


def test_e_crossing_drops_to_gold_zero(tmp_path):
    """The deliberate inter-net bus CROSSING (gold has 0) vanishes under E — the
    cross-check that the mirror is correct (a stale half[] would RAISE it)."""
    spec = _spec("signal_bus_crossing")
    circuit = parse_spec(spec, strict=False)
    res = _run_once(spec, connection_aware_orient=True, pin_anchor=True,
                    coupled_mirror=True)
    path = tmp_path / "c.kicad_sch"
    serialize_to_file(res.geometry, res.parts, res.catalog, path, paper="A4")
    sc = score_schematic(path, spec=circuit, detect_net_merge=True,
                         detect_overlay_short=True)
    overlay, crossing = visual_short_counts(sc)
    assert crossing == 0                                     # gold = 0
    assert overlay == 0


# --- E3: the now-internal bus nets are WIRED, not labeled --------------------

def test_e3_drops_internal_bus_labels():
    """With direct facing wiring the D0-D3 / D0_T-D3_T nets are internal point-to-
    point → no exposed net labels (gold has none)."""
    spec = _spec("signal_bus_crossing")
    res = _run_once(spec, connection_aware_orient=True, pin_anchor=True,
                    coupled_mirror=True)
    assert len(res.geometry.labels) == 0


# --- selector: auto-selects ONLY for the coupled pair -------------------------

def test_selector_auto_selects_coupled_mirror_for_signal_bus():
    spec = _spec("signal_bus_crossing")
    combo = _select_lever_combo(spec)
    assert combo.get("coupled_mirror") is True


# --- E generalization (#5): the 2-net diff pair mirrors cleanly too ----------

def test_e_generalizes_to_diff_pair_mirror():
    """Kickoff #5: a 2-net differential pair (U1 → R → U2 on adjacent MID-pins 3/4)
    now mirrors and auto-selects. The straight bus (each series-R on its own net's
    pin-y) plus the driver decap relocated to the power band's BUS-FREE side (above
    the band here, oriented so its glyph clears the subsystem title) drive the
    inter-net crossing AND the exposed-internal-label count to 0 — so the override
    accepts it over the non-mirror fallback (which shipped 3 pin-stub rakes =
    lethal 3)."""
    spec = _spec("diff_pair_mirror")
    circuit = parse_spec(spec, strict=False)
    internal = _coupled_pair_internal_nets(
        circuit, {p.ref: p for p in circuit.parts})
    assert internal == {"INP", "INN", "INP_T", "INN_T"}

    _AUTO_LEVER_CACHE.clear()
    combo = _select_lever_combo(spec)
    assert combo.get("coupled_mirror") is True, combo

    res = run_on_spec(spec)
    import tempfile
    with tempfile.NamedTemporaryFile(suffix=".kicad_sch", delete=False) as f:
        path = f.name
    serialize_to_file(res.geometry, res.parts, res.catalog, path, paper="A4",
                      driven_power_nets=getattr(res, "driven_power_nets", frozenset()))
    sc = score_schematic(path, spec=circuit, detect_net_merge=True,
                         detect_overlay_short=True)
    Path(path).unlink(missing_ok=True)
    overlay, crossing = visual_short_counts(sc)
    assert crossing == 0                                     # the #5 gate
    assert overlay == 0
    assert sc.lethal == [], [v.kind for v in sc.lethal]      # rakes gone
    assert len(sc.hard) == 0, [h.description for h in sc.hard]
    # the internal bus is WIRED directly — no exposed labels (gold has none)
    exposed = {l.net for l in res.geometry.labels} & internal
    assert exposed == set(), sorted(exposed)


def test_diff_pair_straight_bus_keeps_signal_bus_spread():
    """The straight-bus R placement is restricted to the 2-net pair (it straddles the
    close pins). The wider 4-net signal_bus keeps the monotonic SPREAD column, so it
    stays byte-identical (its serialized output is unchanged by #5)."""
    sb = _spec("signal_bus_crossing")

    def ser(spec):
        r = _run_once(spec, connection_aware_orient=True, pin_anchor=True,
                      coupled_mirror=True)
        return serialize(r.geometry, r.parts, r.catalog,
                         center_on_page=True, relocate_crossing_stubs=True)

    # crossing-free + 4 series-R still spread (a 2-net straight bus would pack them
    # 2.54 mm apart; signal_bus's R column stays > that)
    r = _run_once(sb, connection_aware_orient=True, pin_anchor=True, coupled_mirror=True)
    r_ys = sorted(r.parts[ref].at_mm[1] for ref in ("R1", "R2", "R3", "R4"))
    gaps = [round(b - a, 2) for a, b in zip(r_ys, r_ys[1:])]
    assert all(g >= 5.0 for g in gaps), gaps          # spread, not the 2.54 straight pack


@pytest.mark.parametrize("name", [
    "crystal_rotated", "dual_ldo_power_tree", "bq25622_charger",
    "four_sided_chip", "mcu_quad_decoupling",
])
def test_coupled_mirror_is_noop_off_corpus(name):
    """coupled_mirror is a no-op (byte-identical) on fixtures with no coupled pair
    — the strict trigger keeps it from touching any other layout. (Restricted to
    the deterministic fixtures; opamp / signal_chain carry a pre-existing router
    non-determinism unrelated to this lever.)"""
    spec = _spec(name)

    def ser(**lv):
        r = _run_once(spec, **lv)
        return serialize(r.geometry, r.parts, r.catalog,
                         center_on_page=True, relocate_crossing_stubs=True)

    assert ser() == ser(coupled_mirror=True)
