"""SR-407 step 1 — the shared net-name vocabulary.

These tests are the contract that keeps the four legacy rail tables and the seven
duplicate ground sets from re-diverging. The corpus-anchored tests at the bottom
are the load-bearing ones: they assert against net names that actually exist in
``tests/datasets/``, so a table that drifts away from the fixtures fails here
rather than silently mis-posing a board.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch.net_roles import (
    GROUND_STEMS, POWER_STEMS, ROLE_STEMS,
    channel_index, is_ground_net, is_power_net, rail_role, role_stem,
)
from kicad_mcp.authoring.sch.power_symbols import power_symbol_for

_DATASETS = Path(__file__).resolve().parent / "datasets"


# ---------------------------------------------------------------------------
# decomposition
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("net,stem,idx", [
    ("BST1", "BST", 1),
    ("VOUT", "VOUT", None),
    ("PVIN5", "PVIN", 5),
    ("N_COMP1", "N_COMP", 1),
    ("COMP_RC", "COMP_RC", None),
    ("gnd", "GND", None),          # case-normalised
    ("  GND ", "GND", None),       # stripped
    ("V7V", "V7V", None),          # trailing letter ⇒ no index
    ("0", "0", None),              # all-digits stays whole (a GND spelling)
])
def test_split_stem_and_index(net, stem, idx):
    assert role_stem(net) == stem
    assert channel_index(net) == idx


# ---------------------------------------------------------------------------
# ground
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("net", [
    "GND", "gnd", "GNDA", "GNDD", "AGND", "DGND", "GNDPWR", "GNDREF",
    "VSS", "VSSA", "EARTH", "GROUND", "0",
    "PGND1", "PGND2",   # the gap: channel-indexed ground, missed by every old set
    "GND0",             # scorecard's spelling
])
def test_is_ground_net(net):
    assert is_ground_net(net)


@pytest.mark.parametrize("net", ["VCC", "VIN", "VOUT1", "+3V3", "SW", "FB", "", None])
def test_is_not_ground_net(net):
    assert not is_ground_net(net)


def test_vee_is_a_negative_supply_not_a_ground():
    """``layer0_invariants/legibility.py:76`` counts VEE as ground; that is wrong
    for a split-supply design. Pinned so a future 'reconciliation' doesn't quietly
    adopt the buggy reading."""
    assert not is_ground_net("VEE")
    assert is_power_net("VEE")


def test_ground_and_power_are_disjoint():
    for stem in GROUND_STEMS:
        assert not is_power_net(stem), f"{stem} classified as both ground and power"


# ---------------------------------------------------------------------------
# power
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("net", [
    "VCC", "VDD", "VDDA", "VBUS", "VBAT", "VSYS", "VEE",
    "+3V3", "+5V", "-12V",                    # signed spellings
    "VIN", "PVIN1", "PVIN5", "VOUT", "VOUT3", "AVIN",   # the SR-407 misses
    "INTVCC", "REGN", "SYS", "PMID", "BAT", "V5IN", "V7V", "VREG",
])
def test_is_power_net(net):
    assert is_power_net(net)


@pytest.mark.parametrize("net", [
    "GND", "PGND1",                 # ground is not "power" here
    "SW", "LX1", "BST", "FB", "COMP", "EN", "PG", "RT", "SS",  # regulator roles
    "SDA", "SCL", "PMB_CLK",        # buses
    "VSNS", "VFB",                  # feedback, NOT rails — the V-prefix trap
    "", None,
])
def test_is_not_power_net(net):
    assert not is_power_net(net)


def test_bare_numeric_rail_cannot_swallow_feedback_nets():
    """``_BARE_NUMERIC_RAIL_RE`` requires a digit immediately after ``V`` so it
    matches ``V5IN``/``V7V`` without claiming ``VSNS``/``VFB``/``VC``."""
    assert is_power_net("V5IN") and is_power_net("V7V")
    for signal in ("VSNS", "VFB", "VC", "VBST"):
        assert not is_power_net(signal), signal


# ---------------------------------------------------------------------------
# regulator roles
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("net,role,idx", [
    ("SW", "switch", None), ("LX1", "switch", 1), ("LL2", "switch", 2),
    ("PH", "switch", None), ("PHASE", "switch", None),
    ("BOOT", "boot", None), ("BST3", "boot", 3), ("VBST1", "boot", 1),
    ("BTST", "boot", None), ("HB", "boot", None), ("BS", "boot", None),
    ("FB", "feedback", None), ("VFB2", "feedback", 2), ("VSNS", "feedback", None),
    ("COMP1", "comp", 1), ("ITH", "comp", None), ("N_COMP2", "comp_mid", 2),
    ("COMP_RC", "comp_mid", None),
    ("SS", "softstart", None), ("SS_TR", "softstart", None),
    ("RT", "freq", None), ("FSW", "freq", None),
    ("PGOOD1", "pgood", 1), ("EN", "enable", None),
    ("DRVH1", "gate_hi", 1), ("DRVL2", "gate_lo", 2),
])
def test_rail_role(net, role, idx):
    assert rail_role(net) == (role, idx)


@pytest.mark.parametrize("net", ["VIN", "VOUT1", "GND", "SDA", "", None])
def test_rail_role_none_for_non_roles(net):
    assert rail_role(net) == (None, None)


def test_set_pin_is_not_feedback():
    """lt3045's ``SET`` is a CURRENT-SOURCE pin — a single resistor to GND sets the
    output. Classifying it as feedback would make ``fb_divider`` (SR-401) pose a
    one-resistor 'divider' that isn't one."""
    assert rail_role("SET") == (None, None)


