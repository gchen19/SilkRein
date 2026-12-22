"""Input side of the rule-layout experiments: what every pin, net and part IS, before anything is drawn.

    from enrich import enrich, infer, lint
    facts = infer(spec)             # {"pins": {"U1.5": {...}}, "nets": {...}, "parts": {...}}; each has conf + rule
    spec2, report = enrich(spec)    # connector-strip ICs get a role-sided box symbol (stock multi-unit / FET if one fits)
    hits = lint(spec)               # netlist-level electrical checks, no layout needed

Evidence order for a pin: declared (`part["pins"]`) > symbol pin name/type > net-name lexicon > topology. "Symbol" is the
part's own symbol or, for a connector strip, the stock KiCad symbol whose name starts with the part's VALUE, used only
if its pads and its ground/supply pins agree with the netlist.

Optional, backwards-compatible JSON on a part (any subset; overrides inference):
    "pins": {"5": {"name": "FB", "type": "input", "role": "feedback"}}
"""
from __future__ import annotations

import copy
import re
from collections import Counter, defaultdict, deque
from functools import cache, lru_cache
from pathlib import Path

import kit
from kit import SymbolCatalog, default_symbol_for, is_ground_net, is_power_net, sexpr

STOCK = Path("/usr/share/kicad/symbols")
ROLES = ("supply_in", "ground", "output", "feedback", "control", "switch", "bootstrap", "bias", "input",
         "bidirectional", "reset", "clock", "nc", "passive")
STRIP = re.compile(r"^Connector_Generic:Conn_(\d+)x(\d+)$")

# --- lexicon: pin-function names -------------------------------------------------------------------------------
# (regex on the normalised name, role, needs) - needs "reg": only on a regulator, "sig": only on a non-regulator.
_LEX = [(re.compile(rf"^(?:{rx})$"), role, need) for rx, role, need in (
    (r"[ADPSEC]?GND[ADSP]?\d*|GND(PWR|REF|DETECT)|VSSA?\d*|E?PAD|EP|SHIELD|MOUNTPIN|EARTH|0", "ground", ""),
    (r"N/?C\d*|DNC|TP|KEY", "nc", ""),
    (r"V?BOOST|BOOT|C?BOOT|V?BST|BTST|BS|HB", "bootstrap", "reg"),
    (r"SW[NP]?|LX|PH|PHASE|LL|VSW", "switch", "reg"),
    (r"PG|PGOOD|POK|RDY|INT|IRQ|ALERT|FAULT|FLT|STAT|FLAG|BUSY|LD_DET|UFP|POL|INACT|DISCH", "output", ""),
    (r"V?FB|PGFB|VSNS|VSENSE|SENSE|SNS|OUTS|VOSNS|GOSNS|ADJ|ISNS|CS[NP]", "feedback", "reg"),
    (r"N?(RST|RESET)N?|MR|MCLR|POR", "reset", ""),
    (r"XTAL\w*|XI|XO|XIN|XOUT|OSC\w*|HSE\w*|LSE\w*|CLK|CLKIN|CLKOUT|MCLK|S?CLK|SCK|SWCLK|DSCLK", "clock", ""),
    ((r"TR|SS|TRK|TRACK|COMP|ITH|VC|RT|FSW|FREQ|ILIM|IMON|ISET|VSET|SET|CV|CONT|TRIP|RSEL|CAP[PM+-]?\d?|CP[+-]?|"
     r"REF_RTN|CT|BIAS|TS|TS_BIAS|CC|LDOCAP|VREG|REGN|INTVCC|BP\d*|V7V|V5FILT|VDRV|TRIM|QOD|PMID"), "bias", "reg"),
    (r"VCAP|DEC|V?REF[+]?|COMP|CT|TRIM|CV|CONT", "bias", ""),
    (r"SDA|SCL|(PMB?_)?(CLK|DATA)|IO|GPIO|SWDIO|SWO|UPDI|I/O|DQ|D[+-]|DP|DM|US?B_D[PM+-]|CC[12]|SBU\d|P[A-K]|QSPI|SD",
     "bidirectional", ""),
    ((r"EN|ENABLE|UV|UVLO|CE|SHDN|ON|RUN|QON|MODE|SYNC|SEL|MSEL|PWM|CTRL|ADDR|TONSEL|WP|HOLD|N?CS|CSN|BOOT0|BOOTSEL|"
     r"FC|LV|CHG|CHG_HI|PWR_EN|AD0"), "control", ""),
    (r"SS|S0|LE|OE", "control", "sig"),
    (r"[PAS]?VIN|VI|IN|V5IN|VIN_PWR|VBUS|AUX", "supply_in", "reg"),
    (r"A?VCC[AIOQ]*|A?VDD[AIOQF]*|[AD]VDD|IOVDD|VBUS|VBAT|VAA|VS|V[+]|V-|VEE|VTREF|[PAS]?VIN|V5IN", "supply_in", ""),
    (r"V?OUT|VO|SYS|LDO|BAT|DRV[HL]|GATE|[HL]O|GDR", "output", "reg"),
    (r"\w*OUT|Q|QN|Y|DOUT|SDO|MISO|TXD?|DSO|TDO", "output", ""),
    (r"[-+]|IN[NP+-]?|DIN|SDI|MOSI|RXD?|AIN|TRIG|THRE?S|DSI|TDI|SIG|THR|A|B|\w*IN|G", "input", ""),
)]
_TYPE = {"input": "input", "output": "output", "open_collector": "output", "power_out": "output", "bidirectional":
         "bidirectional", "tri_state": "output", "no_connect": "nc"}


def _norm(name: str) -> str:
    return re.sub(r"[~{}\s]", "", str(name or "")).upper()


def _split(u: str) -> tuple[str, int]:
    m = re.match(r"^(.*?[^\d])(\d+)$", u)
    return (m[1], int(m[2])) if m else (u, 0)


def name_role(name: str, reg: bool) -> tuple[str, float] | None:
    """(role, exactness) of a pin-function name; exactness 1 whole name, .85 one part of A/B, .6 a word in A_B_C."""
    u = _norm(name)
    if not u or u == "~":
        return None

    def one(t):
        for rx, role, need in _LEX:
            if (need == "reg" and not reg) or (need == "sig" and reg):
                continue
            if rx.match(t) or rx.match(_split(t)[0]):
                return role
        return None
    r = one(u) or one(re.sub(r"(_N|N|#)$", "", u))
    if r:
        return r, 1.0
    for t in u.split("/"):
        if "/" in u and one(t):
            return one(t), .85
    words = [w for w in u.split("_") if w not in ("N", "P")]
    if "_" in u:
        for w in reversed(words):
            if one(w):
                return one(w), .6
    return None


