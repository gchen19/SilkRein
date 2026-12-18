"""#199: a posed motif cluster may not land on an earlier motif cluster.

In the order-4 Sallen-Key corpus fixture the solver put U2 40.6 mm right of U1,
spacing each gate by its own body. ``opamp_sallen_key`` then posed each stage
round its gate and reached ~45 mm left of +IN, so stage 2's R3/C3/R4/C4 landed
in stage 1's lower band: R3 on U1's V- pin, the VEE glyph across R3. Layer 2
now moves a colliding cluster's anchor along x until it clears, and re-poses.

The gates are seeded where the solver put them on ``fix/191`` (dd9ef49), so
this runs the template pass alone, in well under a second.
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring import filter_fixtures as ff
from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog
from kicad_mcp.authoring.symbol_lib import SymbolNotFound

STAGE1 = ("U1", "R1", "R2", "C1", "C2")
STAGE2 = ("U2", "R3", "R4", "C3", "C4")
#: Where the placement solve left the two gates (the frame record at dd9ef49).
SOLVED_GATES = {"U1": (124.46, 114.3), "U2": (165.1, 125.73)}


def _lib_present() -> bool:
    try:
        SymbolCatalog().ensure("Amplifier_Operational:OPA197xD")
    except SymbolNotFound:
        return False
    return True


pytestmark = pytest.mark.skipif(
    not _lib_present(), reason="KiCad Amplifier_Operational library not installed")


def _apply(gates: dict):
    from dataclasses import replace

    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch.geometry import pin_world_position
    from kicad_mcp.authoring.sch_gd._util import _assign_extra_units, _catalog_for
    from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
    from kicad_mcp.authoring.sch_gd.layer2_templates import TemplateContext, apply_templates

    spec = ff.load_fixture("sk_lp_10k")["circuit_spec"]
    circuit = parse_spec(spec, strict=False)
    catalog = _catalog_for(circuit, {})
    parts = {p.ref: p for p in circuit.parts}
    _assign_extra_units(parts, circuit, catalog)
    for ref, xy in gates.items():
        parts[ref] = replace(parts[ref], at_mm=xy, rotation_deg=0.0)

    def pin_world(ref, pad):
        try:
            return pin_world_position(parts[ref], pad, catalog)
        except Exception:
            return None

    diag = Diagnostics()
    ctx = TemplateContext(circuit=circuit, catalog=catalog, part_at=parts, pin_world=pin_world,
                          symbol_of=lambda r: parts[r].symbol if r in parts else None)
    app = apply_templates(ctx, diag=diag)
    return app, parts, catalog, diag


def _body_boxes(app, parts, catalog, refs):
    from dataclasses import replace

    from kicad_mcp.authoring.sch.geometry import body_world_bbox
    from kicad_mcp.authoring.sch_gd._util import _lib_id
    out = {}
    for ref in refs:
        xy, rot = app.position_overrides[ref]
        part = replace(parts[ref], at_mm=xy, rotation_deg=rot)
        out[ref] = body_world_bbox(part, _lib_id(part), catalog)
    return out


def test_stage_two_is_posed_right_of_stage_one():
    app, parts, catalog, diag = _apply(SOLVED_GATES)
    posed = {e["anchor_ref"]: e for e in app.engaged if e["template"] == "opamp_sallen_key"}
    assert sorted(posed) == ["U1", "U2"], "both stages must be posed by opamp_sallen_key"
    s1 = _body_boxes(app, parts, catalog, STAGE1)
    s2 = _body_boxes(app, parts, catalog, STAGE2)
    right_of_s1 = max(b[2] for b in s1.values())
    left_of_s2 = min(b[0] for b in s2.values())
    assert left_of_s2 > right_of_s1, (
        f"stage 2 reaches x={left_of_s2:.2f}, inside stage 1 (right edge {right_of_s1:.2f}): "
        f"{ {r: tuple(round(v, 2) for v in b) for r, b in s2.items()} }")
    (rec,) = [r for r in diag.records if r.rule == "motif_cluster_clear"]
    assert rec.subject == "opamp_sallen_key:U2" and rec.decision == "shifted"
    assert rec.features["dx_mm"] > 0          # signal flows left to right
    # the anchor moved, and the gate's override is the moved pose
    assert app.position_overrides["U2"][0][0] == pytest.approx(
        SOLVED_GATES["U2"][0] + rec.features["dx_mm"])


def test_clear_clusters_move_nothing():
    """Gates already far apart: no shift, no record, poses round the solver's anchors."""
    gates = {"U1": (124.46, 114.3), "U2": (254.0, 125.73)}
    app, _parts, _catalog, diag = _apply(gates)
    assert not [r for r in diag.records if r.rule == "motif_cluster_clear"]
    for ref, xy in gates.items():
        assert app.position_overrides[ref][0] == pytest.approx(xy)
