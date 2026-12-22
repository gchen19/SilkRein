"""BLE SoC + antenna design template: the radio corner of a Bluetooth product.

``ble_soc_antenna`` emits a buildable circuit_spec for one SoC (nRF52832,
QFN48) with its supply decoupling, DC/DC or LDO supply, 32 MHz and optional
32.768 kHz crystals, the vendor's two-element ANT-pin network, a 3-element pi
that ships as a straight-through (shunt pads not fitted, 0 ohm series) and the
antenna: a ceramic chip behind its evaluation-board tee, a U.FL connector, or
both behind a 0 ohm selector. Poses are not its business:
:func:`~silkroute.authoring.authoring.rf_frontend.plan_rf_frontend` turns the
spec into a placed RF block, and ``achieved["plan_args"]`` holds the arguments
it needs.

Every value carries where it came from. ``published`` rows agree with the
vendor's published reference table; ``verify`` rows (a value, an order or a pin
assignment) could not be confirmed when this was written and say so in the part's
``Provenance`` property, in ``achieved["values"]`` and in ``notes``. The antenna
tee is read from the chip-antenna catalog, so it follows the catalog, not a copy
of it.
"""
from __future__ import annotations

from silkroute.authoring.authoring.templates.errors import TemplateError

VERIFY = "verify against the vendor reference layout"

_C = "Capacitor_SMD:C_0402_1005Metric"
_L = "Inductor_SMD:L_0402_1005Metric"
_L0603 = "Inductor_SMD:L_0603_1608Metric"
_R = "Resistor_SMD:R_0402_1005Metric"

_PARAMS = {"soc", "antenna", "antenna_mpn", "dcdc", "lfxo", "board_size_mm"}
_ANTENNAS = ("ceramic", "ufl", "both")
#: KiCad land patterns that match a catalog body; a part outside this table has
#: no footprint here and is refused rather than drawn on another part's land.
_CHIP_LANDS = {
    "2450AT18A0100001E": "RF_Antenna:Johanson_2450AT18x100_2400-2500Mhz",
    "2450AT18B0100001E": "RF_Antenna:Johanson_2450AT18x100_2400-2500Mhz",
}

#: The 0.21 mm prepreg: 50 ohm comes out about as wide as an 0402 pad, so the
#: matching parts' pads are not wide, capacitive steps on a thinner line.
_STACKUP = "JLC04161H-7628"

_REF_TABLE = "nRF52832 product specification, reference circuitry, QFN48 (QFAA/QFAB)"
_PUBLISHED = f"published: {_REF_TABLE}"


def _socs() -> dict:
    return {
        "nrf52832": {
            "value": "nRF52832-QFAA", "symbol": "MCU_Nordic:nRF52832-QFxx",
            "footprint": "Package_DFN_QFN:QFN-48-1EP_6x6mm_P0.4mm_EP4.6x4.6mm",
            "ant_pin": "30", "ground": ["31", "45", "49"], "vdd": ["13", "36", "48"],
            "dec1": "1", "dec3": "33", "dec4": "46", "dcc": "47",
            "hfxo": ["34", "35"], "lfxo": ["2", "3"],
            "swdclk": "25", "swdio": "26", "reset": "24",
        },
    }


#: The SoC's neighbours, ``[dx, dy, rotation]`` from its centre at 0 degrees, y down:
#: each decoupler at its pin, the 32 MHz crystal beyond C3 (turned and lifted so that
#: XC1, XC2 and DEC3 get out of the radio side by side: 0.5 mm lower, a router leaves
#: one of them open), the DC/DC parts above DCC / DEC4, the 32.768 kHz crystal and the
#: header at the left. This is this template's own floorplan, not the vendor's artwork.
_SATELLITES = {
    "Y1": [5.6, -3.65, 90], "C1": [8.0, -2.95, 0], "C2": [5.05, -6.25, 90],
    "C7": [5.86, -0.98, 0], "C4": [2.75, -4.21, 180], "C9": [-2.9, -4.66, 90],
    "C10": [-1.0, -4.66, 90], "L3": [0.66, -5.2, 180], "L2": [-1.2, -6.6, 0],
    "C5": [-4.66, -2.35, 180], "Y2": [-5.2, 0.3, 90], "C11": [-7.41, -0.95, 180],
    "C12": [-7.41, 1.55, 180], "C8": [-2.2, 4.66, 270], "J1": [-13.0, -2.54, 0],
}


