"""SR-1797 — bare net names on a single sheet for the price of ONE global label per net.

KiCad names a root-sheet net after its local label with the sheet path in front (``/VIN``)
and an unlabelled wired net after a pin (``Net-(U1-SW)``); the board carries the spec's
``VIN`` and ``SW``. A ``global_label`` is what makes KiCad use the bare name, and SR-1277's
``single_sheet_global_labels`` promoted EVERY label of every board-level net to one. That
fixes the names and costs the sheet: the hex glyph is 3.35 mm wider than the text it
replaces, and promoted labels land on their neighbours. Measured on 21 builds (SR-1797),
all-global made the eyeball lex worse on 17, added LETHALs on 8 (rp2040_min 6 -> 19) and
up to 22 HARDs.

It never needed every label. KiCad joins a sheet's same-named labels whatever their kind,
and the net takes the global's name — so ONE global label per net buys the same names
(measured: 0 ``/NAME`` conflicts) and the rest stay the narrow labels the placer sized
them as. Which one is a free choice, so the scorer makes it: each label of the net is
tried as the global and the one with the smallest lex is kept (the first that costs
nothing; for a net with a label printed into a part body, an equal that leaves that label
plain — SR-2419, ``in_body_promotion``). A net KiCad already
names bare (a power glyph is a global name too) is left alone. On the same 21 builds that
adds no LETHAL anywhere and at most 4 HARDs, and 8 sheets score exactly as before.

A net drawn entirely as wire has no label to promote. It gets one new global label: at a
pin tip growing outward, else standing off the wire, else at a corner or end of the net's
wires — the first place that costs nothing, or the cheapest. A straight pin-to-pin
wire whose cheapest place is across another net's wire (a bus) is redrawn as a label on
each of its two pin tips instead (SR-2522, ``bus_label_pair.py``).

It does get one, even when a posed ``draw`` chain wires every pin of it (SR-2036 asked):
without a name KiCad calls the net ``Net-(J4-Pin_3)`` and the board ``AIN1``, which is the
disagreement this pass exists to remove. What SR-2036 found is that "the cheapest" was blind
to one cost. A flag standing off a pin row lies across the neighbouring pins' wires, and a
wire crossing a flag the short way was a sub-threshold graze in both lenses — so on
rs485_node the ``AIN1`` flag at J4.3 hung across the AIN2 and GND wires for the price of
two cosmetics. ``wire_across_flag.py`` prices that crossing SOFT in the eyeball lens, which
is one of the two this pass sums, so a place clear of foreign wires now beats one across
them at every tier below HARD. When no place is clear (rs485_node's is not: every other
candidate puts the flag on a body or on another label, a HARD) the flag still ships, and
``across_wires`` in the report names it and the nets it crosses — the pose left no room,
and the author can make some.

Since SR-2943 that holds for a name somebody CHOSE. A net whose spec name is a KiCad
auto-name (``Net-(J8-Pad5)``: the spec took it from the source design's netlist) says
nothing a wire does not, so when its NEW flag has no free place it gets none and its
wire stands alone (``UNFLAG_AUTO_NAMED``, ``unflagged_auto_named`` in the report).
KiCad then names it by its own rule (``Net-(J8-Pin_5)``) and ``build_project``'s board
takes that name (``pcb.auto_net_follow``), so the two files still agree. A flag that
has a free place is still drawn, and an author-named net is never left without one.

The pass runs on the emitted file, after the solve: the layout is the one a build with no
promotion at all produces, so nothing upstream — selection, the lethal floor, the goldens —
moves. Greedy in sorted net order; deterministic.

``same_local_global_label`` is KiCad's ERC note for exactly this arrangement. It is the
intended state here, so ``project_writer`` ships it ignored.

Since SR-2434 a hierarchy's sub-sheets take this pass too, for their SR-545-promoted
sheet-local nets (``build_multi_sheet_project`` under ``single_sheet_global_labels="one"``,
the default); cross-sheet nets stay on the solver's ``global_nets`` path, since they need a
flag on every sheet they reach. The netlist the guard reads is of the sheet loaded as its
own root (:func:`_as_own_root`): KiCad drops every net nothing names from a sub-sheet
whose instances sit under the project's root.
"""
from __future__ import annotations

import math
import re
import statistics
import tempfile
from pathlib import Path

from silkrein.core import sexpr

from ..sch_gd import work_bound
from .emit import emit_global_label
from .in_body_promotion import in_body_labels, scored_all
from .label_geometry import (
    GLOBAL_LABEL_ARROW_LENGTH_MM,
    GLOBAL_LABEL_LATERAL_MM,
    LABEL_CONNECTION_PAD_MM,
    bboxes_for_label_rotations,
)
from .promoted_glyph_repromote import repromote_stuck_globals
from .promoted_glyph_restub import restub_glyphs_off_promoted
from .uuids import deterministic_uuid

_LABEL = re.compile(
    r'\t\(label "((?:[^"\\]|\\.)*)"\n'
    r"\t\t\(at ([-\d.]+) ([-\d.]+) (-?\d+)\)\n"
    # SR-3146: a label raised off its wire (``bottom``) is still a plain label. The
    # token is matched and NOT captured: a promotion re-emits the block as a flag
    # without it, on purpose — on a ``global_label`` kicad-cli 10 moves the text
    # up inside the hex outline for ``bottom`` and leaves the outline on the wire.
    r"\t\t\(effects \(font \(size 1\.27 1\.27\)\) \(justify (\w+)(?: bottom)?\)\)\n"
    r'\t\t\(uuid "([^"]+)"\)\n'
    r"\t\)\n")


_unescape = sexpr.unescape      # KiCad's string reader, the writer's inverse (SR-3585)


_TIERS = ("lethal", "hard", "soft", "cosmetic")

#: Eyeball-lens reporters this pass does NOT sum (SR-2461). It places its flag by the
#: whole lex, SOFT included, so a kind added to the lens moves which label is
#: promoted. ``label_crossed_by_foreign_wire`` would make promoting a crossed plain
#: label look free (that SOFT traded for ``wire_across_label_flag``); adopting it
#: here is an emission change with its own census and judge, not a reporter's.
#: SR-3140: ``split_wire_crossing`` is pinned OFF for the same reason — a reporter
#: must not move which label is promoted. SR-3383: ``wire_through_lead`` likewise.
REPORT_ONLY_KWARGS: dict = {"detect_label_crossed_by_foreign_wire": False,
                            "detect_split_wire_crossings": False,
                            "detect_wire_through_lead": False,
                            "detect_lead_through_label": False,     # #559
                            # #443: placing a flag must not be steered by it.
                            "detect_pin_label_strip": False}


