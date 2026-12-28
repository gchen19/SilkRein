"""Connector ESD/EMC coverage check (SR-2590).

Every pin of an **external** connector is a path for a discharge into the
board. Nothing checked that such a pin reaches a protection part before it
reaches silicon: ``esd`` existed only as a spec role string and inside the
``usb_front_end`` motif, which *tolerates* a shared array on D+/D- but asserts
nothing about its absence.

For each external connector this pass classifies every pin and answers one
question per pin — *does its net reach a protection part, or carry a recorded
waiver?*

What counts as external
    Declared beats inferred, and the report says which, per connector
    (``basis``). Declared: the ``external`` / ``internal`` arguments, or an
    ``Interface`` property (``external`` | ``internal``) on the part. Inferred:
    the symbol / footprint / value / description names an interface that leaves
    the enclosure by construction (USB, RJ45, HDMI, barrel jack, audio jack,
    D-sub, card slot, terminal block). **Everything else is treated as
    internal and listed with the reason** — a generic header, a debug port, an
    FPC, a coaxial jack. Internal is the conservative default for *flagging*,
    not a verdict: read ``internal`` and declare what is wrong.

Pin classes
    ``ground`` and ``shield`` need nothing. ``power`` (VBUS, a rail) wants a
    TVS or a series fuse; missing is a **warning**. ``signal`` wants a TVS /
    ESD array / clamp; missing is an **error** when the walk below reaches a
    semiconductor, and ``no_victim`` (reported, not counted) when the net
    reaches no semiconductor — a USB-C CC line into a 5.1 k pulldown has no victim.

How far the walk goes
    Protection directly on the pin's net counts at hop 0. Protection reached
    only through a **series** part still counts, up to ``max_series_hops``
    (default 2): a two-pin resistor of at most 1 kΩ, an inductor, a ferrite
    bead, a fuse, or a common-mode choke. Each result carries ``hops`` and the
    ``via`` refs, so a clamp that sits behind the series element (on the IC
    side, where it is less effective) is visible as such. The walk never enters
    a ground or power net. A common-mode choke is crossed to *all* its other
    signal nets — stock symbols number the pins 1-4 without naming the pairs.

Recognition is deliberately auditable: every protection part found is listed
in ``protection_parts`` with what recognised it (``role``, ``library``,
``symbol``, ``value``, ``description``).

Where the strike goes
    A clamp counts only when it returns to ground (#855): when its symbol names a
    return pin (``GND``, ``VSS``, ``VN``, the common ``A`` of a diode array), that
    pin has to be on a ground net; otherwise one of its pins does. A pin on VBUS or
    another rail is a steering rail, never the return. A ground net is one named as
    such, or one a connector's ground or shield pin sits on, and it has to reach a
    part other than a test point. ``protection_parts[].return`` is ``ground``,
    ``open`` or ``not_ground``. A clamp with a named return pin that is not on
    ground is its own **error** in ``clamp_returns``, whatever else is on the line.

Does the clamp fit the line
    Each credited clamp carries a ``rating`` (#252,
    :mod:`~silkrein.analysis.analysis.clamp_rating`): its working voltage
    against the line's. The pin stays ``protected``; a misfit is its own finding
    in ``clamp_ratings``, counted in ``error_count`` / ``warning_count``, and
    one with an unknown voltage is counted in ``ratings_unchecked``.
"""
from __future__ import annotations

import re
from collections.abc import Iterable

from silkrein.analysis.analysis import clamp_rating
from silkrein.analysis.analysis.annotate import annotate
from silkrein.analysis.analysis.graph import NetGraph, _is_dnp
from silkrein.core.check_waivers import said_by

SERIES_RESISTOR_MAX_OHM = 1000.0
DEFAULT_MAX_SERIES_HOPS = 2
MAX_SERIES_HOPS_LIMIT = 4
#: The victim search crosses any two-pin passive (a 10 k series resistor does
#: not make the IC behind it immune), a little deeper than the protection walk.
_VICTIM_HOPS = 4

WAIVER_PROPERTY = "ESD_Waiver"
INTERFACE_PROPERTY = "Interface"

_GROUND_RE = re.compile(
    r"^(GND\w*|[ADPEC]GND\w*|VSS\w*|EARTH|CHASSIS|0V)$", re.IGNORECASE)
# Stricter than ``annotate.classify_net`` on purpose: that one accepts any name
# starting with ``V`` (``VSYNC``), which would downgrade a signal to a warning.
_RAIL_RE = re.compile(
    r"""^(\+.+
        | \d+V\d*(_\w+)? | \d+\.\d+V(_\w+)?
        | [AD]?V(CC|DD|EE|IN|OUT|BAT|BATT|BUS|SYS|REF|PP|AA|DDA|DDIO)\w*
        | VBAT\w* | BAT[T+]?\+? | DC_?IN )$""",
    re.IGNORECASE | re.VERBOSE)
