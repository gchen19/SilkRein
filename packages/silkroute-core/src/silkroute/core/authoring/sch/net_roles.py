"""One shared vocabulary for what a NET NAME means (SR-407 step 1).

Before this module the tree carried **four** overlapping "is it a rail?" tables and
**seven** near-duplicate ground-name sets, none of which agreed:

===========================================  ==========================================
``POWER_SYMBOLS`` (``sch/power_symbols.py``)  exact match, 10 names (+88 stock, SR-2263 OFF)
``RAIL_NET_NAMES`` (``sch/label_geometry.py``) 13 names + ``+``-prefix
``_POWER_NET_PREFIXES`` (``role_inference``)   prefix match, 6 stems
``_POWER_NAME_RE`` (``analysis/annotate.py``)  regex — the only one that knew ``VIN``
===========================================  ==========================================

The measured consequence (SR-407): ``power_symbol_for`` misses **171 of the 192**
net names on the vendor-extracted (``board``-dialect) fixtures — ``VIN`` ×13,
``VOUT`` ×12, ``SW`` ×8, ``FB`` ×6, ``BOOT`` ×4 — so every ``if power_symbol_for(net)``
false-trigger guard in the layer-2 templates is a **no-op** on exactly the fixtures
that carry 61% of the legibility-floor residue.

THE SPLIT THIS MODULE MAKES
---------------------------
``power_symbol_for`` was answering two unrelated questions at once. They are now
separate, because they have different right answers:

``is_ground_net(name)``
    "Does this net return current?" — for guards and scoring.
``is_power_net(name)``
    "Is this a supply rail?" — for guards and scoring. Broad, stem-aware.
``rail_role(name)``
    "Which regulator pin-role is this, and which channel?" — the shared stem
    table SR-400 asks for, so ``fb_divider`` / ``bootstrap_cap`` /
    ``compensation_network`` / ``multi_channel_repeat`` don't grow seven ad-hoc
    regexes between them.
``power_symbols.power_symbol_for(name)`` *(unchanged, stays where it is)*
    "Which ``power:*`` library symbol RENDERS this net?"

That last one reaches exactly what the stock library can DRAW, and no further:
KiCad 10's ``power`` library has **no** ``VIN`` / ``VOUT`` / ``PVIN`` / ``VSYS`` /
``VBAT`` symbol (verified against ``share/kicad/symbols/power.kicad_symdir`` — it
ships ``VCC VDD VDDA VDDF VAA VBUS VCCQ VCOM VDC VMEM VPP VS VEE VSS VSSA +BATT``
and the numbered ``+Nv`` rails, and that is all). SR-2263 tabled the 88 stock symbols
this vocabulary also calls a rail (``power_symbols.STOCK_POWER_NAMES``) behind
``STOCK_RAIL_GLYPHS``, OFF: ON, the glyphs it adds collide on the three solar
sheets (the knob's docstring has the corpus numbers), so ``+3V0`` / ``VBUS`` are
still drawn as labels and the answer still stops at 10 names. A net can be a genuine
power rail with no glyph to draw it with. Conflating the two is what made the guards
silently inert.

⚠ MIGRATION LANDMINE — READ BEFORE REWIRING ANY GUARD
-----------------------------------------------------
Substituting :func:`is_power_net` into an existing ``power_symbol_for`` guard is
**not** behaviour-preserving, and at least one live recognizer depends on the old
narrowness. ``fb_divider``'s top-leg discriminator is::

    elif not power_symbol_for(far):
        # Top leg: the IC's OWN driven output, NOT a named rail

Its top net *is* ``VOUT``/``VOUT1``. ``is_power_net("VOUT1")`` is ``True``, so a
blind substitution deletes every ``fb_divider`` match on the corpus. Each guard
has to be read for **which of the two questions it was actually asking** — that
is SR-407 step 3 (the shared "IC's own output" helper), not step 1. This module
adds the vocabulary; it rewires nothing.

LATENT BUG — FIXED (SR-412)
-------------------------
``label_geometry.bboxes_for_power_symbol_rotations`` used to pick the glyph's
extent direction from ``is_rail_net(net_name)`` while the glyph itself was
chosen from ``power_symbol_for`` — for ``VBAT`` / ``VBUS`` / ``VSYS`` /
``AVDD`` those two disagreed (rail-style **−Y** bbox for a ``power:GND``
fallback triangle that renders **+Y**), reserving keepout on the opposite
side of the anchor from where the glyph lands. Fixed by SR-412: whenever the
chosen lib_id is known the direction now comes from it
(``label_geometry.is_rail_glyph`` / ``occupancy.glyph_extent_table``); the
name heuristic survives only as the no-lib_id fallback. Still unreachable in
production until SR-407 step 4 widens the ``NetRender.POWER`` gate
(``glue.py`` gates on ``power_symbol_for``), but the geometry path is now
consistent ahead of that; see ``tests/test_label_geometry.py``.

Every name in the tables below is either (a) present in this repo's fixture
corpus, or (b) datasheet-verified in SR-404. Guesses are not welcome here — a
wrong stem silently mis-poses a real board.
"""
from __future__ import annotations