def _reports(text: str, scratch: Path, score_kws: tuple) -> list[dict]:
    """``text`` scored in each frame of ``score_kws``."""
    from .boundary_score import score_schematic
    scratch.write_text(text)
    return [score_schematic(scratch, **kw).to_dict() for kw in score_kws]


def _lex(text: str, scratch: Path, score_kws: tuple) -> tuple:
    """The lex SUMMED over the frames of ``score_kws``. The two lenses disagree about a
    label on a wire (measured on rp2040_min: the eyeball frame saw 0 new LETHALs where the
    production frame saw 7 ``wire_over_power_glyph``), and a choice that is free in one and
    lethal in the other is not free."""
    return _summed(_reports(text, scratch, score_kws))


def _summed(reports: list[dict]) -> tuple:
    out = (0, 0, 0, 0)
    for d in reports:
        out = tuple(a + d["summary"][k] for a, k in zip(out, _TIERS, strict=True))
    return out


def _partition(root) -> frozenset:
    """The netlist's pin sets, names dropped: what is connected to what."""
    return frozenset(frozenset((str(n.get("ref")), str(n.get("pin"))) for n in net.iter("node"))
                     for net in root.iter("net"))


_INSTANCE_PATH = re.compile(r'\(path "/[^"]+"')
_SHEET_UUID = re.compile(r'^\t\(uuid "([^"]+)"\)', re.MULTILINE)


def _as_own_root(text: str) -> str:
    """``text`` with every symbol instance path rooted at the sheet's own uuid.

    A hierarchy's sub-sheet carries its instances under the project's root
    (``/<root>/<sheet>``). Loaded on its own, KiCad resolves no instance for them and
    leaves every net NOTHING NAMES out of the netlist (SR-2434, measured on kicad-cli
    10: a wire between R1.1 and R2.1 absent, present the moment the paths are
    re-rooted or the wire is labelled) — so the partition saw no such net, and the
    flag this pass added to one read as a connectivity change and was reverted.
    Unchanged for a sheet that is its own root (every single sheet)."""
    m = _SHEET_UUID.search(text)
    return _INSTANCE_PATH.sub(f'(path "/{m.group(1)}"', text) if m else text


def _netlist_once(sch_path: Path):
    """KiCad's netlist of ``sch_path`` loaded as a root sheet (see :func:`_as_own_root`)."""
    from silkrein.core.authoring.netlist_partition import export_netlist
    text = sch_path.read_text()
    rooted = _as_own_root(text)
    try:
        if rooted == text:
            return export_netlist(sch_path)
        with tempfile.TemporaryDirectory(prefix="kicad_mcp_onelabel_nl_") as td:
            copy = Path(td) / sch_path.name
            copy.write_text(rooted)
            return export_netlist(copy)
    except RuntimeError:
        return None


def _netlist(sch_path: Path):
    """KiCad's netlist of ``sch_path``, or ``None`` when kicad-cli cannot produce one.
    Tried twice: on a busy box kicad-cli now and then writes nothing (the Windows smoke
    lane built one spec twice and got two schematics), and a build must not turn on that."""
    root = _netlist_once(sch_path)
    return root if root is not None else _netlist_once(sch_path)


def _already_bare(sch_path: Path, circuit) -> tuple[set[str], frozenset] | None:
    """``(bare, partition)``: the spec nets KiCad ALREADY names bare on this sheet — a
    power glyph (or a PWR_FLAG drawn with the net name) is a global name too, and a second
    one buys nothing — and the sheet's connectivity before anything is touched. ``None``
    when kicad-cli cannot say; the caller then promotes every candidate, unguarded."""
    root = _netlist(sch_path)
    if root is None:
        return None
    named = {(str(n.get("ref")), str(n.get("pin"))): net.get("name")
             for net in root.iter("net") for n in net.iter("node")}
    bare = set()
    for net in getattr(circuit, "nets", ()):
        names = {named.get((str(r), str(p))) for r, p in net.nodes} - {None}
        if names == {net.name}:
            bare.add(net.name)
    return bare, _partition(root)


def _insert_at(text: str) -> int:
    """Where a NEW label block goes: after the last label of any kind, else before the
    sheet's closing paren. KiCad does not care; this keeps labels together."""
    blocks = list(re.finditer(r"^\t\((?:label|global_label) [^\n]*\n(?:\t\t[^\n]*\n)+?\t\)\n",
                              text, re.MULTILINE))
    return blocks[-1].end() if blocks else text.rstrip().rfind(")")


# (rotation, justify) as the emitter writes each text direction.
_RIGHT, _UP, _LEFT, _DOWN = (0, "left"), (90, "left"), (180, "right"), (270, "right")