#: The RF row on the sheet: its start, a passive's half length, the gap between parts.
_ROW_X, _ROW_Y, _PIN, _STEP = 109.22, 33.02, 3.81, 10.16
#: The radio below that row and the DC/DC inductors, one above the other, beside it.
_SHEET = {"U1": (165.1, 116.84, 0), "L2": (223.52, 80.01, 0), "L3": (223.52, 95.25, 0)}


class _Bench:
    """Parts, nets and the provenance table, filled in one pass."""

    def __init__(self) -> None:
        self.parts: list[dict] = []
        self.values: dict[str, dict] = {}
        self._nets: dict[str, list] = {}

    def part(self, ref: str, value: str, symbol: str, footprint: str, purpose: str,
             source: str, **extra) -> None:
        self.parts.append({
            "ref": ref, "value": value, "symbol": symbol, "footprint": footprint,
            "purpose": purpose, "properties": {"Provenance": source}, **extra})
        self.values[ref] = {"value": value, "purpose": purpose, "source": source,
                            "verify": VERIFY in source, "dnp": bool(extra.get("dnp"))}

    def net(self, name: str, *nodes: str) -> None:
        self._nets.setdefault(name, []).extend(n.split(".") for n in nodes)

    def nets(self) -> list[dict]:
        return [{"name": k, "nodes": v} for k, v in self._nets.items()]


def _flag(params: dict, key: str, default: bool) -> bool:
    v = params.get(key, default)
    if not isinstance(v, bool):
        msg = f"parameter {key!r} must be true or false, got {v!r}"
        raise TemplateError(msg)
    return v


def _choice(params: dict, key: str, default: str, allowed) -> str:
    v = params.get(key, default)
    if not isinstance(v, str) or v.lower() not in allowed:
        msg = f"parameter {key!r} must be one of {sorted(allowed)}, got {v!r}"
        raise TemplateError(msg)
    return v.lower()


def _size(params: dict) -> list[float]:
    v = params.get("board_size_mm", [46.0, 20.0])
    ok = (isinstance(v, list | tuple) and len(v) == 2
          and all(isinstance(x, int | float) and not isinstance(x, bool) and 10 <= x <= 500
                  for x in v))
    if not ok:
        msg = f"parameter 'board_size_mm' must be [width, height] in 10..500 mm, got {v!r}"
        raise TemplateError(msg)
    return [float(v[0]), float(v[1])]


def _catalog_antenna(params: dict) -> tuple:
    """``(catalog entry, its evaluation-board tee, source to antenna)``."""
    from silkroute.em.openems.chip_antenna import resolve_entry
    from silkroute.em.openems.chip_matching import network_from_catalog

    mpn = params.get("antenna_mpn", "2450AT18A0100001E")
    if not isinstance(mpn, str):
        msg = f"parameter 'antenna_mpn' must be a part number, got {mpn!r}"
        raise TemplateError(msg)
    try:
        entry = resolve_entry(mpn)
    except (KeyError, ValueError) as exc:
        msg = f"antenna_mpn {mpn!r}: {exc}"
        raise TemplateError(msg) from exc
    if entry.mpn not in _CHIP_LANDS:
        msg = (f"antenna_mpn {entry.mpn}: no KiCad land pattern is mapped for this body; "
               f"supported: {sorted(_CHIP_LANDS)}")
        raise TemplateError(msg)
    net = network_from_catalog(entry)
    if net is None or net["topology"] != "tee":
        msg = f"antenna_mpn {entry.mpn}: the catalog records no series-shunt-series tee"
        raise TemplateError(msg)
    return entry, net["elements"]


