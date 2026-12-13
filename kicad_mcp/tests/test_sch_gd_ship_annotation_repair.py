"""SR-656 — ship-frame annotation repair (``serialize._repair_ship_annotation_overlaps``).

The final-emit-only ``horizontal_fields`` setting widens rotated parts' field
text AFTER every scoring gate has run, so a fixture whose selector-frame lex is
HARD-clean could ship a real ``label_over_annotation`` HARD nothing re-checked.
The repair pass runs INSIDE the ship serialization, moves TEXT only (annotation
field anchors via ``ann_overrides``), triggers only on an actually-scored
ship-frame defect, and accepts a candidate only when HARD strictly drops with
LETHAL/SOFT not rising.

Named carriers (the SR-656 enrollment): ``i2c_bidir_ports`` ('+3V3' over R2's
Reference), ``four_sided_chip`` ('VCC' over a '100nF' Value). The third SR-656
carrier, ``bus_with_third_consumer``, had already gone ship-frame clean on main
before this fix; it is asserted at the floor (test_sch_gd_corpus_lethal_floor),
not here.

Cost class: one fixed-combo emit per fixture via the verification emit cache
(same as the fast golden tier / the corpus floor), so this is NOT slow-marked.
"""
from __future__ import annotations

import copy
import json
import tempfile
from pathlib import Path

from kicad_mcp.authoring.sch_gd.verification import golden as gh
from kicad_mcp.authoring.sch_gd.verification.invariants import load_spec, shipped_lex
from tests.util.rebind import rebind_everywhere


def _recorded_combo(fx: str) -> dict:
    return json.loads((gh.GOLDEN_DIR / f"{fx}.combo.json").read_text())["combo"]


def _ship_hard_kinds(fx: str, combo: dict | None = None) -> list[str]:
    """HARD-tier violation kinds of the ship-frame artifact (the repair pass's
    own contract lens — ``shipped_lex`` collapses kinds into counts).

    ``combo`` overrides the recorded one, for rows that must stay anchored on a
    frame that actually carries the defect under test (SR-742's rule)."""
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch.boundary_score import score_schematic
    from kicad_mcp.authoring.sch_gd import serialize as ser_mod
    from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once

    spec = load_spec(fx)
    res = cached_run_once(spec, _recorded_combo(fx) if combo is None else combo)
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "shipped.kicad_sch"
        ser_mod.serialize_to_file(
            copy.deepcopy(res.geometry), copy.deepcopy(res.parts),
            res.catalog, out, **gh.SERIALIZE_KW,
            driven_power_nets=getattr(res, "driven_power_nets", frozenset()))
        sc = score_schematic(out, spec=parse_spec(spec, strict=False))
        return [str(v.kind.value) for v in sc.hard]


def test_ship_frame_annotation_hard_repaired_four_sided_chip():
    """The production emit ships lethal/HARD (0, 0) at the SHIP frame — the
    exact ``label_over_annotation`` HARD the SR-656 enrollment measured is gone."""
    fx = "four_sided_chip"
    lex = shipped_lex(load_spec(fx), _recorded_combo(fx))
    assert lex is not None, f"{fx}: emit failed to serialize/score"
    assert lex[:2] == (0, 0), (
        f"{fx}: ship frame carries lethal/HARD again (full lex {lex}) — the "
        f"SR-656 repair pass regressed")


#: i2c_bidir_ports' combo golden as SR-915/PR SR-921 left it, BEFORE SR-930's paired
#: regen (PR SR-956) moved production onto {port_labels, power_glyph_avoid_pierce}.
#: Pinned on purpose — see :func:`test_ship_frame_annotation_hard_repaired_i2c_bidir_ports`.
_I2C_PRE_930_COMBO = {"pin_anchor": True, "port_labels": True, "power_avoid_wires": True}


def test_ship_frame_annotation_hard_repaired_i2c_bidir_ports():
    """i2c_bidir_ports asserts the KIND-level contract at a PINNED combo.

    ⚠ The combo is not read from the golden, and that is the whole point of
    this row (SR-742's rule, the same one ``test_pierce_clear_126`` applies).
    SR-930's paired regen re-recorded production onto
    ``{port_labels, power_glyph_avoid_pierce}``, and on THAT frame the two
    ``label_over_annotation`` HARDs never form — the repair pass declines
    byte-identically and has nothing to prove. Reading ``_recorded_combo``
    here would therefore have left a green row measuring nothing, which is
    exactly the failure mode SR-742 named.

    So this row stays on ``_I2C_PRE_930_COMBO``, the frame that carries the
    defect. Measured 2026-08-15 on the merged tree, ship-frame HARD kinds:

        repair stubbed out  ['body_overlap', 'label_over_annotation',
                             'label_over_annotation']
        repair active       ['body_overlap']

    The residual ``body_overlap`` is a placement defect a text-only repair
    cannot own (SR-951) — it is not part of this contract, and it is not on the
    sheet production ships. The production frame is covered by
    :func:`test_i2c_bidir_ports_ships_hard_clean_at_its_recorded_combo` below.
    """
    kinds = _ship_hard_kinds("i2c_bidir_ports", _I2C_PRE_930_COMBO)
    assert "label_over_annotation" not in kinds, (
        f"i2c_bidir_ports: ship frame carries label_over_annotation again "
        f"(HARD kinds {kinds}) — the SR-656 repair pass regressed")
    # SR-951 cleared the body_overlap this row used to pin: pin_anchor's snap ran
    # AFTER solve_layout's non-overlap settle, so R2's anchor row still held
    # Cdec and the bodies fused. settle_snapped_nonoverlap now re-settles with
    # the anchors pinned; Cdec yields one grid cell and the bodies are clear
    # (render-verified: renders/schematic/2026-08-15/951_pin_anchor_settle/).
    # SR-954 then cleared the last survivor — the SCL label leaning over R2's
    # body — by keeping port labels out of foreign bodies at placement, so
    # this over-constrained 5-part frame now ships HARD-clean (SR-1065,
    # re-measured 2026-08-22 at main@4109de1a; SR-954's own PR never selected
    # this file, which is how the exact-set row sat stale on main for two
    # days). Re-measure before editing this row.
    assert kinds == [], (
        f"i2c_bidir_ports: HARD kind set moved (now {kinds}, expected empty "
        f"after SR-951's settle + SR-954's port-label burial fix) — re-measure "
        f"before editing this row")