#: SR-2244 lever. A NEW flag's candidates also come from the net's own wire RUNS at grid
#: pitch — a bus drawn as one straight wire has two vertices, both at pins, so nothing
#: along the run was ever tried. OFF reproduces the pre-SR-2244 candidate list exactly.
#:
#: Measured on the round-6 arm-E specs (schematic-only builds, lex summed as the pass
#: sums it, ``lex_after``; main 50c366c2 vs each part of the lever on its own):
#:
#:   daq_node E_opus   base (2,47,280,304)   runs (2,32,264,329)   runs+pool (2,33,264,327)
#:                     runs+pool+cut 8 (2,56,248,301)   pool only (2,47,280,304)
#:   afe4ch E_sonnet   base (3,38,54,83)     runs (0,38,50,85)     runs+pool (0,38,50,85)
#:                     runs+pool+cut 8 (0,39,52,81)     pool only (3,38,54,83)
#:
#: The run points are the lever: −15 HARD on daq_node, the 3 LETHALs gone on afe4ch.
#: Ordering the candidates by the sheet's obstacle pool changed nothing on its own (the
#: pass already takes the first candidate that costs nothing) and cutting the ordered list
#: to the best 8 LOST 23 HARDs on daq_node — the pool counts touches the lex does not price
#: and misses costs it does — so ``POOL_ORDER`` ships OFF and the cut is not applied.
OCCUPANCY_CANDIDATES = True
RUN_CANDIDATES = True
POOL_ORDER = False
_PREFILTER_KEEP: int | None = None
_RUN_PITCH_MM = 2.54
#: SR-2244: nets with the fewest ways to be promoted go first — one existing label, then
#: two, …, and last the nets that get a NEW flag, which have the whole run to choose from
#: and route around the rest. Greedy in plain name order, a free choice taken early stood
#: where a later net with two costly options then had to land (tps56a37: FB and PG each
#: took a free run point, SS's two labels then cost 4 HARDs instead of 2). OFF = name
#: order.
FEWEST_CHOICES_FIRST = True
#: SR-2249: a net whose every promotion raises the lex — its labels all sit where a hex
#: flag does not fit — is offered a NEW flag at its clear places as well, and gets one
#: when that place is FREE (the lex does not rise); its plain labels stay. On the SR-2244
#: sheets 16 of daq_node E_opus's 18 HARDs were promoted flags (label_inside_body,
#: label_over_pin_text, label_over_label), the pass itself adding 11 HARDs to the sheet.
#: Measured first as "strictly cheaper than the cheapest promotion": daq_node E_fable
#: (2,38,203,218) -> (1,47,291,320) — 30 flags across wires, 24 over pin text, each
#: cheaper than a HARD at its step and together 9 HARDs worse — and lt3045 kept two
#: LETHALs the promotion used to clear through the SR-2135 restub. Free-only: E_fable
#: identical to OFF, the corpus 18 sheets better and none worse but lt3045, whose glyph
#: now sat on a PLAIN label of a promoted net — so the restub reaches those too.
#: OFF = promotions only.
NEW_FLAG_WHEN_COSTLY = True
#: SR-2341: a rail glyph the SR-2135 restub could not clear off a promoted global label gets
#: the net's other labels tried as the global instead (see ``promoted_glyph_repromote``).
#: The promotion is chosen on the sheet as it stands at its step; later promotions can take
#: the room the restub then needs. solar_charger_full with ``interior_pin_labels`` on:
#: ``Net-(C33-Pad2)``'s vertical label under J6's C29/C30 GND pair, eyeball LETHAL 8 -> 10.
#: A sheet with no glyph left stuck is untouched. OFF = the restub alone.
REPROMOTE_STUCK = True


#: SR-2943 (owner's decision, option 1): a net whose spec name is a KiCad auto-name
#: (``Net-(REF-PadN)``) and whose NEW flag has no free place — every candidate raises
#: the lex, and so does the SR-2522 label pair — gets no flag. The board then takes the
#: name KiCad gives the wire (``pcb.auto_net_follow``). Measured on
#: ``solar_charger_full``: see ``LIMITATIONS.md`` ("Auto-named nets"). OFF = every
#: all-wire net gets its flag at the cheapest place, as before.
UNFLAG_AUTO_NAMED = True
#: The shape of a KiCad auto-name. The board side has the same pattern
#: (``pcb.auto_net_follow.is_auto_name``); the schematic package may not import the
#: layout package (``.github/layer_ratchet.py``), so it is written twice and
#: ``test_auto_named_net_unflagged_2943`` holds the two to one answer.
_AUTO_NAME = re.compile(r"^Net-\(.+\)$")


def _stands_alone(name: str, added: bool, best: tuple, cur: tuple, guarded: bool,
                  report: dict) -> bool:
    """SR-2943: does ``name`` go without the NEW flag ``best`` would add? Only an
    auto-named net (:data:`_AUTO_NAME`) whose cheapest place
    costs. Not when the work bound cut the search short (SR-3114: a free place may be
    among the candidates never scored), and not when kicad-cli could not read the
    sheet (``guarded`` false): the board follows the netlist's name, and with no
    netlist there is no name to follow. Nor a net whose plain label stays: KiCad would put
    the sheet path before that name. Files ``unflagged_auto_named``."""
    if not (UNFLAG_AUTO_NAMED and added and guarded and best[0] > cur) \
            or name in report["kept_labels"]:
        return False
    if not _AUTO_NAME.match(name):
        return False
    if work_bound.spent("one_global_label"):
        return False
    report["unflagged_auto_named"].append({"net": name, "lex": list(best[0]), "was": list(cur)})
    return True


def _taken(report: dict, name: str, added: bool, best: tuple, cur: tuple) -> tuple:
    """File ``name``'s chosen variant ``best`` in ``report`` (``promoted``, ``added``
    for a NEW flag, ``costly`` when it raised the lex from ``cur``) and return it."""
    if best[0] > cur:
        report["costly"].append({"net": name, "lex": list(best[0]), "was": list(cur)})
    report["promoted"].append(name)
    if added:
        report["added"].append(name)
    return best


_WIRE = re.compile(r"\t\(wire\n\t\t\(pts \(xy ([-\d.]+) ([-\d.]+)\) \(xy ([-\d.]+) ([-\d.]+)\)\)")
_EPS = 0.01


def _on_segment(p, a, b) -> bool:
    """``p`` lies on the axis-aligned (or any straight) segment ``a``–``b``."""
    cross = (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])
    return (abs(cross) < _EPS
            and min(a[0], b[0]) - _EPS <= p[0] <= max(a[0], b[0]) + _EPS
            and min(a[1], b[1]) - _EPS <= p[1] <= max(a[1], b[1]) + _EPS)


_JUNCTION = re.compile(r"\t\(junction\n\t\t\(at ([-\d.]+) ([-\d.]+)\)")