# --- the netlist, indexed --------------------------------------------------------------------------------------
class Net:
    """Nets, pads, symbol pins and two-pin parts of one spec."""

    def __init__(self, spec):
        self.spec = spec
        self.parts = {str(p["ref"]): p for p in spec.get("parts", [])}
        self.nets = {n["name"]: [(str(r), str(p)) for r, p in n.get("nodes", [])] for n in spec.get("nets", [])}
        self.driver = {n["name"]: tuple(str(n["driver"]).rsplit("/", 1)) for n in spec.get("nets", []) if n.get("driver")}
        self.net_of = {q: n for n, qs in self.nets.items() for q in qs}
        self.pads = defaultdict(dict)
        for (r, p), n in self.net_of.items():
            self.pads[r][p] = n
        self.lib, self.sym, self.sym_src = {}, {}, {}
        for r, p in self.parts.items():
            lib = p.get("symbol") or default_symbol_for(r, p.get("footprint") or "")
            self.lib[r], self.sym_src[r] = lib, "symbol"
            self.sym[r] = _symbol_pins(lib, (spec.get("_lib_symbols") or {}).get(lib))
        for r in self.parts:
            if self.is_strip(r):
                stock = stock_match(str(self.parts[r].get("value") or ""), self.pads[r], self.strip_pads(r))
                self.sym[r], self.sym_src[r] = ({}, "none") if not stock else (_symbol_pins(stock), f"stock {stock}")
                if stock:
                    self.lib[r] = stock
        self.two = {r: tuple(self.pads[r].get(p) for p in self._two_pads(r)) for r in self.parts if self._two_pads(r)}

    def is_strip(self, r):
        lib = self.parts[r].get("symbol") or default_symbol_for(r, self.parts[r].get("footprint") or "")
        return bool(STRIP.match(lib)) and r[0].upper() not in "JPXT"

    def strip_pads(self, r):
        lib = self.parts[r].get("symbol") or default_symbol_for(r, self.parts[r].get("footprint") or "")
        m = STRIP.match(lib)
        return [str(i) for i in range(1, int(m[1]) * int(m[2]) + 1)]

    def kind(self, r) -> str:
        """R C L FB D LED Y SW (two-pin), Q, IC, J, TP."""
        lib = self.lib[r].split(":")[-1]
        for rx, k in ((r"^R(_|$)|^R_Pot", "R"), (r"^C(_|$)|^CP", "C"), (r"^L(_|$)", "L"), (r"^FerriteBead", "FB"),
                      (r"^LED", "LED"), (r"^D(_|$)|^1N|^BAT|^MBR", "D"), (r"^Crystal", "Y"), (r"^SW_", "SW"),
                      (r"^Q_", "Q"), (r"^TestPoint", "TP")):
            if re.match(rx, lib):
                return k
        if self.lib[r].startswith(("Transistor_", "Diode:")):
            return "Q" if self.lib[r][0] == "T" else "D"
        if self.lib[r].startswith(("Connector", "DBG", "BDM")) and not self.is_strip(r):
            return "J"
        return {"Q": "Q", "J": "J", "P": "J"}.get(r[0].upper(), "IC")

    def _two_pads(self, r):
        s = self.sym[r]
        return tuple(s) if len(s) == 2 and self.kind(r) in ("R", "C", "L", "FB", "D", "LED", "Y", "SW") else ()

    def hang(self, net, kinds=None):
        """[(ref, other net)] of the two-pin parts on a net."""
        return [(r, b if a == net else a) for r, (a, b) in self.two.items()
                if net in (a, b) and a != b and (kinds is None or self.kind(r) in kinds)]


@cache
def _symbol_pins(lib: str, block: str | None = None) -> dict:
    """{pad: (name, type, unit)}; {} when the symbol cannot be found."""
    cat = SymbolCatalog(preloaded={lib: block} if block else {})
    try:
        cat.ensure(lib)
    except LookupError:
        try:
            cat = SymbolCatalog(preloaded={lib: kit._golden_symbol(lib)})
            cat.ensure(lib)
        except LookupError:
            return {}
    return {p: (cat.pin_name(lib, p) or "", cat.pin_type(lib, p), cat.pin_unit(lib, p)) for p in cat.pin_numbers(lib)}


@lru_cache(maxsize=1)
def _stock_index() -> dict:
    out = defaultdict(list)
    for f in sorted(STOCK.glob("*.kicad_sym")):
        for m in re.finditer(r'^\t\(symbol "([^"]+)"', f.read_text(errors="replace"), re.MULTILINE):
            out[re.sub(r"[^A-Z0-9]", "", m[1].upper())[:5]].append(f"{f.stem}:{m[1]}")
    return out


def stock_match(value: str, pads: dict, drawn: list[str], clash: list | None = None) -> str | None:
    """Stock symbol named after the part's value whose pads cover the wired ones and whose rails agree, else None.
    A candidate that fits except for its rails is appended to `clash` as (symbol, [pads that disagree])."""
    key = re.sub(r"[^A-Z0-9]", "", value.upper())
    if len(key) < 5 or not re.search(r"\d{2}", key):
        return None
    best = None
    for lib in _stock_index().get(key[:5], ()):
        name = re.sub(r"[^A-Z0-9]", "", lib.split(":")[1].upper())
        volts = re.fullmatch(r"([A-Z]+\d+)(\d)(\d)", key)             # MCP1700-3.3 -> MCP1700x-330xxTT
        if not (name.startswith(key) or (volts and re.match(rf"{volts[1]}X?{volts[2]}{volts[3]}0", name))):
            continue
        pins = _symbol_pins(lib)
        if not set(pads) <= set(pins) or abs(len(pins) - len(drawn)) > 1:
            continue
        ok, bad = 0, []
        for p, net in pads.items():
            nm, ty, _u = pins[p]
            gnd = (name_role(nm, True) or ("",))[0] == "ground" or _norm(nm) == "V-"
            sup = ty in ("power_in", "power_out") and not gnd
            ok += gnd == is_ground_net(net)
            if (gnd and rail_sign(net) == 1) or (sup and is_ground_net(net)):
                bad.append((p, nm, net))
        if bad and clash is not None and ok >= len(pads) - 2:
            clash.append((lib, bad))
        if bad or ok < len(pads) - 1:
            continue
        score = (ok, -abs(len(pins) - len(drawn)), -len(name))
        if best is None or score > best[0]:
            best = (score, lib)
    return best[1] if best else None


# --- net level facts from names --------------------------------------------------------------------------------
def rail_sign(net: str | None) -> int:
    """+1 positive rail, -1 negative rail, 0 ground, None (not a rail) - from the name alone."""
    if not net:
        return None
    u = _norm(net)
    if is_ground_net(u):
        return 0
    if re.match(r"^(-\d|VEE|V-$|VNEG|-V)", u):
        return -1
    if u == "V+" or (is_power_net(u) and u[0] != "-") or re.match(r"^[+]?(VIN|VDD|VCC|PVIN|VOUT|VBUS)[_-]", u):
        return 1
    return None


def rail_volts(net: str) -> float | None:
    m = re.search(r"(\d+)V(\d*)", _norm(net))
    return float(f"{m[1]}.{m[2] or 0}") if m else None


# --- inference -------------------------------------------------------------------------------------------------
def infer(spec: dict, _net: Net | None = None) -> dict:
    n = _net or Net(spec)
    pins, reg = {}, {}
    ics = [r for r in n.parts if n.kind(r) == "IC"]
    for r in ics:
        reg[r] = _is_regulator(n, r)
    for r in n.parts:
        k = n.kind(r)
        declared = n.parts[r].get("pins") or {}
        for pad in sorted({*n.sym[r], *n.pads[r], *map(str, declared), *(n.strip_pads(r) if n.is_strip(r) else ())},
                          key=_padkey):
            net, sym = n.pads[r].get(pad), n.sym[r].get(pad)
            d = declared.get(pad) or {}
            f = {"net": net, "name": d.get("name") or (sym[0] if sym else ""), "type": sym[1] if sym else "passive",
                 "name_source": "declared" if d.get("name") else n.sym_src[r] if sym and sym[0] else "none"}
            if k == "IC":
                f["role"], f["conf"], f["rule"] = _pin_role(n, r, pad, f, reg[r], sym)
            elif k == "Q":
                f["role"] = "input" if _norm(f["name"]) in ("G", "B") else "passive"
                f["conf"], f["rule"] = (.95, "symbol:transistor") if sym else (.3, "default:transistor pin unknown")
            elif k == "J":
                nr = name_role(f["name"], False) if not re.match(r"^PIN_|^P?\d+$", _norm(f["name"])) else None
                nn = "ground" if is_ground_net(net) else "supply_in" if rail_sign(net) else None
                f["role"], f["conf"], f["rule"] = ((nr[0], .8, "symbol:name") if nr else (nn, .7, "net:rail") if nn else
                                                   ("bidirectional", .3, "default:connector") if net else
                                                   ("nc", .9, "unconnected"))
            else:
                f["role"], f["conf"], f["rule"] = "passive", .95, f"part:{k}"
            if d.get("role"):
                f["role"], f["conf"], f["rule"] = d["role"], 1.0, "declared"
            if d.get("type"):
                f["type"] = d["type"]
            pins[f"{r}.{pad}"] = f
    _flow(n, pins)
    for r in ics:                                                   # EN tied to VIN looks like a second VIN pad: say so
        byname = [f for p in n.pads[r] if (f := pins[f"{r}.{p}"])["rule"].startswith("net:") and f["role"] == "supply_in"]
        for f in byname:
            if sum(g["net"] == f["net"] for g in byname) > 1:
                f["conf"], f["rule"] = .65, f["rule"] + "; several unnamed pads here, one may be an enable"
    for q, f in pins.items():
        r = q.rsplit(".", 1)[0]
        if n.is_strip(r) and f["name_source"] == "none":
            f["name"], f["name_source"] = _strip_name(n, f, n.kind(r))
    if any(n.is_strip(r) and n.kind(r) == "Q" for r in n.parts):
        _strip_transistors(n, pins)
    nets = _net_classes(n, pins, reg)
    return {"pins": pins, "nets": nets, "parts": _part_roles(n, pins, nets, reg)}


