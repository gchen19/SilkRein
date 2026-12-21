"""SR-1637 — synthesise a multi-side IC symbol for a part the catalog would
otherwise draw as a ``Connector_Generic:Conn_01xNN`` strip.

48 of the 120 ``U`` references in the corpus (41 fixtures) have no stock KiCad
symbol and no ``symbol`` in the spec, so ``default_symbol_for`` hands them a
one-column connector: every net enters from one side, pin names are hidden, and
the emitter pastes a net label on every pin. No placer or router can make a
30-pin one-sided wall legible — the symbol is upstream of everything else.

This module builds a ``.kicad_sym`` block (the exact shape ``symbol_lib``'s
parsers and the serializer's ``lib_symbols`` splice already consume) with pins
on four sides, assigned from the NET each pad lands on:

    ground / negative rail          → BOTTOM   (power_in)
    supply rail (VIN, VCC, +3V3, …) → TOP for ≥ ``_TOP_SUPPLY_MIN_PINS`` pins,
                                      else LEFT (power_in)
    control / sense inputs          → LEFT     (EN, FB, COMP, RT, SS, MODE, …)
    outputs / switch nodes          → RIGHT    (VOUT, SW, LX, BOOT/BST, PG, OUT…)
    everything else                 → whichever of LEFT/RIGHT is shorter
    unconnected pads                → RIGHT, name ``NC``

Pin NAMES are the net names the design wires them to (``VIN`` on the VIN net):
we have no datasheet pin names here, and the net name is what the reader wants
to see at that pin. Pin electrical types are ``power_in`` for rails and ground
(the emitter already drops a ``PWR_FLAG`` on every rail) and ``passive`` for
the rest — the same ERC surface the connector strip had, so an ERC-clean
fixture stays ERC-clean.

Pure: :func:`synthesize_ic_symbols` returns a NEW spec dict with ``symbol`` set
on each rewritten part and the block added under ``spec["_lib_symbols"]`` (the
key ``glue._catalog_for`` already preloads).

When it runs (SR-1637 follow-up, epic SR-1852) — :func:`resolve_synth_ic_symbols`:
OPT-IN everywhere. An explicit ``synth_ic_symbols`` lever wins, then a top-level
spec key ``"synth_ic_symbols": true|false`` (which ``build_project`` / the MCP
tool's ``synth_ic_symbols=`` argument writes); unset means OFF, posed or not.

Why opt-in (measured 2026-10-09): AUTO-on for posed specs was A/B'd on the 41
corpus fixtures with strip ICs, each given generated ``draw`` chains anchored on
the IC. Netlists stayed exact (41/41) and ERC unchanged, but the scorer's
lethal/hard/soft went 20/71/102 → 18/113/512 and 8 fixtures GAINED a lethal
(tps59124 0 → 10). On top of SR-1961's outward labels it was still 11 better /
30 worse. The new defects are the downstream actors that assume one-sided pins —
labels anchored at a pin tip land inside the four-side body, visible pin names
become wire/label obstacles, the fan router cuts through the body — which is
SR-1638's wire/label stage. AUTO-on waits for SR-1638. (The SR-1814 sealed set has no
strip ICs at all, so it neither motivates nor measures this.)

Poses keep resolving because pins are addressed by PAD NUMBER and the synthesised
symbol keeps every pad number (only its side moves). The one pose a side change
could break is a chain ``anchor``: its frame needs a horizontal pin and a pin on
the top/bottom row declines. So a pad a ``draw`` chain anchors on is never put on
the top/bottom row — it goes to the shorter of left/right (ties left), recorded in
``diag`` as ``anchor_kept_horizontal``. ``to``/``align``/``place`` read any pin.
"""
from __future__ import annotations

import copy
import re

from silkroute.core import sexpr
from silkroute.core.authoring.sch.net_roles import is_ground_net, is_power_net
from silkroute.parts.authoring.pcb.footprint_registry import default_symbol_for

SYNTH_LIB = "kicad_mcp_synth"
_CONN_RE = re.compile(r"^Connector_Generic:Conn_\d+x\d+$")
_PITCH = 2.54
_PIN_LEN = 2.54
_TOP_SUPPLY_MIN_PINS = 12   # small regulators keep VIN on the left, like the stock LMR33630

