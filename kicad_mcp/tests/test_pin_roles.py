"""SR-385 — the MCU pin-name role vocabulary.

Structural twin of ``test_net_roles.py`` (SR-407): unit tests for the matcher,
then corpus-anchored tests that hold BOTH directions — recall (the MCF5213
anchors must resolve) and precision (the exact claimed sets are enumerated,
so a loosened alias that starts claiming signal pins fails here rather than
silently over-firing every MCU recognizer). The don't-fire fixtures
(``esp_prog``, ``mcu_quad_decoupling``) are asserted at ZERO roles by design
— see SR-385 scope item 3 before "fixing" that with heuristics.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch.pin_roles import (
    PIN_ROLES, PIN_ROLE_ALIASES, PIN_ROLE_PATTERNS,
    has_role, normalize_pin_segments, pin_name_roles, pin_roles,
    pins_with_role,
)
from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog

_DATASETS = Path(__file__).resolve().parent / "datasets"


# ---------------------------------------------------------------------------
# normalization — the piece shared with symbols/banking (SR-87)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("raw,segments", [
    ("~{RESET}", ("RESET",)),                    # KiCad overbar
    ("~{BKPT}/TMS", ("BKPT", "TMS")),            # overbar + multi-function
    ("DSCLK/~{TRST}", ("DSCLK", "TRST")),        # overbar on a later segment
    ("QSPI_CS0/SDA/CTS1/PQS3", ("QSPI_CS0", "SDA", "CTS1", "PQS3")),
    ("Rst", ("RST",)),                           # case-normalised
    ("/RESET", ("RESET",)),                      # leading-slash active-low style
    ("", ()),
    (None, ()),
])
def test_normalize_pin_segments(raw, segments):
    assert normalize_pin_segments(raw) == segments


def test_normalizer_is_bankings():
    """SR-385 mandates ONE shared normalization with the SR-87 banking table. We
    import banking's (private) ``_normalize_segments``; this pins its contract
    so a banking refactor that changes overbar/slash handling fails here
    loudly instead of silently skewing role recall."""
    from kicad_mcp.symbols.banking import _normalize_segments
    assert _normalize_segments("~{BKPT}/TMS") == ["BKPT", "TMS"]
    assert _normalize_segments("/RESET") == ["RESET"]
    assert normalize_pin_segments("~{BKPT}/TMS") == ("BKPT", "TMS")


# ---------------------------------------------------------------------------
# matcher
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("name,roles", [
    # one role per family, aliases + numbered patterns
    ("NRST", {"reset"}), ("~{RESET}", {"reset"}), ("RSTI", {"reset"}),
    ("RSTO", {"reset"}), ("RUN", {"reset"}), ("EN", {"reset"}),
    ("BOOT0", {"boot_strap"}), ("BOOTSEL", {"boot_strap"}),
    ("CLKMOD1", {"boot_strap"}), ("MODE2", {"boot_strap"}),
    ("RCON/EZPCS", {"boot_strap"}), ("JTAG_EN", {"boot_strap"}),
    ("VDDA", {"analog_supply"}), ("VCCA", {"analog_supply"}),
    ("VREF+", {"vref"}), ("VRH", {"vref"}), ("VRL", {"vref"}),
    ("XTAL", {"osc"}), ("CLKIN/EXTAL", {"osc"}), ("OSC32_IN", {"osc"}),
    ("SWDIO", {"debug"}), ("DSCLK/~{TRST}", {"debug"}), ("UPDI", {"debug"}),
    ("USB_DP", {"usb"}), ("D+", {"usb"}), ("DM", {"usb"}),
    ("SDA", {"i2c"}), ("SCL/CANTX/PAS0/UTXD2", {"i2c"}),
    ("QSPI_CS3/SYNCA/SYNCB/PQS6", {"qspi"}), ("QSPI_SD2", {"qspi"}),
    ("VCAP", {"int_reg"}), ("VCAP1", {"int_reg"}), ("DEC3", {"int_reg"}),
    ("VDD_SDIO", {"int_reg"}),
])
def test_pin_name_roles(name, roles):
    assert pin_name_roles(name) == frozenset(roles)


def test_multi_function_pin_carries_multiple_roles():
    """SR-385's acceptance case verbatim: kit U102 pin 20 is one physical pin
    with four alternate functions and TWO roles at once."""
    assert pin_name_roles("QSPI_CS0/SDA/CTS1/PQS3") == {"qspi", "i2c"}
    assert has_role("QSPI_CS0/SDA/CTS1/PQS3", "i2c")
    assert has_role("QSPI_CS0/SDA/CTS1/PQS3", "qspi")
    assert not has_role("QSPI_CS0/SDA/CTS1/PQS3", "debug")


@pytest.mark.parametrize("name", ["", None, "1", "Pin_1", "A", "K", "PQS3"])
def test_empty_or_roleless_names_yield_empty_set(name):
    assert pin_name_roles(name) == frozenset()


def test_has_role_rejects_unknown_role():
    """A typo'd role in a recognizer must fail loudly, not never-match."""
    with pytest.raises(ValueError):
        has_role("NRST", "rset")
    with pytest.raises(ValueError):
        pins_with_role(SymbolCatalog(preloaded={}), "X:Y", "rset")