def _padkey(p):
    m = re.match(r"^([A-Za-z]*)(\d*)", p)
    return (m[1], int(m[2] or 0), p)


def _is_regulator(n: Net, r) -> bool:
    if n.lib[r].startswith(("Regulator_", "Power_Management", "Reference_Voltage")):
        return True
    if n.lib[r].startswith(("Amplifier", "Comparator", "Timer", "MCU", "74", "Interface")):
        return False
    names = {_split(_norm(x))[0] for x in [*(s[0] for s in n.sym[r].values()), *n.pads[r].values(),
                                           *((d or {}).get("name", "") for d in (n.parts[r].get("pins") or {}).values())]}
    if names & {"SW", "LX", "PH", "BST", "VBST", "BTST", "INTVCC", "PVIN", "LL", "VFB"}:
        return True
    pos = {x for x in n.pads[r].values() if rail_sign(x) == 1}
    if len(pos) >= 2 and len(n.pads[r]) <= 12:                 # two different positive rails on a small part
        return True
    return bool(names & {"VIN", "IN", "VI"} and names & {"VOUT", "OUT", "VO"} and "FB" in names)


def _inductor_to_switch(n: Net, r, net) -> bool:
    """`net` is the far side of an inductor whose near side is a switch-like net of this IC."""
    sw = {x for x in n.pads[r].values() if x and (name_role(x, True) or ("",))[0] == "switch"}
    sw |= {x for p, x in n.pads[r].items() if (n.sym[r].get(p) or ("",))[0] and
           (name_role(n.sym[r][p][0], True) or ("",))[0] == "switch"}
    return any(o in sw for _l, o in n.hang(net, ("L",)))


def _pin_role(n: Net, r, pad, f, reg, sym):
    net, name = f["net"], f["name"]
    src = "declared:name" if f["name_source"] == "declared" else f"{n.sym_src[r].split()[0]}:name"
    nr = name_role(name, reg)
    if sym is None and net is None and not name:
        return "nc", .6, "unconnected, no name"
    if nr or (sym and sym[1] in _TYPE):
        role, conf, rule = (nr[0], .95 * nr[1], f"{src} {name!r}") if nr else (_TYPE[sym[1]], .85, f"symbol:type {sym[1]}")
        typ = sym[1] if sym else ""
        if nr and typ in ("input", "output", "open_collector") and nr[1] < 1 and _TYPE[typ] != role and \
                role in ("input", "output", "bidirectional"):
            role, conf, rule = _TYPE[typ], .85, f"symbol:type {typ}"
        if role == "bias" and typ == "output" and reg is False:
            role, rule = "output", "symbol:type output"
        if role == "output" and typ in ("power_in", "input") and _norm(name) not in ("DISCH",) and not reg:
            role, rule = "input", f"symbol:type {typ}"
    elif sym and sym[1] == "power_in" and net:
        role, conf, rule = ("ground" if is_ground_net(net) else "supply_in"), .85, "symbol:type power_in"
    else:
        role, conf, rule = _role_from_net(n, r, net, reg)
    return _context(n, r, net, reg, role, conf, rule, name)


def _role_from_net(n: Net, r, net, reg):
    if net is None:
        return "nc", .6, "unconnected"
    if is_ground_net(net):
        return "ground", .9, "net:ground name"
    nr = name_role(net, reg)
    pos = sorted({x for x in n.pads[r].values() if rail_sign(x) == 1 and rail_volts(x)}, key=rail_volts)
    if rail_sign(net) == 1 and reg and len(pos) == 2 and not n.hang(net, ("L",)):    # two rails with a voltage: step-down
        return ("supply_in", .7, "topology:higher rail in") if net == pos[1] else ("output", .7, "topology:lower rail out")
    if nr and nr[1] == 1:
        return nr[0], .8, f"net:name {net!r}"
    if rail_sign(net) is not None:
        return "supply_in", .75, "net:rail name"
    if nr:
        return nr[0], .55, f"net:word in {net!r}"
    if {n.kind(x) for x, _p in n.nets[net]} & {"Y"}:
        return "clock", .75, "topology:crystal"
    hang = n.hang(net)
    if hang and all(is_ground_net(o) for _x, o in hang) and reg:
        return "bias", .5, "topology:only parts to ground"
    return "bidirectional", .25, "default:signal of unknown direction"


def _context(n: Net, r, net, reg, role, conf, rule, name=""):
    """Corrections that need the neighbourhood, for a role found from a name."""
    if net is None:
        return role, conf, rule
    hang = n.hang(net)
    if role == "output" and reg and _inductor_to_switch(n, r, net) and re.match(r"^V?O(UT)?\d*$|^V?OUT", _norm(name or net)):
            return "feedback", min(conf, .85), rule + "; topology:output is made by the inductor, so this pin senses it"
    if role == "supply_in" and reg:
        names = {_split(_norm(x))[0] for x in n.pads[r].values()} | {_split(_norm(s[0]))[0] for s in n.sym[r].values()}
        alone = [x for x, _p in n.nets[net] if n.two.get(x) is None]
        if re.match(r"^A?V(CC|DD)", _norm(net)) and names & {"VIN", "PVIN", "IN", "SVIN", "AVIN"} and set(alone) == {r} \
                and hang and all(n.kind(x) == "C" and is_ground_net(o) for x, o in hang):
            return "bias", .8, rule + "; topology:only a capacitor to ground, supply comes in elsewhere"
    if role == "ground" and not is_ground_net(net) and rail_sign(net) == 1:
        return role, .5, rule + f"; CONFLICT net {net!r} is a positive rail"
    if role == "nc" and net:
        return role, conf, rule
    if is_ground_net(net) and role in ("supply_in", "output"):
        return role, .5, rule + "; CONFLICT net is ground"
    return role, conf, rule


def _flow(n: Net, pins):
    """Signal direction from a declared net driver, handed on through series resistors."""
    seen, todo = set(), deque((net, 0) for net in n.driver)
    while todo:
        net, hop = todo.popleft()
        if net in seen or rail_sign(net) is not None:
            continue
        seen.add(net)
        drv = n.driver.get(net)
        for q in n.nets.get(net, ()):
            f = pins.get(f"{q[0]}.{q[1]}")
            if f and n.kind(q[0]) == "IC" and f["rule"].startswith(("net:", "default:", "topology:")):
                is_drv = q == drv
                f["role"], f["conf"] = ("output" if is_drv else "input"), (.9 if hop == 0 else .6)
                f["rule"] = "declared:net driver" if hop == 0 else "topology:behind a series R from a declared driver"
        if drv is None or n.kind(drv[0]) == "IC" or hop:
            todo.extend((o, hop + 1) for x, o in n.hang(net, ("R",)) if rail_sign(o) is None and hop < 1)