# Net-name stems that read as OUTPUTS of the IC (go on the right).
_OUT_STEMS = (
    "VOUT", "OUT", "SW", "LX", "BOOT", "BST", "PG", "PGOOD", "POK", "RDY",
    "LDO", "SDO", "MISO", "TX", "TXD", "DOUT", "Q", "DRV", "GATE", "HO", "LO",
    "PH", "PHASE", "CS", "SCLK", "SCK", "CLKOUT", "MCLK", "INT", "IRQ", "ALERT",
    "VREG", "REGN", "INTVCC", "BP", "VCC_OUT", "LDO_OUT", "PMID", "SYS",
)
# Net-name stems that read as control / sense INPUTS (go on the left).
_IN_STEMS = (
    "EN", "ENABLE", "FB", "VFB", "COMP", "RT", "RT_CLK", "SS", "SS_TR", "TRK",
    "TRACK", "SYNC", "MODE", "PWM", "IN", "INP", "INN", "DIN", "SDI", "MOSI",
    "RX", "RXD", "RST", "NRST", "RESET", "ADDR", "ADDR0", "ADDR1", "ILIM",
    "OCP", "VSET", "ISET", "SEL", "CTRL", "CE", "SHDN", "TRIG", "THRES", "CONT",
    "SCL", "SDA", "BOOTSEL", "REF", "CLKIN", "XIN", "XTAL", "D+", "D-", "DP", "DM",
    "CSN", "NCS", "WP", "HOLD", "IO", "GPIO",
)


def _stem(name: str) -> str:
    u = name.strip().upper()
    u = re.sub(r"[^A-Z0-9+_-]", "", u)
    # strip a trailing channel / instance number: VOUT1 → VOUT, ADDR0 stays (listed)
    return u


def _matches(u: str, stems: tuple[str, ...]) -> bool:
    for s in stems:
        if u == s or re.match(rf"^{re.escape(s)}[0-9_]*$", u) or u.startswith(s + "_"):
            return True
    return False


def classify_pin_net(net_name: str | None) -> str:
    """``"ground" | "supply" | "out" | "in" | "other" | "nc"`` for a pad's net."""
    if not net_name:
        return "nc"
    u = _stem(net_name)
    if is_ground_net(u):
        return "ground"
    if _matches(u, _OUT_STEMS):
        return "out"
    if _matches(u, _IN_STEMS):
        return "in"
    if is_power_net(u):
        return "supply"
    return "other"


def _is_strip_ic(part: dict) -> bool:
    ref = str(part.get("ref", ""))
    if not ref or ref[0].upper() in ("J", "P", "X", "T"):   # genuine connectors / test points
        return False
    # an EXPLICIT ``Connector_Generic`` on a U-ref is the same placeholder,
    # written out by circuit_to_spec / the synthesizers (measured: most corpus
    # strip ICs carry it explicitly rather than by footprint fallback)
    lib = part.get("symbol") or default_symbol_for(ref, part.get("footprint", "") or "")
    return bool(_CONN_RE.match(lib))


def _pad_count_of(lib: str) -> int:
    m = re.search(r"Conn_(\d+)x(\d+)$", lib)
    return int(m.group(1)) * int(m.group(2)) if m else 0


def _pad_sort_key(p: str):
    return (0, int(p)) if p.isdigit() else (1, p)