_PIN_GROUND_RE = re.compile(r"^(GND\w*|[ADP]GND|VSS\w*|EP|0V)$", re.IGNORECASE)
#: Where a clamp's strike current leaves it, by the name of the pin.
_PIN_RETURN_RE = re.compile(r"^(GND\w*|[ADP]GND|VSS\w*|VN|V-|G|0V)$", re.IGNORECASE)
_CATHODE_RE = re.compile(r"^K\d*$", re.IGNORECASE)
#: Wider than ``_GROUND_RE``: a clamp may return to ``USB_GND`` or to a shield net.
_RETURN_NET_RE = re.compile(
    r"(^|[^A-Z])([ADPEC]?GND|SHIELD|SHLD|CHASSIS|EARTH)", re.IGNORECASE)
_PIN_CHASSIS_RE = re.compile(r"^(SH|SHLD|SHIELD\w*|SHELL|CHASSIS)$", re.IGNORECASE)
_PIN_SHIELD_RE = re.compile(
    r"^(SH|SHLD|SHIELD\w*|SHELL|CHASSIS|MP\d*|MH\d*|MOUNT\w*|S\d?|TAB)$",
    re.IGNORECASE)
_PIN_POWER_RE = re.compile(
    r"^(VBUS|VCC\w*|VDD\w*|VIN|VOUT|VBAT\w*|BAT\+?|V\+|\+\d+V\d*|\d+V\d*|PWR)$",
    re.IGNORECASE)

# --- "external" inference ---------------------------------------------------
# (pattern, reason). Matched against lib_id + footprint + value + description.
_EXTERNAL_PATTERNS: tuple[tuple[re.Pattern, str], ...] = tuple(
    (re.compile(p, re.IGNORECASE), why) for p, why in (
        (r"usb", "USB port"),
        (r"rj-?(45|11|12|9)\b|8p8c|ethernet|magjack", "RJ / Ethernet jack"),
        (r"hdmi|display.?port|\bdvi\b|\bvga\b", "video port"),
        (r"barrel|dc.?jack|power.?jack|jack.?dc", "DC power jack"),
        (r"audio.?jack|phone.?jack|\btrr?s\b|3\.5\s?mm|connector_audio",
         "audio jack"),
        (r"d-?sub|\bd[be]-?(9|15|25)\b|dsub", "D-sub"),
        (r"micro.?sd|sd.?card|sim.?card|card.?(slot|socket)|connector_card",
         "card slot"),
        (r"screw.?terminal|terminal.?block|terminalblock|pluggable|phoenix",
         "field-wiring terminal block"),
    ))
_INTERNAL_PATTERNS: tuple[tuple[re.Pattern, str], ...] = tuple(
    (re.compile(p, re.IGNORECASE), why) for p, why in (
        (r"jtag|\bswd\b|cortex.?debug|tag.?connect|debug|\bisp\b|\bicsp\b",
         "debug / programming header"),
        (r"\bffc\b|\bfpc\b|flex", "FPC / FFC (board-to-board)"),
        (r"mezzanine|board.?to.?board|\bb2b\b", "board-to-board"),
        (r"\bsma\b|\bbnc\b|u\.?fl|coax|\bmmcx\b|\bipex\b",
         "coaxial RF connector — declare external if it is a panel port"),
        (r"pinheader|pin.?header|pinsocket|conn_0\dx\d\d",
         "generic pin header / socket"),
    ))

# --- protection recognition -------------------------------------------------
_PROT_SYMBOL_RE = re.compile(
    r"^(D_TVS\w*|Varistor\w*|TVS\w*|ESD\w*)$", re.IGNORECASE)
_PROT_VALUE_RE = re.compile(
    r"""^(USBLC\d | TPD\d[ESF] | PRTR5V | PESD\d | ESD[A-Z]*\d | [LN]?ESD\d
        | SMAJ | SMBJ | SMCJ | SMF\d | P[46]KE | SP05\d | RCLAMP
        | NUP\d | SZNUP | IP42\d\d | D3V3 | CDSOT | CDNBS | SRV05 | TVS
        | PGB\d | CM12\d\d | ECMF | DT1240 | WE-TVS | PTVS )""",
    re.IGNORECASE | re.VERBOSE)
# Tight on purpose: "±15 kV ESD-protected RS-485 transceiver" must not match.
_PROT_DESC_RE = re.compile(
    r"""\bTVS\b | transient.voltage.suppress | \bvaristor\b | \bMOV\b
        | ESD.(protection.)?(diode|array|suppressor)
        | (diode|clamp).array""",
    re.IGNORECASE | re.VERBOSE)
