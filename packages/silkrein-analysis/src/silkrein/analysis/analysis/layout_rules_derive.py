"""The patch model and ``derive_layout_rules``: net-class assignment from the netlist, with the USB
heuristic.

Split out of :mod:`layout_rules` (SR-1682); re-exported there.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

from silkrein.analysis.analysis.graph import NetGraph
from silkrein.core.diff_pair_names import USB_DATA, find_diff_pairs

from .layout_rules_classes import (
    DIFF_PAIR_CLASS,
    DIFF_PAIR_USB_CLASS,
    GROUND_CLASS,
    HIGH_CURRENT_POWER_CLASS,
    POWER_CLASS,
    NetClassDefinition,
    _current_driven_class,
    _rail_is_high_current,
    _width_tier,
    default_class_template,
)
from .layout_rules_switcher import (
    SwitcherKeepout,
)

# --- patch model -----------------------------------------------------------


@dataclass
class NetClassAssignment:
    """One pattern→class mapping for ``netclass_patterns``.

    ``pattern`` is a literal net name (not a glob) — picked from the
    annotated ``NetGraph``, so every assignment corresponds to a net that
    actually exists. ``rationale`` explains why this net ended up in the
    class, for review.
    """
    pattern: str
    netclass: str
    rationale: str


@dataclass
class LayoutRulesPatch:
    """Reviewable patch for ``net_settings`` in a ``.kicad_pro`` file.

    ``classes`` holds every class the patch introduces plus the ``Default``
    class KiCad requires. ``assignments`` maps individual net names to
    classes via literal ``netclass_patterns`` entries.

    Call :func:`apply_layout_rules_to_pro` to merge this into an existing
    ``.kicad_pro`` file. The function returns a structural diff so agents
    can see exactly what changed.
    """
    classes: list[NetClassDefinition]
    assignments: list[NetClassAssignment]
    # Human-readable one-line summary per net, keyed by pattern. Useful for
    # printing a table in the MCP response without re-scanning assignments.
    rationale: dict[str, str] = field(default_factory=dict)
    # Diagnostic counts — how many nets the rules considered vs. classified.
    summary: dict[str, int] = field(default_factory=dict)
    # Phase 12d V1: switching-regulator keep-out *guidance* (not geometric
    # zones — see module docstring). Populated by attaching the result of
    # :func:`derive_switcher_keepouts`, or left empty for LDO-only designs.
    switcher_keepouts: list["SwitcherKeepout"] = field(default_factory=list)
    # #685: one record per net whose declared current replaced a name-derived
    # pair class: {net, partner, current_a, required_width_mm, netclass,
    # replaced, replaced_width_mm}.
    pair_overrides: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        """JSON-friendly projection for MCP responses."""
        return {
            "classes": [c.to_kicad_dict() for c in self.classes],
            "assignments": [
                {
                    "pattern": a.pattern,
                    "netclass": a.netclass,
                    "rationale": a.rationale,
                }
                for a in self.assignments
            ],
            "summary": dict(self.summary),
            "switcher_keepouts": [k.to_dict() for k in self.switcher_keepouts],
        }


# --- derivation ------------------------------------------------------------


def derive_layout_rules(
    graph: NetGraph,
    *,
    currents: Optional[dict[str, float]] = None,
    copper_thickness_m: float = 35e-6,        # pdn.DEFAULT_COPPER_THICKNESS_M (1 oz)
    external: bool = True,
    allowed_temp_rise_c: float = 10.0,        # pdn.DEFAULT_ALLOWED_TEMP_RISE_C
    ampacity_model: str = "ipc2221",
    fab_floor_mm: float = 0.0,
    held_pairs: frozenset[str] = frozenset(),
) -> LayoutRulesPatch:
    """Walk the annotated ``NetGraph`` and pick a net class per net.

    Class selection ladder (first match wins, most specific first):

    1. Ground nets → ``Ground`` class.
    2. High-current power rails (``+BATT``/``VBUS``/``+VDC``/``+VSYS``/``+5V``)
       → ``HighCurrent_Power``. Rationale: these carry the bulk load current
       in typical designs and benefit from wider traces + looser clearance.
    3. Other power rails → ``Power``.
    4. Differential pairs tagged by 12a's ``signal_class == "diff_pair"``
       → ``DiffPair_USB`` if the partner match came from a USB polarity
       token (``D+/D-``, ``DP/DM``, ``USB_D*``), else generic ``DiffPair``.
    5. Everything else stays on the ``Default`` class — no explicit
       assignment is written. This keeps the patch minimal; agents can add
       more classes (e.g. analog-sensitive signals) in later passes.

    **Current-driven width (Phase 16 B′.1).** ``currents`` maps a net name to
    the steady-state current it carries (amperes). For each net
    with a current, the track width is sized from the IPC-2221 ampacity curve
    (``trace_min_width_mm`` — the width that holds ΔT ≤ ``allowed_temp_rise_c``
    for that current on ``copper_thickness_m`` copper, ``external`` layer),
    floored by the net's name-based class width and ``fab_floor_mm`` and bucketed
    up to a shared ``Current_<w>mm`` class. This *overrides* the name-based class
    for that net — a 5 A rail gets a wide trace whatever its name. Power/ground
    nets *without* a current keep the name-based width but are flagged
    "current not specified" in their rationale (honest, not silently wrong).
    A net in a differential-pair class keeps it while that class is wide enough
    for the current (a data pair's milliamps never move it); a wider need replaces
    the class, which was only guessed from the name, and is recorded in
    ``pair_overrides`` (#685). ``held_pairs`` names nets or classes whose pair
    geometry the spec declared: those keep it.
    ``currents`` ``None``/empty ⇒ byte-identical to the name-based derivation.

    The patch always includes the ``Default`` class definition so callers
    can review (and tune) the baseline at the same time.
    """
    currents = currents or {}
    classes_used: dict[str, NetClassDefinition] = {
        "Default": default_class_template(),
    }
    assignments: list[NetClassAssignment] = []
    rationale: dict[str, str] = {}
    pair_overrides: list[dict] = []
    counts = {
        "total": 0,
        "ground": 0,
        "power_high_current": 0,
        "power": 0,
        "diff_pair_usb": 0,
        "diff_pair": 0,
        "default": 0,
        "unnamed_skipped": 0,
        "current_driven": 0,
        "width_not_current_verified": 0,
    }

    for net_name, tags in graph.net_tags.items():
        counts["total"] += 1

        # Skip unnamed / placeholder nets — they churn between netlist
        # exports and are invisible to the router anyway.
        if tags.kind == "unnamed" or not net_name or net_name.startswith("<unnamed"):
            counts["unnamed_skipped"] += 1
            continue

        cls: Optional[NetClassDefinition] = None
        why: str = ""

        if tags.kind == "ground":
            cls = GROUND_CLASS
            why = "ground net — wider track for copper pour integrity"
        elif tags.kind == "power":
            if _rail_is_high_current(net_name):
                cls = HIGH_CURRENT_POWER_CLASS
                voltage_hint = (
                    f" ({tags.voltage_nominal_v:g}V nominal)"
                    if tags.voltage_nominal_v is not None else ""
                )
                why = (
                    f"high-current rail{voltage_hint} — battery/USB supply, "
                    f"widen track + loosen clearance"
                )
                counts["power_high_current"] += 1
            else:
                cls = POWER_CLASS
                voltage_hint = (
                    f" ({tags.voltage_nominal_v:g}V)"
                    if tags.voltage_nominal_v is not None else ""
                )
                why = f"power rail{voltage_hint}"
                counts["power"] += 1
        elif tags.signal_class == "diff_pair":
            partner = tags.diff_partner or ""
            if any(_looks_like_usb(*pair) for pair in _pairs_of_line(graph, net_name)):
                cls = DIFF_PAIR_USB_CLASS
                why = f"USB diff pair (partner: {partner}) — 90Ω controlled impedance"
                counts["diff_pair_usb"] += 1
            else:
                cls = DIFF_PAIR_CLASS
                why = f"differential pair (partner: {partner})"
                counts["diff_pair"] += 1

        # Phase 16 B′.1: current-driven width overrides the name-based class for
        # any net whose current is known (a pair class yields only when it is too
        # narrow, #685). Power/ground rails without a current are flagged so the
        # name-based width is honestly "not current-verified".
        cur = currents.get(net_name)
        amp_w = 0.0
        if cur and cur > 0:
            from silkrein.analysis.analysis.pdn import (
                trace_min_width_mm,  # lazy: keeps numpy off the hot path
            )
            amp_w = trace_min_width_mm(
                cur, copper_thickness_m=copper_thickness_m, external=external,
                allowed_temp_rise_c=allowed_temp_rise_c, ampacity_model=ampacity_model)
        pair_cls = cls if cls in (DIFF_PAIR_CLASS, DIFF_PAIR_USB_CLASS) else None
        if amp_w > 0 and (pair_cls is None or _current_replaces_pair(
                net_name, pair_cls, amp_w, held_pairs)):
            base_w = cls.track_width if cls is not None else default_class_template().track_width
            tier = _width_tier(max(amp_w, base_w, fab_floor_mm))
            cls = classes_used.get(f"Current_{tier:.2f}mm") or _current_driven_class(tier)
            why = (f"carries {cur:g} A → ≥{amp_w:.3f} mm "
                   f"({ampacity_model.upper()} ΔT≤{allowed_temp_rise_c:g}°C); "
                   f"track {tier:.2f} mm")
            counts["current_driven"] += 1
            if pair_cls is not None:
                pair_overrides.append({
                    "net": net_name, "partner": tags.diff_partner, "current_a": cur,
                    "required_width_mm": amp_w, "netclass": cls.name,
                    "replaced": pair_cls.name, "replaced_width_mm": pair_cls.track_width})
        elif cls is not None and cls.name in (
            POWER_CLASS.name, GROUND_CLASS.name, HIGH_CURRENT_POWER_CLASS.name,
        ):
            why += " · width name-based (current not specified)"
            counts["width_not_current_verified"] += 1

        if cls is None:
            counts["default"] += 1
            continue

        if tags.kind == "ground":
            counts["ground"] += 1

        classes_used.setdefault(cls.name, cls)
        assignments.append(NetClassAssignment(
            pattern=net_name, netclass=cls.name, rationale=why,
        ))
        rationale[net_name] = why

    # Sort classes for deterministic output; put Default last since it's the
    # catch-all and humans read specific classes first.
    non_default = sorted(
        (c for c in classes_used.values() if c.name != "Default"),
        key=lambda c: (c.priority, c.name),
    )
    ordered_classes = non_default + [classes_used["Default"]]
    assignments.sort(key=lambda a: (a.netclass, a.pattern))

    return LayoutRulesPatch(
        classes=ordered_classes,
        assignments=assignments,
        rationale=rationale,
        summary=counts,
        pair_overrides=pair_overrides,
    )


def _current_replaces_pair(net_name: str, pair_cls: NetClassDefinition,
                           amp_w: float, held_pairs: frozenset[str]) -> bool:
    """#685 — a declared current beats a pair class guessed from the net's name when
    that class is too narrow for it, unless the spec declared the pair's geometry."""
    return (amp_w > pair_cls.track_width + 1e-9
            and net_name not in held_pairs and pair_cls.name not in held_pairs)


# --- USB detection heuristic ----------------------------------------------

#: What stands before the polarity in a USB data line: ``D``, or behind ``USB`` also ``USB_D_P``,
#: ``USB_DATA0+``, ``USB_D1_CONN_P`` and a hub's ``USB_DN1_P``. Not the ``TD`` of an Ethernet
#: ``TDP`` (#852).
_USB_LINE = re.compile(rf"{USB_DATA}$")
_USB_NAMED_LINE = re.compile(
    rf"{USB_DATA}(?:ATA|IFF|[PN](?=\d))?\d*(?:_(?!SS|TX|RX|CLK)[A-Z0-9]+)*_?$")
_USB_LEG = re.compile(rf"{USB_DATA}_?([-+PMN])", re.IGNORECASE)
#: The line is the whole name of the net or of KiCad's pin: ``DP``, ``Net-(U6-DP1)``.
_USB_ALONE = re.compile(rf"(?:^|\(.*-){USB_DATA}$")
#: Tokens that say another interface. In a net's own name one may sit inside a word:
#: ``REFCLK_D+``, ``GETH_D+``, ``SERDESLANE0_D+``, ``QSFPLANE0_D+`` are not USB (#984).
_INTERFACE_TOKENS = (r"PCIE|PE[TR][PN]?\d|SATA|HDMI|TMDS|LVDS|MIPI|[CD]SI|CAM\d*_|ETH|MDI|TRD|"
                     r"SGMII|XAUI|[TR]X\d*_D|CLK")
_OTHER_INTERFACE = re.compile(rf"{_INTERFACE_TOKENS}|LANE|RS-?4(?:85|22)", re.IGNORECASE)
#: In the sheet path ``LANE`` must not be the tail of ``Plane`` / ``Backplane`` (#984).
_OTHER_INTERFACE_SHEET = re.compile(
    rf"{_INTERFACE_TOKENS}|(?<!P)LANE|RS-?4(?:85|22)", re.IGNORECASE)


def _pairs_of_line(graph: NetGraph, net_name: str) -> list[tuple[str, str]]:
    """The net and its partner. A net that has its class from the other side of a series
    resistor has no partner of its own: the pairs on that side, if its name says that it is
    the data line (``PA12/USB_DP``) and not a pull-up's switch or an amplifier's feedback."""
    tags = graph.net_tags[net_name]
    if tags.diff_partner:
        return [(net_name, tags.diff_partner)]
    group = tags.logical_signal_group
    if not _USB_LEG.search(net_name):
        return []
    return [(name, t.diff_partner) for name, t in sorted(graph.net_tags.items())
            if group and t.logical_signal_group == group and t.diff_partner]


def _opposite_usb_legs(name_a: str, name_b: str) -> bool:
    """For two nets that a connector or the spec pairs and their names do not:
    ``Net-(U1-PA12/USB_DP)`` and ``Net-(U1-PA11/USB_DM)``."""
    a, b = _USB_LEG.search(name_a), _USB_LEG.search(name_b)
    return bool(a and b) and {a[1].upper(), b[1].upper()} in ({"+", "-"}, {"P", "M"}, {"P", "N"})


def _looks_like_usb(name_a: str, name_b: str) -> bool:
    """True if the diff-pair name pair hints at USB (as opposed to LVDS etc.).

    ``D+`` / ``D-`` and ``DP`` / ``DM`` are USB's own spellings. ``DP`` / ``DN`` is anybody's:
    without the word USB it is taken for USB only where nothing stands in front of it."""
    both = f"{name_a}|{name_b}".upper()
    leaves = [name.upper().rpartition("/")[2] for name in (name_a, name_b)]
    # The names have to differ in the polarity of a data line: ``DP1.TX0+`` is a DisplayPort
    # lane, and so is ``USB_DP1_TX_P``.
    differ = enumerate(zip(*leaves, strict=False))
    at = next((i for i, (a, b) in differ if a != b), 0)
    before, legs = leaves[0][:at], {leaf[at:at + 1] for leaf in leaves}
    if any("USB" in leaf for leaf in leaves):
        return bool(_USB_NAMED_LINE.search(before)) or (
            not find_diff_pairs([name_a, name_b]) and _opposite_usb_legs(*leaves))
    # A sheet called USB does not make every pair on it USB.
    on_usb_sheet = "USB" in both
    if _OTHER_INTERFACE.search("|".join(leaves)):
        return False
    if not on_usb_sheet and _OTHER_INTERFACE_SHEET.search(
            "|".join(name.upper().rpartition("/")[0] for name in (name_a, name_b))):
        return False
    if not find_diff_pairs([name_a, name_b]):
        return _opposite_usb_legs(*leaves)
    line = _USB_ALONE if legs == {"P", "N"} and not on_usb_sheet else _USB_LINE
    return bool(line.search(before))