def test_unverified_bootstrap_alias_stays_out():
    """``CB`` was a guessed bootstrap alias in an early SR-404 draft and is flagged
    there as unverified. It stays out until a datasheet backs it."""
    assert rail_role("CB") == (None, None)


def test_no_role_stem_is_also_a_power_stem():
    """A name can't be both a per-channel pin-role and a supply rail — that
    ambiguity is what made the old tables contradict each other."""
    assert not (set(ROLE_STEMS) & POWER_STEMS)


def test_rail_role_index_never_leaks_without_a_role():
    """``+3V3`` decomposes to ``('+3V', 3)``; the phantom index must not escape
    into SR-402's ``(role, index)`` channel grouping."""
    assert rail_role("+3V3") == (None, None)


# ---------------------------------------------------------------------------
# relationship to the glyph table (the split this module exists to make)
# ---------------------------------------------------------------------------

def test_power_symbol_for_stays_narrow():
    """``power_symbol_for`` answers a DIFFERENT question — which ``power:*``
    library symbol renders the net. KiCad 10's stock power library has no VIN /
    VOUT / PVIN symbol, so these are correctly ``None`` and must stay ``None``.
    Widening the glyph table is not the fix for the guard gap (SR-407)."""
    for net in ("VIN", "VOUT", "PVIN1", "VSYS", "VBAT", "SW", "BST"):
        assert power_symbol_for(net) is None, net
        assert is_power_net(net) or rail_role(net)[0], net


def test_every_glyph_rail_is_also_a_power_net():
    """The narrow table must be a strict subset of the broad one, or a guard
    migrated from one to the other would LOSE nets."""
    from kicad_mcp.authoring.sch.power_symbols import POWER_SYMBOLS, STOCK_POWER_NAMES
    for net in (*POWER_SYMBOLS, *STOCK_POWER_NAMES):
        assert is_power_net(net) or is_ground_net(net), net


# ---------------------------------------------------------------------------
# corpus anchors — the tests that keep the tables honest
# ---------------------------------------------------------------------------

def _net_names(base: str, *, board_dialect: bool | None = None) -> set[str]:
    names: set[str] = set()
    root = _DATASETS / base
    if not root.is_dir():
        return names
    for d in sorted(root.iterdir()):
        spec_path = d / "spec.json"
        if not d.is_dir() or not spec_path.is_file():
            continue
        spec = json.loads(spec_path.read_text())
        if board_dialect is not None and ("board" in spec) != board_dialect:
            continue
        for n in spec.get("nets", []):
            names.add(n["name"] if isinstance(n, dict) else n)
    return names


def _floor_board_nets() -> set[str]:
    """The 16 vendor-extracted (``board``-dialect) fixtures in the legibility-floor
    set — the exact population SR-407 measured (192 net names, 171 unrecognised)."""
    return _net_names("hand_authored_references", board_dialect=True)