def _net_wires(text: str, seeds: list) -> tuple[list, list]:
    """``(own, foreign)``: every wire of the net whose pin tips are ``seeds``, and every
    other wire on the sheet. Wires join the way KiCad joins them: at a shared endpoint or
    at a junction dot — a bare T or a crossing does NOT connect, and following one would
    put this net's label on another net's wire. Nor does a pin tip that sits inside
    another wire's span with no dot (SR-3642: a lock rebuild left Rf.2's tip on the NINV
    run of opamp_inverter; KiCad keeps them apart, and taking that run for ``OUT``'s put
    ``OUT``'s flag on it)."""
    wires = [((float(m.group(1)), float(m.group(2))), (float(m.group(3)), float(m.group(4))))
             for m in _WIRE.finditer(text)]
    dots = [(float(m.group(1)), float(m.group(2))) for m in _JUNCTION.finditer(text)]

    def same(p, q):
        return abs(p[0] - q[0]) < _EPS and abs(p[1] - q[1]) < _EPS

    reached: list = []
    todo = [w for w in wires
            if any(same(p, e) for p in seeds for e in w)
            or any(same(d, p) and _on_segment(d, *w) for d in dots for p in seeds)]
    while todo:
        w = todo.pop()
        if w in reached:
            continue
        reached.append(w)
        joins = list(w) + [d for d in dots if _on_segment(d, *w)]
        todo.extend(
            o for o in wires if o not in reached and (
                any(same(p, e) for p in joins for e in o)
                or any(same(d, p) and _on_segment(d, *o) for d in dots for p in joins)))
    return reached, [w for w in wires if w not in reached]


def _wire_vertices(text: str, seeds: list) -> list:
    """The endpoints of every wire of the net whose pin tips are ``seeds`` (see
    :func:`_net_wires`). Sorted; the seeds are not repeated."""
    reached, foreign = _net_wires(text, seeds)
    seen = {(round(x, 2), round(y, 2)) for x, y in seeds}
    out = []
    for p in sorted(e for w in reached for e in w):
        key = (round(p[0], 2), round(p[1], 2))
        # A label binds to EVERY wire through its anchor, so a corner another net's wire
        # passes over is not a place for one.
        if key not in seen and not any(_on_segment(p, *w) for w in foreign):
            seen.add(key)
            out.append(p)
    return out


def _run_points(own: list, foreign: list, skip: list) -> list:
    """SR-2244: grid points strictly inside the net's own straight wire runs, off every
    foreign wire and not in ``skip`` (the tips and vertices already offered). Sorted."""
    seen = {(round(x, 2), round(y, 2)) for x, y in skip}
    out = []
    for a, b in own:
        if abs(a[0] - b[0]) < _EPS:
            axis, fixed, lo, hi = 1, a[0], min(a[1], b[1]), max(a[1], b[1])
        elif abs(a[1] - b[1]) < _EPS:
            axis, fixed, lo, hi = 0, a[1], min(a[0], b[0]), max(a[0], b[0])
        else:
            continue
        k = math.ceil((lo + _EPS) / _RUN_PITCH_MM)
        while k * _RUN_PITCH_MM < hi - _EPS:
            v = round(k * _RUN_PITCH_MM, 4)
            k += 1
            p = (fixed, v) if axis == 1 else (v, fixed)
            key = (round(p[0], 2), round(p[1], 2))
            if key in seen or any(_on_segment(p, *w) for w in foreign):
                continue
            seen.add(key)
            out.append(p)
    return sorted(out)


def _run_candidates(own: list, foreign: list, skip: list) -> list[tuple]:
    """SR-2244: a flag standing off the run to either side at each run point. Along the run
    it would point back down its own wire (``label_struck_by_own_wire``, SR-2177)."""
    out = []
    for x, y in _run_points(own, foreign, skip):
        vertical = any(abs(a[0] - b[0]) < _EPS and _on_segment((x, y), a, b) for a, b in own)
        out.extend((x, y, *o) for o in ((_RIGHT, _LEFT) if vertical else (_UP, _DOWN)))
    return out


def _flag_bbox(name: str, x: float, y: float, rot: int, justify: str) -> tuple:
    """The scorer's box for a global label of ``name`` at ``(x, y)`` in this pose — the
    same table the obstacle-pool parser registers one with."""
    return bboxes_for_label_rotations(
        name, (x, y), 1.27, arrow_length_mm=GLOBAL_LABEL_ARROW_LENGTH_MM,
        lateral_mm=GLOBAL_LABEL_LATERAL_MM, connection_pad_mm=LABEL_CONNECTION_PAD_MM,
        justify=justify)[rot]


def _order_by_occupancy(text: str, name: str, candidates: list, own: list, seeds: list,
                        scratch: Path) -> tuple[list, int]:
    """SR-2244: ``candidates`` ordered by how many FOREIGN items of the sheet their flag
    would touch (the net's own wires and pins are not foreign), ties in the given order,
    cut to ``_PREFILTER_KEEP``. Returns ``(ordered, clear)`` — ``clear`` is how many
    touch nothing. One parse of the sheet per net; the full scorings that follow are
    what this is saving."""
    from .obstacle_pool import Kind
    from .obstacle_pool_parser import build_pool_from_sch
    scratch.write_text(text)
    pool = build_pool_from_sch(scratch)
    own_mid = {(round((a[0] + b[0]) / 2, 2), round((a[1] + b[1]) / 2, 2)) for a, b in own}
    _pin_kinds = (Kind.PIN_TIP, Kind.PIN_STUB, Kind.PIN_TEXT)

    def foreign(ob) -> bool:
        if ob.kind is Kind.WIRE_SEGMENT:
            return (round(ob.anchor[0], 2), round(ob.anchor[1], 2)) not in own_mid
        if ob.kind in _pin_kinds:
            bb = ob.bbox
            return not any(bb[0] - 0.05 <= sx <= bb[2] + 0.05 and bb[1] - 0.05 <= sy <= bb[3] + 0.05
                           for sx, sy in seeds)
        return True

    scored = sorted(
        (sum(1 for ob in pool.iter_overlaps(_flag_bbox(name, x, y, rot, just)) if foreign(ob)), i)
        for i, (x, y, rot, just) in enumerate(candidates))
    kept = scored if _PREFILTER_KEEP is None else scored[:_PREFILTER_KEEP]
    return [candidates[i] for _, i in kept], sum(1 for n, _ in scored if n == 0)


