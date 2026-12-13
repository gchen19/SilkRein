"""One shared vocabulary for what an MCU PIN NAME means (SR-385, epic SR-384).

The pin-name twin of :mod:`net_roles` (SR-407): that module answers "what does
this NET name mean" for the regulator family; this one answers "what is this
IC pin's ROLE" for the MCU family. Every MCU-adjacent recognizer needs "is
this net attached to a reset / boot-strap / analog-supply / oscillator /
debug / USB / QSPI pin?" — a single resistor from a rail to an IC pin is,
structurally, an I²C pull-up AND a boot strap AND a reset pull-up AND an LED
bias at once, and only the pin name separates them.

WHY THIS TABLE IS NOT ``BANK_RULES`` (SR-87) — measured, not asserted
-------------------------------------------------------------------
SR-385 requires either one table shared with :mod:`kicad_mcp.symbols.banking`
or a written justification for two. Measured against the SR-385 vocabulary and
``kit``'s MCF5213 (100 pins), ``BANK_RULES`` answers a *different, coarser
question* — "which side of the symbol body does this pin render on":

* Four of these roles (``reset``, ``boot_strap``, ``osc``, ``debug``) all
  collapse into the single ``control`` bank — a bank can't tell a reset
  recognizer from a boot-strap recognizer.
* ``usb`` / ``qspi`` / ``i2c`` aliases land in the ``other`` bank **100% of
  the time** (0/15 distinguished); 56 of the MCF5213's 100 pins land in
  ``other``.
* Conversely no bank maps back to a unique role, so the sharing can't run in
  either direction.

Re-grading ``BANK_RULES`` to role granularity would rewrite banked symbol
*layout* (bank ⇒ body side ⇒ geometry), risking byte changes to every emitted
banked symbol, to serve a consumer that doesn't want sides at all. So the
tables stay separate. What IS shared — the part SR-385 actually flags as the
drift trap — is the **name normalization**: overbar stripping and
slash-splitting live in exactly one place,
:func:`_normalize_segments`, defined here and imported by
:mod:`kicad_mcp.symbols.banking` (it was banking's until SR-3092, when this
module moved to core; ``test_pin_roles.py`` pins its contract so a refactor
that changes it fails loudly rather than silently skewing role recall).

THE FALLBACK IS DON'T FIRE
--------------------------
No usable pin names ⇒ empty role set ⇒ every role-anchored recognizer
declines. ``esp_prog`` and ``mcu_quad_decoupling`` carry no ``_lib_symbols``
pin names and therefore see ZERO MCU roles **by design** — a motif that
guesses is strictly worse than the generic Layer-1 fallback, which at least
doesn't claim to know what it's drawing. Asserted in tests; do not "fix" it
with heuristics.

Two hard requirements from real data (both in ``kit``):

* names are slash-separated multi-function — ``QSPI_CS0/SDA/CTS1/PQS3`` is
  one pin with four alternate functions; "is this SDA?" must be True, and a
  pin may carry several roles at once (that one is ``{i2c, qspi}``);
* KiCad overbar syntax must be stripped — ``~{RESET}``, ``~{TRST}``,
  ``~{URTS1}`` all appear in ``kit``.

Every alias below is either (a) in SR-385's vocabulary (datasheet-standard
vendor names), or (b) measured in this repo's fixture corpus — provenance is
marked per line. Guesses are not welcome here: a loose alias silently claims
signal nets, which is the worse failure direction (see the deliberate
omissions at the bottom).
"""
from __future__ import annotations

import re
from typing import Optional

__all__ = [
    "PIN_ROLES", "PIN_ROLE_ALIASES", "PIN_ROLE_PATTERNS",
    "normalize_pin_segments", "pin_name_roles", "has_role",
    "pin_roles", "pins_with_role",
]


#: The canonical role names — SR-385's proposed vocabulary, lower-cased to match
#: the :mod:`net_roles` convention. ``reset`` is the run/stop-control family
#: (it includes ``EN`` / ``RUN`` per SR-385, not just literal reset pins);
#: ``osc`` deliberately does not split IN from OUT — a crystal recognizer
#: anchors on "this is the oscillator pair", and the pair's orientation is
#: recoverable from the names when a motif ever needs it.
PIN_ROLES: frozenset[str] = frozenset({
    "reset", "boot_strap", "analog_supply", "vref", "osc",
    "debug", "usb", "i2c", "qspi", "int_reg",
})


def _aliases(**by_role: tuple[str, ...]) -> dict[str, str]:
    table: dict[str, str] = {}
    for role, names in by_role.items():
        assert role in PIN_ROLES, role
        for name in names:
            assert name not in table, f"alias {name!r} claimed twice"
            table[name] = role
    return table