def plan_sides(pads: list[str], net_of: dict[str, str], *,
               horizontal=frozenset()) -> dict[str, list[tuple[str, str]]]:
    """Assign each pad to a side. Returns ``{side: [(pad, name), …]}`` with the
    pads on each side ordered top-to-bottom (left/right) or left-to-right
    (top/bottom), grouped by name so twin pins (VIN/VIN) sit together.

    ``horizontal``: pads that must face left/right — a ``draw`` chain anchors on
    them (see the module docstring). Empty ⇒ the classic plan."""
    sides: dict[str, list[tuple[str, str]]] = {
        "left": [], "right": [], "top": [], "bottom": [], "nc": []}
    cls = {p: classify_pin_net(net_of.get(p)) for p in pads}
    n_supply = sum(1 for p in pads if cls[p] == "supply")
    supply_side = "top" if len(pads) >= _TOP_SUPPLY_MIN_PINS or n_supply >= 3 else "left"
    others = []
    for p in sorted(pads, key=_pad_sort_key):
        name = net_of.get(p) or "NC"
        c = cls[p]
        if c == "ground":
            sides["bottom"].append((p, name))
        elif c == "supply":
            sides[supply_side].append((p, name))
        elif c == "in":
            sides["left"].append((p, name))
        elif c == "out":
            sides["right"].append((p, name))
        elif c == "nc":
            sides.setdefault("nc", []).append((p, "NC"))
        else:
            others.append((p, name))
    for item in others:                      # balance the two signal sides
        side = "left" if len(sides["left"]) <= len(sides["right"]) else "right"
        sides[side].append(item)
    for vert in ("top", "bottom"):           # an anchored pad never faces up/down
        for item in [t for t in sides[vert] if t[0] in horizontal]:
            sides[vert].remove(item)
            side = "left" if len(sides["left"]) <= len(sides["right"]) else "right"
            sides[side].append(item)
    # keep twins adjacent: stable sort by name within a side, NC last
    for s in sides:
        sides[s].sort(key=lambda t: (t[1] == "NC", t[1]))
    return sides


# Top / bottom rows carry the rails: each supply pin gets its own power glyph
# (≈2.5 mm wide) and adjacent DIFFERENT rails (PVIN1 / PVIN2 / VDD) would
# overlap at 2.54 mm — priced inter_net_power_symbol_overlap (measured on
# adp5052 ×5). Two pitches keeps them apart.
_RAIL_PITCH = 5.08


# The (effects (font (size 1.27 1.27))) tail every pin name / number carries.
_PIN_TEXT_EFFECTS = ('\t\t\t\t\t(effects\n\t\t\t\t\t\t(font\n\t\t\t\t\t\t\t(size 1.27 1.27)\n'
                     '\t\t\t\t\t\t)\n\t\t\t\t\t)\n\t\t\t\t)\n')


def _grid(v: float) -> float:
    return round(round(v / 1.27) * 1.27, 2)