_FUSE_SYMBOL_RE = re.compile(r"^(Fuse|Polyfuse)\w*$", re.IGNORECASE)
_FUSE_TEXT_RE = re.compile(r"\b(poly)?fuse\b|\bPTC\b|resettable", re.IGNORECASE)
_CMC_RE = re.compile(
    r"common.?mode|\bCMC\b|L_(Ferrite_)?Coupled|Filter_EMI_LL|^(ACM|DLW|WCM)\d",
    re.IGNORECASE)

_OHM_RE = re.compile(
    r"^\s*(\d+(?:\.\d+)?)\s*([RrkKmMΩ]?)\s*(\d*)\s*(?:Ω|ohms?)?\s*$")


def _ohms(value) -> float | None:
    """``"27R"`` → 27, ``"4k7"`` → 4700, ``"0"`` → 0; ``None`` when unparseable
    (an unparseable resistor is not crossed — unknown is never a pass)."""
    if value is None:
        return None
    m = _OHM_RE.match(str(value))
    if not m:
        return None
    whole, unit, frac = m.groups()
    mult = {"": 1.0, "R": 1.0, "r": 1.0, "Ω": 1.0, "k": 1e3, "K": 1e3,
            "m": 1e-3, "M": 1e6}[unit]
    num = float(f"{whole}.{frac}") if frac else float(whole)
    return num * mult


def _is_ground(net: str | None) -> bool:
    return bool(net) and bool(_GROUND_RE.match(net.rsplit("/", 1)[-1]))


def _is_rail(net: str | None) -> bool:
    return bool(net) and bool(_RAIL_RE.match(net.rsplit("/", 1)[-1]))


def _prefix(ref: str) -> str:
    return re.match(r"[A-Za-z]*", ref or "").group(0).upper()


def _symbol(comp: dict) -> str:
    return (comp.get("lib_id") or "").split(":", 1)[-1]


def _library(comp: dict) -> str:
    lib_id = comp.get("lib_id") or ""
    return lib_id.split(":", 1)[0] if ":" in lib_id else ""


def _text(comp: dict) -> str:
    props = comp.get("properties") or {}
    return " ".join(str(x) for x in (
        comp.get("lib_id"), comp.get("footprint"), comp.get("value"),
        comp.get("description"), props.get("ki_keywords")) if x)


def _prop(comp: dict, key: str) -> str | None:
    for k, v in (comp.get("properties") or {}).items():
        if str(k).lower() == key.lower() and v is not None:
            return str(v)
    return None


def _passive_kind(comp: dict) -> str | None:
    """``R`` | ``C`` | ``L`` | ``FB`` | ``F`` for a plain passive, else None."""
    sym, lib = _symbol(comp), _library(comp)
    if lib == "Device" or not lib:
        if _FUSE_SYMBOL_RE.match(sym):
            return "F"
        if re.match(r"^(FerriteBead|L_Ferrite)(_Small)?$", sym):
            return "FB"
        for kind in ("R", "C", "L"):
            if re.match(rf"^{kind}(_|$)", sym) and not _CMC_RE.search(sym):
                return kind
        if lib:
            return None
    pre = _prefix(comp.get("ref", ""))
    return {"R": "R", "C": "C", "L": "L", "FB": "FB", "F": "F"}.get(pre)


def _is_test_point(comp: dict) -> bool:
    return (_symbol(comp).lower().startswith("testpoint")
            or _prefix(comp.get("ref", "")) == "TP"
            or comp.get("role") == "test_pad")


def _is_connector(comp: dict) -> bool:
    if _is_test_point(comp):
        return False
    return (_library(comp).lower().startswith("connector")
            or comp.get("role") in ("connector", "edge_connector")
            or _prefix(comp.get("ref", "")) in ("J", "P", "CN", "CON"))


def _protection(comp: dict, pin_count: int) -> tuple[str, str] | None:
    """``(kind, recognised_by)`` when ``comp`` is a protection part.

    ``kind`` is ``fuse`` (series; counts for power pins only), ``esd_array``
    (three or more pins), ``varistor`` or ``tvs``.
    """
    sym, lib, value = _symbol(comp), _library(comp), str(comp.get("value") or "")
    desc = " ".join(str(x) for x in (
        comp.get("description"), (comp.get("properties") or {}).get("ki_keywords"))
        if x)
    passive = _passive_kind(comp)
    if passive in ("R", "C", "L", "FB"):
        return None
    if passive == "F" or (
            comp.get("role") == "protection" and _FUSE_TEXT_RE.search(_text(comp))):
        return "fuse", "symbol" if _FUSE_SYMBOL_RE.match(sym) else "refdes"
    by = None
    if comp.get("role") == "protection":
        by = "role"
    elif lib == "Power_Protection":
        by = "library"
    elif _PROT_SYMBOL_RE.match(sym):
        by = "symbol"
    elif _PROT_VALUE_RE.match(value) or _PROT_VALUE_RE.match(sym):
        by = "value"
    elif _PROT_DESC_RE.search(desc):
        by = "description"
    if by is None:
        return None
    if re.search(r"varistor|\bMOV\b", f"{sym} {desc}", re.IGNORECASE):
        return "varistor", by
    return ("esd_array" if pin_count >= 3 else "tvs"), by