import re
from typing import Optional

__all__ = [
    "is_ground_net", "is_power_net", "rail_role", "role_stem", "channel_index",
    "GROUND_STEMS", "POWER_STEMS", "ROLE_STEMS",
]


# --------------------------------------------------------------------------
# Name decomposition
# --------------------------------------------------------------------------

# DOTALL: ``.`` stops at a line feed without it, so the pattern had no match on a
# name holding one and the caller died on a bare assert (SR-3554).
_SPLIT_RE = re.compile(r"^(?P<stem>.*?)(?P<index>\d*)$", re.DOTALL)


def _split(net_name: str) -> tuple[str, Optional[int]]:
    """``('BST1' → ('BST', 1))``; ``('GND' → ('GND', None))``.

    Trailing digits are the channel index on a multi-channel PMIC (``BST1``…
    ``BST4``). Names that are *all* digits (``"0"``, a common GND spelling) keep
    the whole string as the stem — ``"0"`` is a ground name, not channel 0 of an
    empty stem.
    """
    u = net_name.strip().upper()
    if not u or u.isdigit():
        return u, None
    m = _SPLIT_RE.match(u)
    if m is None:       # unreachable: the pattern is total — every string is a stem
        return u, None  # and an optional run of trailing digits (SR-3554)
    stem, idx = m.group("stem"), m.group("index")
    return stem, (int(idx) if idx else None)


def role_stem(net_name: str) -> str:
    """The net name with its channel index stripped: ``'VOUT3' → 'VOUT'``."""
    return _split(net_name)[0]


def channel_index(net_name: str) -> Optional[int]:
    """The trailing channel index, or ``None``: ``'BST2' → 2``, ``'BST' → None``."""
    return _split(net_name)[1]


# --------------------------------------------------------------------------
# Ground
# --------------------------------------------------------------------------

#: Reconciles the seven duplicate sets in ``boundary_score`` / ``spec_canon`` /
#: ``scorecard`` / ``layer0_invariants.legibility`` / ``opamp_difference`` /
#: ``decoupler_snap`` / ``connector_ic``. Measured: on the 801 distinct net names
#: in the corpus those sets differ nowhere — the only ground spellings present are
#: ``GND`` and ``GNDA``, which all seven agree on. The union is therefore a safe
#: reconciliation, and it closes one real gap: ``PGND1`` / ``PGND2`` (tps59124)
#: were classified as ground by NO existing table, because every one of them is an
#: exact match and none stripped the channel index.
GROUND_STEMS: frozenset[str] = frozenset({
    "GND", "AGND", "DGND", "PGND", "EGND", "CGND",
    "GNDA", "GNDD", "GNDS", "GNDPWR", "GNDREF",
    "VSS", "VSSA",
    "EARTH", "GROUND",
    "0",          # the SPICE/netlist spelling; kept for imported netlists
})

#: NOT here on purpose: ``VEE`` is a NEGATIVE SUPPLY, not a ground — it is the
#: op-amp family's lower rail. ``layer0_invariants/legibility.py:76`` counts it as
#: ground, which is wrong for a split-supply design where V+ / V- / GND are three
#: distinct nets. It lives in :data:`POWER_STEMS` instead. Called out so the
#: omission doesn't read as a transcription slip.


def is_ground_net(net_name: Optional[str]) -> bool:
    """True for a current-return net: ``GND``, ``AGND``, ``PGND2``, ``VSS``, ``0``.

    Channel-indexed spellings resolve (``PGND1`` → ``PGND``, ``GND0`` → ``GND``),
    which is the gap every old exact-match set left open on ``tps59124``.
    """
    if not net_name:
        return False
    return _split(net_name)[0] in GROUND_STEMS


# --------------------------------------------------------------------------
# Power rails
# --------------------------------------------------------------------------

#: Supply-rail stems. Split by provenance so the next person can tell a measured
#: name from an inherited one.
POWER_STEMS: frozenset[str] = frozenset({
    # --- already known to one of the four legacy tables ---------------------
    "VCC", "VDD", "VDDA", "VDDIO", "VDDQ", "VDDF", "VAA", "VEE",
    "VBUS", "VBAT", "VBATT", "VSYS", "AVDD", "DVDD", "IOVDD", "VCCQ",
    "VPP", "VCOM", "VDC", "VMEM", "VS", "AVCC", "AVREF", "VREF",
    # --- measured in this repo's board-dialect fixtures (SR-407) --------------
    # These are the ones no table knew, and they are 89% of the misses.
    "VIN", "PVIN", "AVIN", "VOUT", "VREG", "VDRV", "INTVCC", "REGN",
    "SYS", "PMID", "BAT", "V5IN", "V7V", "VPULL", "VPU", "BP", "VIN_PWR",
})