def _supply(b: _Bench, soc: dict, *, dcdc: bool) -> None:
    for ref, pin, value in (("C8", soc["vdd"][0], "100nF"), ("C4", soc["vdd"][1], "100nF"),
                            ("C9", soc["vdd"][2], "4.7uF")):
        b.part(ref, value, "Device:C", _C, f"supply decoupling at U1 pin {pin}",
               f"{_REF_TABLE}; value and pin assignment: {VERIFY}",
               role="decoupling", decouples=f"U1.{pin}")
        b.net("VDD", f"{ref}.1", f"U1.{pin}")
        b.net("GND", f"{ref}.2")
    for ref, key, value in (("C5", "dec1", "100nF"), ("C7", "dec3", "100pF"),
                            ("C10", "dec4", "1uF")):
        name = key.upper()
        b.part(ref, value, "Device:C", _C, f"{name} regulator decoupling",
               f"{_REF_TABLE}; value: {VERIFY}",
               role="decoupling", decouples=f"U1.{soc[key]}")
        b.net(name, f"U1.{soc[key]}", f"{ref}.1")
        b.net("GND", f"{ref}.2")
    if dcdc:
        order = "10 uH on DCC, 15 nH on DEC4"
        b.part("L2", "10uH", "Device:L", _L0603, "DC/DC inductor, at least 50 mA DC",
               f"{_PUBLISHED}; order ({order}): {VERIFY}", role="passive")
        b.part("L3", "15nH", "Device:L", _L, "DC/DC high-frequency choke",
               f"{_PUBLISHED}; order ({order}): {VERIFY}", role="passive")
        b.net("DCC", f"U1.{soc['dcc']}", "L2.1")
        b.net("DCC_L", "L2.2", "L3.1")
        b.net("DEC4", "L3.2")


def _clocks(b: _Bench, soc: dict, *, lfxo: bool) -> None:
    b.part("Y1", "32MHz", "Device:Crystal_GND24", "Crystal:Crystal_SMD_2016-4Pin_2.0x1.6mm",
           "HFXO crystal, 2016 case", f"{_PUBLISHED}; pick a part with 8 pF load: {VERIFY}")
    b.net("XC1", f"U1.{soc['hfxo'][0]}", "Y1.1", "C1.1")
    b.net("XC2", f"U1.{soc['hfxo'][1]}", "Y1.3", "C2.1")
    b.net("GND", "Y1.2", "Y1.4", "C1.2", "C2.2")
    for ref in ("C1", "C2"):
        b.part(ref, "12pF", "Device:C", _C, "HFXO load capacitor",
               f"{_PUBLISHED}; re-derive for the crystal's own load capacitance",
               role="passive")
    if not lfxo:
        return
    b.part("Y2", "32.768kHz", "Device:Crystal", "Crystal:Crystal_SMD_3215-2Pin_3.2x1.5mm",
           "LFXO crystal, 3215 case", f"{_REF_TABLE}, optional part: {VERIFY}")
    for ref, net, pin, leg in (("C11", "XL1", soc["lfxo"][0], "1"),
                               ("C12", "XL2", soc["lfxo"][1], "2")):
        b.part(ref, "12pF", "Device:C", _C, "LFXO load capacitor",
               f"{_REF_TABLE}: {VERIFY}; re-derive for the crystal's load capacitance",
               role="passive")
        b.net(net, f"U1.{pin}", f"Y2.{leg}", f"{ref}.1")
        b.net("GND", f"{ref}.2")


def _soc_match_and_pi(b: _Bench, soc: dict) -> None:
    b.part("C3", "0.8pF", "Device:C", _C, "ANT-pin match, shunt",
           (f"{_REF_TABLE}; the 0.8 pF seen quoted is for the nRF52811: value, and which side "
            f"of L1: {VERIFY}"), role="passive")
    b.part("L1", "3.9nH", "Device:L", _L, "ANT-pin match, series",
           f"{_PUBLISHED}; other revisions print 3.3 nH with 1.0 pF: {VERIFY}",
           role="passive")
    b.net("RF_ANT_PIN", f"U1.{soc['ant_pin']}", "C3.1", "L1.1")
    tune = "tuning slot of this template, not a vendor part: set on the bench with a VNA"
    b.part("C13", "DNP", "Device:C", _C, "pi, shunt on the radio side", tune,
           role="passive", dnp=True)
    b.part("R1", "0R", "Device:R", _R, "pi, series", tune, role="passive")
    b.part("C14", "DNP", "Device:C", _C, "pi, shunt on the antenna side", tune,
           role="passive", dnp=True)
    b.net("RF_50", "L1.2", "C13.1", "R1.1")
    b.net("GND", "C3.2", "C13.2", "C14.2")