def test_i2c_bidir_ports_ships_hard_clean_at_its_recorded_combo():
    """What the user actually receives. SR-930's regen moved selection here, and
    on the recorded combo the fixture is lethal/HARD (0, 0) with the repair
    pass declining byte-identically — the ``label_over_annotation`` the row
    above repairs never forms on this frame.

    Kept separate from that row rather than folded into it: one asserts the
    repair WORKS, this one asserts the SHIPPED sheet is clean, and after SR-930
    those are no longer the same measurement on this fixture. Its
    ``KNOWN_LETHAL_CARRIERS`` entry is deleted on the strength of this."""
    fx = "i2c_bidir_ports"
    lex = shipped_lex(load_spec(fx), _recorded_combo(fx))
    assert lex is not None, f"{fx}: emit failed to serialize/score"
    assert lex[:2] == (0, 0), (
        f"{fx}: ship frame carries lethal/HARD again (full lex {lex}) — "
        f"re-open the KNOWN_LETHAL_CARRIERS entry SR-930 deleted")


def _ship_serialize(fx: str, run_repair: bool, monkeypatch) -> str:
    """The ship-frame artifact text, with the repair pass optionally stubbed
    out. Serializes a DEEP COPY (the ship frame's relocate passes mutate
    geometry in place; ``cached_run_once`` returns the SHARED cache entry)."""
    from kicad_mcp.authoring.sch_gd import serialize as ser_mod
    from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once

    if not run_repair:
        rebind_everywhere(monkeypatch, ser_mod, "_repair_ship_annotation_overlaps",
            lambda *a, **k: 0)
    res = cached_run_once(load_spec(fx), _recorded_combo(fx))
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "shipped.kicad_sch"
        ser_mod.serialize_to_file(
            copy.deepcopy(res.geometry), copy.deepcopy(res.parts),
            res.catalog, out, **gh.SERIALIZE_KW,
            driven_power_nets=getattr(res, "driven_power_nets", frozenset()))
        return out.read_text()


def test_repair_is_active_on_a_carrier(monkeypatch):
    """The repair demonstrably CHANGES the shipped bytes on a SR-656 carrier —
    guards against the trigger silently going dead (a dead trigger would keep
    the lex test green only until the next placement drift).

    SR-1742 moved the canary off ``four_sided_chip``: its SR-656 defect was 'VCC'
    over a 100nF Value that KiCad drew FLIPPED (a 180° field, justify
    reversed by the symbol transform). With the emitter writing the token
    KiCad draws as intended, that Value sits beside its cap, the HARD never
    forms, and the pass declines byte-identically — which
    ``test_ship_frame_annotation_hard_repaired_four_sided_chip`` still pins at
    lex (0, 0). ``regulator_with_fb_and_indicator`` is a carrier the pass
    repairs both before and after SR-1742 (one field each), so it survives the
    field-justify change that retired the old one."""
    fx = "regulator_with_fb_and_indicator"
    with_repair = _ship_serialize(fx, True, monkeypatch)
    monkeypatch.undo()
    without = _ship_serialize(fx, False, monkeypatch)
    assert with_repair != without, (
        f"{fx}: repair pass produced byte-identical output to the "
        "repair-stubbed emit — the trigger no longer fires on a known carrier")


def test_repair_is_byte_neutral_on_a_clean_sheet(monkeypatch):
    """A defect-free sheet stays BYTE-IDENTICAL: the pass gates on an
    actually-scored ship-frame ``label_over_annotation`` HARD, so a clean
    fixture's artifact must not move at all (the corpus emit goldens enforce
    this corpus-wide; this is the fast canary)."""
    with_repair = _ship_serialize("rc_lowpass", True, monkeypatch)
    monkeypatch.undo()
    without = _ship_serialize("rc_lowpass", False, monkeypatch)
    assert with_repair == without, (
        "rc_lowpass: the SR-656 repair pass changed a defect-free sheet — the "
        "gate-on-actual-overlap is leaking")
