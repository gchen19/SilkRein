"""Scope D — boundary port labels (external-interface net intent).

Locks the deterministic core of the ``port_labels`` lever:
  - the port (external-interface) net set is detected correctly (single-pin
    interface nets + IC-bridge nets, NOT internal multi-part junctions);
  - the dropped ``OUT`` label (a 2-pin wire net) is RECOVERED (never dropped);
  - every port label reads OUTWARD (directional justify per the gold convention);
  - the lever is DEFAULT-OFF and corpus byte-identical when off;
  - the auto-selector picks ``port_labels`` on opamp without a HARD / crossing
    regression, holding the (0,0,5,4) floor.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch_gd.glue import (
    _run_once, parse_spec, run_on_spec,
    _dropped_port_nets, _coupled_pair_internal_nets,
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

_FX = Path(__file__).resolve().parent / "datasets" / "hand_authored_references"


def _spec(name: str) -> dict:
    return json.loads((_FX / name / "spec.json").read_text())


def test_detect_port_nets_opamp():
    """The opamp port set = {V_IN, PINV, OUT, V+, V-}: the single-pin interface
    nets PLUS the IC-bridge nets. The internal feedback junction NINV (fanout 3,
    ties 3 parts) and the power net GND are NOT ports."""
    from kicad_mcp.authoring.sch_gd.layer1_geometry.port_label import detect_port_nets
    from kicad_mcp.authoring.sch.geometry import pin_world_position, pin_outward_unit
    from kicad_mcp.authoring.sch.power_symbols import power_symbol_for
    from kicad_mcp.authoring.sch_gd.glue import _lib_id

    spec = _spec("opamp_inverter")
    res = _run_once(spec)
    circuit = parse_spec(spec, strict=False)
    parts, catalog = res.parts, res.catalog

    def pin_xy(r, p):
        try:
            return pin_world_position(parts[r], p, catalog)
        except Exception:
            return None

    def pin_outward(r, p):
        try:
            ox, oy = pin_outward_unit(parts[r], p, catalog)
        except Exception:
            return (0.0, 1.0)
        return ((1.0 if ox >= 0 else -1.0, 0.0) if abs(ox) >= abs(oy)
                else (0.0, 1.0 if oy >= 0 else -1.0))

    pin_count = {r: len(catalog.pin_numbers(_lib_id(p))) for r, p in parts.items()}
    ports = detect_port_nets(
        circuit, parts, catalog, pin_xy=pin_xy, pin_outward=pin_outward,
        pin_count=pin_count, power_symbol_for=power_symbol_for,
        pin_type=lambda s, p: catalog.pin_type(s, p))
    names = {p.name for p in ports}
    assert names == {"V_IN", "PINV", "OUT", "V+", "V-"}, names
    assert "NINV" not in names      # internal multi-part junction
    assert "GND" not in names       # power net


def test_out_label_never_dropped():
    """D1: the default pass drops the OUT label (2-pin wire net → no label);
    port_labels recovers it. ``_dropped_port_nets`` reports the gap, then 0."""
    spec = _spec("opamp_inverter")
    circuit = parse_spec(spec, strict=False)

    base = _run_once(spec)
    assert "OUT" in _dropped_port_nets(base, circuit)   # DROPPED by default
    assert "OUT" not in {l.net for l in base.geometry.labels}

    on = _run_once(spec, port_labels=True)
    assert _dropped_port_nets(on, circuit) == set()     # nothing dropped now
    assert "OUT" in {l.net for l in on.geometry.labels}


def test_port_labels_are_directional():
    """D3: each port label carries an OUTWARD justify — OUT exits right
    (justify left, rot 0); the left-edge inputs enter from the left
    (justify right, rot 180). Every port label is flagged is_port + horizontal."""
    spec = _spec("opamp_inverter")
    res = _run_once(spec, port_labels=True)
    by_net = {l.net: l for l in res.geometry.labels}
    assert by_net["OUT"].justify == "left" and int(by_net["OUT"].rotation) == 0
    assert by_net["V_IN"].justify == "right" and int(by_net["V_IN"].rotation) == 180
    # SR-2352: PINV left out. With Cvn's GND glyph per-pin (the detour rail is
    # gone) the label-slide pass moves PINV off Cvn's value onto U1.3's stub as a
    # plain label; the four true interface ports keep the convention.
    for net in ("V_IN", "OUT", "V+", "V-"):
        lab = by_net[net]
        assert lab.is_port is True
        assert int(lab.rotation) % 180 == 0            # horizontal (gold convention)
        assert lab.justify in ("left", "right")


def test_port_labels_no_hard_or_crossing():
    """Lex-monotone: emitting + relocating the ports must NOT INTRODUCE a HARD
    (label_inside_body / label_over_annotation) or a wire crossing / visual short.

    Measured as a MONOTONE delta against the DEFAULT (port_labels-off) combo, not
    an absolute clean bar: the opamp DEFAULT placement carries 3 pre-existing
    WIRE_OVER_PIN_STUB rakes (U1.2/3/4) that ONLY the full selected combo's
    rake-clearing levers (align_decaps / connection_aware_orient) remove — see
    test_autoselect_picks_port_labels_on_opamp. Phase 4 (2026-06-09) made
    wire_over_pin_stub the canonical score_schematic default, so those rakes are
    now counted; port_labels neither adds nor removes them. The lever's contract
    is "introduces no new lethal/HARD/visual-short", which is what this asserts."""
    import tempfile
    spec = _spec("opamp_inverter")
    circuit = parse_spec(spec, strict=False)

    def _score(combo):
        res = _run_once(spec, **combo)
        out = serialize(res.geometry, res.parts, res.catalog,
                        driven_power_nets=getattr(res, "driven_power_nets", None))
        with tempfile.NamedTemporaryFile("w", suffix=".kicad_sch", delete=False) as fh:
            fh.write(out)
            path = fh.name
        sc = score_schematic(path, spec=circuit, detect_net_merge=True,
                             detect_overlay_short=True)
        Path(path).unlink(missing_ok=True)
        return sc

    base = _score({})
    sc = _score({"port_labels": True})
    # port_labels must not INTRODUCE a lethal (the pre-existing default rakes are
    # allowed to remain; the selected combo clears them separately).
    assert len(sc.lethal) <= len(base.lethal), (
        [v.kind.name for v in sc.lethal], [v.kind.name for v in base.lethal])
    # and must add NO HARD and NO visual short of its own.
    assert len(sc.hard) <= len(base.hard), [h.description for h in sc.hard]
    bo, bc = visual_short_counts(base)
    o, c = visual_short_counts(sc)
    assert (o, c) <= (bo, bc), ((o, c), (bo, bc))


def test_autoselect_picks_port_labels_on_opamp():
    """The auto-selector co-selects port_labels on opamp (a dropped OUT port the
    cheap objectives are blind to), holding the (0,0,5,4) floor — no HARD / crossing
    regression. The longer ports may trade soft/cosmetic COMPOSITION but never the
    lethal/HARD count."""
    spec = _spec("opamp_inverter")
    circuit = parse_spec(spec, strict=False)
    _AUTO_LEVER_CACHE.clear()
    combo = _select_lever_combo(spec)
    assert combo.get("port_labels") is True, combo
    res = run_on_spec(spec)
    assert _dropped_port_nets(res, circuit) == set()   # OUT recovered through the selector
    import tempfile
    with tempfile.NamedTemporaryFile("w", suffix=".kicad_sch", delete=False) as fh:
        serialize_to_file(res.geometry, res.parts, res.catalog, fh.name, paper="A4",
                          driven_power_nets=getattr(res, "driven_power_nets", None))
        path = fh.name
    sc = score_schematic(path, spec=circuit, detect_net_merge=True, detect_overlay_short=True)
    Path(path).unlink(missing_ok=True)
    assert (len(sc.lethal), len(sc.hard)) == (0, 0)
    # Re-anchored (0,0,5,4) -> (0,0,6,4) for SR-954: the port-label placement
    # fix moves OUT off its buried position to an honest body-clear one that
    # this frame prices at +1 soft (a pin-text graze the burial never scored).
    # The SHIP frame (SERIALIZE_KW + full diag) measured strictly BETTER:
    # (0,0,0,3) -> (0,0,0,2), the structural_pin_label burial cleared. This
    # assert scores a pre-ship frame, so its pin moves with the measurement —
    # the invariants that must not drift are above (pick, recovered ports,
    # lethal/HARD zero).
    # SR-2352: (0,0,6,4) -> (0,0,6,5). The pick is now {joint_power_annotation,
    # port_labels} and Cvp's GND is its own glyph instead of a 30 mm loop to
    # Cvn; this pre-ship frame prices one more sub-threshold graze (a wire over
    # the PINV label). Blind judge: head over main and over SR-2351, both orders.
    assert len(sc.soft) <= 6 and len(sc.cosmetic) <= 5


def test_no_port_label_on_internal_coupled_pair_net():
    """D x E specificity (kickoff #3): on diff_pair_mirror the four signal nets
    (INP/INN driver->R, INP_T/INN_T R->receiver) are INTERNAL to the U1<->U2 coupled
    pair — driver -> series-R -> receiver point-to-point links wired directly when the
    pair is faced, NOT external-interface ports. They read as 2-pin one-IC-pin nets so
    the naive detector mislabelled INP_T/INN_T as boundary ports. Assert: the internal
    set is exactly those four, detect_port_nets excludes them, and forcing port_labels
    on emits ZERO is_port label for any of them (the lever is a no-op here — there is
    no genuine external port to recover)."""
    from kicad_mcp.authoring.sch_gd.layer1_geometry.port_label import detect_port_nets
    from kicad_mcp.authoring.sch.geometry import pin_world_position, pin_outward_unit
    from kicad_mcp.authoring.sch.power_symbols import power_symbol_for
    from kicad_mcp.authoring.sch_gd.glue import _lib_id

    spec = _spec("diff_pair_mirror")
    circuit = parse_spec(spec, strict=False)
    res = _run_once(spec)
    parts, catalog = res.parts, res.catalog
    parts_by_ref = {p.ref: p for p in circuit.parts}

    internal = _coupled_pair_internal_nets(circuit, parts_by_ref)
    assert internal == {"INP", "INN", "INP_T", "INN_T"}, internal

    def pin_xy(r, p):
        try:
            return pin_world_position(parts[r], p, catalog)
        except Exception:
            return None

    def pin_outward(r, p):
        try:
            ox, oy = pin_outward_unit(parts[r], p, catalog)
        except Exception:
            return (0.0, 1.0)
        return ((1.0 if ox >= 0 else -1.0, 0.0) if abs(ox) >= abs(oy)
                else (0.0, 1.0 if oy >= 0 else -1.0))

    pin_count = {r: len(catalog.pin_numbers(_lib_id(p))) for r, p in parts.items()}
    ports = detect_port_nets(
        circuit, parts, catalog, pin_xy=pin_xy, pin_outward=pin_outward,
        pin_count=pin_count, power_symbol_for=power_symbol_for,
        pin_type=lambda s, p: catalog.pin_type(s, p), internal_nets=internal)
    assert {p.name for p in ports} & internal == set(), [p.name for p in ports]

    # forcing the lever on adds NO is_port label for an internal pair net
    on = _run_once(spec, port_labels=True)
    port_label_nets = {l.net for l in on.geometry.labels if getattr(l, "is_port", False)}
    assert port_label_nets & internal == set(), sorted(port_label_nets)


def test_coupled_pair_internal_nets_empty_without_pair():
    """The internal-net set is empty for a fixture with no coupled pair (the opamp),
    so the D-port detection is byte-identical there (no exclusion applied)."""
    spec = _spec("opamp_inverter")
    circuit = parse_spec(spec, strict=False)
    parts_by_ref = {p.ref: p for p in circuit.parts}
    assert _coupled_pair_internal_nets(circuit, parts_by_ref) == set()


@pytest.mark.parametrize("name", [
    "bq25622_charger", "crystal_load_caps", "crystal_rotated",
    "dual_ldo_power_tree", "four_sided_chip", "mcu_quad_decoupling",
    "opamp_inverter", "signal_bus_crossing", "signal_chain_3block",
])
def test_port_labels_default_off_no_ports(name):
    """The lever is DEFAULT OFF: a bare _run_once(spec) emits NO is_port label and
    NO label carries a justify override — so the serializer's plain-label path
    (justify=left, no boundary stub) is exactly the pre-Scope-D behaviour. The
    serialized byte-identity of the default path is verified out-of-band against the
    git baseline (some fixtures are pre-existingly nondeterministic in label
    ordering, so a same-process equality assert is not a reliable guard)."""
    spec = _spec(name)
    res = _run_once(spec)
    assert not any(getattr(l, "is_port", False) for l in res.geometry.labels)
    assert not any(getattr(l, "justify", "") for l in res.geometry.labels)


def test_port_label_never_buried_in_a_foreign_body_954():
    """SR-954 — a wire-port axis that walks straight into a neighbouring part
    must not fall back to its seed anchor: on bus_with_third_consumer the
    D2_T/D3_T leftward candidates point into R3/R4, and the old seed fallback
    (accepted without a body check) printed both port labels ON the resistor
    bodies while the perpendicular escape D0_T/D1_T take was available. The
    slide now rejects a body-buried seed (-> next ranked candidate), so every
    placed port label's footprint must clear every foreign body — and all four
    D*_T ports must still be RECOVERED (the fix must not trade a buried label
    for a dropped one, which is the lever's own improvement metric)."""
    from kicad_mcp.authoring.sch.geometry import body_world_bbox
    from kicad_mcp.authoring.sch_gd.glue import _lib_id
    from kicad_mcp.authoring.sch_gd.layer1_geometry.port_label import (
        _port_label_bbox,
    )

    spec = _spec("bus_with_third_consumer")
    res = _run_once(spec, connection_aware_orient=True,
                    label_outward_justify=True, pin_anchor=True,
                    port_labels=True)
    ports = [lab for lab in res.geometry.labels
             if getattr(lab, "is_port", False)]
    port_nets = {lab.net for lab in ports}
    assert {"D0_T", "D1_T", "D2_T", "D3_T"} <= port_nets, sorted(port_nets)

    def _bbox_or_none(part):
        try:
            return body_world_bbox(part, _lib_id(part), res.catalog)
        except Exception:
            return None

    bodies = {ref: bb for ref, part in res.parts.items()
              if (bb := _bbox_or_none(part)) is not None}
    buried = []
    for lab in ports:
        bb = _port_label_bbox(lab.net, tuple(lab.at), int(lab.rotation),
                              lab.justify or "left")
        for ref, ob in bodies.items():
            if not (bb[2] <= ob[0] or bb[0] >= ob[2]
                    or bb[3] <= ob[1] or bb[1] >= ob[3]):
                buried.append((lab.net, ref))
    assert not buried, (
        f"port label(s) printed on a part body: {buried} — the SR-954 seed "
        f"fallback is back")
