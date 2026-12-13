"""SR-386 mcu_reset — the role-anchored variants of the por_rc recognizer.

por_rc IS the mcu_reset motif (SR-386 chose extension over a second recognizer
that would fight it for variant V1). These tests pin the family contract:

  1. each variant fixture detects with the right ``variant`` label, the anchor
     is the MCU's reset-role pin (SR-385 ``pin_roles``), and multi-candidate
     anchoring picks the MCU over a supervisor whose output carries the same
     role;
  2. v0-v2 own only the reset node (never GND, never the rail) and wire every
     member — including the V2 button the legacy arm would have orphaned;
  3. v3 declines ALL overrides (measured: generic (0,0,1,3) beats a
     positions-only half-draw (0,0,3,4));
  4. the DON'T-FIRE contract: stripping the pin names kills the role-only
     variants outright — no heuristic fallback;
  5. the role-anchored arm is STRICT: an unaccounted part on the node declines
     the whole match rather than claiming the net around it;
  6. the legacy no-role arm still matches its fixture with legacy semantics
     (no ``role_anchor``), and rc_lowpass stays silent on every mcu_reset
     fixture (complementarity).
"""
from __future__ import annotations

import copy
import tempfile
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch_gd.verification import golden

V0, V1, V2, V3 = ("mcu_reset_cap_only", "mcu_reset_pullup",
                  "mcu_reset_button", "mcu_reset_supervisor")
ALL = (V0, V1, V2, V3)


def _ctx(spec: dict):
    """Post-placement TemplateContext over a spec, mirroring glue.py's ctx
    construction (same shape as test_sch_gd_por_rc._ctx)."""
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch.geometry import pin_world_position
    from kicad_mcp.authoring.sch_gd._util import _assign_extra_units, _catalog_for
    from kicad_mcp.authoring.sch_gd.layer2_templates.primitive import TemplateContext

    circuit = parse_spec(spec, strict=False)
    catalog = _catalog_for(circuit, spec.get("_lib_symbols", {}))
    parts = {p.ref: p for p in circuit.parts}
    try:
        _assign_extra_units(parts, circuit, catalog)
    except Exception:
        pass

    def pin_world(ref, pad):
        p = parts.get(ref)
        if p is None:
            return None
        try:
            return pin_world_position(p, pad, catalog)
        except Exception:
            return None

    return TemplateContext(
        circuit=circuit, catalog=catalog, part_at=parts, pin_world=pin_world,
        symbol_of=lambda r: parts[r].symbol if r in parts else None)


def _detect(spec):
    from kicad_mcp.authoring.sch_gd.layer2_templates.por_rc import PorRcPrimitive
    return PorRcPrimitive().detect(_ctx(spec))


@pytest.mark.parametrize("fx", ALL)
def test_fixture_present(fx):
    assert (golden.CORPUS / fx / "spec.json").exists()


# ---------------------------------------------------------------------------
# detection — variants + role anchor
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("fx,variant,members", [
    (V0, "v0_cap_only", {"C1"}),
    (V1, "v1_pullup_cap", {"R1", "C1"}),
    (V2, "v2_button", {"R1", "C1", "SW1"}),
    (V3, "v3_supervisor", {"R1", "C1"}),
])
def test_detect_variant(fx, variant, members):
    (m,) = _detect(golden.load_spec(fx))
    assert m.meta["variant"] == variant
    assert m.meta["role_anchor"] is True
    assert set(m.member_refs) == members
    # The anchor is the MCU's NRST pin, resolved by SR-385 pin-role.
    assert (m.anchor.ref, m.anchor.pin) == ("U1", "1")
    assert m.meta["por_net"] == "NRST"


def test_supervisor_output_carries_role_but_mcu_wins_anchor():
    """The MAX803-style ~{RESET} output resolves to role 'reset' too (overbar
    stripped by the shared normalizer); the anchor must still be the MCU,
    chosen by symbol size — and the supervisor is recorded in meta."""
    from kicad_mcp.authoring.sch.pin_roles import pin_roles

    spec = golden.load_spec(V3)
    ctx = _ctx(spec)
    assert pin_roles(ctx.catalog, "SUP3_SYM:RSTSUP", "2") == {"reset"}
    (m,) = _detect(spec)
    assert m.anchor.ref == "U1"
    assert m.meta["supervisor_ref"] == "U2"
    assert m.meta["supervisor_pad"] == "2"


def test_rail_recorded_only_when_pullup_present():
    (m0,) = _detect(golden.load_spec(V0))
    assert m0.meta["r_ref"] is None and m0.meta["rail_net"] is None
    (m1,) = _detect(golden.load_spec(V1))
    assert m1.meta["r_ref"] == "R1" and m1.meta["rail_net"] == "+3V3"


# ---------------------------------------------------------------------------
# emission — ownership + the v3 decline
# ---------------------------------------------------------------------------

def _emit(fx):
    from kicad_mcp.authoring.sch_gd.layer2_templates.por_rc import PorRcPrimitive
    prim = PorRcPrimitive()
    ctx = _ctx(golden.load_spec(fx))
    (m,) = prim.detect(ctx)
    return m, prim.emit(m, ctx), ctx