def _classify_external(comp: dict) -> tuple[bool, str]:
    text = _text(comp)
    for rx, why in _INTERNAL_PATTERNS[:3]:      # debug/FPC/b2b win over "usb"
        if rx.search(text):
            return False, why
    for rx, why in _EXTERNAL_PATTERNS:
        if rx.search(text):
            return True, why
    for rx, why in _INTERNAL_PATTERNS[3:]:
        if rx.search(text):
            return False, why
    return False, ("no external-interface pattern matched — declare it "
                   "external if it leaves the enclosure")


#: One entry of the property: ``pins=reason | by name``.
_ENTRY = re.compile(r"(?P<pins>[^=]+)=(?P<reason>.*\S.*)\|\s*by\s+(?P<by>\S.*)", re.DOTALL)


def waiver_error(waivers) -> str | None:
    """Why ``waivers`` cannot be used: each must say who gives it and why."""
    if not isinstance(waivers or {}, dict):
        return "waivers must be a dict: {pin: {by, reason}}"
    bad = sorted(str(k) for k, w in (waivers or {}).items() if not said_by(w))
    return None if not bad else (
        f"a waiver must say who gives it and why, which {', '.join(bad)} does not: "
        f'{{"{bad[0]}": {{"by": "<name>", "reason": "<why>"}}}}')


def parse_waiver_property(text: str) -> tuple[dict[str, dict], list[str]]:
    """``"A5,B5=CC clamps are inside the PD controller | by A. Lee; SBU1=unused | by A. Lee"``
    → ``({"A5": {"by": "A. Lee", "reason": "..."}, "B5": ..., "SBU1": ...}, [])``. Keys are
    pin numbers or pin names, or ``*`` for the whole connector. An entry with no reason or no
    name is returned in the second list: it waives nothing."""
    out: dict[str, dict] = {}
    bad: list[str] = []
    for entry in filter(None, (e.strip() for e in (text or "").split(";"))):
        said = _ENTRY.fullmatch(entry)
        pins = [p for p in map(str.strip, said["pins"].split(",")) if p] if said else []
        if not pins:
            bad.append(entry)
        for pin in pins:
            out[pin] = {k: said[k].strip() for k in ("by", "reason")}
    return out, bad


def _named_return_pins(names: dict[str, str | None]) -> list[str]:
    """The pins a clamp's symbol names as its return, ``[]`` when it names none."""
    named = [p for p, n in names.items() if _PIN_RETURN_RE.match(n or "")]
    if named or len(names) < 3:
        return named
    anodes = [p for p, n in names.items() if (n or "").upper() == "A"]
    rest = [n or "" for p, n in names.items() if p not in anodes]
    common = len(rest) >= 2 and all(_CATHODE_RE.match(n) for n in rest)
    return anodes if common else []


def _is_open(net: str | None) -> bool:
    return net is None or net.lower().startswith("unconnected-")