#: ``+3V3`` / ``+5V`` / ``-12V`` — any signed-numeric rail spelling.
_SIGNED_RAIL_RE = re.compile(r"^[+-]")

#: ``V5IN`` / ``V7V`` / ``V3P3`` — a bare ``V<digits>...`` supply spelling that
#: didn't get a ``+``. Deliberately requires a digit right after the ``V`` so it
#: cannot swallow signal nets like ``VSNS`` or ``VFB``.
_BARE_NUMERIC_RAIL_RE = re.compile(r"^V\d")


def is_power_net(net_name: Optional[str]) -> bool:
    """True for a supply rail — ``VIN``, ``PVIN2``, ``VOUT1``, ``+3V3``, ``VCC``.

    Ground is NOT a power net here (ask :func:`is_ground_net` for that); the two
    predicates are disjoint, which is what the ``_is_rail`` composite
    (``power_symbol_for(n) is not None and not _is_gnd(n)``) was open-coding in
    seven templates.

    ⚠ Broader than ``power_symbol_for``. See the module docstring's MIGRATION
    LANDMINE before substituting this into an existing guard.
    """
    if not net_name:
        return False
    u = net_name.strip().upper()
    if not u:
        return False
    if is_ground_net(u):
        return False
    if _SIGNED_RAIL_RE.match(u):
        return True
    stem, _ = _split(u)
    if stem in POWER_STEMS:
        return True
    return bool(_BARE_NUMERIC_RAIL_RE.match(stem))


# --------------------------------------------------------------------------
# Regulator pin-roles (SR-400's shared stem table)
# --------------------------------------------------------------------------

#: alias stem → canonical role. The vendor-naming spread SR-400 calls out, with the
#: boot/switch alphabets datasheet-verified in SR-404 across 14 parts.
#:
#: DELIBERATE OMISSIONS, each a measured trap:
#:   * ``SET`` (lt3045) is a **current-source** pin — a resistor to GND sets the
#:     output, it is not a divider tap. Calling it ``feedback`` would make
#:     ``fb_divider`` mis-pose a one-resistor "divider".
#:   * ``CB`` was a *guessed* bootstrap alias in an early draft of SR-404 and is
#:     explicitly flagged there as unverified. It stays out until a datasheet
#:     backs it.
#:   * ``PGFB`` (lt3045) is power-good feedback, not loop feedback.
ROLE_STEMS: dict[str, str] = {
    # switch node — SW/PH/LX/LL verified in SR-404; PHASE measured (tps59124 family)
    "SW": "switch", "PH": "switch", "LX": "switch", "LL": "switch",
    "PHASE": "switch",
    # bootstrap — BOOT/BST/VBST/HB/BOOST/BS verified in SR-404; BTST measured
    "BOOT": "boot", "BST": "boot", "VBST": "boot", "BTST": "boot",
    "HB": "boot", "BOOST": "boot", "BS": "boot",
    # loop feedback
    "FB": "feedback", "VFB": "feedback", "VSNS": "feedback", "GOSNS": "feedback",
    # loop compensation — N_COMP / COMP_RC are the internal R–C mid-nodes
    "COMP": "comp", "ITH": "comp", "VC": "comp",
    "N_COMP": "comp_mid", "COMP_RC": "comp_mid",
    # soft start
    "SS": "softstart", "SS_TR": "softstart", "TR": "softstart",
    # switching frequency
    "RT": "freq", "FSW": "freq", "FREQ": "freq",
    # power good / enable
    "PG": "pgood", "PGOOD": "pgood",
    "EN": "enable",
    # gate drive (external-FET controllers: tps59124)
    "DRVH": "gate_hi", "DRVL": "gate_lo",
}


def rail_role(net_name: Optional[str]) -> tuple[Optional[str], Optional[int]]:
    """``('BST2') → ('boot', 2)``; ``('VOUT') → (None, None)``.

    Returns ``(role, channel_index)``. ``role`` is ``None`` for anything that is
    not a recognised regulator pin-role — including supply rails, which are
    :func:`is_power_net`'s job, not a per-channel role.

    The channel index is what makes ``multi_channel_repeat`` (SR-402) cheap:
    grouping nets by ``(role, index)`` and keeping roles shared by ≥2 indices
    recovers the channel structure with no geometry at all.
    """
    if not net_name:
        return None, None
    stem, idx = _split(net_name)
    role = ROLE_STEMS.get(stem)
    # No role ⇒ no index either. ``+3V3`` decomposes to ``('+3V', 3)``, and
    # handing back a phantom "channel 3" would poison SR-402's ``(role, index)``
    # grouping the moment a rail slipped into the scan.
    return (role, idx) if role else (None, None)
