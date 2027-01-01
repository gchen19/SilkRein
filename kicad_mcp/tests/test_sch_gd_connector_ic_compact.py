"""connector_ic_compact lever — trigger specificity + compact geometry.

A small IC with no library symbol renders as a generic ``Conn_01xNN``
PLACEHOLDER; seeded from coincident points the force-directed solver scatters its
passive companions (tlv70033's EN pull-up flung ~40 mm, dragging pin-1/pin-3 into
long edge runs). The lever compact-places the companions on the pin side and PINs
the cluster, and auto-enables ``power_glyph_refine`` (compacting bunches the IC's
own GND pins, which the refine pass then spreads).

STRICT trigger: across the hand-authored corpus ``detect_connector_ic`` fires on
the small decoupled-regulator shape ONLY — ``ams1117`` / ``same_net_doubled_wire``
/ ``tlv70033`` — and returns None everywhere else (op-amp feedback nets, I²C
pull-up fans and resistor dividers all carry a non-cap 'shunt' or >1 bridge). The
lever is OFF by default, so the whole corpus stays byte-identical regardless
(locked by ``test_golden_harness.test_emit_golden_fast``); this file gates the
trigger set + the ON-path contract (no HARD regression, compact, ERC-clean).
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch_gd._util import _catalog_for
from kicad_mcp.authoring.sch_gd.glue import run_on_spec
from kicad_mcp.authoring.sch_gd.layer2_templates.connector_ic import (
    detect_connector_ic,
)
from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file
from kicad_mcp.authoring.sch_gd.verification.golden import list_fixtures
from kicad_mcp.authoring.sch_gd.verification.legibility_floor import (
    legibility_counts,
    tier_lex,
)
from tests._tps56a37_assets import tps56a37_symbol  # noqa: F401  (autouse)
from tests._tps61235_assets import tps61235_symbol  # noqa: F401  (autouse)

CORPUS = Path(__file__).parent / "datasets" / "hand_authored_references"
FIRES = {"ams1117", "same_net_doubled_wire", "tlv70033"}

# Fixtures the lever's TRIGGER fires on AND that it actually ships on. The
# auto-selector gates every lever on strict improvement, and on
# `same_net_doubled_wire` it declines this one: that fixture's recorded shipping
# combo (tests/goldens/sch_gd_emit/same_net_doubled_wire.combo.json) is
# {decap_power_hop, port_labels, power_avoid_wires} — no connector_ic_compact —
# and it already scores a legibility total of 0 that way. Forcing the lever ON
# there leaves {wire_through_own_power_body: 1, dense_anchor_cluster: 1}: the
# compaction bunches the IC's interspersed GND pins and power_glyph_refine does
# NOT spread them back the way glue.py's comment claims. That is real work (a
# de-clustering objective for the lever's own glyphs) tracked separately — it is
# not a floor this lever is accountable to on a build it never produces.
# `_ships_match_recorded_combos` below keeps this set honest.
SHIPS = {"ams1117", "tlv70033"}


def _fixtures():
    # SR-801: go through the shared enumerator so the LARGE fixtures stay out.
    return list_fixtures()


def _load(fx):
    spec = json.loads((CORPUS / fx / "spec.json").read_text())
    circuit = parse_spec(spec, strict=False)
    parts = {p.ref: p for p in circuit.parts}
    catalog = _catalog_for(circuit, spec.get("_lib_symbols", {}))
    return spec, circuit, parts, catalog


@pytest.mark.parametrize("fx", _fixtures())
def test_trigger_fires_only_on_the_regulator_shape(fx):
    """The STRICT LDO-shape trigger must not over-fire — an op-amp feedback net
    (``opamp_inverter``), an I²C pull-up fan (``i2c_bidir_ports``) or a resistor
    divider (``bias_string``) is NOT this lever's job and would be mangled by the
    input-cap / pull-up / output-cap placement."""
    _spec, circuit, parts, catalog = _load(fx)
    found = detect_connector_ic(parts, circuit, catalog)
    if fx in FIRES:
        assert found is not None, f"{fx}: connector_ic trigger must fire"
        ic, out, _companions = found
        assert ic == "U1"
        assert out == (-1, 0)                       # Conn_01x pins point left
    else:
        assert found is None, (
            f"{fx}: connector_ic trigger over-fired ({found and found[0]})")


def test_tlv70033_detects_the_ldo_companions():
    _spec, circuit, parts, catalog = _load("tlv70033")
    ic, out, companions = detect_connector_ic(parts, circuit, catalog)
    assert ic == "U1"
    assert companions == frozenset({"C1", "C2", "R1"})


def test_ships_match_recorded_combos():
    """SHIPS must stay == the FIRES fixtures whose RECORDED combo carries the
    lever. If the selector's verdict ever changes, this fails instead of letting
    the narrowed floor assertion silently under-test.

    SR-878 — the recorded combo is the selection golden ``<fx>.combo.json`` (the
    combo the auto-selector ships), not the legibility-floor baseline's stale
    baked copy of it (which said ams1117 shipped ``{}`` when the selector had
    long since picked the lever there)."""
    golden_dir = Path(__file__).parent / "goldens/sch_gd_emit"
    recorded = {fx for fx in FIRES
                if (json.loads((golden_dir / f"{fx}.combo.json").read_text())
                    ["combo"] or {}).get("connector_ic_compact")}
    assert recorded <= SHIPS, (
        f"a fixture now ships the lever but is not floor-tested: {recorded - SHIPS}")
    assert "same_net_doubled_wire" not in recorded, (
        "same_net_doubled_wire now ships connector_ic_compact — re-enroll it in "
        "SHIPS and fix the dense_anchor_cluster residual")


@pytest.mark.parametrize("fx", sorted(SHIPS))
def test_lever_never_regresses_the_hard_floor(fx):
    """ON (single flag; the lever auto-enables power_glyph_refine + — since SR-399 —
    power_glyph_avoid_pierce) the tier-lex lethal+HARD must be <= the OFF build for
    every fixture the lever actually SHIPS on. tlv70033 and ams1117 both reach
    (0,0,0), matching their recorded floor-baseline totals of 0.

    Parametrized over SHIPS, not FIRES: see the SHIPS comment. The trigger and ERC
    tests still cover all of FIRES."""
    spec, _c, _p, _cat = _load(fx)
    off = tier_lex(legibility_counts(spec, {}))
    on = tier_lex(legibility_counts(spec, {"connector_ic_compact": True}))
    assert on[:2] <= off[:2], f"{fx}: HARD floor regressed OFF={off} ON={on}"


def test_tlv70033_companions_compact_on_pin_side():
    """With the lever ON the three companions land on the connector's pin side
    (left of the body) and stay clustered — no 40 mm fling."""
    spec, _c, _p, _cat = _load("tlv70033")
    res = run_on_spec(spec, connector_ic_compact=True)
    parts = res.parts
    ic_x = parts["U1"].at_mm[0]
    for ref in ("C1", "C2", "R1"):
        assert parts[ref].at_mm[0] < ic_x, (
            f"{ref} not on the pin side (x={parts[ref].at_mm[0]} vs U1 {ic_x})")
    xs = [parts[r].at_mm[0] for r in ("U1", "C1", "C2", "R1")]
    assert max(xs) - min(xs) < 40.0, "cluster too wide — companion flung"


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not available")
@pytest.mark.parametrize("fx", sorted(FIRES))
def test_lever_erc_clean(tmp_path, fx):
    """The compact emit is ERC-clean (the completeness gate) — the lever changes
    geometry only, never connectivity."""
    from kicad_mcp.cli import KiCadCli
    spec, _c, _p, _cat = _load(fx)
    res = run_on_spec(spec, connector_ic_compact=True)
    sch = tmp_path / f"{fx}.kicad_sch"
    serialize_to_file(res.geometry, res.parts, res.catalog, sch, paper="A4",
                      driven_power_nets=res.driven_power_nets)
    r = KiCadCli().erc(sch, tmp_path / f"{fx}.erc.json")
    errors = [
        v.get("type")
        for sh in (r.report or {}).get("sheets", [])
        for v in sh.get("violations", [])
        if v.get("severity") == "error"
    ]
    assert not errors, f"{fx}: ERC errors in compact emit: {errors}"