#: The names the vocabulary deliberately does NOT classify. Every one is a real
#: signal, bus, or configuration strap — not a rail and not a regulator pin-role —
#: so leaving them out is precision, not a gap. Enumerated rather than counted so
#: that a future table change has to justify each addition or removal.
_KNOWN_NON_RAILS: frozenset[str] = frozenset({
    # config straps / address selects
    "ADDR0", "ADDR1", "PMB_ADDR", "MSEL1", "MSEL2", "MODE", "RSEL", "TONSEL",
    # buses
    "SDA", "SCL", "PMB_CLK", "PMB_DATA", "SMB_ALERT",
    # GPIO / generic pin names
    "IO0", "IO1", "IO2", "IO3", "IN1", "OUT",
    # per-part single-pin functions
    "ILIM", "TRIP1", "TRIP2", "FAULT", "CC", "BIAS", "LDOCAP",
    "REF", "REF_RTN",
    # charge-pump flying-cap nodes (lm2662)
    "N_CAPP", "N_CAPM",
    # deliberate exclusions documented in net_roles.ROLE_STEMS
    "SET",     # lt3045: a current-source pin, NOT a divider tap
    "PGFB",    # power-good feedback, not loop feedback
    # flasher_astable (SR-1287) — the cross-coupled BJT astable enrolled by SR-1237
    # (7a4281ed). Adjudicated against the fixture's own netlist rather than
    # pattern-matched by name; every one of these SWINGS between the rails by
    # design, which is the opposite of a rail:
    #   B1  = Q1 base + RB1 + C2   -- an RC TIMING node; its whole function is
    #   B2  = Q2 base + RB2 + C1      to charge and discharge. Claiming it as a
    #                                 rail would fire the `power_symbol_for`
    #                                 guards on the one node that must not sit
    #                                 at a fixed potential.
    #   COL1 = Q1 collector + RL1 + C1  -- the switching nodes, pulled to VCC
    #   COL2 = Q2 collector + RL2 + C2     through the load resistor and to
    #                                      saturation by the transistor.
    #   LEDK1 = LED1 cathode + RL1   -- the midpoint between an LED and its
    #   LEDK2 = LED2 cathode + RL2      series resistor, not a supply.
    "B1", "B2", "COL1", "COL2", "LEDK1", "LEDK2",
})


def test_corpus_population_is_the_one_407_measured():
    """Guards the recall test below against silently passing on an empty or
    drifted set."""
    assert 100 <= len(_floor_board_nets()) <= 200


def test_classifier_reaches_the_regulator_corpus():
    """SR-407's headline measurement, as a gate.

    Measured on this population: ``power_symbol_for`` classifies **4 of 127
    (3.1%)** distinct net names, which is why every ``if power_symbol_for(net)``
    guard is inert on the fixtures carrying 61% of the floor residue. The shared
    vocabulary reaches **95 of 127 (74.8%)**, and the 32 it declines are all in
    :data:`_KNOWN_NON_RAILS`.

    Both halves are asserted: recall must not fall, and — more importantly —
    precision must not be bought by claiming signal nets.
    """
    names = _floor_board_nets()
    classified = {n for n in names
                  if is_ground_net(n) or is_power_net(n) or rail_role(n)[0]}

    legacy = {n for n in names if power_symbol_for(n)}
    assert len(classified) > 10 * len(legacy), (
        f"shared vocabulary ({len(classified)}) is not a material improvement on "
        f"power_symbol_for ({len(legacy)}) over {len(names)} names")

    frac = len(classified) / len(names)
    assert frac >= 0.70, (
        f"recall fell to {frac:.0%} of the regulator corpus "
        f"({len(names) - len(classified)} unclassified): "
        f"{sorted(names - classified)[:20]}")

    unexpected = (names - classified) - _KNOWN_NON_RAILS
    assert not unexpected, (
        f"net names newly left unclassified — add to _KNOWN_NON_RAILS only if "
        f"they are genuinely not rails: {sorted(unexpected)}")

    overclaimed = classified & _KNOWN_NON_RAILS
    assert not overclaimed, (
        f"the vocabulary now claims nets documented as non-rails: "
        f"{sorted(overclaimed)}")


def test_classifier_does_not_over_claim_on_signal_nets():
    """PRECISION, not just recall. The held-out boards (kit, tigard) are mostly
    digital signal nets — ``/AD0``, ``/ACK``, ``/RESET``. A rail table loose enough
    to claim those would make the guards fire everywhere, which is a worse failure
    than the inert guards SR-407 is fixing."""
    signals = {n for n in _net_names("held_out")
               if n.startswith("/") and not any(
                   tok in n.upper() for tok in ("VCC", "VDD", "GND", "3.3V", "5V", "VBUS"))}
    assert len(signals) > 50, "held-out signal population unexpectedly small"
    claimed = {n for n in signals if is_power_net(n) or is_ground_net(n)}
    assert not claimed, f"signal nets claimed as power/ground: {sorted(claimed)[:20]}"


def test_pgnd_channel_ground_is_recovered():
    """The concrete gap the reconciliation closes (tps59124)."""
    assert {"PGND1", "PGND2"} <= _floor_board_nets()
    assert is_ground_net("PGND1") and is_ground_net("PGND2")


def test_no_corpus_net_is_both_ground_and_power():
    for n in _net_names("hand_authored_references") | _net_names("held_out"):
        assert not (is_ground_net(n) and is_power_net(n)), n