#: exact normalized segment → role. Provenance per line: SR-385 = the issue's
#: datasheet-verified vocabulary; kit = measured on ``tests/datasets/held_out/kit``.
PIN_ROLE_ALIASES: dict[str, str] = _aliases(
    reset=(
        "NRST", "RESET", "RESETN", "RUN", "CHIP_PU", "EN", "MR",   # SR-385
        "MCLR",                       # SR-385 (BANK_RULES already knew it)
        "RSTI", "RSTO",               # kit: MCF5213's actual reset pair (in/out)
        "RST",                        # kit: LV101 pin 1 "Rst"
    ),
    boot_strap=(
        "BOOTSEL",                    # SR-385
        "RCON", "JTAG_EN", "TEST",    # SR-385, all three measured on kit U102
    ),
    analog_supply=(
        "VDDA", "AVCC", "AVDD", "VDDANA", "ADC_AVDD",   # SR-385
        "VCCA",                       # kit: MCF5213's analog-supply spelling
    ),
    vref=(
        "VREF+", "VREFP", "AREF", "VREFH",              # SR-385
        "VREF-", "VREFN", "VREFL",    # symmetric low references
        "VRH", "VRL",                 # kit: MCF5213's reference pair
    ),
    osc=(
        "XIN", "XOUT", "XTAL1", "XTAL2", "OSC_IN", "OSC_OUT",     # SR-385
        "XL1", "XL2", "XTAL_P", "XTAL_N",                          # SR-385
        "OSC32_IN", "OSC32_OUT", "XIN32", "XOUT32",                # SR-385 (32 kHz)
        "XTAL", "EXTAL",              # kit: MCF5213's crystal pair
    ),
    debug=(
        "SWDIO", "SWCLK", "SWO", "TCK", "TMS", "TDI", "TDO",       # SR-385
        "UPDI", "DSCLK", "DSI", "DSO", "BKPT",                     # SR-385 (BDM)
        "TRST",                       # kit: DSCLK/~{TRST} — JTAG reset is debug
        "JTMS", "JTCK", "JTDI", "JTDO",   # STM32 alt-function spellings
    ),
    usb=(
        "USB_DP", "USB_DM", "DP", "DM", "D+", "D-",                # SR-385
        "USBDP", "USBDM",             # underscore-less vendor spelling
        # SR-392: the USB-C configuration-channel pair. Measured on KiCad's
        # stock ``Connector:USB_C_Receptacle_USB2.0_16P`` (pins A5/B5) and
        # spec'd by onsemi AN-5086 (5.1k per CC line advertises a sink).
        # INDEXED FORMS ONLY, deliberately: bare ``CC`` is a charger
        # constant-current pin and a BJT collector spelling, so claiming it
        # would tag non-USB nets (the same argument that keeps ``CB`` out,
        # SR-404). A receptacle that only breaks out one CC line still
        # resolves through ``CC1``.
        "CC1", "CC2",
    ),
    i2c=("SDA", "SCL"),               # SR-385
    qspi=(
        "QSPI_SS", "QSPI_SCLK", "QSPI_CLK", "QSPI_DIN", "QSPI_DOUT",  # SR-385
    ),
    int_reg=(
        "VREG_VIN", "VREG_VOUT", "DCC", "DECUSB", "VDD_SDIO",      # SR-385
    ),
)

#: Numbered families from SR-385 that would need one alias row per index.
#: ``fullmatch`` per normalized segment, same as the alias table.
PIN_ROLE_PATTERNS: tuple[tuple[re.Pattern, str], ...] = (
    (re.compile(r"BOOT[01]"), "boot_strap"),          # SR-385
    (re.compile(r"CLKMOD\d"), "boot_strap"),          # SR-385, measured on kit
    (re.compile(r"MODE\d"), "boot_strap"),            # SR-385
    (re.compile(r"QSPI_(?:CS|SD)[0-3]"), "qspi"),     # SR-385, CS0–CS3 on kit
    (re.compile(r"VCAP\d?"), "int_reg"),              # SR-385
    (re.compile(r"DEC[1-4]"), "int_reg"),             # SR-385
)