def _net_candidates(text: str, net, parts, catalog, shift, *, scratch: Path | None = None,
                    stats: dict | None = None) -> list[tuple]:
    """``(x, y, rotation, justify)`` places a NEW label could go, best guesses first: each
    pin tip growing outward (along the pin's own wire — the usual look), then standing off
    the wire to either side (a two-pin net between close parts has no room along it), then
    every corner and end of the net's wires in all four directions.

    With ``OCCUPANCY_CANDIDATES`` and a ``scratch`` file (SR-2244): also each grid point
    along the net's own runs, standing off to either side, and the whole list ordered by
    the sheet's obstacle pool and cut to the best few. ``stats`` (if given) receives
    ``offered`` / ``clear`` / ``scored`` counts for the report."""
    from .geometry import pin_outward_unit, pin_world_position
    tips, out = [], []
    for ref, pad in sorted((str(r), str(p)) for r, p in net.nodes):
        part = parts.get(ref)
        if part is None:
            continue
        try:
            x, y = pin_world_position(part, pad, catalog)
            ox, oy = pin_outward_unit(part, pad, catalog)
        except Exception:  # a pin the symbol does not number offers no candidate
            continue
        if abs(ox) >= abs(oy):
            outward = _RIGHT if ox >= 0 else _LEFT
            side = (_UP, _DOWN)
        else:
            outward = _UP if oy < 0 else _DOWN
            side = (_RIGHT, _LEFT)
        tips.append((x + shift[0], y + shift[1], outward, side))
    seeds = [(x, y) for x, y, _, _ in tips]
    own, foreign = _net_wires(text, seeds)
    # SR-3642: a label binds every wire through its anchor, so a tip another net's wire
    # runs through is no place for one (the vertices and run points below already skip
    # such points).
    tips = [t for t in tips if not any(_on_segment(t[:2], *w) for w in foreign)]
    out.extend((x, y, *o) for x, y, o, _ in tips)
    out.extend((x, y, *o) for x, y, _, side in tips for o in side)
    vertices = _wire_vertices(text, seeds)
    out.extend((x, y, *o) for x, y in vertices for o in (_RIGHT, _UP, _LEFT, _DOWN))
    if not (OCCUPANCY_CANDIDATES and scratch is not None):
        return out
    if RUN_CANDIDATES:
        out.extend(_run_candidates(own, foreign, seeds + vertices))
    offered, clear = len(out), None
    if POOL_ORDER:
        out, clear = _order_by_occupancy(text, net.name, out, own, seeds, scratch)
    if stats is not None:
        stats.update(offered=offered, clear=clear, scored=len(out))
    return out


def _emit_shift(sch_path: Path, parts) -> tuple[float, float]:
    """The translation the serializer applied (page centring): emitted minus solved, the
    median over every part."""
    from ..sch_gd.draw_report import _emitted_positions, _ref_key
    em = _emitted_positions(sch_path)
    d = [(em[_ref_key(str(k))][0] - p.at_mm[0], em[_ref_key(str(k))][1] - p.at_mm[1])
         for k, p in (parts or {}).items()
         if getattr(p, "at_mm", None) is not None and _ref_key(str(k)) in em]
    if not d:
        return (0.0, 0.0)
    return (statistics.median(x for x, _ in d), statistics.median(y for _, y in d))


_MIN_PINS = 2


def _across_wires(sch_path: Path, names: set) -> list[dict]:
    """``[{net, over}]`` for each of ``names`` whose flag on the shipped sheet is drawn
    across a foreign wire (``wire_across_flag.py``); ``over`` is the nets crossed, ``""``
    for a wire nothing names. Sorted by net."""
    from .obstacle_pool_parser import build_pool_from_sch
    from .wire_across_flag import crossed_nets
    if not names:
        return []
    crossed = crossed_nets(build_pool_from_sch(sch_path))
    return [{"net": n, "over": crossed[n]} for n in sorted(names & set(crossed))]


#: SR-2753: a label that is costly to promote where it points is also offered pointing the
#: other way. A label on a pin tip that reads towards another net's pin (a USB-C
#: receptacle's SHIELD, 7.62 mm from its GND) lies on whatever stands at that pin, and
#: as a flag it is 3.35 mm longer. OFF reproduces the pre-SR-2753 variant list.
#:
#: Only where the turn cannot read back over the label's own conductor, which the scorer
#: does not price for a flag: the anchor is a pin tip of the net, the turned text does not
#: run back up that pin (rp2040_flash_gpio: SWDIO turned across its own header pin and
#: the header body scored FREE), and no wire leaves the tip that way. Measured on
#: solar_charger_full sheet_p1 (86 nets to promote): 3 flags turn — J2's SHIELD,
#: SWCLK, SWDIO — and the production lex goes (8, 23, 166, 105) -> (6, 23, 154, 108):
#: the SHIELD flag no longer lies on the GND glyphs beside it, so the SR-2135 restub has
#: nothing to move there. The 5 hierarchical goldens and the arm-E tinytapeout build are
#: byte-identical. It costs one more scoring of the sheet per lens for each label that
#: may turn and is not free.
TURNED_PROMOTIONS = True
_TURNED = {_RIGHT: _LEFT, _LEFT: _RIGHT, _UP: _DOWN, _DOWN: _UP}


def _turned(rot: int, justify: str) -> tuple[int, str]:
    """``(rotation, justify)`` of the same anchor read the other way: the emitter's own
    pair for the opposite direction, or the justify alone for a pose it does not write
    (KiCad takes a label's direction from ``justify``, SR-2209)."""
    return _TURNED.get((rot % 360, justify),
                       (rot, "left" if justify == "right" else "right"))


def _reads(rot: int, justify: str) -> tuple[int, int]:
    """Unit vector the text of a label posed ``(rot, justify)`` runs along, from its
    anchor (sheet axes, y down)."""
    away = 1 if justify != "right" else -1
    return (0, -away) if rot % 180 == 90 else (away, 0)


def _pin_tips(net, parts, catalog, shift) -> list[tuple]:
    """``(x, y, ox, oy)`` of each pin tip of ``net`` on the emitted sheet (``shift`` is
    :func:`_emit_shift`'s) with the pin's outward unit vector."""
    from .geometry import pin_outward_unit, pin_world_position
    out = []
    for ref, pad in sorted((str(r), str(p)) for r, p in net.nodes):
        part = parts.get(ref)
        if part is None:
            continue
        try:
            x, y = pin_world_position(part, pad, catalog)
            ox, oy = pin_outward_unit(part, pad, catalog)
        except Exception:  # a pin the symbol does not number
            continue
        out.append((x + shift[0], y + shift[1], ox, oy))
    return out