def _ceramic(b: _Bench, entry, tee: list[dict], src_net: str) -> list[str]:
    cite = (f"catalog: {entry.manufacturer} {entry.mpn} evaluation board; the vendor says "
            "the values on another board will differ")
    refs = []
    for el, (cap, ind) in zip(tee, (("C15", "L4"), ("C16", "L5"), ("C17", "L6")),
                              strict=True):
        ref = ind if el["kind"] == "L" else cap
        refs.append(ref)
        b.part(ref, el["label"].replace(" ", ""), f"Device:{el['kind']}",
               _L if el["kind"] == "L" else _C, f"antenna tee, {el['role']}",
               f"{cite} ({el['mpn']})", role="passive")
    b.net(src_net, f"{refs[0]}.1")
    b.net("RF_TEE", f"{refs[0]}.2", f"{refs[1]}.1", f"{refs[2]}.1")
    b.net("GND", f"{refs[1]}.2")
    b.net("ANT_FEED", f"{refs[2]}.2", "AE1.1")
    b.part("AE1", entry.mpn, "Device:Antenna_Chip", _CHIP_LANDS[entry.mpn],
           "2.4 GHz chip antenna; pin 2 is a solder anchor with no connection",
           f"catalog: {entry.manufacturer} {entry.mpn}")
    return refs


def _ufl(b: _Bench, net: str) -> None:
    b.part("J2", "U.FL", "Connector:Conn_Coaxial",
           "Connector_Coaxial:U.FL_Hirose_U.FL-R-SMT-1_Vertical",
           "50 ohm coaxial connector for an external antenna or a VNA",
           "KiCad library land for U.FL-R-SMT-1", role="connector")
    b.net(net, "J2.1")
    b.net("GND", "J2.2")


def _header(b: _Bench, soc: dict) -> None:
    b.part("J1", "SWD", "Connector_Generic:Conn_01x05",
           "Connector_PinHeader_1.27mm:PinHeader_1x05_P1.27mm_Vertical",
           "supply and SWD: VDD, SWDIO, SWDCLK, nRESET, GND",
           "pin order is this template's own", role="connector")
    b.net("VDD", "J1.1")
    b.net("SWDIO", f"U1.{soc['swdio']}", "J1.2")
    b.net("SWDCLK", f"U1.{soc['swdclk']}", "J1.3")
    b.net("nRESET", f"U1.{soc['reset']}", "J1.4")
    b.net("GND", "J1.5")


def _draw_rf_row(b: _Bench, series: list[str], shunts: dict[str, list[str]],
                 end: tuple[str, float, float]) -> None:
    """Pin the RF chain on the sheet as one row, radio side at the left, and what
    ``_SHEET`` lists around it.

    ``shunts[ref]`` hang on the wire left of ``ref`` (``""``: right of the last
    series part). ``end`` is the antenna symbol and its signal pin's offset."""
    pose: dict[str, tuple[float, float, float]] = dict(_SHEET)
    x = _ROW_X
    for ref in [*series, ""]:
        for hanger in shunts.get(ref, ()):
            pose[hanger] = (x, _ROW_Y + _PIN, 0)
            x += _STEP
        if ref:
            pose[ref] = (x + _PIN, _ROW_Y, 90)
            x += 2 * _PIN + _STEP
    pose[end[0]] = (x - end[1], _ROW_Y - end[2], 0)
    for part in b.parts:
        if part["ref"] in pose:
            sx, sy, rot = pose[part["ref"]]
            part["sch_at_mm"] = [round(sx, 2), round(sy, 2)]
            part["sch_rotation_deg"] = rot