class _Walker:
    def __init__(self, g: NetGraph, max_hops: int):
        self.g = g
        self.max_hops = max_hops
        self.pins: dict[str, list[tuple[str, str]]] = {}
        for (ref, pin), net in g.pin_to_net.items():
            self.pins.setdefault(ref, []).append((pin, net))
        self.prot: dict[str, tuple[str, str]] = {}
        #: clamp -> ``{"return": ground | open | not_ground, "pins": its named return pins}``
        self.returns: dict[str, dict] = {}
        for ref, comp in g.components.items():
            p = _protection(comp, len(self.pins.get(ref, ())))
            if p and not _is_connector(comp):
                self.prot[ref] = p
                self.returns[ref] = self._return_of(ref, comp)

    def _pin_names(self, ref: str, comp: dict) -> dict[str, str | None]:
        """Every pin of ``ref`` a name or a net is known for. A spec leaves an open pin
        out of its nets, so its graph carries the symbol's pins in ``pin_names``."""
        names = dict(comp.get("pin_names") or {})
        for pin, net in self.pins.get(ref, ()):
            for node in self.g.nodes_on(net):
                if node["ref"] == ref and str(node["pin"]) == pin:
                    names[pin] = _pin_name(node.get("pinfunction"), pin) or names.get(pin)
        return names

    def _returns_to_ground(self, net: str | None, own_ref: str) -> bool:
        if _is_open(net) or _is_rail(net):
            return False
        others = [n for n in self.g.nodes_on(net) if n["ref"] != own_ref
                  and not _is_test_point(self.g.components.get(n["ref"], {"ref": n["ref"]}))]
        if _is_ground(net) or _RETURN_NET_RE.search(net.rsplit("/", 1)[-1]):
            return bool(others)
        return any(
            _is_connector(self.g.components.get(n["ref"], {}))
            and (_PIN_GROUND_RE.match(name) or _PIN_CHASSIS_RE.match(name))
            for n in others
            for name in [_pin_name(n.get("pinfunction"), str(n["pin"])) or ""])

    def _return_of(self, ref: str, comp: dict) -> dict:
        names = self._pin_names(ref, comp)
        on = dict(self.pins.get(ref, ()))
        named = _named_return_pins(names)
        nets = [on.get(p) for p in named] or list(on.values())
        if any(self._returns_to_ground(n, ref) for n in nets):
            state = "ground"
        elif named and all(self._dead_end(n, ref) for n in nets):
            state = "open"
        else:
            state = "not_ground"
        return {"return": state, "pins": [
            {"pin": p, "name": names[p], "net": None if _is_open(on.get(p)) else on[p]}
            for p in sorted(named, key=_pin_sort)]}

    def _dead_end(self, net: str | None, own_ref: str) -> bool:
        """Open, or on a net that reaches nothing but test points."""
        return _is_open(net) or all(
            n["ref"] == own_ref
            or _is_test_point(self.g.components.get(n["ref"], {"ref": n["ref"]}))
            for n in self.g.nodes_on(net))

    def _series_far(self, ref: str, net: str, *, any_passive: bool) -> list[str]:
        """Nets on the far side of ``ref`` when it is a series element."""
        comp = self.g.components.get(ref, {})
        nets = [n for _, n in self.pins.get(ref, ())]
        far = sorted({n for n in nets if n != net})
        if _CMC_RE.search(f"{_symbol(comp)} {comp.get('value') or ''} "
                          f"{comp.get('description') or ''}") and len(nets) == 4:
            return far
        kind = _passive_kind(comp)
        if kind is None or len(nets) != 2 or len(far) != 1:
            return []
        if any_passive:
            return far
        if kind == "R":
            ohm = _ohms(comp.get("value"))
            return far if ohm is not None and ohm <= SERIES_RESISTOR_MAX_OHM else []
        return far if kind in ("L", "FB", "F") else []

    def reach(self, start: str, *, any_passive: bool, hops: int
              ) -> list[tuple[str, int, tuple[str, ...]]]:
        """``[(net, hop, via_refs)]`` reachable from ``start`` across series
        parts, breadth-first, never entering a ground net, and never entering
        a rail unless the walk started on one."""
        on_rail = _is_rail(start)
        seen = {start}
        order = [(start, 0, ())]
        i = 0
        while i < len(order):
            net, hop, via = order[i]
            i += 1
            if hop >= hops:
                continue
            for node in self.g.nodes_on(net):
                ref = node["ref"]
                if ref in via or (
                        ref in self.prot and self.prot[ref][0] != "fuse"):
                    continue
                for far in self._series_far(ref, net, any_passive=any_passive):
                    if far in seen or _is_ground(far) or (
                            _is_rail(far) and not on_rail):
                        continue
                    seen.add(far)
                    order.append((far, hop + 1, (*via, ref)))
        return order

    def protection_for(self, net: str, klass: str, own_ref: str
                       ) -> tuple[list[dict], list[str]]:
        """The protection ``net`` reaches, and the clamps on it that return nowhere."""
        found: list[dict] = []
        dead: list[str] = []
        for n, hop, via in self.reach(net, any_passive=False, hops=self.max_hops):
            for node in self.g.nodes_on(n):
                ref = node["ref"]
                if ref == own_ref or ref not in self.prot or ref in via:
                    continue
                kind, _ = self.prot[ref]
                if kind == "fuse" and klass != "power":
                    continue
                if _is_dnp(self.g.components[ref]):
                    continue
                if kind != "fuse" and self.returns[ref]["return"] != "ground":
                    dead.append(ref)
                    continue
                if not any(f["ref"] == ref for f in found):
                    found.append({"ref": ref, "kind": kind, "hops": hop,
                                  "via": list(via), "net": n})
        for row in found:
            if row["kind"] != "fuse":
                row["rating"] = self._rating(row, net, klass, own_ref)
        return found, sorted(set(dead), key=_pin_sort)

    def _rating(self, clamp: dict, net: str, klass: str, own_ref: str) -> dict:
        # Only ICs on the line itself: one behind a divider does not see it.
        direct = [] if klass == "power" else self.victims(net, own_ref, direct=True)
        return clamp_rating.rate(
            clamp_rating.clamp_vrwm(self.g.components[clamp["ref"]]),
            clamp_rating.line_voltage(self.g, [clamp["net"], net], direct, _is_rail))

    def victims(self, net: str, own_ref: str, *, direct: bool = False) -> list[str]:
        """Semiconductors ``net`` reaches through any passive chain, or with
        ``direct`` only through the series parts the protection walk crosses."""
        out: set[str] = set()
        for n, _, via in self.reach(net, any_passive=not direct,
                                    hops=self.max_hops if direct else _VICTIM_HOPS):
            for node in self.g.nodes_on(n):
                ref = node["ref"]
                comp = self.g.components.get(ref, {})
                if ref == own_ref or ref in via or ref in self.prot:
                    continue
                if _passive_kind(comp) or _is_test_point(comp) \
                        or _is_connector(comp) \
                        or _library(comp) == "Switch" \
                        or _prefix(ref) in ("SW", "H", "MH", "FID"):
                    continue
                out.add(ref)
        return sorted(out)