def _may_turn(text: str, at: tuple, reads: tuple, tips: list) -> bool:
    """SR-2753: may a label anchored ``at`` be read along ``reads`` instead? Only on a pin
    tip of its own net, not back up that pin, and not along a wire that leaves the tip."""
    tip = next((t for t in tips if abs(t[0] - at[0]) < _EPS and abs(t[1] - at[1]) < _EPS), None)
    if tip is None or reads[0] * tip[2] + reads[1] * tip[3] < -_EPS:
        return False
    for m in _WIRE.finditer(text):
        a, b = (float(m.group(1)), float(m.group(2))), (float(m.group(3)), float(m.group(4)))
        for near, far in ((a, b), (b, a)):
            if (abs(near[0] - at[0]) < _EPS and abs(near[1] - at[1]) < _EPS
                    and (far[0] - at[0]) * reads[0] + (far[1] - at[1]) * reads[1] > _EPS):
                return False
    return True


def _raised_mid_wire(text: str, label: re.Match) -> bool:
    """#1166: is ``label`` text raised above the middle of a level wire, as the lever
    ``wire_net_names`` writes it? As a flag it would lie on that wire. A bus member's raised
    label stands on the end of its stub and is not meant."""
    if not label.group(0).split("(uuid", 1)[0].rstrip().endswith("bottom))"):
        return False
    at = (float(label.group(2)), float(label.group(3)))
    ends = (tuple(map(float, m.groups())) for m in _WIRE.finditer(text))
    return any(abs(y0 - y1) < _EPS and abs(at[1] - y0) < _EPS
               and min(x0, x1) + _EPS < at[0] < max(x0, x1) - _EPS for x0, y0, x1, y1 in ends)


def _promotions(text: str, name: str, shape: str, tips: list | None = None) -> list[str]:
    """``text`` with each existing label of ``name`` turned global, one variant apiece —
    then (:data:`TURNED_PROMOTIONS`, with the net's pin ``tips``) each one that
    :func:`_may_turn` again pointing the other way. The turned ones come last, so
    :func:`_cheapest` reaches them only when no label is free as it stands. A label
    :func:`_raised_mid_wire` stands upright as a flag, up or down, before it lies level."""
    out, turned = [], []
    for m in _LABEL.finditer(text):
        if _unescape(m.group(1)) != name:
            continue
        at, pose = (float(m.group(2)), float(m.group(3))), (int(m.group(4)), m.group(5))
        poses = [(90, "left"), (90, "right")] if _raised_mid_wire(text, m) else []
        for rot, justify in (*poses, pose):
            block = emit_global_label(name, at, m.group(6), shape=shape,
                                      rotation_deg=rot, justify=justify) + "\n"
            out.append(text[:m.start()] + block + text[m.end():])
        other = _turned(*pose)
        if TURNED_PROMOTIONS and tips and _may_turn(text, at, _reads(*other), tips):
            block = emit_global_label(name, at, m.group(6), shape=shape,
                                      rotation_deg=other[0], justify=other[1]) + "\n"
            turned.append(text[:m.start()] + block + text[m.end():])
    return out + turned


def _promotion_variants(text: str, name: str, shape: str, net, parts, catalog, shift,
                        sch_path: Path) -> tuple[list[str], tuple | None]:
    """:func:`_promotions` of ``name``, with the net's pin tips when the solve is at hand
    so that its labels may be turned (SR-2753). ``(variants, shift)``: the emit shift is
    worked out once, here or by a later caller, and handed back."""
    tips: list = []
    if TURNED_PROMOTIONS and net is not None and parts is not None and catalog is not None:
        if shift is None:
            shift = _emit_shift(sch_path, parts)
        tips = _pin_tips(net, parts, catalog, shift)
    return _promotions(text, name, shape, tips), shift


def _additions(text: str, name: str, shape: str, candidates: list) -> list[str]:
    """``text`` with one NEW global label of ``name`` at each candidate place."""
    at = _insert_at(text)
    out = []
    for i, (x, y, rot, just) in enumerate(candidates):
        block = emit_global_label(
            name, (x, y), deterministic_uuid(f"one_global/{name}/{i}"),
            shape=shape, rotation_deg=rot, justify=just) + "\n"
        out.append(text[:at] + block + text[at:])
    return out


def _cheapest(variants: list[str], cur: tuple, scratch: Path, score_kw: tuple) -> tuple:
    """``(lex, text)`` of the first variant that costs nothing (they are ordered best guess
    first), failing that the cheapest — the first of equals, so the choice is stable."""
    best = None
    for i, v in enumerate(variants):      # SR-3114: the first is always scored
        if i and not work_bound.take("one_global_label"):
            break
        lex = _lex(v, scratch, score_kw)
        if best is None or lex < best[0]:
            best = (lex, v)
        if lex <= cur:
            break
    return best


def _pick(variants: list[str], name: str, in_body: frozenset, cur: tuple, scratch: Path,
          score_kw: tuple, report: dict) -> tuple:
    """:func:`_cheapest`, except for a net one of whose labels is printed into a part
    body (SR-2419, ``in_body_promotion``): all its variants are scored, and when the pick
    would put the flag on that label, an equal that leaves it plain is taken instead —
    or, the default since round 4, simply its smallest lex (``IN_BODY_TAKES_SMALLEST``).
    Named in ``in_body_scored``."""
    best = scored_all(variants, name, in_body, cur, lambda v: _lex(v, scratch, score_kw))
    if best is None:
        return _cheapest(variants, cur, scratch, score_kw)
    report["in_body_scored"].append(name)
    return best


def _new_flag_if_cheaper(best: tuple, text: str, name: str, shape: str, net, parts, catalog,
                         shift, scratch: Path, score_kw: tuple, cur: tuple,
                         report: dict) -> tuple[tuple, bool]:
    """SR-2249: every promotion of ``name`` costs (``best`` is the cheapest). Offer a NEW
    flag at the net's clear places and take it when it is FREE — the lex does not rise —
    the plain labels staying. A name :func:`_raised_mid_wire` stays one for a flag that
    only costs less than itself would (#1166). ``(best, added)``."""
    extra = _new_flag_variants(text, name, shape, net, parts, catalog, shift, scratch, report)
    alt = _cheapest(extra, cur, scratch, score_kw) if extra else None
    raised = any(_unescape(m.group(1)) == name and _raised_mid_wire(text, m)
                 for m in _LABEL.finditer(text))
    if alt is None or (alt[0] >= best[0] if raised else alt[0] > cur):
        return best, False
    report["kept_labels"].append(name)
    return alt, True


