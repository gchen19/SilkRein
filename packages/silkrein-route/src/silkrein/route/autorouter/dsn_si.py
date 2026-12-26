"""Phase 16 Thread C — inject SI routing constraints into a Specctra DSN.

The Phase-16 SI rules (crosstalk aggressor↔victim clearances + geometric
switcher keep-out areas) are emitted as a KiCad ``.kicad_dru`` file that
``kicad-cli pcb drc`` enforces **after** routing. The Freerouting autorouter,
however, only sees the ``.dsn`` we hand it — it never reads ``.kicad_dru`` — so
it happily routes straight into violations the post-route DRC then flags.

This module closes that gap: given an exported DSN's *text* plus the same rule
objects the ``.kicad_dru`` is built from, it rewrites the DSN so Freerouting
honours (best-effort) the two geometry-bearing constraint families:

* **Crosstalk clearances** → Specctra **net classes** (one per aggressor net,
  one per victim net) plus ``class_class`` clearance rules at each
  :class:`CrosstalkRule.min_spacing_mm`. Freerouting's DSN reader recognises
  ``class``, ``class_class`` (``(classes A B)`` + a ``(rule (clearance N))``),
  and clearance-class pairs — verified against the bundled
  ``freerouting-2.2.4.jar`` parser (``NetClass$ClassClass`` carries
  ``class_names`` + ``rules``; ``Rule$ClearanceRule`` carries ``value`` +
  ``clearance_class_pairs``).
* **Switcher keep-outs** → ``(keepout "name" (polygon <layer> 0 x1 y1 …))``
  regions inside the ``(structure …)`` scope, on every copper layer. The jar's
  ``Structure$KeepoutType`` enum (``keepout`` / ``via_keepout`` /
  ``place_keepout``) and ``Shape.read_area_scope`` (POLYGON/RECTANGLE/…)
  confirm the token + nesting.

**Units.** KiCad exports ``(resolution um 10)`` and ``(unit um)`` — coordinates
are plain micrometres (the ``10`` is the grid resolution, not a unit
multiplier). We parse the ``(resolution <unit> …)`` token and scale mm → that
unit so the injection survives a non-``um`` export. Coordinates are also
**y-negated** to match KiCad's DSN convention (board y grows down, Specctra y
grows up — the exported boundary path confirms negative y).

**Default-off byte-identical (project hard rule).** With no rules *and* no
areas, :func:`augment_dsn_text` returns its input unchanged.

**Verification status.** The DSN *structure* is statically verified against a
real KiCad-exported DSN and the Freerouting jar's parser class shapes
(``tests/test_dsn_si_rules.py``). The end-to-end "Freerouting actually keeps the
injected clearance" round-trip is **VERIFIED** against ``freerouting-2.2.4``
(``tests/test_dsn_si_roundtrip.py``, ``freerouting`` marker, Java 25): a routed
aggressor↔victim pair opens from its plain spacing to ≥ the injected clearance
while non-injected pairs stay put. That verification is what surfaced the
load-bearing per-class-clearance + strip-from-default requirement above; the
naive bare-class form was parsed but silently ignored by the router.

**Jar scope.** Every "verified" above was first verified against ``freerouting-2.2.4``
and **re-verified on the pinned 2.5.0** (SR-2117, 2026-10-30): the injected pair opened
378 -> 1406 um and no other pair moved (2.2.4 also widened GND<->VDD 433 -> 860 um).
A different jar — ``FREEROUTING_JAR``, or the router bench's ``--fr-jar`` — is not
covered; re-run the ``freerouting``-marked round-trip against it before relying on
the injection.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable, Optional

from .plane_layers import _DSN_NAME

# Specctra/DSN length-unit → micrometre conversion. KiCad exports ``um``; the
# others are honoured only so a non-default export doesn't get mis-scaled.
_UNIT_TO_UM = {
    "um": 1.0,
    "mm": 1000.0,
    "inch": 25400.0,
    "mil": 25.4,
}


def _detect_unit(dsn_text: str) -> str:
    """The DSN's length unit from its ``(resolution <unit> …)`` token.

    Falls back to the ``(unit <unit>)`` token, then ``um`` (KiCad's default).
    """
    m = re.search(r"\(resolution\s+(\w+)", dsn_text)
    if m and m.group(1).lower() in _UNIT_TO_UM:
        return m.group(1).lower()
    m = re.search(r"\(unit\s+(\w+)", dsn_text)
    if m and m.group(1).lower() in _UNIT_TO_UM:
        return m.group(1).lower()
    return "um"


def _mm_to_unit(mm: float, unit: str) -> float:
    """Convert millimetres to the DSN's length unit."""
    return mm * 1000.0 / _UNIT_TO_UM[unit]


def _fmt(v: float) -> str:
    """Format a DSN scalar: integers stay integral, else trim trailing zeros."""
    if abs(v - round(v)) < 1e-9:
        return str(int(round(v)))
    return f"{v:.4f}".rstrip("0").rstrip(".")


def _sanitize_class_name(net: str) -> str:
    """A Specctra-safe net-class identifier derived from a net name.

    Net names can contain ``/`` (hierarchical), ``+``, ``-`` etc.; map any run
    of non-alphanumerics to ``_`` and prefix so the class can't collide with a
    bare net name (``class`` and ``net`` share a namespace in Freerouting).
    """
    return "si_" + re.sub(r"[^A-Za-z0-9]+", "_", net).strip("_")


def _copper_layers(dsn_text: str) -> list[str]:
    """Copper-layer tokens from the ``(structure …)`` ``(layer NAME (type signal))``
    entries, verbatim (a name with a space keeps its quotes, #616) — keep-out
    polygons get emitted on each. Empty ⇒ caller defaults."""
    layers: list[str] = []
    for m in re.finditer(r"\(layer\s+" + _DSN_NAME, dsn_text):
        name = m.group(1)
        if name not in layers:
            layers.append(name)
    return layers


def _find_scope_close(dsn_text: str, scope_open_idx: int) -> int:
    """Index of the ``)`` that closes the scope whose ``(`` is at
    ``scope_open_idx`` (bracket-balanced, quote-aware)."""
    depth = 0
    in_quote = False
    i = scope_open_idx
    n = len(dsn_text)
    while i < n:
        c = dsn_text[i]
        if c == '"':
            in_quote = not in_quote
        elif not in_quote:
            if c == "(":
                depth += 1
            elif c == ")":
                depth -= 1
                if depth == 0:
                    return i
        i += 1
    raise ValueError("unbalanced DSN scope")


def _scope_indent(dsn_text: str, scope_open_idx: int) -> str:
    """Leading whitespace of the line containing ``scope_open_idx`` (so injected
    children line up with the scope's existing body)."""
    line_start = dsn_text.rfind("\n", 0, scope_open_idx) + 1
    indent = ""
    for ch in dsn_text[line_start:scope_open_idx]:
        if ch in " \t":
            indent += ch
        else:
            break
    return indent


# --- crosstalk → net classes + class_class clearance -----------------------


def _crosstalk_blocks(
    rules, unit: str, *, via_name: Optional[str], def_width: float,
    def_clearance: float,
) -> tuple[list[str], list[str]]:
    """``(class …)`` + ``(class_class …)`` text blocks for the crosstalk rules.

    Returns ``(class_blocks, class_class_blocks)`` so the caller can place them
    inside the ``(network …)`` scope (where Freerouting reads both). One single-
    net class per distinct aggressor and victim; one ``class_class`` clearance
    per :class:`CrosstalkRule` at its ``min_spacing_mm`` (scaled to ``unit``).

    **Each ``(class …)`` carries its own ``(rule (clearance …))`` and (if the
    board defines one) a ``(circuit (use_via …))``.** This is load-bearing, not
    cosmetic: in Freerouting 2.x ``Network.insert_net_class`` only assigns a net
    to a *dedicated* clearance class when its class defines a clearance rule. A
    bare ``(class si_X X)`` leaves the net in the default clearance class, so the
    ``class_class`` matrix entry is inserted but **never consulted** — the
    injected clearance is silently ignored by the router. The per-class clearance
    keeps each net's baseline clearance at the board default (so non-injected
    pairs are unaffected); only the ``class_class`` entry elevates the specific
    aggressor↔victim pair. Verified live against ``freerouting-2.2.4`` (a CLK↔RST
    analogue opened from 0.38 mm to ≥ the injected clearance; non-injected pairs
    stayed put). The caller must also strip these nets from any pre-existing
    ``(class …)`` (see :func:`_strip_nets_from_classes`) so the net lands in
    exactly its ``si_`` class.
    """
    # Stable de-dup: a net appears once as a class even if it's in many pairs.
    net_class: dict[str, str] = {}
    order: list[str] = []
    for r in rules:
        for net in (r.aggressor, r.victim):
            if net and net not in net_class:
                net_class[net] = _sanitize_class_name(net)
                order.append(net)

    use_via = (
        f"\n  (circuit (use_via {_quote_if_needed(via_name)}))" if via_name else ""
    )
    base_rule = f"(rule (width {_fmt(def_width)}) (clearance {_fmt(def_clearance)}))"
    class_blocks = [
        f"(class {net_class[net]} {_quote_if_needed(net)}"
        f"{use_via}\n"
        f"  {base_rule}\n"
        f")"
        for net in order
    ]

    cc_blocks: list[str] = []
    seen_pairs: set[tuple[str, str, str]] = set()
    for r in rules:
        if not r.aggressor or not r.victim:
            continue
        ca, cv = net_class[r.aggressor], net_class[r.victim]
        clr = _fmt(_mm_to_unit(r.min_spacing_mm, unit))
        key = (ca, cv, clr)
        if key in seen_pairs:
            continue
        seen_pairs.add(key)
        cc_blocks.append(
            f"(class_class (classes {ca} {cv})\n"
            f"  (rule (clearance {clr}))\n"
            f")"
        )
    return class_blocks, cc_blocks


def _impedance_class_blocks(
    widths, unit: str, *, via_name: Optional[str], def_clearance: float,
) -> list[str]:
    """``(class …)`` blocks pinning each impedance-controlled net's trace width.

    SR-544: ``board.impedance_targets`` back-solved the stackup and was then
    dropped before routing, so Freerouting laid the one net whose width was
    explicitly specified at the board default — 0.25 mm where 0.90 mm was
    declared, roughly 116 Ω into a 50 Ω antenna, with nothing warning.

    Specctra net classes carry ``(rule (width …))`` and Freerouting honours
    them; this is the same mechanism the crosstalk clearances already ride on
    (``Network.insert_net_class``), so the net must be stripped from every
    other class first or the router keeps the default.

    The class width is the FULL impedance width, never the SR-546 neck: the
    neck exists so a pad escape is legal, and letting the router route the
    whole net at neck width would reintroduce exactly the defect. The escape
    itself is handed to the router as fixed wiring instead.

    Each entry is an ``analysis.layout_rules.ImpedanceWidthRule`` (or any
    object/dict with ``net`` + ``width_mm``).
    """
    use_via = (
        f"\n  (circuit (use_via {_quote_if_needed(via_name)}))" if via_name else ""
    )
    blocks: list[str] = []
    seen: set[str] = set()
    for w in widths:
        get = w.get if isinstance(w, dict) else (lambda k, d=None: getattr(w, k, d))
        net = get("net")
        width_mm = get("width_mm")
        if not net or not width_mm:
            continue
        net = str(net)
        if net in seen:
            continue
        seen.add(net)
        # Distinct prefix from the crosstalk classes' ``si_`` so the two
        # families never collide on one net name.
        cls = "z_" + re.sub(r"[^A-Za-z0-9_]", "_", net)
        blocks.append(
            f"(class {cls} {_quote_if_needed(net)}"
            f"{use_via}\n"
            f"  (rule (width {_fmt(_mm_to_unit(float(width_mm), unit))}) "
            f"(clearance {_fmt(def_clearance)}))\n"
            f")"
        )
    return blocks


# --- SR-751: isolation domains → class-to-class routing clearance -------------


@dataclass(frozen=True)
class IsolationClassRule:
    """One domain pair's routing clearance, as a Specctra class-to-class rule.

    SR-751 (Layer 4 of the SR-747 safety epic). SR-750 derives a required creepage +
    clearance per isolation domain pair and writes them into the project
    ``.kicad_dru``, which stock ``kicad-cli pcb drc`` enforces **after** the
    router has already laid copper. Freerouting never reads a ``.kicad_dru``,
    so without this the safety spacing is a post-hoc complaint rather than a
    routing constraint — the SR-544 intent-drop shape this epic exists to stop.

    ``class_a`` / ``class_b`` are the ``ISO_<DOMAIN>`` net-class names SR-750
    already wrote into the ``.kicad_pro``; reusing them verbatim means a human
    reading the DSN, the ``.kicad_dru`` and the project file sees one vocabulary.

    ``router_clearance_mm`` is what the ROUTER is held to and is deliberately
    **not** simply ``clearance_mm``: on a bare board two same-layer tracks'
    surface path equals their air path, so routing to the (smaller) clearance
    guarantees a creepage violation the moment ``creepage_mm > clearance_mm`` —
    which is every row the 60601-1 table ships. See
    :func:`..authoring.isolation_layout.router_clearance_mm` for the derivation
    and for the slot credit that legitimately relaxes it.
    """
    class_a: str
    class_b: str
    nets_a: tuple[str, ...]
    nets_b: tuple[str, ...]
    router_clearance_mm: float
    domains: tuple[str, str] = ()
    creepage_mm: float | None = None
    clearance_mm: float | None = None
    rationale: str = ""

    @property
    def nets(self) -> set[str]:
        return set(self.nets_a) | set(self.nets_b)

    def as_dict(self) -> dict:
        return {
            "classes": [self.class_a, self.class_b],
            "domains": list(self.domains),
            "nets_a": list(self.nets_a), "nets_b": list(self.nets_b),
            "router_clearance_mm": self.router_clearance_mm,
            "creepage_mm": self.creepage_mm,
            "clearance_mm": self.clearance_mm,
            "rationale": self.rationale,
        }


def _isolation_blocks(
    rules, unit: str, *, via_name: str | None, def_width: float,
    def_clearance: float,
) -> tuple[list[str], list[str]]:
    """``(class ISO_X …)`` + ``(class_class …)`` blocks for the isolation rules.

    Structurally the crosstalk path (:func:`_crosstalk_blocks`) with one
    difference that matters: an isolation class is **multi-net** — it is the
    whole domain — where a crosstalk class is a single net. Every load-bearing
    detail carries over unchanged and for the same measured reason:

    * each ``(class …)`` must carry its own ``(rule (clearance …))`` or
      Freerouting 2.x leaves its nets in the *default* clearance class and the
      ``class_class`` matrix entry is inserted but never consulted;
    * that per-class clearance stays at the **board default**, so spacing
      *within* a domain is untouched — the standard asks for distance between
      domains, never mains-track-to-mains-track;
    * the caller must strip these nets from every pre-existing ``(class …)``
      (:func:`_strip_nets_from_classes`) or the net sits in two classes and the
      router keeps the default.

    **One ``class_class`` per PAIR, at that pair's own distance.** SR-702's trap
    is a per-pair rule collapsing into a single global widest clearance: it
    routes legally, it looks like success, and it silently over-spaces every
    other pair while proving nothing about the one under test. A three-domain
    board with 1xMOOP and 2xMOPP pairs must emit two entries carrying two
    distinct numbers. :func:`..autorouter.isolation_dsn.verify_isolation_dsn`
    asserts exactly that against the written file.
    """
    use_via = (
        f"\n  (circuit (use_via {_quote_if_needed(via_name)}))" if via_name else ""
    )
    base_rule = f"(rule (width {_fmt(def_width)}) (clearance {_fmt(def_clearance)}))"

    # A domain can appear in several pairs; emit its class exactly once, in
    # first-seen order so the DSN diff is stable.
    class_nets: dict[str, tuple[str, ...]] = {}
    for r in rules:
        for cname, nets in ((r.class_a, r.nets_a), (r.class_b, r.nets_b)):
            if cname not in class_nets:
                class_nets[cname] = tuple(nets)

    class_blocks = [
        f"(class {_quote_if_needed(cname)} "
        + " ".join(_quote_if_needed(n) for n in nets)
        + f"{use_via}\n  {base_rule}\n)"
        for cname, nets in class_nets.items()
        if nets
    ]

    cc_blocks: list[str] = []
    seen: set[tuple[str, str]] = set()
    for r in rules:
        if not r.nets_a or not r.nets_b:
            continue
        key = tuple(sorted((r.class_a, r.class_b)))
        if key in seen:
            continue
        seen.add(key)  # type: ignore[arg-type]
        clr = _fmt(_mm_to_unit(r.router_clearance_mm, unit))
        cc_blocks.append(
            f"(class_class (classes {_quote_if_needed(r.class_a)} "
            f"{_quote_if_needed(r.class_b)})\n"
            f"  (rule (clearance {clr}))\n"
            f")"
        )
    return class_blocks, cc_blocks


def _quote_if_needed(tok: str) -> str:
    """Quote a token that contains whitespace or DSN-special chars."""
    if tok and re.fullmatch(r"[A-Za-z0-9_.+\-]+", tok):
        return tok
    return '"' + tok.replace('"', r"\"") + '"'


def _layer_token(layer: str, layer_names: dict[str, str] | None = None) -> str:
    """The DSN's token for a canonical copper layer: its user name when the
    designer renamed it (``layer_names``), quoted where it has to be (#616)."""
    return _quote_if_needed((layer_names or {}).get(layer, layer))


def _board_via_name(dsn_text: str) -> Optional[str]:
    """The board's default via padstack name from ``(via "…")`` in the structure
    scope, so an injected ``si_`` class can route with the same via. ``None`` ⇒
    omit ``use_via`` (the class then inherits the autorouter default via)."""
    m = re.search(r'\(via\s+"([^"]+)"', dsn_text)
    return m.group(1) if m else None


def _trace_defaults(dsn_text: str) -> tuple[float, float]:
    """``(default_width, default_clearance)`` (DSN units) from the structure-level
    ``(rule (width …) (clearance …))``, falling back to any rule, then KiCad's
    200 um / 150 um defaults. Used to give each ``si_`` class a baseline rule that
    leaves non-injected clearances at the board default."""
    width = clearance = None
    sm = re.search(r"\(structure\b", dsn_text)
    scope = dsn_text
    if sm:
        scope = dsn_text[sm.start():_find_scope_close(dsn_text, sm.start()) + 1]
    wm = re.search(r"\(width\s+([\d.]+)\)", scope)
    cm = re.search(r"\(clearance\s+([\d.]+)\)", scope)
    if wm:
        width = float(wm.group(1))
    if cm:
        clearance = float(cm.group(1))
    if width is None:
        m = re.search(r"\(width\s+([\d.]+)\)", dsn_text)
        width = float(m.group(1)) if m else 200.0
    if clearance is None:
        m = re.search(r"\(clearance\s+([\d.]+)\)", dsn_text)
        clearance = float(m.group(1)) if m else 150.0
    return width, clearance


def _strip_nets_from_classes(dsn_text: str, nets: set[str]) -> str:
    """Remove ``nets`` tokens from every pre-existing ``(class NAME tok tok …``
    net-list line. A Specctra net belongs to exactly one class; leaving a net in
    ``kicad_default`` *and* an ``si_`` class means the router keeps it in the
    default clearance class and the injected ``class_class`` never binds. Matches
    only ``(class `` (with a space) so ``(class_class …`` is untouched."""
    def repl(m: "re.Match") -> str:
        name, rest = m.group(1), m.group(2)
        kept = [t for t in rest.split() if t not in nets]
        return f"(class {name}" + (" " + " ".join(kept) if kept else "")

    return re.sub(r"\(class\s+(\S+)([^\n(]*)", repl, dsn_text)


# --- Phase 17 D4: pre-routed fixed wiring → (wiring …) ----------------------


_WIRE_TYPES = ("fix", "protect", "shove_fixed")


@dataclass
class FixedWire:
    """A pre-routed trace to drop into the DSN ``(wiring …)`` scope.

    ``points`` are board-mm vertices (scaled to the DSN unit + y-negated on
    emit, matching the keep-out convention). ``layer`` is the canonical copper
    layer (``"F.Cu"`` / ``"In2.Cu"`` / …); :func:`augment_dsn_text` writes a
    renamed one as the DSN names it. ``wire_type`` is Freerouting's
    ``FixedState`` token — ``fix`` (immovable), ``protect`` (kept but the router
    may route around), or ``shove_fixed`` (the router may shove but not delete).
    Freerouting's ``io.specctra.parser.Wiring.calc_fixed`` reads this.
    """
    net: str
    layer: str
    width_mm: float
    points: list[tuple[float, float]]
    wire_type: str = "fix"


@dataclass
class FixedVia:
    """A pre-placed via for the ``(wiring …)`` scope. ``padstack`` defaults to the
    board's via padstack (the ``(via "…")`` declared in the structure scope)."""
    net: str
    at_mm: tuple[float, float]
    padstack: Optional[str] = None
    wire_type: str = "fix"


def _wiring_blocks(wires, vias, unit: str, default_via: Optional[str],
                   layer_names: dict[str, str] | None = None) -> list[str]:
    """``(wire (path …) … (type …))`` + ``(via …)`` blocks for the wiring scope.

    Coordinates + widths scale mm → ``unit``; y is negated (KiCad DSN convention).
    A via without an explicit ``padstack`` uses ``default_via``; if neither is
    available the via is skipped (a via needs a declared padstack to route)."""
    def g(obj, attr, default=None):
        return obj.get(attr, default) if isinstance(obj, dict) else getattr(obj, attr, default)

    blocks: list[str] = []
    for w in wires:
        pts = g(w, "points") or []
        if len(pts) < 2:
            continue  # a path needs at least two vertices
        wtype = g(w, "wire_type", "fix")
        if wtype not in _WIRE_TYPES:
            wtype = "fix"
        coords = " ".join(
            f"{_fmt(_mm_to_unit(x, unit))} {_fmt(_mm_to_unit(-y, unit))}"
            for x, y in pts
        )
        blocks.append(
            f"(wire (path {_layer_token(g(w, 'layer'), layer_names)} "
            f"{_fmt(_mm_to_unit(g(w, 'width_mm'), unit))} {coords}) "
            f"(net {_quote_if_needed(g(w, 'net'))}) (type {wtype}))"
        )
    for v in vias:
        ps = g(v, "padstack") or default_via
        if ps is None:
            continue
        wtype = g(v, "wire_type", "fix")
        if wtype not in _WIRE_TYPES:
            wtype = "fix"
        x, y = g(v, "at_mm")
        blocks.append(
            f"(via {_quote_if_needed(ps)} {_fmt(_mm_to_unit(x, unit))} "
            f"{_fmt(_mm_to_unit(-y, unit))} (net {_quote_if_needed(g(v, 'net'))}) "
            f"(type {wtype}))"
        )
    return blocks


# --- switcher keep-out → (keepout …) polygons ------------------------------


def _keepout_blocks(areas, unit: str, layers: list[str]) -> list[str]:
    """``(keepout "name" (polygon <layer> 0 x1 y1 …))`` blocks, one per area per
    copper layer (``layers`` are DSN tokens, written verbatim). Coordinates are
    scaled to ``unit`` and y-negated (KiCad DSN convention). ``polygon`` aperture
    width 0 = the polygon outline itself.

    An area flagged ``via_only`` emits ``(via_keepout …)`` instead — bars only vias
    (not tracks or planes), so a stitch via can be kept out of a corridor without
    punching a hole in a plane net (Freerouting's ``Structure$KeepoutType`` enum)."""
    blocks: list[str] = []
    use_layers = layers or ["F.Cu", "B.Cu"]
    for a in areas:
        name = a["name"] if isinstance(a, dict) else a.name
        poly = a["polygon"] if isinstance(a, dict) else a.polygon
        via_only = (a.get("via_only", False) if isinstance(a, dict)
                    else getattr(a, "via_only", False))
        if not poly:
            continue
        token = "via_keepout" if via_only else "keepout"
        coords = " ".join(
            f"{_fmt(_mm_to_unit(x, unit))} {_fmt(_mm_to_unit(-y, unit))}"
            for x, y in poly
        )
        for layer in use_layers:
            blocks.append(
                f'({token} "{name}" (polygon {layer} 0 {coords}))'
            )
    return blocks


# --- SR-547: net-motivated corridors through a declared board keep-out --------
#
# What the DSN can and cannot say (verified with ``javap`` against
# ``freerouting-2.2.4.jar``, the jar the KiCad plugin ships):
#
# * ``(keepout …)`` / ``(via_keepout …)`` / ``(place_keepout …)`` are read by
#   ``Structure.insert_keepout`` and inserted via
#   ``BasicBoard.insert_obstacle(Area, layer, clearance_class, FixedState)`` —
#   the overload **without** a net array. The keepout scope's only optional rule
#   handle is ``(clearance_class <name>)``.
# * ``ObstacleArea.is_obstacle(Item)`` *does* start with
#   ``if (p_other.shares_net(this)) return false;`` — so the board model can
#   express a net exception. Nothing in the DSN reader ever populates those
#   nets.
# * ``(plane <net> <shape>)`` is the one structure-scope construct that carries a
#   net, but ``Structure`` inserts it with ``insert_conduction_area(…,
#   is_obstacle=false, …)``, so it obstructs nothing.
#
# **There is therefore no net-scoped keep-out in DSN as Freerouting 2.2.4 reads
# it.** Issue SR-547's Ask 1c cannot be a net attribute. What *is* expressible is
# geometry: emit the region minus a corridor the invited net may pass through.
# Enforcement does not move — the ``.kicad_dru`` ``insideArea`` rule still bars
# every other net from the whole region, corridor included, and post-route DRC
# is still the gate — but the router stops concluding the feed is impossible.
#
# (``Shape.read_area_scope`` also honours ``(window <shape>)`` for keepouts, and
# ``Shape.transform_area_to_board`` turns shape #2..n into holes of a
# ``PolylineArea``. That is a second, more compact encoding of the same intent.
# We emit the tiled subtraction instead because plain ``(keepout … (polygon …))``
# is the form already round-trip-verified against the jar, and it does not
# depend on how FR's area code handles a hole coincident with its border.)

# Coordinate agreement tolerance, in mm, when matching a DSN keep-out polygon
# against a declared ``board.keepouts`` rectangle. KiCad writes integral µm.
_KEEPOUT_MATCH_TOL_MM = 0.005

# One ``(keepout <name?> (polygon <layer> <aperture> <coords…>))`` on one line —
# the shape KiCad's ExportSpecctraDSN writes for a rule area (name is ``""``).
_KEEPOUT_RE = re.compile(
    r'\(keepout\s+(?P<name>"[^"]*"|[^\s()]+)?\s*'
    r'\(polygon\s+(?P<layer>"[^"]*"|[^\s()]+)\s+(?P<aper>[-\d.]+)\s+'
    r"(?P<coords>[-\d.\s]+?)\)\s*\)"
)


def _bbox(pts: list[tuple[float, float]]) -> tuple[float, float, float, float]:
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def _rect_subtract(
    region: tuple[float, float, float, float],
    holes: Iterable[Iterable[float]],
) -> list[tuple[float, float, float, float]]:
    """``region`` minus ``holes`` as a list of axis-aligned rectangles.

    Grid-decomposes on every hole edge, drops the covered cells, then merges
    runs along x and identical adjacent bands along y so the output stays a
    handful of rectangles rather than a cell soup. Holes are clipped to the
    region; a hole that swallows it returns ``[]``.
    """
    lo_x, lo_y, hi_x, hi_y = region
    clipped: list[tuple[float, float, float, float]] = []
    for h in holes:
        a, b, c, d = (float(v) for v in h)
        hx0, hx1 = max(lo_x, min(a, c)), min(hi_x, max(a, c))
        hy0, hy1 = max(lo_y, min(b, d)), min(hi_y, max(b, d))
        if hx1 - hx0 > 0 and hy1 - hy0 > 0:
            clipped.append((hx0, hy0, hx1, hy1))
    if not clipped:
        return [(lo_x, lo_y, hi_x, hi_y)]

    xs = sorted({lo_x, hi_x, *(v for h in clipped for v in (h[0], h[2]))})
    ys = sorted({lo_y, hi_y, *(v for h in clipped for v in (h[1], h[3]))})
    # keep[j][i] — cell (xs[i]..xs[i+1]) × (ys[j]..ys[j+1]) survives?
    keep: list[list[bool]] = []
    for j in range(len(ys) - 1):
        cy = (ys[j] + ys[j + 1]) / 2.0
        row = []
        for i in range(len(xs) - 1):
            cx = (xs[i] + xs[i + 1]) / 2.0
            row.append(not any(hx0 <= cx <= hx1 and hy0 <= cy <= hy1
                               for hx0, hy0, hx1, hy1 in clipped))
        keep.append(row)

    # Runs along x per band, then merge vertically-identical adjacent bands.
    def _runs(row: list[bool]) -> list[tuple[int, int]]:
        runs, start = [], None
        for i, alive in enumerate(row):
            if alive and start is None:
                start = i
            elif not alive and start is not None:
                runs.append((start, i))
                start = None
        if start is not None:
            runs.append((start, len(row)))
        return runs

    out: list[tuple[float, float, float, float]] = []
    j = 0
    while j < len(keep):
        runs = _runs(keep[j])
        if not runs:
            j += 1
            continue
        k = j + 1
        while k < len(keep) and _runs(keep[k]) == runs:
            k += 1
        for i0, i1 in runs:
            out.append((xs[i0], ys[j], xs[i1], ys[k]))
        j = k
    return out


def _keepout_polygon_block(
    name: str, layer: str, aper: str,
    rect: tuple[float, float, float, float], unit: str,
) -> str:
    """One ``(keepout "name" (polygon …))`` for a board-mm rectangle.

    Vertex order and y-negation match what KiCad's exporter writes (first point
    repeated to close the ring), so a rewritten keep-out reads like a native one.
    """
    x0, y0, x1, y1 = rect
    ring = [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]
    coords = "  ".join(
        f"{_fmt(_mm_to_unit(x, unit))} {_fmt(_mm_to_unit(-y, unit))}"
        for x, y in ring
    )
    return f'(keepout "{name}" (polygon {layer} {aper}  {coords}))'


def rewrite_board_keepouts(
    dsn_text: str, board_keepouts: Iterable, *, unit: str | None = None,
) -> tuple[str, list[dict]]:
    """SR-547 — replace blanket DSN keep-outs with corridor-carved ones.

    KiCad's ``ExportSpecctraDSN`` writes each declared ``board.keepouts`` rule
    area as an un-named, net-blind ``(keepout "" (polygon <layer> 0 …))``, once
    per copper layer of the zone. For every such polygon whose bounding box
    matches a declared keep-out that carries ``allow_windows_mm`` (the corridors
    :func:`authoring.pcb_writer._keepout_allow_corridors` derived from
    ``allow_nets`` + pad geometry), the single blanket polygon is replaced by the
    region **minus** those corridors — named, so the router's log and any later
    reader can tell which declaration it came from.

    Keep-outs with no ``allow_windows_mm`` (i.e. no ``allow_nets``, or no
    allowed-net pad inside the region) are left **exactly** as exported, as is
    every keep-out we can't match to a declaration — switcher keep-outs and
    hand-drawn rule areas are untouched.

    Returns ``(new_text, applied)`` where each ``applied`` entry is
    ``{name, layer, windows, replaced_with}``.
    """
    decls: list[dict] = []
    for ko in board_keepouts or ():
        get = ko.get if isinstance(ko, dict) else (
            lambda k, d=None, _o=ko: getattr(_o, k, d))
        wins = list(get("allow_windows_mm", []) or [])
        rect = get("rect_mm")
        name = get("name")
        if not wins or not rect or not name:
            continue
        x0, y0, x1, y1 = (float(v) for v in rect)
        decls.append({
            "name": str(name),
            "region": (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)),
            "windows": wins,
        })
    if not decls:
        return dsn_text, []

    u = unit or _detect_unit(dsn_text)
    scale = _UNIT_TO_UM[u] / 1000.0        # DSN units → mm
    applied: list[dict] = []

    def _replace(m: re.Match[str]) -> str:
        raw = m.group("coords").split()
        if len(raw) < 6 or len(raw) % 2:
            return m.group(0)
        try:
            pts = [(float(raw[i]) * scale, -float(raw[i + 1]) * scale)
                   for i in range(0, len(raw), 2)]
        except ValueError:
            return m.group(0)
        bx0, by0, bx1, by1 = _bbox(pts)
        for d in decls:
            rx0, ry0, rx1, ry1 = d["region"]
            if max(abs(bx0 - rx0), abs(by0 - ry0),
                   abs(bx1 - rx1), abs(by1 - ry1)) > _KEEPOUT_MATCH_TOL_MM:
                continue
            parts = _rect_subtract(d["region"], d["windows"])
            if not parts:
                return m.group(0)     # corridors swallow it — keep the original
            layer, aper = m.group("layer"), m.group("aper")
            applied.append({"name": d["name"], "layer": layer.strip('"'),
                            "windows": [list(w) for w in d["windows"]],
                            "replaced_with": len(parts)})
            # One block per line, lined up with the polygon we're replacing —
            # a DSN nobody can read is a DSN nobody checks.
            sep = "\n" + _scope_indent(dsn_text, m.start())
            return sep.join(
                _keepout_polygon_block(d["name"], layer, aper, r, u)
                for r in parts
            )
        return m.group(0)

    return _KEEPOUT_RE.sub(_replace, dsn_text), applied