def _strip_name(n: Net, f, kind):
    """A pin name for a pad nobody named: the net's name if it is a pin-function name, else a role word."""
    net, role = f["net"], f["role"]
    if not net:
        return "", "none"
    if role == "ground":
        return _norm(net), "net"
    if rail_sign(net) is not None and (name_role(net, True) or ("", 0))[1] < 1 and _norm(net) not in ("V+", "V-"):   # +3V3, VIN_5V
        return {"supply_in": "VCC" if not re.search("IN", _norm(net)) else "VIN", "output": "VOUT"}.get(role, net), "role"
    return net, "net"


def _strip_transistors(n: Net, pins):
    """Gate / drain / source of a 3-pad strip transistor from its surroundings."""
    for r in n.parts:
        if not (n.is_strip(r) and n.kind(r) == "Q") or n.sym[r] or len(n.pads[r]) != 3 or n.parts[r].get("pins"):
            continue
        pad = n.pads[r]
        def gate(x):
            u = _norm(x)
            return bool(re.search(r"GATE|DRV|^G\d*$", u)) + .5 * any(n.kind(q) == "R" for q, _ in n.hang(x)) \
                - (rail_sign(x) is not None) * 2
        g = max(pad, key=lambda p: gate(pad[p]))
        rest = [p for p in pad if p != g]
        def src(p, pad=pad):                     # source: ground side of a low-side switch; the switch node of a high-side one
            x = pad[p]
            return (is_ground_net(x) or bool(re.match(r"^PGND", _norm(x)))) * 4 - (rail_sign(x) == 1) * 2 + \
                bool(re.search(r"SRC|SOURCE", _norm(x))) * 3
        s, d = sorted(rest, key=src, reverse=True)
        if src(s) == src(d) or gate(pad[g]) < 1:
            continue
        for p, nm, role in ((g, "G", "input"), (s, "S", "passive"), (d, "D", "passive")):
            pins[f"{r}.{p}"].update(name=nm, name_source="topology", role=role, conf=.7, rule="topology:transistor terminals")


def _net_classes(n: Net, pins, reg):
    out = {}
    for net, nodes in n.nets.items():
        roles = Counter(pins[f"{r}.{p}"]["role"] for r, p in nodes if f"{r}.{p}" in pins and n.kind(r) == "IC")
        best = max((pins[f"{r}.{p}"]["conf"] for r, p in nodes if f"{r}.{p}" in pins and n.kind(r) == "IC"), default=0)
        sign, c = rail_sign(net), None
        sig_only = roles and not roles.keys() & {"supply_in", "ground", "bias"} and best >= .8
        if sign == 0:
            c = ("ground", .95, "name")
        elif roles["output"] and sign == 1 and any(reg.get(r) and pins[f"{r}.{p}"]["role"] == "output" for r, p in nodes):
            c = ("reg_output", .85, "a regulator output pin drives it")
        elif sign and any(pins[f"{r}.{p}"]["role"] == "switch" for r2, o in n.hang(net, ("L",)) for r, p in n.nets.get(o, ())
                          if f"{r}.{p}" in pins) and not roles["supply_in"]:
            c = ("reg_output", .85, "inductor from a switch pin")
        elif sign and roles["bias"] and not roles.keys() & {"supply_in", "output"}:
            c = ("bias", .8, "a supply name, but only a pin that makes its own supply")
        elif sign and not (sig_only and _norm(net) in ("VIN", "VOUT", "VREF")):
            c = ("supply" if sign == 1 else "supply_neg", .85, "name")
        if c is None:
            for role, cls in (("switch",) * 2, ("bootstrap",) * 2, ("feedback",) * 2, ("clock",) * 2, ("reset",) * 2,
                              ("bias",) * 2, ("control",) * 2, ("bidirectional", "bus"), ("supply_in", "supply")):
                if roles[role] and best >= .5:
                    c = (cls, round(best * .95, 2), f"pin role {role}")
                    break
        if c is None:
            u = _norm(net)
            one = len(nodes) == 1
            if roles["output"] or re.search(r"OUT\d*$", u):
                c = ("signal_out", .75 if roles["output"] else .6, "output pin" if roles["output"] else "name")
            elif re.search(r"(^|_)V?_?IN([NP_]|\d|$)|DRV$", u) or (one and roles["input"]):
                c = ("signal_in", .6, "name or undriven input")
            else:
                c = ("signal", .5 if not roles else .7, "default")
        out[net] = {"class": c[0], "conf": c[1], "rule": c[2], "port": len(nodes) == 1, "degree": len(nodes)}
    return out


def _farads(v: str) -> float | None:
    m = re.match(r"^\s*([\d.]+)\s*([pnuµm]?)", str(v or ""))
    return float(m[1]) * {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "m": 1e-3, "": 1}[m[2]] if m else None


def _part_roles(n: Net, pins, nets, reg):
    out = {}
    cls = lambda x: nets[x]["class"] if x in nets else "open"
    rail = lambda x: cls(x) in ("supply", "reg_output", "supply_neg")
    xtal = {x for r, ab in n.two.items() if n.kind(r) == "Y" for x in ab}
    for r in n.parts:
        k = n.kind(r)
        if r not in n.two:
            role = {"IC": "regulator" if reg.get(r) else "ic", "Q": "transistor", "J": "connector", "TP": "test_point"}.get(k, k)
            if n.lib[r].startswith("Amplifier_Op"):
                role = "opamp"
            elif n.lib[r].startswith("Comparator"):
                role = "comparator"
            out[r] = {"role": role, "conf": .85, "rule": f"symbol {n.lib[r]}" if not n.is_strip(r) else "pins and nets"}
            continue
        a, b = n.two[r]
        ca, cb = cls(a), cls(b)
        g = b if ca != "ground" and cb == "ground" else a if ca == "ground" else None
        x = (a if g == b else b) if g else None                      # the non-ground end of a part to ground
        pair, c = {ca, cb}, None
        if k in ("C",):
            if x and rail(x):
                c = ("bulk" if (_farads(n.parts[r].get("value")) or 0) >= 4e-6 else "bypass", .9, "rail to ground")
            elif "supply" in pair and "supply_neg" in pair:
                c = ("bypass", .85, "across both rails")
            elif x in xtal:
                c = ("crystal_load", .9, "crystal leg to ground")
            elif pair == {"bootstrap", "switch"}:
                c = ("bootstrap", .95, "boot pin to switch pin")
            elif x and cls(x) in ("bias", "reset", "feedback"):
                c = ({"bias": "pin_bypass", "reset": "reset_delay", "feedback": "feedback_shunt"}[cls(x)], .8, f"{cls(x)} pin to ground")
            elif x:
                c = ("snubber" if any(cls(o) == "switch" for _q, o in n.hang(x, ("R",))) else "shunt_filter", .6, "signal to ground")
            elif "feedback" in pair:
                c = ("feedforward", .8, "across the top of the feedback divider")
            elif _opamp_loop(n, pins, a, b):
                c = ("amp_feedback", .85, "op-amp output to input")
            elif ca == cb == "bias":
                c = ("flying", .75, "between two pins of the IC")
            else:
                c = ("coupling", .5, "signal to signal")
            if x and cls(x) == "signal" and len(n.nets[x]) == 2 and any(cls(o) == "bias" for _q, o in n.hang(x, ("R",))):
                c = ("compensation", .8, "series R-C from a programming pin to ground")
        elif k == "R":
            mid = [z for z in (a, b) if cls(z) == "signal" and len(n.nets[z]) == 2 and
                   any(is_ground_net(o) for _q, o in n.hang(z, ("C",)))]
            if mid and "bias" in pair:
                c = ("compensation", .8, "series R-C from a programming pin to ground")
            elif "feedback" in pair:
                f = a if ca == "feedback" else b
                o = b if f == a else a
                c = ("divider_bottom", .9, "feedback to ground") if cls(o) == "ground" or \
                    (cls(o) == "feedback" and re.search("GO?SNS|GND", _norm(o))) else ("divider_top", .85, "output to feedback")
            elif x and rail(x):
                c = ("load_or_bleed", .6, "rail to ground")
            elif x:
                if cls(x) == "bias":
                    c = ("pin_program", .8, "programming pin to ground")
                elif any(x in (n.pads[q].get(i), n.pads[q].get(j)) for q, _u, _o, i, j, _c in _amps(n)) and \
                        any(_opamp_loop(n, pins, x, o) for q, o in n.hang(x, ("R",)) if q != r):
                    c = ("amp_gain_leg", .85, "op-amp input to ground beside its feedback resistor")
                elif 1 in _reach(n, x, (r,)):
                    c = ("divider_bottom", .7, "tap to ground, resistors lead up to a rail")
                else:
                    c = ("pulldown", .65, "signal to ground")
            elif (rail_sign(a) == 1 or rail(a)) != (rail_sign(b) == 1 or rail(b)):
                s = a if rail(b) or rail_sign(b) == 1 else b
                down = 0 in _reach(n, s, (r,))
                led = any(n.kind(q) == "LED" for q, _o in n.hang(s))
                c = ("led_series", .9, "in series with an LED") if led else ("divider_top", .65, "rail to tap") if down else \
                    ("pin_program", .6, "rail to programming pin") if cls(s) == "bias" else ("pullup", .75, "signal to rail")
            elif _opamp_loop(n, pins, a, b):
                c = ("amp_feedback", .85, "op-amp output to input")
            elif any(n.kind(q) == "LED" for z in (a, b) for q, _o in n.hang(z)):
                c = ("led_series", .85, "in series with an LED")
            elif {0, 1} in ({*_reach(n, a, (r,))} | {*_reach(n, b, (r,))},) and len(_reach(n, a, (r,))) == 1:
                c = ("divider_middle", .75, "between two taps of a string")
            else:
                c = ("series", .6, "signal to signal")
        elif k in ("L", "FB"):
            c = ("power_inductor", .95, "on a switch pin") if "switch" in pair else ("supply_filter", .7, "between rails") \
                if rail(a) and rail(b) else ("load", .7, "rail to a transistor") if rail(a) != rail(b) and any(
                    n.kind(q) == "Q" for q, _p in n.nets.get(b if rail(a) else a, ())) else ("series_filter", .55, "default")
        elif k in ("D", "LED"):
            par = any(n.kind(q) == "L" and set(ab) == {a, b} for q, ab in n.two.items())
            c = ("indicator", .9, "LED") if k == "LED" else ("flyback", .9, "across an inductor") if par else ("diode", .5, "default")
        else:
            c = ({"Y": "crystal", "SW": "switch_button"}[k], .95, "symbol")
        out[r] = {"role": c[0], "conf": c[1], "rule": c[2], "nets": [a, b]}
    return out