def _pin_name(raw: str | None, pin: str) -> str | None:
    """kicad-cli's netlist writes a pin shared by several pads as
    ``<name>_<pad>`` (``VBUS_A4``, ``Pin_3_3``); strip the pad back off."""
    if not raw:
        return None
    if raw.endswith(f"_{pin}") and len(raw) > len(pin) + 1:
        return raw[: -len(pin) - 1]
    return raw


def _pin_class(name: str | None, net: str, n_nodes: int) -> str:
    bare = name or ""
    if n_nodes <= 1 or net.lower().startswith("unconnected-"):
        return "unconnected"
    if _is_ground(net) or _PIN_GROUND_RE.match(bare):
        return "ground"
    if _PIN_SHIELD_RE.match(bare):
        return "shield"
    if _is_rail(net) or _PIN_POWER_RE.match(bare):
        return "power"
    return "signal"


def _pin_sort(pin: str):
    m = re.match(r"([A-Za-z]*)(\d*)(.*)", pin)
    return (m.group(1), int(m.group(2) or 0), m.group(3))


def _exposure(comp: dict, ref: str, ext: set, intl: set
              ) -> tuple[bool, str, str] | None:
    """``(is_external, basis, reason)`` for a connector, or ``None`` for a part
    this check has nothing to say about."""
    declared = (_prop(comp, INTERFACE_PROPERTY) or "").strip().lower()
    if ref in ext or ref in intl:
        return ref in ext, "declared", (
            "`external` argument" if ref in ext else "`internal` argument")
    if declared == "external" or (declared == "internal" and _is_connector(comp)):
        return declared == "external", "declared", f"`{INTERFACE_PROPERTY}` property"
    if _is_connector(comp):
        is_ext, why = _classify_external(comp)
        return is_ext, "inferred", why
    return None


def _return_detail(ref: str, value: str | None, net: str, back: dict) -> str:
    who = f"{ref} ({value})" if value else ref
    if not back["pins"]:
        return f"{who} is on {net} but has no pin on a ground net: it protects nothing"
    pins = [f"{p['name']} pin {p['pin']}" for p in back["pins"]]
    nets = sorted({p["net"] for p in back["pins"] if p["net"]})
    at = f"on {', '.join(nets)}" if nets else "not connected"
    if nets and back["return"] == "open":
        at += ", which reaches no other part"
    return (f"{who} is on {net} but its {', '.join(pins)} "
            f"{'is' if len(pins) == 1 else 'are'} not on a ground net ({at}): "
            f"it protects nothing")


def _rating_finding(ref: str, net: str, rating: dict) -> dict:
    """``{severity, detail}`` of one clamp rating; ``severity`` is None for a
    clamp that fits and for one that could not be checked."""
    vrwm, line, src = rating["vrwm_v"], rating["line_v"], rating["source"]
    if rating["verdict"] == "unchecked":
        need = []
        if vrwm is None:
            need.append("the clamp's working voltage (declare ratings.voltage_v, or a "
                        f"`{clamp_rating.VRWM_PROPERTY}` property)")
        if line is None:
            need.append("the line voltage (no rail name, pull-up or single IC supply gives it)")
        return {"severity": None, "detail": f"{ref} on net {net!r} not checked: "
                                            f"unknown {' and '.join(need)}"}
    told = (f"{ref} on net {net!r}: working voltage {vrwm:g} V ({src['vrwm']}) "
            f"on a {line:g} V line ({src['line']})")
    if rating["verdict"] == "below_line":
        # An IC's supply bounds the line, it does not state it.
        named = not src["line"].startswith("supply of")
        return {"severity": "error" if named else "warning",
                "detail": f"{told} — it conducts in normal operation"}
    if rating["verdict"] == "far_above_line":
        return {"severity": "warning",
                "detail": f"{told} — it clamps far too high to protect what is behind it"}
    return {"severity": None, "detail": told}