# --- injection -------------------------------------------------------------


def _inject_into_scope(
    dsn_text: str, scope_keyword: str, blocks: list[str],
) -> str:
    """Insert ``blocks`` just before the close of the top-level ``(scope_keyword …)``
    scope, indented to match. Raises if the scope isn't found."""
    if not blocks:
        return dsn_text
    m = re.search(r"\(" + re.escape(scope_keyword) + r"\b", dsn_text)
    if not m:
        raise ValueError(f"DSN has no ({scope_keyword} …) scope to inject into")
    open_idx = m.start()
    close_idx = _find_scope_close(dsn_text, open_idx)
    base_indent = _scope_indent(dsn_text, open_idx)
    child_indent = base_indent + "  "
    rendered = "".join(
        child_indent + line + "\n"
        for block in blocks
        for line in block.split("\n")
    )
    # Place before the closing ')'; ensure it sits on its own line region.
    insert_at = close_idx
    prefix = dsn_text[:insert_at]
    if not prefix.endswith("\n"):
        rendered = "\n" + rendered
    return prefix + rendered + dsn_text[insert_at:]


def augment_dsn_text(
    dsn_text: str,
    *,
    crosstalk_rules: Optional[Iterable] = None,
    keepout_areas: Optional[Iterable] = None,
    fixed_wires: Optional[Iterable] = None,
    fixed_vias: Optional[Iterable] = None,
    impedance_widths: Optional[Iterable] = None,
    board_keepouts: Iterable | None = None,
    isolation_rules: Iterable | None = None,
    layer_names: dict[str, str] | None = None,
) -> str:
    """Return ``dsn_text`` with SI constraints injected (default-off identity).

    Parameters
    ----------
    dsn_text:
        A Specctra DSN as exported by KiCad (``ExportSpecctraDSN``).
    crosstalk_rules:
        Iterable of :class:`analysis.layout_rules.CrosstalkRule` (or anything
        with ``.aggressor`` / ``.victim`` / ``.min_spacing_mm``). Each pair
        becomes a ``class_class`` clearance between single-net classes, placed
        in the ``(network …)`` scope.
    keepout_areas:
        Iterable of :class:`analysis.layout_rules.SwitcherKeepoutArea` (or its
        ``to_dict()`` form). Each becomes ``(keepout …)`` polygons on every
        copper layer, placed in the ``(structure …)`` scope.
    impedance_widths:
        SR-544 — iterable of :class:`analysis.layout_rules.ImpedanceWidthRule`
        (or its dict form). Each becomes a single-net ``(class …)`` carrying
        ``(rule (width …))`` in the ``(network …)`` scope, so Freerouting
        routes a declared 50 Ω net at its declared width instead of the board
        default. Without it the impedance intent stops at the stackup solver.
    fixed_wires / fixed_vias:
        Phase 17 D4 — pre-routed :class:`FixedWire` / :class:`FixedVia` (or their
        dict forms). Each becomes a ``(wire (path …) (type fix))`` /
        ``(via … (type fix))`` in the ``(wiring …)`` scope, so the autorouter
        keeps the recommended hot-loop trace and routes the rest around it.
    board_keepouts:
        SR-547 — the ``board_keepout_areas`` dicts ``build_pcb`` returns for a
        spec's declared ``board.keepouts``. Any of them carrying
        ``allow_windows_mm`` has the *already exported* blanket keep-out polygon
        rewritten in place as the region minus those corridors, so an
        ``allow_nets`` net can reach its own pad inside the region instead of
        coming back unroutable. Unlike the other parameters this **rewrites**
        rather than injects, because the polygon it fixes is written by KiCad's
        exporter, not by us. See :func:`rewrite_board_keepouts`.
    isolation_rules:
        SR-751 — iterable of :class:`IsolationClassRule`. Each isolation domain
        becomes a multi-net Specctra ``(class ISO_<DOMAIN> …)`` and each
        declared domain PAIR becomes its own ``class_class`` clearance at that
        pair's derived distance, so Freerouting keeps the 60601-1 spacing while
        it routes instead of the ``.kicad_dru`` catching the breach afterwards.
        See :func:`_isolation_blocks`, and
        :func:`..autorouter.isolation_dsn.verify_isolation_dsn` for the
        read-back that proves the per-pair rule actually landed.
    layer_names:
        #616 — ``{canonical: user name}`` of the board's renamed copper layers
        (:func:`.plane_layers.board_layer_names`). The DSN names a layer by its
        user name, so a ``fixed_wires`` layer is translated through it.

    With everything omitted/empty the input is returned **unchanged
    (byte-identical)** — the Phase-16 default-off contract.
    """
    rules = list(crosstalk_rules or [])
    areas = list(keepout_areas or [])
    wires = list(fixed_wires or [])
    vias = list(fixed_vias or [])
    imped = list(impedance_widths or [])
    bkos = list(board_keepouts or [])
    iso = list(isolation_rules or [])
    if not rules and not areas and not wires and not vias and not imped \
            and not bkos and not iso:
        return dsn_text  # default-off: byte-identical

    unit = _detect_unit(dsn_text)
    out = dsn_text

    # SR-547 first: it rewrites keep-outs KiCad already wrote, so doing it before
    # any injection keeps it away from blocks we add (and a declared keep-out
    # with no ``allow_windows_mm`` leaves the text byte-identical).
    if bkos:
        out, _ = rewrite_board_keepouts(out, bkos, unit=unit)

    # Keep-outs go into (structure …); clearances into (network …). Inject
    # structure first so network's byte offsets aren't perturbed mid-edit
    # (each call re-searches, so order is correctness-neutral, but doing the
    # earlier scope first keeps the diff readable).
    if areas:
        layers = _copper_layers(out)
        ko_blocks = _keepout_blocks(areas, unit, layers)
        out = _inject_into_scope(out, "structure", ko_blocks)

    net_names: set[str] = set()
    imp_nets: set[str] = set()

    if rules:
        net_names = {n for r in rules for n in (r.aggressor, r.victim) if n}
        # Each net must live in exactly its si_ class for the class_class to bind.
        out = _strip_nets_from_classes(out, net_names)
        via_name = _board_via_name(out)
        def_w, def_c = _trace_defaults(out)
        class_blocks, cc_blocks = _crosstalk_blocks(
            rules, unit, via_name=via_name, def_width=def_w, def_clearance=def_c)
        out = _inject_into_scope(out, "network", class_blocks + cc_blocks)

    if imped:
        # SR-544. Same single-class discipline as the crosstalk path: a Specctra
        # net belongs to exactly one class, so leaving the net in
        # ``kicad_default`` means the router uses the default width and the
        # injected ``(rule (width …))`` is never consulted.
        for w in imped:
            get = w.get if isinstance(w, dict) else (lambda k, d=None: getattr(w, k, d))
            if get("net"):
                imp_nets.add(str(get("net")))
        out = _strip_nets_from_classes(out, imp_nets)
        _, def_c = _trace_defaults(out)
        out = _inject_into_scope(out, "network", _impedance_class_blocks(
            imped, unit, via_name=_board_via_name(out), def_clearance=def_c))

    if iso:
        # SR-751. Same single-class discipline as above — but a *domain* class,
        # not a per-net one. Runs last so its strip sees the classes the SI
        # families just wrote.
        #
        # A Specctra net belongs to exactly ONE class, so a net that is both
        # isolation-tagged and SI-constrained cannot carry both rules. Picking
        # a winner silently is precisely the SR-544 defect this epic exists to
        # stop — in either direction (drop the safety spacing, or drop the
        # 50 Ohm width and route an antenna feed at the board default). Refuse
        # and name the nets; merging the two constraint families into one class
        # is real work and must be done deliberately, not implied by an
        # argument-ordering accident.
        iso_nets = {n for r in iso for n in r.nets}
        contested: dict[str, list[str]] = {}
        for label, other in (("crosstalk_rules", net_names if rules else set()),
                             ("impedance_widths", imp_nets if imped else set())):
            for net in sorted(iso_nets & set(other)):
                contested.setdefault(net, []).append(label)
        if contested:
            detail = "; ".join(f"{net} (also in {', '.join(fams)})"
                               for net, fams in sorted(contested.items()))
            msg = (f"augment_dsn_text: {len(contested)} net(s) are claimed by "
                   f"BOTH an isolation domain class and another Specctra class "
                   f"family: {detail}. A Specctra net belongs to exactly one "
                   f"class, so one of the two constraints would be silently "
                   f"dropped at the router. Refusing. "
                   f"Resolve it in the spec — untag the net, or drop the "
                   f"competing SI rule — rather than letting argument order "
                   f"decide which safety-relevant number survives.")
            raise ValueError(msg)
        out = _strip_nets_from_classes(out, iso_nets)
        def_w, def_c = _trace_defaults(out)
        iso_class_blocks, iso_cc_blocks = _isolation_blocks(
            iso, unit, via_name=_board_via_name(out),
            def_width=def_w, def_clearance=def_c)
        out = _inject_into_scope(out, "network", iso_class_blocks + iso_cc_blocks)

    if wires or vias:
        wiring_blocks = _wiring_blocks(wires, vias, unit, _board_via_name(out), layer_names)
        out = _inject_into_scope(out, "wiring", wiring_blocks)

    return out