def _amps(n: Net):
    """(ref, unit, out pad, + pad, - pad, is comparator) of every wired amplifier gate."""
    for r in n.parts:
        by = defaultdict(dict)
        for p, (nm, ty, u) in n.sym[r].items():
            if nm in ("+", "-") and ty == "input":
                by[u][nm] = p
            elif ty in ("output", "open_collector"):
                by[u]["o"], by[u]["od"] = p, ty == "open_collector"
        for u, d in by.items():
            if {"+", "-", "o"} <= d.keys() and any(p in n.pads[r] for p in (d["+"], d["-"], d["o"])):
                yield r, u, d["o"], d["+"], d["-"], d["od"] or n.lib[r].startswith("Comparator")


def _opamp_loop(n: Net, pins, a, b):
    for r, _u, o, p, m, _c in _amps(n):
        out, ins = n.pads[r].get(o), {n.pads[r].get(p), n.pads[r].get(m)}
        for x, y in ((a, b), (b, a)):                                # to the input itself, or to the node one resistor before it
            if x == out and (y in ins or (rail_sign(y) is None and any(o in ins for _r, o in n.hang(y, ("R",))))):
                return True
    return False


# --- symbols ---------------------------------------------------------------------------------------------------
P = 2.54                         # pin pitch; a pin that carries a standing part gets 2 P, a part between two pins 3 P
_FX = "(effects (font (size 1.27 1.27)))"


def _carries(n: Net, net):
    """Standing two-pin parts of a net: 'up' to a rail, 'down' to ground, 'side' otherwise."""
    out = set()
    for r, o in n.hang(net):
        s = rail_sign(o)
        out.add("down" if s in (0, -1) else "up" if s == 1 else "side")
    return out


def plan(n: Net, r, facts) -> dict:
    """{"left"|"right": [(pad, y in P)], "top"|"bottom": [(pad, x in P)], "hidden": [...]} for one strip IC."""
    F = {p: facts["pins"][f"{r}.{p}"] for p in n.strip_pads(r)}
    reg = facts["parts"][r]["role"] == "regulator"
    net = {p: F[p]["net"] for p in F}
    chan = {p: _split(_norm(F[p]["name"]))[1] if reg else 0 for p in F}
    sides = {s: [] for s in ("left", "right", "top", "bottom", "hidden")}
    out_nets = {net[p] for p in F if F[p]["role"] in ("output", "feedback") and net[p] and rail_sign(net[p]) == 1}
    pull = lambda p: {o for x, o in n.hang(net[p], ("R",))} if net[p] else set()
    clock_like = Counter()
    for p in sorted(F, key=_padkey):
        role, named = F[p]["role"], F[p]["name"] and F[p]["name_source"] != "none"
        if net[p] is None and not named:
            sides["hidden"].append(p)
        elif role == "ground" or (role == "nc" and is_ground_net(net[p])) or rail_sign(net[p]) == -1:
            sides["bottom"].append(p)
        elif role == "supply_in":
            sides["left" if reg else "top"].append(p)
        elif role in ("switch", "bootstrap", "feedback", "output"):
            sides["right"].append(p)
        elif role in ("input", "control", "reset", "clock", "bias") or (reg and role == "bidirectional" and F[p]["conf"] >= .5):
            sides["left"].append(p)
        else:
            clock_like[p] += 1
    free = list(clock_like)                                          # direction unknown: keep the bus on one side
    if free:
        sides["right" if len(sides["right"]) <= len(sides["left"]) else "left"] += free

    def lkey(p):                                                     # supply, then what hangs from it, then what stands on ground
        role, c = F[p]["role"], _carries(n, net[p]) if net[p] else set()
        up = bool({net[q] for q in F if F[q]["role"] == "supply_in"} & pull(p))
        k = 0 if role == "supply_in" else 1 if role == "control" and (up or rail_sign(net[p]) == 1) else 2 if up or c == {"up"} else \
            3 if role in ("control", "reset", "input") and "down" not in c else 4 if role != "bias" else 5
        return (k, chan[p] if role == "bias" else 0, net[p] or "~", _padkey(p))

    def rkey(p):
        role, c = F[p]["role"], _carries(n, net[p]) if net[p] else set()
        nested = bool(pull(p) & out_nets)
        k = {"bootstrap": 1, "switch": 2, "output": 3, "feedback": 6}.get(role, 7)
        if role == "output" and rail_sign(net[p]) != 1:
            k = 9 if net[p] is None else 5 if nested else 0 if c == {"up"} else 8
        if role == "feedback" and net[p] in out_nets:
            k = 4
        drv = re.match(r"^(DRV|DR|UGATE|LGATE|HO|LO|G)?_?(H|L|UGATE|LGATE|HO|LO)\d*$", _norm(F[p]["name"]))
        if role == "output" and reg and drv:                         # gate drives above and below the switch node they work on
            k = .5 if "H" in drv[2] or "U" in drv[2] else 2.5
        return (chan[p], k, net[p] or "~", _padkey(p))
    sides["left"].sort(key=lkey)
    sides["right"].sort(key=rkey)
    for s in ("top", "bottom"):
        sides[s].sort(key=lambda p: (net[p] or "~", _padkey(p)))
    bridge = {frozenset(ab): x for x, ab in n.two.items() if None not in ab}
    for s in ("left", "right"):                                      # a part between two pins: bring those pins together
        for ab in bridge:
            a, b = ([p for p in sides[s] if net[p] == x] for x in tuple(ab))
            if a and b and not any(rail_sign(x) is not None for x in ab):
                order = sorted([a, b], key=lambda g: sides[s].index(g[0]))
                i = sides[s].index(order[0][-1])
                rest = [p for p in sides[s] if p not in order[1]]
                sides[s] = rest[:i + 1] + order[1] + rest[i + 1:]

    def rows(seq):
        y, at, out = 0, {}, []
        for i, p in enumerate(seq):
            if i:
                q = seq[i - 1]
                if net[p] and net[p] == net[q]:
                    d = 1
                elif net[p] and net[q] and frozenset((net[p], net[q])) in bridge:
                    d = 3
                else:
                    d = 2 if (net[p] and _carries(n, net[p])) or (net[q] and _carries(n, net[q])) or \
                        F[p]["role"] != F[q]["role"] else 1
                if chan[p] and chan[q] and chan[p] != chan[q] and "down" in (_carries(n, net[q]) if net[q] else ()) and \
                        F[q]["role"] == "feedback":
                    d = 5                                            # the divider's lower half ends above the next channel
                y += d
                for x in pull(p):                                    # a resistor from an earlier rail row down to this row
                    if x in at:
                        y = max(y, at[x] + 3)
            out.append((p, y))
            if net[p]:
                at[net[p]] = y
                if F[p]["role"] == "switch":                         # the inductor carries this row on to the output rail
                    at.update({o: y for _l, o in n.hang(net[p], ("L",)) if o})
        return out

    def cols(seq):
        x, out = 0, []
        for i, p in enumerate(seq):
            x += 0 if not i else 1 if net[p] == net[seq[i - 1]] else 3
            out.append((p, x))
        return out
    return {"left": rows(sides["left"]), "right": rows(sides["right"]), "top": cols(sides["top"]),
            "bottom": cols(sides["bottom"]), "hidden": sides["hidden"]}