# ---------------------------------------------------------------------------
# precision — what the table deliberately does NOT match
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("name", [
    "CLKIN",          # generic clock input, not the crystal (kit: CLKIN/EXTAL)
    "SS",             # SPI slave-select vs soft-start ambiguity; QSPI_SS only
    "VSTBY",          # battery-backup supply (kit), not int_reg
    "~{IRQ4}/PNQ4",   # interrupts are not a SR-385 family
    "EZPCK",          # EzPort alt-function; host pins carry roles via other segments
    "CB",             # unverified alias, same rule as net_roles (SR-404)
    "PA13", "GPIO7",  # port pins stay portless-of-role
    "CANRX", "UTXD2", "PWM1/PTD0",   # peripheral signals
    "VCC", "GND", "VSSA",            # plain rails: net/bank vocabulary, not a role
])
def test_deliberate_non_matches(name):
    assert pin_name_roles(name) == frozenset()


def test_tables_are_internally_consistent():
    """Every alias/pattern maps into PIN_ROLES, and no exact alias is also
    claimed by a numbered pattern of a DIFFERENT role — the one way the two
    halves of the table could drift into contradiction."""
    assert set(PIN_ROLE_ALIASES.values()) <= PIN_ROLES
    assert {r for _, r in PIN_ROLE_PATTERNS} <= PIN_ROLES
    for alias, role in PIN_ROLE_ALIASES.items():
        for rx, pat_role in PIN_ROLE_PATTERNS:
            if rx.fullmatch(alias):
                assert pat_role == role, (alias, role, pat_role)


# ---------------------------------------------------------------------------
# corpus anchors — recall AND precision against real fixtures
# ---------------------------------------------------------------------------

def _load(base: str, fixture: str) -> tuple[dict, SymbolCatalog]:
    spec = json.loads((_DATASETS / base / fixture / "spec.json").read_text())
    return spec, SymbolCatalog(preloaded=spec.get("_lib_symbols") or {})


def _claimed(spec: dict, cat: SymbolCatalog) -> tuple[int, dict]:
    """(resolvable_pin_count, {(ref, pad): sorted-roles}) over every part whose
    symbol the catalog can resolve (preloaded or stock)."""
    n, claims = 0, {}
    for part in spec.get("parts", []):
        lib = part.get("symbol")
        if not lib:
            continue
        try:
            pads = cat.pin_numbers(lib)
        except Exception:
            continue
        for pad in pads:
            n += 1
            roles = pin_roles(cat, lib, pad)
            if roles:
                claims[(part["ref"], pad)] = tuple(sorted(roles))
    return n, claims


_MCF5213 = "U102_SYM:MCF5213-LQFP100_U102"


def test_mcf5213_role_anchors():
    """SR-385's acceptance bar: roles resolve against kit's MCF5213 (100 pins,
    multi-function names). Exact pad tuples, measured 2026-07-20."""
    _, cat = _load("held_out", "kit")
    assert cat.pin_name(_MCF5213, "20") == "QSPI_CS0/SDA/CTS1/PQS3"
    assert pin_roles(cat, _MCF5213, "20") == {"qspi", "i2c"}

    assert pins_with_role(cat, _MCF5213, "reset") == ("96", "97")        # RSTI, RSTO
    assert pins_with_role(cat, _MCF5213, "osc") == ("72", "73")          # XTAL, CLKIN/EXTAL
    assert pins_with_role(cat, _MCF5213, "debug") == ("76", "79", "80", "85")
    assert pins_with_role(cat, _MCF5213, "qspi") == ("12", "13", "16", "17", "18", "19", "20")
    assert pins_with_role(cat, _MCF5213, "i2c") == ("10", "11", "18", "20")
    assert pins_with_role(cat, _MCF5213, "vref") == ("48", "49")         # VRL, VRH
    assert pins_with_role(cat, _MCF5213, "analog_supply") == ("50",)     # VCCA
    assert pins_with_role(cat, _MCF5213, "boot_strap") == ("5", "21", "26", "39", "40")
    assert pins_with_role(cat, _MCF5213, "usb") == ()                    # MCF5213 has no USB