def _label_pair_if_cheaper(best: tuple, text: str, name: str, shape: str, net, parts,
                           catalog, shift, scratch: Path, score_kw: tuple, cur: tuple,
                           report: dict) -> tuple:
    """SR-2522: the cheapest place for ``name``'s NEW flag raises the lex (``best``). When
    the flag lies across another net's wire there and the net is one straight wire from
    pin to pin (``bus_label_pair``), offer it as a label pair instead — the wire out,
    the flag on one pin tip and a plain label on the other — and take that when it is
    FREE (the lex does not rise; the SR-2249 rule, re-measured in ``bus_label_pair``).
    Named in ``label_pairs``."""
    from . import bus_label_pair as blp
    if not blp.BUS_LABEL_PAIR:
        return best
    tips = _pin_tips(net, parts, catalog, shift)
    own, _ = _net_wires(text, [(x, y) for x, y, _, _ in tips])
    straight = blp.straight_run(own, tips) is not None
    if not (straight or blp.TIP_LABELS_ANY_SHAPE):
        return best
    scratch.write_text(best[1])
    if not _across_wires(scratch, {name}):
        return best
    pairs = (blp.pair_variants if straight else blp.tip_label_variants)(
        text, name, shape, own, tips, _insert_at)
    alt = _cheapest(pairs, cur, scratch, score_kw) if pairs else None
    if alt is None or alt[0] > cur:
        return best
    report["label_pairs"].append(name)
    return alt


def _when_costly(best: tuple, added: bool, text: str, name: str, shape: str, net, parts,
                 catalog, shift, sch_path: Path, scratch: Path, score_kw: tuple, cur: tuple,
                 report: dict) -> tuple:
    """The cheapest variant of ``name`` raises the lex. A net with labels is offered a
    NEW flag (SR-2249, :data:`NEW_FLAG_WHEN_COSTLY`); a net already getting a new flag is
    offered a label pair (SR-2522). ``(best, added, shift)``."""
    if work_bound.spent("one_global_label"):                        # SR-3114
        return best, added, shift
    if added:
        return _label_pair_if_cheaper(best, text, name, shape, net, parts, catalog, shift,
                                      scratch, score_kw, cur, report), added, shift
    if not NEW_FLAG_WHEN_COSTLY:
        return best, added, shift
    if shift is None:
        shift = _emit_shift(sch_path, parts)
    best, added = _new_flag_if_cheaper(best, text, name, shape, net, parts, catalog, shift,
                                       scratch, score_kw, cur, report)
    return best, added, shift


def _new_flag_variants(text: str, name: str, shape: str, net, parts, catalog, shift,
                       scratch: Path, report: dict) -> list[str]:
    """``text`` with a NEW flag of ``name`` at each candidate place (see
    :func:`_net_candidates`); the candidate counts go to ``report["candidates"]``."""
    stats: dict = {}
    variants = _additions(text, name, shape, _net_candidates(
        text, net, parts, catalog, shift, scratch=scratch, stats=stats))
    if stats:
        report["candidates"].append({"net": name, **stats})
    return variants


def _promotion_order(text: str, nets: dict, bare: set) -> list[str]:
    """The nets to promote, in the order they are promoted: name order, or with
    ``FEWEST_CHOICES_FIRST`` by how many existing labels each has (a net with none gets a
    NEW flag and goes last), names breaking ties."""
    order = sorted(set(nets) - bare)
    if not FEWEST_CHOICES_FIRST:
        return order
    choices = {n: len(_promotions(text, n, nets[n] or "bidirectional")) or float("inf")
               for n in order}
    return sorted(order, key=lambda n: (choices[n], n))


def _restub(text: str, cur: tuple, report: dict, scratch: Path, score_kw: tuple,
            before: frozenset | None = None, original: str | None = None):
    """SR-2135: a promoted label is 3.35 mm wider than the one every glyph pass sized; a
    glyph it now covers moves, on the file — as does one left on a plain label of a
    promoted net (SR-2249, the net took a new flag instead). With ``before`` (the sheet's
    partition) each move is held to it by KiCad on its own (SR-2265). With ``original``
    (the sheet before any promotion), a glyph still stuck on a promoted global label
    after that has the net's other labels tried as the global instead (SR-2341,
    ``REPROMOTE_STUCK``). ``(text, lex)`` after."""
    if not report["promoted"] or work_bound.cut("one_global_label"):   # #768: no time
        return text, cur
    keeps = None
    if before is not None:
        guard_path = scratch.with_name("restub_guard_" + scratch.name)

        def keeps(t: str) -> bool:
            guard_path.write_text(t)
            root = _netlist(guard_path)
            ok = root is not None and _partition(root) == before
            if not ok:                           # a spot KiCad says joins (or cannot say)
                report["restub_vetoed"].append(
                    _moved_nets(before, root) if root is not None else "unverified")
            return ok
        report["restub_vetoed"] = []
    def lex(t):
        return _lex(t, scratch, score_kw)

    def score(t):
        return _reports(t, scratch, score_kw)
    text, report["restubbed"] = restub_glyphs_off_promoted(
        text, set(report["promoted"]), lex, score, keeps_connectivity=keeps)
    report["repromoted"] = []
    if REPROMOTE_STUCK and original is not None:
        text, report["repromoted"] = repromote_stuck_globals(
            text, original, set(report["promoted"]) - set(report["added"]), lex, score,
            keeps_connectivity=keeps)
    moved = report["restubbed"] or report["repromoted"]
    return text, (_lex(text, scratch, score_kw) if moved else cur)


def _moved_nets(before: frozenset, after) -> list[dict]:
    """The nets KiCad sees differently after: ``[{name, pins}]`` for each net of ``after``
    whose pin set is not one of ``before``'s, by name (SR-2265)."""
    out = []
    for net in after.iter("net"):
        pins = frozenset((str(n.get("ref")), str(n.get("pin"))) for n in net.iter("node"))
        if pins not in before:
            out.append({"name": net.get("name"), "pins": len(pins)})
    return sorted(out, key=lambda d: str(d["name"]))