def build_symbol_block(lib_id: str, value: str, pads: list[str],
                       net_of: dict[str, str], *, footprint: str = "",
                       horizontal=frozenset()) -> str:
    """Emit a ``(symbol "<lib_id>" …)`` block with four-side pins."""
    name = lib_id.split(":", 1)[1]
    sides = plan_sides(pads, net_of, horizontal=horizontal)
    nl, nr, nt, nb = (len(sides[s]) for s in ("left", "right", "top", "bottom"))
    # body height fits the taller of the two vertical sides; width the wider of
    # the two horizontal sides AND the longest facing name pair.
    rows = max(nl, nr, 1)
    cols = max(nt, nb, 1) * 2          # rail rows sit at _RAIL_PITCH = 2 × _PITCH
    text_w = 0.0
    for i in range(rows):
        lw = len(sides["left"][i][1]) if i < nl else 0
        rw = len(sides["right"][i][1]) if i < nr else 0
        text_w = max(text_w, (lw + rw) * 1.0 + 3.0)   # ~1.0 mm per glyph at 1.27 font + gap
    half_h = _grid(max(rows * _PITCH / 2.0 + _PITCH, 5.08))
    half_w = _grid(max(cols * _PITCH / 2.0 + _PITCH, text_w / 2.0, 7.62))
    L = []
    L.append(f'\t(symbol "{lib_id}"')
    L.append('\t\t(pin_names\n\t\t\t(offset 1.016)\n\t\t)')
    L.append('\t\t(exclude_from_sim no)\n\t\t(in_bom yes)\n\t\t(on_board yes)')

    def prop(k, v, x, y, hide=False):
        h = "\n\t\t\t(hide yes)" if hide else ""
        L.append(f'\t\t(property "{sexpr.escape(k)}" "{sexpr.escape(v)}"\n'
                 f'\t\t\t(at {x} {y} 0){h}\n\t\t\t(effects\n'
                 '\t\t\t\t(font\n\t\t\t\t\t(size 1.27 1.27)\n\t\t\t\t)\n\t\t\t)\n\t\t)')
    prop("Reference", "U", _grid(half_w + 1.27), _grid(half_h + 1.27))
    prop("Value", value, _grid(half_w + 1.27), _grid(-half_h - 1.27))
    prop("Footprint", footprint, 0, _grid(-half_h - 5.08), hide=True)
    prop("Datasheet", "", 0, 0, hide=True)
    prop("Description", f"kicad_mcp synthesised four-side symbol for {value} (SR-1637)",
         0, 0, hide=True)
    L.append(f'\t\t(symbol "{name}_0_1"\n\t\t\t(rectangle\n'
             f'\t\t\t\t(start {-half_w} {half_h})\n\t\t\t\t(end {half_w} {-half_h})\n'
             '\t\t\t\t(stroke\n\t\t\t\t\t(width 0.254)\n\t\t\t\t\t(type default)\n\t\t\t\t)\n'
             '\t\t\t\t(fill\n\t\t\t\t\t(type background)\n\t\t\t\t)\n\t\t\t)\n\t\t)')
    L.append(f'\t\t(symbol "{name}_1_1"')

    def pin(ptype, x, y, rot, pname, pnum):
        L.append(f'\t\t\t(pin {ptype} line\n\t\t\t\t(at {x} {y} {rot})\n'
                 f'\t\t\t\t(length {_PIN_LEN})\n'
                 f'\t\t\t\t(name "{sexpr.escape(pname)}"\n' + _PIN_TEXT_EFFECTS +
                 f'\t\t\t\t(number "{sexpr.escape(pnum)}"\n' + _PIN_TEXT_EFFECTS + '\t\t\t)')

    def ptype_of(pname):
        c = classify_pin_net(None if pname == "NC" else pname)
        if c in ("ground", "supply"):
            return "power_in"
        return "no_connect" if c == "nc" else "passive"

    def col_ys(n):   # centred, top-to-bottom, on the 2.54 grid
        top = _grid((n - 1) * _PITCH / 2.0)
        return [_grid(top - i * _PITCH) for i in range(n)]

    def row_xs(n):
        left = _grid(-(n - 1) * _RAIL_PITCH / 2.0)
        return [_grid(left + i * _RAIL_PITCH) for i in range(n)]

    for (p, pname), y in zip(sides["left"], col_ys(nl), strict=True):
        pin(ptype_of(pname), _grid(-half_w - _PIN_LEN), y, 0, pname, p)
    for (p, pname), y in zip(sides["right"], col_ys(nr), strict=True):
        pin(ptype_of(pname), _grid(half_w + _PIN_LEN), y, 180, pname, p)
    for (p, pname), x in zip(sides["top"], row_xs(nt), strict=True):
        pin(ptype_of(pname), x, _grid(half_h + _PIN_LEN), 270, pname, p)
    for (p, pname), x in zip(sides["bottom"], row_xs(nb), strict=True):
        pin(ptype_of(pname), x, _grid(-half_h - _PIN_LEN), 90, pname, p)
    # Unconnected pads: hidden no_connect pins stacked at the body centre —
    # ERC-quiet, not drawn, not marked, not a keepout (adp5052 has 20 of 49).
    for (p, _pname) in sides.get("nc", []):
        L.append('\t\t\t(pin no_connect line\n\t\t\t\t(at 0 0 0)\n'
                 '\t\t\t\t(length 0)\n\t\t\t\t(hide yes)\n'
                 '\t\t\t\t(name "NC"\n' + _PIN_TEXT_EFFECTS +
                 f'\t\t\t\t(number "{sexpr.escape(p)}"\n' + _PIN_TEXT_EFFECTS + '\t\t\t)')
    L.append('\t\t)')
    L.append('\t)')
    return "\n".join(L)


def _synth_lib_id(value: str, ref: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9_.+-]", "_", value or ref) or ref
    return f"{SYNTH_LIB}:{safe}"