def ble_soc_antenna(params: dict) -> dict:
    """Synthesize a BLE SoC with its matching network and antenna.

    Params (all optional): ``soc`` ("nrf52832"), ``antenna`` ("ceramic" |
    "ufl" | "both"), ``antenna_mpn`` (ceramic only, default 2450AT18A0100001E),
    ``dcdc`` (default True), ``lfxo`` (default True), ``board_size_mm``
    (default [46, 20], the antenna evaluation board's size).
    """
    extra = set(params) - _PARAMS
    if extra:
        msg = f"unknown parameter(s) {sorted(extra)}; allowed: {sorted(_PARAMS)}"
        raise TemplateError(msg)
    socs = _socs()
    soc_key = _choice(params, "soc", "nrf52832", set(socs))
    antenna = _choice(params, "antenna", "ceramic", set(_ANTENNAS))
    dcdc, lfxo = _flag(params, "dcdc", True), _flag(params, "lfxo", True)
    size = _size(params)
    if antenna == "ufl" and "antenna_mpn" in params:
        msg = "parameter 'antenna_mpn' applies to antenna='ceramic' or 'both', not 'ufl'"
        raise TemplateError(msg)
    soc = socs[soc_key]

    b = _Bench()
    b.part("U1", soc["value"], soc["symbol"], soc["footprint"], "Bluetooth LE SoC",
           "KiCad library symbol and land", role="mcu")
    b.net("GND", *(f"U1.{p}" for p in soc["ground"]))
    _supply(b, soc, dcdc=dcdc)
    _clocks(b, soc, lfxo=lfxo)
    _soc_match_and_pi(b, soc)
    chain = ["C3", "L1", "C13", "R1", "C14"]
    series, shunts = ["L1", "R1"], {"L1": ["C3"], "R1": ["C13"], "": ["C14"]}
    end = ("J2", -5.08, 0.0)
    entry = None
    if antenna == "ufl":
        b.net("RF_OUT", "R1.2", "C14.1")
        _ufl(b, "RF_OUT")
    else:
        entry, tee = _catalog_antenna(params)
        src = "RF_OUT"
        b.net("RF_OUT", "R1.2", "C14.1")
        if antenna == "both":
            pick = "selector: fit exactly one of R2 (chip antenna) and R3 (U.FL)"
            b.part("R2", "0R", "Device:R", _R, "selects the chip antenna", pick,
                   role="passive")
            b.part("R3", "0R", "Device:R", _R, "selects the U.FL connector", pick,
                   role="passive", dnp=True)
            b.net("RF_OUT", "R2.1", "R3.1")
            b.net("RF_CHIP", "R2.2")
            b.net("RF_UFL", "R3.2")
            _ufl(b, "RF_UFL")
            src = "RF_CHIP"
        first, middle, last = _ceramic(b, entry, tee, src)
        head = "R2" if antenna == "both" else first
        series += [*(["R2"] if antenna == "both" else []), first, last]
        shunts = {**shunts, "": [], head: ["C14"], last: [middle]}
        end = ("AE1", -2.54, 2.54)
    _draw_rf_row(b, series, shunts, end)
    _header(b, soc)
    return _finish(b, soc_key, antenna, entry, size, dcdc=dcdc, lfxo=lfxo, chain=chain)


def _finish(b: _Bench, soc_key: str, antenna: str, entry, size: list[float], *,
            dcdc: bool, lfxo: bool, chain: list[str]) -> dict:
    ant_ref = "J2" if antenna == "ufl" else "AE1"
    plan_args = {"antenna_ref": ant_ref, "soc_ref": "U1", "ant_pin": _socs()[soc_key]["ant_pin"],
                 "satellites": {r: p for r, p in _SATELLITES.items() if r in b.values}}
    if entry is not None:
        plan_args["antenna_mpn"] = entry.mpn
    unsure = sorted(r for r, v in b.values.items() if v["verify"])
    notes = [
        ("next: plan_rf_frontend(spec, **achieved['plan_args']), then build_project with "
         "the plan's spec and build_args, then route_rf_chain, then autoroute; the "
         "schematic's layout search takes minutes on this sheet, and "
         "lever_budget_seconds=1 skips it; "
         "without the plan nothing poses the antenna, its clearance or the RF chain"),
        f"not confirmed offline, {VERIFY}: {', '.join(unsure)} (see achieved['values'])",
        ("the pi ships straight through (C13, C14 not fitted, R1 0 ohm); the ANT-pin "
         "network and the pi depend on this board's stackup and copper, so tune them "
         "with a VNA"),
        (f"U1 pin 32 (DEC2) is left open, as is every GPIO: {VERIFY}. Load capacitors "
         "follow the fitted crystals: C = 2 * CL less the pin and trace capacitance of one "
         "side (12 pF for CL = 8 pF and 4 pF)"),
    ]
    if antenna == "both":
        notes.append("R2 and R3 are alternatives: fitting both loads the radio with two "
                     "antennas")
    if not dcdc:
        notes.append("LDO supply: DCC is left open, and firmware must keep the DC/DC "
                     "converter disabled")
    if not lfxo:
        notes.append("no 32.768 kHz crystal: firmware must select the RC or synthesized "
                     "low-frequency clock")
    return {
        "template": "ble_soc_antenna",
        "spec": {
            "parts": b.parts, "nets": b.nets(),
            "board": {"layers": 4, "size_mm": size, "fab_profile": "jlcpcb_4layer",
                      "fab_stackup": _STACKUP},
        },
        "achieved": {
            "soc": soc_key, "antenna": antenna,
            "antenna_mpn": entry.mpn if entry is not None else None,
            "dcdc": dcdc, "lfxo": lfxo, "tuning_slots": chain,
            "plan_args": plan_args, "values": b.values,
        },
        "notes": notes,
    }