@work_bound.stage("one_global_label")
def promote_one_label_per_net(sch_path: Path | str, nets: dict, *, circuit=None, parts=None,
                              catalog=None, lens: str = "eyeball") -> dict:
    """Rewrite ``sch_path`` so each net in ``nets`` (``{name: shape}``) carries exactly one
    ``global_label``. ``circuit`` / ``parts`` / ``catalog`` (the solve's own) let a net
    with no label at all get one at a pin tip; without them such a net is left alone.

    Returns ``{promoted, added, unlabelled, costly, already_bare, restubbed, lex_before,
    lex_after, lens, guard, across_wires, candidates, kept_labels, label_pairs,
    in_body_scored, unflagged_auto_named}`` — ``unflagged_auto_named`` the auto-named
    nets (``Net-(…)``) left WITHOUT a flag because no place for a new one was free
    (``[{net, lex, was}]``, the lex the cheapest place would have cost; SR-2943 — KiCad
    names such a net itself and the board follows); ``in_body_scored`` the nets with a
    label printed into a part body, whose promotions were all scored so that an equal
    one could leave that label plain (SR-2419, ``in_body_promotion``);
    ``label_pairs`` ⊆ ``added`` are the straight bus wires redrawn as a flag on one pin
    tip and a plain label on the other because the flag had no place clear of other
    nets' wires (SR-2522,
    ``bus_label_pair``); ``added`` ⊆
    ``promoted`` are the nets that got a NEW flag (no label, or every promotion costly
    — those are also in ``kept_labels``, SR-2249), ``unlabelled`` the ones that still have
    none, ``costly`` the promotions
    that raised the lex (with the lex either side), ``already_bare`` the nets KiCad named
    correctly without help, ``restubbed`` the power glyphs moved off a promoted label
    (SR-2135), each held to the sheet's connectivity on its own (SR-2265: ``restub_vetoed``
    has the nets each refused spot would have changed), ``repromoted`` the nets whose
    global moved to another of their labels because a glyph stayed stuck on the first
    (``[{net, was, lex}]``, SR-2341), ``across_wires``
    the promoted nets whose flag is drawn across another net's wire (``[{net, over}]``,
    SR-2036), ``clock_cut`` (present only then) the nets that took their first choice
    unscored because the build's deadline had passed (#768; ``lex_after`` does not count
    them). When the guard fails, ``guard_nets`` names the nets KiCad saw change
    (``[{name, pins}]``) and the sheet is put back (``reverted``). Lexes are summed over
    ``lens`` and the production frame."""
    from ...schematic_inspect import _lens_kwargs
    sch_path = Path(sch_path)
    text = original = sch_path.read_text()
    report = {"promoted": [], "added": [], "unlabelled": [], "costly": [], "lens": lens,
              "across_wires": [], "candidates": [], "kept_labels": [], "label_pairs": [],
              "in_body_scored": [], "unflagged_auto_named": []}
    if not nets:
        return report
    score_kw = tuple({**_lens_kwargs(ln, detect_net_merge=True, detect_annotation_stack=False),
                      **REPORT_ONLY_KWARGS}
                     for ln in dict.fromkeys((lens, "production")))
    known = _already_bare(sch_path, circuit) if circuit is not None else None
    bare, before = known or (set(), None)
    report["already_bare"] = sorted(set(nets) & bare)
    by_name = {n.name: n for n in getattr(circuit, "nets", ())}
    shift = None
    with tempfile.TemporaryDirectory(prefix="kicad_mcp_onelabel_") as td:
        scratch = Path(td) / sch_path.name
        reports = _reports(text, scratch, score_kw)
        cur, in_body = _summed(reports), in_body_labels(text, reports)
        report["lex_before"] = list(cur)
        for name in _promotion_order(text, nets, bare):
            shape = nets[name] or "bidirectional"
            variants, shift = _promotion_variants(text, name, shape, by_name.get(name), parts,
                                                  catalog, shift, sch_path)
            added = False
            # A one-pin net with no label is a no-connect: nothing on the board to disagree
            # with, and a global label on a lone pin is an ERC error (SR-588).
            can_add = (name in by_name and len(by_name[name].nodes) >= _MIN_PINS
                       and parts is not None and catalog is not None)
            if not variants and can_add:
                if shift is None:
                    shift = _emit_shift(sch_path, parts)
                variants = _new_flag_variants(text, name, shape, by_name[name], parts, catalog,
                                              shift, scratch, report)
                added = bool(variants)
            if not variants:
                report["unlabelled"].append(name)
                continue
            if work_bound.cut("one_global_label"):
                # #768: the build's clock is out. The net takes its first choice, as at
                # the work bound, and that choice is not scored either.
                report["clock_cut"] = [*report.get("clock_cut", ()), name]
                _, text = _taken(report, name, added, (cur, variants[0]), cur)
                continue
            best = _pick(variants, name, frozenset() if added else in_body, cur, scratch,
                         score_kw, report)
            if best[0] > cur and can_add:
                best, added, shift = _when_costly(
                    best, added, text, name, shape, by_name[name], parts, catalog, shift,
                    sch_path, scratch, score_kw, cur, report)
            if _stands_alone(name, added, best, cur, before is not None, report):
                continue
            cur, text = _taken(report, name, added, best, cur)
        text, cur = _restub(text, cur, report, scratch, score_kw, before, original)
        report["lex_after"] = list(cur)
    if not report["promoted"]:
        return report
    original = sch_path.read_text()
    sch_path.write_text(text)
    # A label is a connection. Ask KiCad whether these changed what is connected to what;
    # a name is never worth a short, so if they did the sheet goes back. When KiCad cannot
    # answer (before or after) the check did not FAIL, it did not happen: the promotion
    # stays and the report says ``unverified`` — ERC and the net-merge scan still follow.
    after = _netlist(sch_path) if before is not None else None
    report["guard"] = "passed" if after is not None else "unverified"
    if after is not None and _partition(after) != before:
        # Say which nets moved (SR-2265): ``failed`` alone sent the next session to diff
        # two netlists by hand.
        sch_path.write_text(original)
        report.update(reverted=True, would_have_promoted=report["promoted"], guard="failed",
                      guard_nets=_moved_nets(before, after), promoted=[], added=[],
                      lex_after=report["lex_before"])
    report["across_wires"] = _across_wires(sch_path, set(report["promoted"]))
    return report
