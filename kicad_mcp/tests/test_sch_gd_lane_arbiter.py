"""Lane arbiter (Phase 3 slice 5) — trigger specificity + band geometry.

The arbiter's contract (design/sch_gd_lane_arbiter_handoff_2026-06-09.md):
across the hand-authored corpus ``detect_multi_group_ic`` fires only on genuine
multi-group single-edge ICs — designs whose functional chains no other lever
owns. Placement: every group lands on the PIN side in pin order down the column
(the through-body-cut fix), the gate-drive transistor's load chain co-relocates
(the failed-attempt-2 lesson), and the walk is deterministic.

SR-819 — what this file used to claim, and why it was wrong.

    STRICT trigger — ... it fires on EXACTLY regulator_with_fb_and_indicator
    and mosfet_gate_drive; everywhere else it returns None SO THE FIXTURE
    STAYS BYTE-IDENTICAL.

Both halves were false, and the second one is the load-bearing mistake.

* The census was written 2026-06-12 (1eeb193d), when those two were the only
  multi-group single-edge ICs in the corpus. The nine fixtures it later failed
  on — ``adp5052 lmr33630 lt3045 lt8640 lt8640s tps59124 tps61088 tps65263
  tps7h4012`` — were all added AFTER it, between 2026-06-16 and 2026-06-27.
  They are multi-rail regulators with an FB divider and several cap banks: the
  detector's contract describes them exactly. The trigger never broadened; the
  only change to it since (``_dedup_ladder_dividers``, b30c1482, SR-175) NARROWED
  it. So this was a stale expectation, not a regression — and it was misfiled
  once already, as "the pre-existing vendor missing-lib deselects" in b30c1482's
  own commit message.

* Trigger strictness is NOT what keeps the corpus byte-identical. ``lane_arbiter``
  is an OPT-IN lever; the registry adopts it only when ``_lane_improves`` shows a
  strict ``(lethal, HARD, family, soft)`` drop (registry.py, rank 10). The proof
  is in the committed combo goldens: the trigger fires on eleven fixtures and the
  lever is adopted on TWO — and one of those two is ``lt8640``, which the old
  census called an over-fire. Seven of the nine carry a GREEN
  ``test_registry_selects_recorded_combo``, so their recorded ``{}``-of-arbiter
  combo IS production's pick: the improvement gate declined the lever on its own.

So the gates below are split in two. One pins the trigger census — a genuine
broadening onto a twelfth fixture still reds. The other pins ADOPTION, which is
where the byte-identity guarantee actually lives, and asserts it is a strict
subset of the trigger. Asserting only the trigger measured a property that was
never the guarantee (``feedback_dont_trust_lex_tuple_alone``, same shape).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch_gd._util import _catalog_for
from kicad_mcp.authoring.sch_gd.layer2_templates.lane_arbiter import (
    _detect_gate_drive_motif,
    arbitrate_lanes,
    detect_multi_group_ic,
)
from kicad_mcp.authoring.sch_gd.verification.golden import list_fixtures
from tests._tps56a37_assets import tps56a37_symbol  # noqa: F401  (autouse)
from tests._tps61235_assets import tps61235_symbol  # noqa: F401  (autouse)

CORPUS = Path(__file__).parent / "datasets" / "hand_authored_references"
GOLDEN_DIR = Path(__file__).parent / "goldens" / "sch_gd_emit"

# The DECLARED trigger census: every routine-tier fixture that is a multi-group
# single-edge IC. The two originals plus the nine multi-rail regulators added
# after the census was first written (see the module docstring). A NEW name here
# is a real broadening and must be justified in its PR; a name DISAPPEARING is a
# real narrowing and must be too.
FIRES = {
    # the two the arbiter was designed on (2026-06-12)
    "regulator_with_fb_and_indicator",   # FB divider + PG indicator + 2 cap banks
    "mosfet_gate_drive",                 # gate-drive chain + VCC decap
    # multi-rail regulators added 2026-06-16 .. 2026-06-27 — FB divider(s) plus
    # cap banks on a single-edge IC, i.e. the detector's contract verbatim
    "adp5052",     # 5 dividers + 16 cap banks
    "lmr33630",    # 1 divider + 4 cap banks
    "lt3045",      # 1 divider + 3 cap banks
    "lt8640",      # 1 divider + 6 cap banks
    "lt8640s",     # 1 divider + 6 cap banks
    "tps59124",    # 2 dividers + 8 cap banks
    "tps61088",    # 1 divider + 6 cap banks
    "tps65263",    # 3 dividers + 14 cap banks
    "tps7h4012",   # 1 divider + 4 cap banks
}

# Where the byte-identity guarantee actually lives: the registry adopts the
# lever only where ``_lane_improves`` shows a strict lex drop. Read off the
# committed combo goldens, which ARE production's picks.
# #129: lt8640 left — with annotation_over_annotation HARD its pick is
# {decap_anchor, fb_divider, open_lanes, pin_anchor}, blind-judged for the new sheet.
ADOPTS = {"regulator_with_fb_and_indicator"}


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
def test_trigger_fires_only_on_the_declared_multi_group_ics(fx):
    """The trigger census. Cheap — detector only, no emit."""
    _spec, circuit, parts, catalog = _load(fx)
    found = detect_multi_group_ic(parts, circuit, catalog)
    if fx in FIRES:
        assert found is not None, (
            f"{fx}: arbiter trigger must fire — it is a declared multi-group "
            f"single-edge IC. A trigger NARROWING is as much a behaviour change "
            f"as a broadening; justify it and update FIRES.")
    else:
        assert found is None, (
            f"{fx}: arbiter trigger fired on ({found and found[0]}) but the "
            f"fixture is not in the declared census. Either the trigger "
            f"broadened (fix the detector) or this fixture is a genuine "
            f"multi-group single-edge IC that was added to the corpus after "
            f"the census (add it to FIRES, with its group shape, and check "
            f"whether the lever is now ADOPTED on it — that is the part that "
            f"moves the emit). Do NOT widen FIRES to silence a real broadening.")


def test_lever_adoption_is_a_strict_subset_of_the_trigger():
    """SR-819 — the guarantee the trigger was wrongly credited with.

    The corpus stays byte-identical not because the trigger is narrow but
    because ``_lane_improves`` declines the lever wherever it does not strictly
    lower ``(lethal, HARD, family, soft)``. Read adoption off the committed
    combo goldens — those are what ``run_on_spec`` actually picks — and pin it.

    A fixture appearing here means the arbiter started re-placing whole groups
    on a design it previously left alone: review the emit diff and the render
    before blessing it, because this is the set whose sheets the arbiter owns.
    """
    adopted = {
        p.name[:-len(".combo.json")]
        for p in sorted(GOLDEN_DIR.glob("*.combo.json"))
        if json.loads(p.read_text())["combo"].get("lane_arbiter")
    }
    assert adopted == ADOPTS, (
        f"lane_arbiter adoption moved: recorded {sorted(adopted)}, "
        f"declared {sorted(ADOPTS)} — the arbiter now owns a different set of "
        f"sheets; review the emit diff + render before updating ADOPTS")
    assert adopted <= FIRES, (
        f"adopted on {sorted(adopted - FIRES)} where the trigger does not fire "
        f"— impossible unless the registry lever bypassed `_lane_trigger`")


def test_regulator_groups_complete():
    _spec, circuit, parts, catalog = _load("regulator_with_fb_and_indicator")
    ic, groups = detect_multi_group_ic(parts, circuit, catalog)
    assert ic == "U1"
    by_kind = {}
    for g in groups:
        by_kind.setdefault(g.kind, []).append(g)
    assert [g.refs for g in by_kind["divider"]] == [("Rfb1", "Rfb2")]
    # the SERIES indicator (PG → Rpg → PGIND → D1 → GND), anchored at PG —
    # NOT the bq-style detector's false (Rfb2, D1) match through the GND rail.
    assert [(g.anchor_pad, g.refs) for g in by_kind["indicator"]] == [("5", ("Rpg", "D1"))]
    banks = {g.anchor_pad: g.refs for g in by_kind["cap_bank"]}
    assert banks == {"1": ("C1", "C2"), "6": ("C3", "C4")}


def test_gate_drive_chain_co_relocates_the_load():
    _spec, circuit, parts, _catalog = _load("mosfet_gate_drive")
    found = _detect_gate_drive_motif(parts, circuit)
    assert found is not None
    rref, ic, ic_pad, qref, chain = found
    assert (rref, ic, ic_pad, qref) == ("Rg", "U1", "3", "Q1")
    # the WHOLE downstream chain: pull-down + load LED + sense R — relocating
    # the gate drive without these strands the load (HARD 3, attempt 2).
    assert set(chain) == {"Rpd", "D1", "Rs"}


def _arbitrated(fx):
    _spec, circuit, parts, catalog = _load(fx)
    owned = arbitrate_lanes(parts, circuit, catalog)
    return circuit, parts, catalog, owned


def test_regulator_bands_pin_side_and_pin_ordered():
    from kicad_mcp.authoring.sch.geometry import pin_world_position

    circuit, parts, catalog, owned = _arbitrated("regulator_with_fb_and_indicator")
    assert owned == {"C1", "C2", "C3", "C4", "Rfb1", "Rfb2", "Rpg", "D1"}
    # U1's pins face -X: every laned part must sit on the PIN side (left of the
    # pin column) — that is what retires the through-body VOUT span.
    pin_x = pin_world_position(parts["U1"], "1", catalog)[0]
    for r in owned:
        assert parts[r].at_mm[0] < pin_x, f"{r} landed on the body side"
    # bands keep pin order down the column: VIN bank (pin 1) above the divider
    # (pin 4) above the indicator (pin 5) above the VOUT bank (pin 6).
    y = lambda r: parts[r].at_mm[1]
    assert max(y("C1"), y("C2")) < min(y("Rfb1"), y("Rfb2"))
    assert max(y("Rfb1"), y("Rfb2")) < min(y("Rpg"), y("D1"))
    assert max(y("Rpg"), y("D1")) < min(y("C3"), y("C4"))


def test_mosfet_bands_pin_side_and_pin_ordered():
    from kicad_mcp.authoring.sch.geometry import pin_world_position

    circuit, parts, catalog, owned = _arbitrated("mosfet_gate_drive")
    assert owned == {"Cmcu", "Rg", "Q1", "Rpd", "D1", "Rs"}
    pin_x = pin_world_position(parts["U1"], "1", catalog)[0]
    for r in owned:
        assert parts[r].at_mm[0] < pin_x, f"{r} landed on the body side"
    y = lambda r: parts[r].at_mm[1]
    # VCC decap band (pin 1) above the gate-drive chain (pin 3); the chain
    # reads Rg → Q1 → (load) down the column.
    assert y("Cmcu") < y("Rg") < y("Q1")
    assert y("Q1") < min(y("Rpd"), y("D1"), y("Rs"))


def test_arbitrate_is_deterministic_and_noop_when_unfired():
    # two independent runs → identical placement.
    _c1, parts_a, _cat, _o = _arbitrated("regulator_with_fb_and_indicator")
    _c2, parts_b, _cat2, _o2 = _arbitrated("regulator_with_fb_and_indicator")
    assert {r: (p.at_mm, p.rotation_deg) for r, p in parts_a.items()} == \
           {r: (p.at_mm, p.rotation_deg) for r, p in parts_b.items()}
    # an unfired fixture is untouched (byte-identity precondition).
    _spec, circuit, parts, catalog = _load("mcu_quad_decoupling")
    before = {r: (p.at_mm, p.rotation_deg) for r, p in parts.items()}
    owned = arbitrate_lanes(parts, circuit, catalog)
    assert owned == set()
    assert {r: (p.at_mm, p.rotation_deg) for r, p in parts.items()} == before


def _regulator_with_d1_as(value, symbol):
    """regulator_with_fb_and_indicator with its PG LED (D1) swapped for another
    2-pin part — same topology (PG → Rpg → PGIND → D1 → GND), different part."""
    spec = json.loads((CORPUS / "regulator_with_fb_and_indicator" / "spec.json").read_text())
    for p in spec["parts"]:
        if p["ref"] == "D1":
            p.update(value=value, symbol=symbol)
    circuit = parse_spec(spec, strict=False)
    return circuit, {p.ref: p for p in circuit.parts}


@pytest.mark.parametrize(("value", "symbol"), [
    ("1N4148", "Diode:1N4148"),      # series signal / clamp diode
    ("SMBJ5.0A", "Device:D_TVS"),     # TVS
    ("diode", "Device:D"),            # a value that SAYS diode (the old 2nd hole)
])
def test_series_chain_through_a_plain_diode_is_not_an_indicator(value, symbol):
    """SR-2175: a D-ref that is not an LED is not a series indicator. Before the
    fix ``_series_indicator_groups`` accepted any ``D*`` ref (or a value/lib_id
    containing "diode") and posed an R + 1N4148 chain off an IC pin as the PG
    indicator lane. It now shares ``detectors._is_led`` with the SR-2157 twin."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.lane_arbiter import (
        _series_indicator_groups,
    )
    circuit, parts = _regulator_with_d1_as(value, symbol)
    assert _series_indicator_groups(parts, circuit, "U1") == []


@pytest.mark.parametrize(("value", "symbol"), [
    ("PGOOD", "Device:LED"),          # the fixture as committed
    ("LED", "Device:D"),              # D-ref, value names an LED
])
def test_series_chain_through_an_led_is_still_an_indicator(value, symbol):
    """Control for the negative above: same topology, an LED → still grouped,
    so the diode case is rejected for the PART, not the shape."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.lane_arbiter import (
        _series_indicator_groups,
    )
    circuit, parts = _regulator_with_d1_as(value, symbol)
    groups = _series_indicator_groups(parts, circuit, "U1")
    assert [(g.kind, g.anchor_pad, g.refs) for g in groups] == \
        [("indicator", "5", ("Rpg", "D1"))]


def test_lane_arbiter_and_detectors_share_one_led_predicate():
    """One source of truth: the arbiter uses the detectors' ``_is_led`` object,
    not a second copy that can drift loose again."""
    from kicad_mcp.authoring.sch_gd.layer2_templates import lane_arbiter
    from kicad_mcp.authoring.sch_gd.layer3_judgment import detectors
    assert lane_arbiter._is_led is detectors._is_led