def resolve_synth_ic_symbols(spec, explicit=None) -> bool:
    """Whether this build synthesises four-side IC symbols (see the module docstring):
    an explicit lever value, else the spec's ``synth_ic_symbols`` key, else OFF —
    posed or not (AUTO-on waits for SR-1638)."""
    if explicit is not None:
        return bool(explicit)
    if not isinstance(spec, dict):
        return False
    return bool(spec.get("synth_ic_symbols"))


def strip_ic_refs(spec) -> list[str]:
    """The refs :func:`synthesize_ic_symbols` would consider (strip-placeholder ICs)."""
    if not isinstance(spec, dict):
        return []
    return [str(p["ref"]) for p in spec.get("parts", []) or []
            if isinstance(p, dict) and _is_strip_ic(p)]


def _anchored_pads(draw) -> dict[str, set[str]]:
    """``{ref: {pad, …}}`` every ``draw`` chain entry anchors on (``"REF.PAD"``)."""
    from .draw_keys import chain_entry_keys_error
    out: dict[str, set[str]] = {}
    for e in draw if isinstance(draw, list) else ():
        # SR-2138: an entry carrying a key outside the grammar declines in
        # Layer-2 — it must not shape the synthesised symbol either.
        if isinstance(e, dict) and "place" not in e and chain_entry_keys_error(e):
            continue
        a = e.get("anchor") if isinstance(e, dict) else None
        if isinstance(a, str) and "." in a:
            ref, pad = a.rsplit(".", 1)
            out.setdefault(ref.strip(), set()).add(pad.strip())
    return out


def synthesize_ic_symbols(spec: dict, *, diag=None) -> dict:
    """Return a copy of ``spec`` where every strip-placeholder IC carries a
    synthesised four-side symbol (``symbol`` set, block in ``_lib_symbols``)."""
    out = copy.deepcopy(spec)
    parts = out.get("parts", []) or []
    nets = out.get("nets", []) or []
    net_of: dict[tuple[str, str], str] = {}
    for n in nets:
        for node in n.get("nodes", []) or []:
            if isinstance(node, (list, tuple)) and len(node) >= 2:
                net_of[(str(node[0]), str(node[1]))] = str(n.get("name", ""))
    libs = dict(out.get("_lib_symbols", {}) or {})
    anchored = _anchored_pads(out.get("draw"))
    rewritten = []
    for part in parts:
        if not _is_strip_ic(part):
            continue
        ref = str(part["ref"])
        lib = part.get("symbol") or default_symbol_for(ref, part.get("footprint", "") or "")
        count = _pad_count_of(lib)
        pads = [str(i) for i in range(1, count + 1)]
        my_nets = {p: net_of.get((ref, p)) for p in pads}
        # a part whose pads the design never names can't be sided — leave it
        if not any(my_nets.values()):
            continue
        # two strip ICs with the same value but different wiring need distinct blocks
        value, footprint = str(part.get("value", "")), part.get("footprint", "") or ""
        horiz = frozenset(anchored.get(ref, ()))
        base = _synth_lib_id(value, ref)
        lib_id = base
        k = 2
        while lib_id in libs and libs[lib_id] != build_symbol_block(
                lib_id, value, pads, my_nets, footprint=footprint, horizontal=horiz):
            lib_id = f"{base}_{k}"
            k += 1
        libs[lib_id] = build_symbol_block(lib_id, value, pads, my_nets, footprint=footprint,
                                          horizontal=horiz)
        if diag is not None and horiz:
            moved = sorted(p for side in ("top", "bottom")
                           for p, _ in plan_sides(pads, my_nets)[side] if p in horiz)
            if moved:
                diag.record(component="ic_symbol_synth", subject=ref, decision=lib_id,
                            rule="anchor_kept_horizontal",
                            rationale=f"draw anchors on pad(s) {moved}: kept off the rail rows")
        part["symbol"] = lib_id
        rewritten.append(ref)
        if diag is not None:
            diag.record(component="ic_symbol_synth", subject=ref, decision=lib_id,
                        rule="strip_placeholder", rationale=f"{count} pads sided from net names")
    if libs:
        out["_lib_symbols"] = libs
    out["_synth_ic_refs"] = rewritten
    return out