@pytest.mark.parametrize("fx,placed", [
    (V0, {"C1"}), (V1, {"R1", "C1"}), (V2, {"R1", "C1", "SW1"}),
])
def test_emit_claims_only_reset_node(fx, placed):
    """Claims only NRST — never GND, never the rail (decoupler.py rule; GND
    claims regress ERC power_pin_not_driven)."""
    _, local, _ = _emit(fx)
    assert local.handled_nets == frozenset({"NRST"})
    assert set(local.placed_parts) == placed
    assert local.wires and all(w.net == "NRST" for w in local.wires)


def test_emit_v2_wires_the_button():
    """The V2 button is a wired member: one emitted wire lands on SW1's
    reset-node pad AT ITS OVERRIDDEN POSITION. (The legacy arm ignored
    buttons entirely — under handled_nets that orphaned the pin, which is
    why V2 exists.)"""
    import dataclasses
    from kicad_mcp.authoring.sch.geometry import pin_world_position

    m, local, ctx = _emit(V2)
    (xy, rot) = local.placed_parts["SW1"]
    moved = dataclasses.replace(ctx.part_at["SW1"], at_mm=xy, rotation_deg=rot)
    sw_pad_world = pin_world_position(moved, m.meta["sw_por_pad"], ctx.catalog)
    endpoints = {w.a for w in local.wires} | {w.b for w in local.wires}
    assert any(abs(x - sw_pad_world[0]) < 0.51 and abs(y - sw_pad_world[1]) < 0.51
               for x, y in endpoints), (sw_pad_world, sorted(endpoints))


def test_emit_v3_declines_all_overrides():
    """Measured decision (SR-386): with a supervisor on the node the motif
    overrides nothing — generic placement+routing scored (0,0,1,3) vs
    (0,0,3,4) for the positions-only half-draw."""
    _, local, _ = _emit(V3)
    assert not local.placed_parts
    assert not local.wires
    assert not local.handled_nets


# ---------------------------------------------------------------------------
# DON'T-FIRE + strictness
# ---------------------------------------------------------------------------

def test_v0_without_pin_names_does_not_fire():
    """SR-385 scope item 3: no pin names => no role anchor => the cap-only
    variant has NOTHING to key on and must decline (a bare C-to-GND next to
    an IC is any decoupler in the world). Do not 'fix' with heuristics.

    The no-name spec is authored the way real ones are (the esp_prog
    pattern): a stock placeholder symbol with numeric pin names, no
    ``_lib_symbols``."""
    spec = copy.deepcopy(golden.load_spec(V0))
    spec["_lib_symbols"] = {}
    for part in spec["parts"]:
        if part["ref"] == "U1":
            part["symbol"] = "Connector_Generic:Conn_01x08"
    assert _detect(spec) == []


def test_role_arm_declines_on_unaccounted_member():
    """STRICT membership: a 2-pin part the arm can't classify (a discharge
    diode) on the reset node declines the WHOLE match — with role data
    present, guessing is worse than the generic fallback."""
    spec = copy.deepcopy(golden.load_spec(V1))
    spec["parts"].append({
        "ref": "D1", "value": "BAT54", "symbol": "Device:D_Schottky",
        "footprint": "Diode_SMD:D_SOD-323", "subsystem": "mcu_reset",
        "sheet": "main", "at_mm": [100.0, 100.0],
        "purpose": "reset discharge diode — unmodeled member"})
    for net in spec["nets"]:
        if net["name"] == "NRST":
            net["nodes"].append(["D1", "1"])
        if net["name"] == "+3V3":
            net["nodes"].append(["D1", "2"])
    assert _detect(spec) == []


def test_legacy_arm_unchanged_on_no_role_fixture():
    """The pre-SR-386 por_rc fixture (placeholder Conn symbols, no pin names)
    still matches on the LEGACY arm: same members, no role_anchor, no variant
    tagging — byte-safety of the fork, pinned."""
    (m,) = _detect(golden.load_spec("por_rc"))
    assert set(m.member_refs) == {"R1", "C1"}
    assert "role_anchor" not in m.meta
    assert "variant" not in m.meta
    assert m.meta["consumer_ref"] == "U1"


@pytest.mark.parametrize("fx", ALL)
def test_rc_lowpass_stays_silent(fx):
    """Complementarity holds for every variant: the reset node is rail-fed or
    role-anchored, never a signal-to-signal filter."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.rc_lowpass import RcLowpassPrimitive
    assert RcLowpassPrimitive().detect(_ctx(golden.load_spec(fx))) == []


# ---------------------------------------------------------------------------
# emitted-artifact quality
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("fx", ALL)
def test_fixture_is_clean(fx):
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.glue import run_on_spec
    from kicad_mcp.authoring.sch_gd.serialize import serialize
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose

    spec = golden.load_spec(fx)
    res = run_on_spec(spec)
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "c.kicad_sch"
        p.write_text(serialize(res.geometry, res.parts, res.catalog,
                               **golden.SERIALIZE_KW))
        lex = tuple(diagnose(p, parse_spec(spec, strict=False))["lex"])
    assert lex[:2] == (0, 0), f"{fx} carries lethal/HARD: {lex}"