class _Report:
    """The lists a run accumulates, plus the waiver ledger
    (``key -> [{by, reason}, source, used]``)."""

    def __init__(self, waivers: dict[str, dict]):
        self.ledger: dict[str, list] = {
            k: [{f: v[f].strip() for f in ("by", "reason")}, "argument", False]
            for k, v in waivers.items()}
        self.malformed: list[dict] = []
        self.connectors: list[dict] = []
        self.internal: list[dict] = []
        self.unprotected: list[dict] = []
        self.waived: list[dict] = []
        self.no_victim: list[dict] = []
        #: ``(clamp, pin's net) -> row``: one finding however many pins share it
        self.ratings: dict[tuple[str, str], dict] = {}
        #: clamp -> row: a named return pin that is not on ground
        self.returns: dict[str, dict] = {}

    def take_dead_clamps(self, w: _Walker, pin: str, net: str, dead: list[str]) -> None:
        for ref in dead:
            back = w.returns[ref]
            if not back["pins"]:
                continue        # a clamp from line to line may have no return at all
            value = w.g.components[ref].get("value")
            row = self.returns.setdefault(ref, {
                "ref": ref, "value": value, "net": net, "pins": [],
                "return": back["return"], "return_pins": back["pins"],
                "severity": "error", "detail": _return_detail(ref, value, net, back)})
            row["pins"].append(pin)

    def take_ratings(self, w: _Walker, pin: str, net: str, prot: list[dict]) -> None:
        for clamp in prot:
            if "rating" not in clamp:
                continue
            row = self.ratings.setdefault((clamp["ref"], net), {
                "ref": clamp["ref"], "value": w.g.components[clamp["ref"]].get("value"),
                "net": net, "pins": [], **clamp["rating"],
                **_rating_finding(clamp["ref"], net, clamp["rating"])})
            row["pins"].append(pin)

    def take_property_waivers(self, ref: str, comp: dict) -> None:
        found, bad = parse_waiver_property(_prop(comp, WAIVER_PROPERTY) or "")
        want = "waives nothing: expected `pins=reason | by name`"
        self.malformed += [{"ref": ref, "entry": b, "detail": want} for b in bad]
        for key, why in found.items():
            self.ledger.setdefault(
                f"{ref}.{key}", [why, f"`{WAIVER_PROPERTY}` property", False])

    def judge(self, w: _Walker, ref: str, pin: str, name: str | None,
              net: str) -> dict:
        """One pin's row; files it under the right heading as a side effect."""
        klass = _pin_class(name, net, len(w.g.nodes_on(net)))
        row = {"pin": pin, "name": name, "net": net, "class": klass}
        where = {"ref": ref, "pin": pin, "name": name, "net": net}
        if klass in ("ground", "shield", "unconnected"):
            return {**row, "status": "not_required"}
        prot, dead = w.protection_for(net, klass, ref)
        self.take_dead_clamps(w, f"{ref}.{pin}", net, dead)
        if prot:
            self.take_ratings(w, f"{ref}.{pin}", net, prot)
            return {**row, "status": "protected", "protection": prot}
        victims = w.victims(net, ref) if klass == "signal" else []
        if klass == "signal" and not victims:
            self.no_victim.append(where)
            return {**row, "status": "no_victim"}
        keys = [f"{ref}.{pin}", f"{ref}.{name}", f"{ref}.*", f"net:{net}"]
        key = next((k for k in keys if k in self.ledger), None)
        if key:
            said, source, _ = self.ledger[key]
            self.ledger[key][2] = True
            self.waived.append({**where, "class": klass, **said,
                                "source": source, "key": key})
            return {**row, "status": "waived", "waiver": said}
        want = ("TVS / ESD array / clamp" if klass == "signal"
                else "TVS or series fuse")
        detail = (f"{ref} pin {pin}{f' ({name})' if name else ''} on net "
                  f"{net!r}: no {want} within {w.max_hops} series hop(s)")
        if victims:
            detail += f"; reaches {', '.join(victims)}"
        for clamp in dead:
            detail += "; " + _return_detail(
                clamp, w.g.components[clamp].get("value"), net, w.returns[clamp])
        self.unprotected.append({
            **where, "class": klass,
            "severity": "error" if klass == "signal" else "warning",
            "victims": victims, "detail": detail})
        return {**row, "status": "unprotected"}