def _pin_type(f, first_out: bool) -> str:
    role, conf = f["role"], f["conf"]
    if f["type"] in ("open_collector", "power_out", "input", "output", "bidirectional", "power_in") and conf >= .8 and \
            (f["name_source"] != "net"):
        return "passive" if f["type"] == "power_out" and not first_out else f["type"]
    if f["net"] is None:
        return "no_connect" if role == "nc" else "passive"
    return "power_in" if role in ("supply_in", "ground") else "passive"


def box_symbol(lib_id, part, pl, F) -> str:
    """The .kicad_sym block. Library Y is up; all pins land on the 2.54 mm grid relative to the origin."""
    name = lib_id.split(":", 1)[1]
    disp = lambda p: re.sub(r"[~{}]", "", F[p]["name"]) or p
    tw = lambda s: max((len(disp(p)) for p, _ in pl[s]), default=0) * 1.15
    h = max([y for s in ("left", "right") for _p, y in pl[s]] or [0])
    span = {s: max([x for _p, x in pl[s]] or [0]) * P for s in ("top", "bottom")}
    mid = max(span["top"] if pl["top"] else 0, span["bottom"] if pl["bottom"] else 0)
    vert = bool(pl["top"] or pl["bottom"])
    half = max(tw("left"), tw("right")) + (mid / 2 + 2.0 if vert else 1.5) + 1.0
    half = max(P * 3, -(-half // P) * P)
    top = P * (2 if not pl["top"] else max(2, -(-(tw("top") + 1.5) // P)) if h else 2)
    bot = 2 * P
    y0 = round((h * P) / 2 / P) * P                                   # row 0
    ytop, ybot = y0 + top, y0 - h * P - bot
    if pl["bottom"] or pl["top"]:                                     # room for the rotated names of facing top and bottom pins
        need = tw("top") + tw("bottom") + 4
        while ytop - ybot < need:
            ybot -= P
    val, fp = str(part.get("value") or ""), str(part.get("footprint") or "")

    def prop(k, v, x, y, hide=""):
        return (f'\t\t(property "{sexpr.escape(k)}" "{sexpr.escape(v)}" (at {x:g} {y:g} 0){hide} '
                f'(effects (font (size 1.27 1.27)) (justify left)))')

    def pin(p, x, y, rot, ty, extra="", ln=P):
        return (f'\t\t\t(pin {ty} line (at {x:g} {y:g} {rot}) (length {ln:g}){extra} '
                f'(name "{sexpr.escape(F[p]["name"] or "NC")}" {_FX}) (number "{sexpr.escape(p)}" {_FX}))')
    outs, L = set(), []

    def ty(p):
        f = F[p]
        first = f["net"] not in outs
        if f["role"] == "output":
            outs.add(f["net"])
        return _pin_type(f, first)
    for p, y in pl["left"]:
        L.append(pin(p, -half - P, y0 - y * P, 0, ty(p)))
    for p, y in pl["right"]:
        L.append(pin(p, half + P, y0 - y * P, 180, ty(p)))
    for s, yy, rot in (("top", ytop + P, 270), ("bottom", ybot - P, 90)):
        x0 = -round(span[s] / 2 / P) * P
        L += [pin(p, x0 + x * P, yy, rot, ty(p)) for p, x in pl[s]]
    L += [pin(p, 0, 0, 0, "no_connect", " (hide yes)", 0) for p in pl["hidden"]]
    return "\n".join([
        f'\t(symbol "{lib_id}"', "\t\t(pin_names (offset 1.016))", "\t\t(exclude_from_sim no) (in_bom yes) (on_board yes)",
        prop("Reference", "U", -half, ytop + 3.81), prop("Value", val, -half, ytop + 1.27),
        prop("Footprint", fp, 0, ybot - 2 * P, " (hide yes)"), prop("Datasheet", "", 0, 0, " (hide yes)"),
        prop("Description", f"role-sided box symbol inferred for {val}", 0, 0, " (hide yes)"),
        (f'\t\t(symbol "{name}_0_1" (rectangle (start {-half:g} {ytop:g}) (end {half:g} {ybot:g}) '
        "(stroke (width 0.254) (type default)) (fill (type background))))"),
        f'\t\t(symbol "{name}_1_1"', *L, "\t\t)", "\t)"])


def _transistor_symbol(n: Net, r, F):
    """A real FET symbol with this part's pad numbers when gate, drain and source are all known."""
    by = {F[p]["name"]: p for p in n.pads[r]}
    if set(by) != {"G", "D", "S"}:
        return None
    s, d = n.net_of[(r, by["S"])], n.net_of[(r, by["D"])]
    kind = "Q_PMOS" if rail_sign(s) == 1 and rail_sign(d) != 1 else "Q_NMOS"
    cat = SymbolCatalog()
    cat.ensure(f"Device:{kind}")
    lib = f"rule_layout:{kind}_{by['G']}{by['D']}{by['S']}"
    blk = cat.block(f"Device:{kind}").replace(f'"Device:{kind}"', f'"{lib}"').replace(f'"{kind}_', f'"{lib.split(":")[1]}_')
    for t, p in by.items():
        blk = blk.replace(f'(number "{t}"', f'(number "@{p}"')
    return lib, blk.replace('(number "@', '(number "')


def enrich(spec: dict) -> tuple[dict, dict]:
    """(new spec, report). Every connector-strip IC gets a symbol; nets, refs and pad numbers never change."""
    out = copy.deepcopy(spec)
    n = Net(out)
    facts = infer(out, n)
    libs = dict(out.get("_lib_symbols") or {})
    rep = {"infer": facts, "ics": {}, "ask": []}
    for part in out.get("parts", []):
        r = str(part["ref"])
        if not n.is_strip(r) or not n.pads[r]:
            continue
        F = {p: facts["pins"][f"{r}.{p}"] for p in n.strip_pads(r) if f"{r}.{p}" in facts["pins"]}
        multi = n.sym_src[r].startswith("stock") and (n.kind(r) == "Q" or len({u for _n, _t, u in n.sym[r].values()}) > 1)
        fet = _transistor_symbol(n, r, F) if n.kind(r) == "Q" else None
        if multi and not part.get("pins"):
            part["symbol"], how, pl = n.lib[r], "stock symbol named by the value", None
        elif fet:
            (part["symbol"], libs[fet[0]]), how, pl = fet, "FET symbol, terminals from topology", None
        else:
            pl = plan(n, r, facts)
            base = "rule_layout:" + re.sub(r"[^A-Za-z0-9_.+-]", "_", f"{part.get('value') or 'IC'}_{r}")
            part["symbol"], libs[base], how = base, box_symbol(base, part, pl, F), "box"
        rep["ics"][r] = {"symbol": part["symbol"], "how": how, "names_from": n.sym_src[r], "plan": pl}
        for p, f in F.items():
            if f["net"] and (f["conf"] < .7 or f["name_source"] in ("role",)):
                rep["ask"].append({"pin": f"{r}.{p}", "net": f["net"], "name": f["name"], "role": f["role"], "conf": f["conf"],
                                   "why": f["rule"]})
        for p in (pl or {}).get("hidden", ()):
            rep["ask"].append({"pin": f"{r}.{p}", "net": None, "name": "", "role": "nc", "conf": f["conf"],
                               "why": "pad has no net and no name: hidden in the symbol"})
    if libs:
        out["_lib_symbols"] = libs
    return out, rep


# --- lint ------------------------------------------------------------------------------------------------------
_POS = re.compile(r"^(V[+]|A?VCC\w*|A?VDD\w*|[PAS]?VIN\d*|VBAT|VBUS|VI|IN|VS)$")
_NEG = re.compile(r"^(V-|VEE|VSS\w*|[APDS]?GND\d*)$")


def _reach(n: Net, net, skip=(), kinds=("R", "L", "FB")) -> set:
    """Rail signs reached from a net through resistors, inductors and beads, stopping at the first rail; 'low' where a
    transistor to ground can pull it down."""
    seen, todo, out = set(), [net], set()
    while todo:
        x = todo.pop()
        if x is None or x in seen:
            continue
        seen.add(x)
        if rail_sign(x) is not None:
            out.add(rail_sign(x))
            continue
        todo += [o for r, o in n.hang(x, kinds) if r not in skip]
        for r, p in n.nets.get(x, ()):
            t = _terminals(n, r)
            if t and p == t.get("D") and is_ground_net(n.pads[r].get(t.get("S"))):
                out.add("low")
    return out


def _rails(n: Net, net, skip=()) -> set:
    """Names of the positive rails reached the same way."""
    seen, todo, out = set(), [net], set()
    while todo:
        x = todo.pop()
        if x in seen:
            continue
        seen.add(x)
        if rail_sign(x) == 1:
            out.add(x)
        elif rail_sign(x) is None:
            todo += [o for r, o in n.hang(x, ("R", "L", "FB")) if r not in skip and o]
    return out


def _terminals(n: Net, r):
    """{"G","D","S"} -> pad (B, C, E mapped on) of a transistor whose symbol names its pins."""
    if n.kind(r) != "Q":
        return None
    m = {"B": "G", "C": "D", "E": "S"}
    t = {m.get(_norm(v[0]), _norm(v[0])): p for p, v in n.sym[r].items()}
    return t if {"G", "D", "S"} <= t.keys() else None


@cache
def _polarity(lib):
    """'P' or 'N' channel / junction of a transistor symbol."""
    if re.search(r"PMOS|PNP", lib):
        return "P"
    cat = SymbolCatalog()
    try:
        cat.ensure(lib)
    except LookupError:
        return "N"
    return "P" if re.search(r"P-Channel|PNP", cat.block(lib), re.IGNORECASE) else "N"


def _dc_ohmic(n: Net, start) -> dict:
    """{net: number of resistors} from a net through R/L/FB, not through rails."""
    dist, todo = {start: 0}, deque([start])
    while todo:
        x = todo.popleft()
        for _r, o in n.hang(x, ("R", "L", "FB")):
            if o and o not in dist and rail_sign(o) is None:
                dist[o] = dist[x] + 1
                todo.append(o)
    return dist


def lint(spec: dict) -> list[dict]:
    """Electrical checks on the netlist. severity: error (cannot be meant), warning (probably wrong), info (look once)."""
    n = Net(spec)
    F = infer(spec, n)
    pins, nets, parts, hits = F["pins"], F["nets"], F["parts"], []

    def hit(rule, sev, where, msg):
        hits.append({"rule": rule, "severity": sev, "where": where, "message": msg})
    for f in (_lint_diodes, _lint_caps, _lint_pulls, _lint_feedback, _lint_amps, _lint_supplies, _lint_transistors, _lint_shape):
        f(n, pins, nets, parts, hit)
    return hits


def _ak(n: Net, r):
    by = {_norm(v[0]): n.pads[r].get(p) for p, v in n.sym[r].items()}
    return by.get("A"), by.get("K")


def _lint_diodes(n, pins, nets, parts, hit):
    for r in n.two:
        k = n.kind(r)
        a, c = _ak(n, r) if k in ("D", "LED") else (None, None)
        if not a or not c or a == c:
            continue
        ra, rc = _reach(n, a, (r,)), _reach(n, c, (r,))
        if k == "LED":
            if rail_sign(c) == 1 and _rails(n, a, (r,)) <= {c}:
                hit("led_reversed", "error", r, f"cathode sits on {c} and nothing above it reaches the anode net {a}: {r} never lights")
            elif 1 in rc and 1 not in ra:
                hit("led_reversed", "error", r, f"cathode net {c} is fed from a positive rail and anode net {a} is not: {r} never lights")
            elif 0 in ra and 1 not in ra and (rail_sign(a) == 0 and -1 not in rc or not rc & {0, -1, "low"}):
                hit("led_reversed", "error", r, f"anode net {a} goes to ground and cathode net {c} does not: {r} never lights")
            if not any(n.kind(x) == "R" for z in (a, c) if rail_sign(z) is None for x, _o in n.hang(z)):
                hit("led_no_resistor", "warning", r, "no series resistor on either side")
            continue
        if any(n.kind(q) == "L" and set(ab) == {a, c} for q, ab in n.two.items()):
            if rail_sign(a) == 1 or rail_sign(c) in (0, -1):
                hit("flyback_reversed", "error", r, f"across an inductor with its anode on the higher side ({a}): conducts whenever the switch is on")
        elif rail_sign(a) == 1 and rail_sign(c) in (0, -1):
            hit("diode_forward_across_rails", "error", r, f"anode on {a}, cathode on {c}: shorts the rail")


def _level(n: Net, net):
    """Rough DC level 0..10 of a net, None if unknown."""
    s = rail_sign(net)
    if s is not None:
        return {1: 10, 0: 0, -1: -10}[s]
    for r, p in n.nets.get(net, ()):
        t = _terminals(n, r)
        if t and is_ground_net(n.pads[r].get(t["S"])):
            if p == t["G"] and _norm(n.sym[r][p][0]) == "B":
                return 1
            if p == t["D"] and 1 in _reach(n, net, (), ("R", "L", "FB", "LED")):
                return 8
    got = _reach(n, net)
    return 5 if {0, 1} <= got else 9 if got == {1} else 1 if got == {0} else None


def _lint_caps(n, pins, nets, parts, hit):
    for r, (plus, minus) in n.two.items():
        if n.kind(r) != "C" or not re.search(r"Polarized|:CP", n.lib[r]):
            continue
        a, b = _level(n, plus), _level(n, minus)
        if a is not None and b is not None and a < b:
            hit("polarised_cap_reversed", "error" if None not in (rail_sign(plus), rail_sign(minus)) else "warning", r,
                f"+ is on {plus}, which sits lower than {minus}")


def _lint_pulls(n, pins, nets, parts, hit):
    for net, qs in n.nets.items():
        if rail_sign(net) is not None:
            continue
        words = set(re.split(r"[_/]", _norm(net))) | {_norm(pins[f"{r}.{p}"]["name"]) for r, p in qs if n.kind(r) == "IC"}
        i2c = bool(words & {"SDA", "SCL"})
        od = i2c or any(pins[f"{r}.{p}"]["type"] == "open_collector" for r, p in qs) or \
            any((name_role(w, True) or ("",))[0] == "output" and re.match(r"PG|POK|INT|IRQ|ALERT|FAULT|FLT|STAT", w) for w in words)
        far = [(r, rail_sign(o)) for r, o in n.hang(net, ("R",))]
        if od and any(s == 0 for _r, s in far) and not any(s == 1 for _r, s in far):
            r = next(r for r, s in far if s == 0)
            hit("open_drain_pulled_down", "error" if i2c else "warning", r, f"{net} is {'I2C' if i2c else 'open drain'} but {r} ties it to ground and nothing pulls it up")


def _lint_feedback(n, pins, nets, parts, hit):
    for q, f in pins.items():
        r, net = q.rsplit(".", 1)[0], f["net"]
        if n.kind(r) != "IC" or f["role"] != "feedback" or not net or rail_sign(net) is not None or \
                re.search("GO?SNS", _norm(f["name"])):
            continue
        ups = [(x, o) for x, o in n.hang(net, ("R",)) if rail_sign(o) != 0]
        if not ups:
            if any(rail_sign(o) == 0 for _x, o in n.hang(net, ("R",))):
                hit("feedback_no_top", "info", q, f"{net} has a resistor to ground but none to an output: fine only if the top one is inside the IC")
            continue
        ins = {n.pads[r].get(p.rsplit(".", 1)[1]) for p, g in pins.items() if p.rsplit(".", 1)[0] == r and g["role"] == "supply_in"}
        for x, o in ups:
            if o in ins and nets[o]["class"] != "reg_output":
                hit("feedback_not_from_output", "error", x, f"feedback {net} is taken from {o}, a supply input of {r}, not from its output")
            elif nets[o]["class"] in ("switch", "bootstrap"):
                hit("feedback_not_from_output", "error", x, f"feedback {net} is taken from {o}, a switching node")


def _lint_amps(n, pins, nets, parts, hit):
    for r, u, o, p, m, comp in _amps(n):
        out, plus, minus = (n.pads[r].get(x) for x in (o, p, m))
        if comp or not out:
            continue
        d = _dc_ohmic(n, out)
        far = d.get(minus, 99)
        only_ac = plus not in d and rail_sign(minus) is not None and any({a, b} == {out, plus} for a, b in n.two.values())
        if d.get(plus, 99) < far or only_ac:
            hit("opamp_positive_feedback", "error" if d.get(plus) == 0 else "warning", f"{r} unit {u}",
                f"output {out} feeds the + input ({plus}) more directly than the - input ({minus}): inputs swapped?")


def _lint_supplies(n, pins, nets, parts, hit):
    told = set()
    for r in n.parts:
        if n.is_strip(r) and n.sym_src[r] == "none":
            clash = []
            stock_match(str(n.parts[r].get("value") or ""), n.pads[r], n.strip_pads(r), clash)
            if clash:
                lib, bad = min(clash, key=lambda c: len(c[1]))
                hit("disagrees_with_library", "warning", r, f"{lib} has " + ", ".join(f"pin {p} = {nm} (here on {x})" for p, nm, x in bad))
    for r in n.parts:
        if n.kind(r) != "IC":
            continue
        F = {p: pins[f"{r}.{p}"] for p in n.pads[r] if f"{r}.{p}" in pins}
        neg = any(rail_sign(f["net"]) == -1 for f in F.values())
        for p, f in F.items():
            if f["name_source"] in ("net", "role", "topology", "none"):
                continue
            nm, s = _norm(f["name"]), rail_sign(f["net"])
            if (_POS.match(nm) and (s == -1 or (s == 0 and not neg))) or (_NEG.match(nm) and s == 1):
                hit("supply_polarity", "error", f"{r}.{p}", f"pin {nm} is on net {f['net']}")
        ins = {f["net"] for f in F.values() if f["role"] == "supply_in" and f["conf"] >= .7}
        for p, f in F.items():
            if f["role"] == "output" and f["net"] in ins and f["name_source"] not in ("net", "none") and rail_sign(f["net"]) == 1:
                hit("output_shorted_to_input", "error", f"{r}.{p}", f"output pin {f['name']} is on supply net {f['net']}")
        for net in sorted(ins - {None}):
            if len(n.nets[net]) > 1 and net not in told and not any(rail_sign(o) is not None and rail_sign(o) != rail_sign(net) for _c, o in n.hang(net, ("C",))):
                told.add(net)
                hit("supply_no_bypass", "warning", r, f"{net} has no capacitor to ground")
        for p, f in F.items():
            if f["role"] == "bootstrap" and nets[f["net"]]["class"] != "switch":
                caps = [o for _c, o in n.hang(f["net"], ("C",))]
                if caps and not any(nets[o]["class"] == "switch" for o in caps):
                    hit("bootstrap_cap_not_to_switch", "error", f"{r}.{p}", f"boot capacitor returns to {caps[0]}, not to the switch node")


def _lint_transistors(n, pins, nets, parts, hit):
    for r in n.parts:
        t = _terminals(n, r)
        if not t:
            continue
        g, d, s = (n.pads[r].get(t[k]) for k in "GDS")
        sd, ss, pch = rail_sign(d), rail_sign(s), _polarity(n.lib[r]) == "P"
        names = [n.sym[r][t[k]][0] for k in "DS"]
        if not pch and ((sd in (0, -1) and ss != sd) or (ss == 1 and sd != 1)) or \
                pch and ((sd == 1 and ss != 1) or (ss in (0, -1) and sd != ss)):
            if pch and sd == 1 and _reach(n, g) == {0}:
                hit("fet_reverse_protection", "info", r, f"P-channel with its drain on {d} and gate to ground: reads as reverse-polarity protection")
            else:
                hit("transistor_swapped", "error", r, f"{'P' if pch else 'N'}-type with {names[0]} on {d} and {names[1]} on {s}: "
                    f"{names[0]} and {names[1]} look swapped")
        else:
            rd, rs = _reach(n, d), _reach(n, s)
            if (rd == {0} and rs == {1}) if not pch else (rd == {1} and rs == {0}):
                hit("transistor_swapped", "warning", r, f"{'P' if pch else 'N'}-type whose {names[0]} side leads to "
                    f"{'+' if pch else 'ground'} and {names[1]} side to {'ground' if pch else '+'}: swapped?")


def _lint_shape(n, pins, nets, parts, hit):
    seen = Counter((str(r), str(p)) for x in n.spec["nets"] for r, p in x["nodes"])
    for (r, p), c in seen.items():
        if c > 1:
            hit("pad_listed_twice", "error", f"{r}.{p}", f"appears {c} times in the nets")
    for r, (a, b) in n.two.items():
        if a and a == b:
            hit("part_shorted", "error", r, f"both pads are on {a}")
        elif None in (a, b):
            hit("part_half_open", "warning", r, "one pad has no net")
    for net, qs in n.nets.items():
        if len(qs) != 1:
            continue
        q = ".".join(qs[0])
        role = pins.get(q, {}).get("role")
        auto = _norm(net).startswith(("NET-(", "UNCONNECTED"))
        if (n.kind(qs[0][0]) == "IC" and role in ("feedback", "bootstrap", "switch", "bias")) or \
                (role in ("supply_in", "ground") and auto):
            hit("critical_pin_alone", "warning", q, f"{role} pin {pins[q]['name']} alone on net {net}")
        elif auto:
            hit("single_node_net", "info", q, f"auto-named net {net} joins nothing: an unconnected pin")
        elif rail_sign(net) is None:
            hit("single_node_net", "info", q, f"{net} has one node: a sheet port, or a forgotten connection")