# DELIBERATE OMISSIONS, each a measured or documented trap — enumerated so a
# future addition has to argue with the reason, not rediscover it:
#   * ``CLKIN`` (kit: ``CLKIN/EXTAL``) — a generic external-clock input, not
#     the crystal itself; claiming it would tag every clock-distribution pin
#     ``osc``. The kit pin still resolves via its ``EXTAL`` segment.
#   * ``SS`` — SPI slave-select vs regulator soft-start (``net_roles`` maps
#     the net spelling to ``softstart``). Only the explicit ``QSPI_SS`` form
#     is claimed.
#   * ``VSTBY`` (kit) — a battery-backup SUPPLY pin, not an internal-regulator
#     decoupling node; belongs to rail vocabulary, not ``int_reg``.
#   * ``~{IRQn}`` (kit ×7) — interrupts are not a SR-385 role family.
#   * ``EZP*`` (kit: EzPort programming alt-functions riding RCON/QSPI pins) —
#     the strap/qspi segments on those pins already carry the roles.
#   * ``CB`` — flagged unverified in SR-404 on the net side; same rule here.


def _normalize_segments(name: str) -> list[str]:
    """Split a (possibly multiplexed) pin name into match segments.

    "PB3/JTDO" → ["PB3", "JTDO"]; "~{RST}" → ["RST"]; "/RESET" → ["RESET"].
    The whole normalized name is prepended so single-segment names match
    patterns containing a literal "/" -less name unchanged.
    """
    n = (name or "").strip().upper()
    n = n.replace("~{", "").replace("}", "").replace("~", "")
    n = n.lstrip("/#")
    if not n:
        return [""]
    segs = [s.strip().lstrip("/#") for s in n.split("/") if s.strip()]
    if not segs:
        return [n]
    return segs


def normalize_pin_segments(name: Optional[str]) -> tuple[str, ...]:
    """``'~{BKPT}/TMS' → ('BKPT', 'TMS')`` — upper-cased, overbar-stripped,
    slash-split match segments (empty names yield no segments).

    Thin wrapper over ``_normalize_segments`` (banking's too) so both role tables
    normalize identically — the one piece SR-385 mandates be shared.
    """
    return tuple(s for s in _normalize_segments(name or "") if s)


def pin_name_roles(name: Optional[str]) -> frozenset[str]:
    """All roles a raw pin name carries — ``frozenset()`` when it carries none.

    ``'QSPI_CS0/SDA/CTS1/PQS3' → {'qspi', 'i2c'}``; multi-function pins
    legitimately hold several roles at once. Absent/empty names return the
    empty set (never raise) — the DON'T-FIRE contract.
    """
    roles: set[str] = set()
    for seg in normalize_pin_segments(name):
        role = PIN_ROLE_ALIASES.get(seg)
        if role:
            roles.add(role)
        for rx, pat_role in PIN_ROLE_PATTERNS:
            if rx.fullmatch(seg):
                roles.add(pat_role)
    return frozenset(roles)


def _check_role(role: str) -> None:
    if role not in PIN_ROLES:
        raise ValueError(f"unknown pin role {role!r} (valid: {sorted(PIN_ROLES)})")


def has_role(name: Optional[str], role: str) -> bool:
    """``has_role('QSPI_CS0/SDA/CTS1/PQS3', 'i2c') → True``.

    Raises ``ValueError`` on a role name outside :data:`PIN_ROLES` — a typo'd
    role in a recognizer must fail loudly, not silently never-match.
    """
    _check_role(role)
    return role in pin_name_roles(name)


# ---------------------------------------------------------------------------
# Catalog-level accessors — the free-function form of the ``ctx.pin_roles``
# accessor SR-385 proposes. Wiring them onto ``TemplateContext``
# (``layer2_templates/primitive.py``) is deferred to keep this module purely
# additive; the future accessor should delegate here.
# ---------------------------------------------------------------------------

def pin_roles(catalog, lib_id: Optional[str], pad: str) -> frozenset[str]:
    """Roles of ``pad`` on ``lib_id``, resolved through a ``SymbolCatalog``.

    Empty set on ANY resolution failure — missing ``lib_id``, symbol not in
    the catalog or its libraries, unknown pad, blank pin name. That is the
    DON'T-FIRE contract, not error swallowing: a recognizer holding a symbol
    the catalog can't see must decline, exactly as it would for a nameless
    stock connector.
    """
    if not lib_id:
        return frozenset()
    try:
        name = catalog.pin_name(lib_id, pad)
    except Exception:
        return frozenset()
    return pin_name_roles(name)


def pins_with_role(catalog, lib_id: Optional[str], role: str) -> tuple[str, ...]:
    """Pad numbers on ``lib_id`` carrying ``role``, in declaration order
    (deterministic). Empty tuple under the same DON'T-FIRE conditions as
    :func:`pin_roles`; ``ValueError`` on an unknown role name.
    """
    _check_role(role)
    if not lib_id:
        return ()
    try:
        pads = catalog.pin_numbers(lib_id)
    except Exception:
        return ()
    return tuple(
        pad for pad in pads if role in pin_name_roles(catalog.pin_name(lib_id, pad))
    )