def _bad_arguments(ext: set, intl: set, waivers: dict, max_series_hops) -> str | None:
    both = sorted(ext & intl)
    if both:
        return f"declared both external and internal: {both}"
    if not 0 <= int(max_series_hops) <= MAX_SERIES_HOPS_LIMIT:
        return f"max_series_hops must be 0..{MAX_SERIES_HOPS_LIMIT}"
    return waiver_error(waivers)


def check_connector_protection(
    graph: NetGraph,
    *,
    external: Iterable[str] | None = None,
    internal: Iterable[str] | None = None,
    waivers: dict[str, dict] | None = None,
    max_series_hops: int = DEFAULT_MAX_SERIES_HOPS,
) -> dict:
    """Run the check over ``graph``. See the module docstring for the rules.

    ``waivers`` maps ``"J1.A5"`` (pin number or pin name), ``"J1.*"`` or
    ``"net:USB_CC1"`` to ``{"by": who, "reason": why}``. Part-level waivers come from the
    connector's ``ESD_Waiver`` property (:func:`parse_waiver_property`).
    """
    ext, intl = set(external or ()), set(internal or ())
    waivers = waivers or {}
    error = _bad_arguments(ext, intl, waivers, max_series_hops)
    if error:
        return {"ok": False, "error": error}

    if not graph.net_tags:
        annotate(graph)                 # pull-up levels, for the clamp ratings
    w = _Walker(graph, int(max_series_hops))
    rep = _Report(waivers)
    test_points = 0
    for ref in sorted(graph.components, key=_pin_sort):
        comp = graph.components[ref]
        if _is_test_point(comp) and ref not in ext:
            test_points += 1
            continue
        exposure = _exposure(comp, ref, ext, intl)
        if exposure is None:
            continue
        is_ext, basis, reason = exposure
        head = {"ref": ref, "value": comp.get("value"),
                "lib_id": comp.get("lib_id"), "basis": basis, "reason": reason,
                "dnp": _is_dnp(comp)}
        pins = sorted(w.pins.get(ref, ()), key=lambda pn: _pin_sort(pn[0]))
        if not is_ext:
            rep.internal.append({**head, "pin_count": len(pins)})
            continue
        rep.take_property_waivers(ref, comp)
        names = {str(n["pin"]): n.get("pinfunction")
                 for net in {n for _, n in pins} for n in graph.nodes_on(net)
                 if n["ref"] == ref}
        rep.connectors.append({**head, "pins": [
            rep.judge(w, ref, pin, _pin_name(names.get(pin), pin), net)
            for pin, net in pins]})

    unused = [{"key": k, **v[0], "source": v[1],
               "detail": "matched no unprotected pin (protected already, "
                         "nothing to protect, or no such pin / net)"}
              for k, v in sorted(rep.ledger.items()) if not v[2]]
    protection_parts = [
        {"ref": ref, "value": graph.components[ref].get("value"),
         "kind": kind, "recognised_by": by,
         "shunts": w.returns[ref]["return"] == "ground" if kind != "fuse" else None,
         "return": w.returns[ref]["return"] if kind != "fuse" else None,
         "dnp": _is_dnp(graph.components[ref]),
         "nets": sorted({n for _, n in w.pins.get(ref, ())})}
        for ref, (kind, by) in sorted(w.prot.items(),
                                      key=lambda kv: _pin_sort(kv[0]))]
    ratings, returns = list(rep.ratings.values()), list(rep.returns.values())
    findings = [f["severity"] for f in (*rep.unprotected, *ratings, *returns)]
    return {
        "ok": True,
        "error_count": findings.count("error"),
        "warning_count": findings.count("warning"),
        "ratings_unchecked": sum(r["verdict"] == "unchecked" for r in ratings),
        "waived_count": len(rep.waived),
        "external_count": len(rep.connectors),
        "internal_count": len(rep.internal),
        "walk": {"max_series_hops": w.max_hops,
                 "series_resistor_max_ohm": SERIES_RESISTOR_MAX_OHM,
                 "crossed": ["resistor <= 1 kΩ", "inductor", "ferrite bead",
                             "fuse", "common-mode choke"],
                 "never_enters": ["ground", "power rail (from a signal pin)"]},
        "unprotected": rep.unprotected,
        "clamp_returns": returns,
        "clamp_ratings": ratings,
        "waived": rep.waived,
        "no_victim": rep.no_victim,
        "unused_waivers": unused,
        "malformed_waivers": rep.malformed,
        "connectors": rep.connectors,
        "internal": rep.internal,
        "protection_parts": protection_parts,
        "test_points_ignored": test_points,
        "unknown_refs": sorted((ext | intl) - set(graph.components)),
    }