def test_kit_exact_claimed_set():
    """The FULL kit claim set, enumerated. Recall: every anchor below is a real
    role pin (U102 = MCF5213, U301 = ethernet MAC's JTAG, LV101's Rst).
    Precision: nothing outside this set may be claimed — 779 of kit's 809
    resolvable pins are ports / peripheral signals / rails and must decline."""
    spec, cat = _load("held_out", "kit")
    n, claims = _claimed(spec, cat)
    assert n >= 500, "kit population collapsed — fixture moved or catalog broke"
    expected = {
        ("LV101", "1"): ("reset",),
        ("U102", "5"): ("boot_strap",),
        ("U102", "10"): ("i2c",), ("U102", "11"): ("i2c",),
        ("U102", "12"): ("qspi",), ("U102", "13"): ("qspi",),
        ("U102", "16"): ("qspi",), ("U102", "17"): ("qspi",),
        ("U102", "18"): ("i2c", "qspi"), ("U102", "19"): ("qspi",),
        ("U102", "20"): ("i2c", "qspi"),
        ("U102", "21"): ("boot_strap",), ("U102", "26"): ("boot_strap",),
        ("U102", "39"): ("boot_strap",), ("U102", "40"): ("boot_strap",),
        ("U102", "48"): ("vref",), ("U102", "49"): ("vref",),
        ("U102", "50"): ("analog_supply",),
        ("U102", "72"): ("osc",), ("U102", "73"): ("osc",),
        ("U102", "76"): ("debug",), ("U102", "79"): ("debug",),
        ("U102", "80"): ("debug",), ("U102", "85"): ("debug",),
        ("U102", "96"): ("reset",), ("U102", "97"): ("reset",),
        ("U301", "4"): ("debug",), ("U301", "20"): ("debug",),
        ("U301", "89"): ("debug",), ("U301", "104"): ("debug",),
    }
    assert claims == expected


def test_interf_u_exact_claimed_set():
    """interf_u: exactly U9's JTAG port + BUS1's RESET line — 374 other
    resolvable pins decline."""
    spec, cat = _load("held_out", "interf_u")
    n, claims = _claimed(spec, cat)
    assert n >= 300
    assert claims == {
        ("U9", "17"): ("debug",), ("U9", "18"): ("debug",),
        ("U9", "31"): ("debug",), ("U9", "96"): ("debug",),
        ("BUS1", "2"): ("reset",),
    }


@pytest.mark.parametrize("base,fixture,min_pins", [
    # Named pins exist (A/K, VCC, Pin_N…) but none carry an MCU role.
    ("held_out", "sonde_u", 80),
    ("held_out", "tigard", 300),
    ("held_out", "bq25622_planes", 30),
])
def test_zero_claims_on_role_free_fixtures(base, fixture, min_pins):
    spec, cat = _load(base, fixture)
    n, claims = _claimed(spec, cat)
    assert n >= min_pins, f"{fixture} population collapsed"
    assert claims == {}, f"{fixture} pins newly claimed: {sorted(claims)}"


@pytest.mark.parametrize("base,fixture", [
    ("held_out", "esp_prog"),
    ("hand_authored_references", "mcu_quad_decoupling"),
])
def test_dont_fire_fixtures_yield_nothing_by_design(base, fixture):
    """SR-385 scope item 3: no usable pin names ⇒ empty role set ⇒ every
    role-anchored recognizer declines. These two fixtures see zero MCU roles
    BY DESIGN — do not 'fix' this with heuristics; a motif that guesses is
    strictly worse than the generic Layer-1 fallback."""
    spec, cat = _load(base, fixture)
    assert not spec.get("_lib_symbols"), (
        f"{fixture} grew pin-name-bearing _lib_symbols — this test's premise "
        "changed; re-measure before touching the assertion below")
    _, claims = _claimed(spec, cat)
    assert claims == {}


def test_catalog_resolution_failures_yield_empty_not_raise():
    """The DON'T-FIRE contract at the accessor layer: unknown symbol, unknown
    pad, missing lib_id — empty result, never an exception."""
    cat = SymbolCatalog(preloaded={})
    assert pin_roles(cat, "NoSuch:Symbol", "1") == frozenset()
    assert pins_with_role(cat, "NoSuch:Symbol", "reset") == ()
    assert pin_roles(cat, None, "1") == frozenset()
    assert pins_with_role(cat, None, "reset") == ()

    _, kit_cat = _load("held_out", "kit")
    assert pin_roles(kit_cat, _MCF5213, "999") == frozenset()   # no such pad
