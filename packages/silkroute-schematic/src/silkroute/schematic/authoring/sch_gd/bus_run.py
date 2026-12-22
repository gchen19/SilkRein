"""SR-3146 — a parallel run between two facing pin rows ships as a KiCad BUS.

rp2040_min E_opus draws GPIO0-15 as sixteen straight wires at pin pitch between
U1 and J3, 15.24 mm apart, and the public writer then promotes one global-label
flag per net onto them: 19 flags across wires. The user's decision (2026-12-08,
on the issue): draw the run as a bus, never wires and labels both.

A RUN is every such net between one pair of pin rows — :data:`MIN_NETS` or more,
at least two of them on adjacent pins — where each

* has exactly two pins, on the same two parts, the pins facing each other;
* is drawn as one straight horizontal wire from tip to tip and nothing else
  (no power glyph, no other wire); and
* is a plain sheet-local signal (not a power net, not a cross-sheet / hex net).
  A wire the author posed with ``draw`` qualifies like any other: the issue's
  own sheet is sixteen posed chains, and the decision covers it.

It is redrawn as KiCad itself draws a bus::

    pin -- stub + net label -- bus entry -- BUS -- bus entry -- stub + net label -- pin

with one bus label: the vector ``GPIO[0..15]`` when the names are one prefix and
an integer each (``lo..hi`` spans them; a pin of the row wired elsewhere leaves a
hole in the range, as a tap that is not taken does on any bus), else a group
through a ``(bus_alias …)``. Rows the run skips are crossed by the bus line: a
label there that the line would strike refuses the redraw (``label_over_bus``). The members
connect BY NAME (the bus is a drawing and an ERC membership check, measured with
kicad-cli 10 in ``tests/test_bus_run_3146.py``); the bus label is GLOBAL, which
makes KiCad name every member net bare (``GPIO0``, not ``/GPIO0``), so the public
writer's one-global-label promotion finds them already bare and adds no flag.

The redraw is kept only when, on the sheet as it ships, neither the production
nor the eyeball lens gains a LETHAL or a HARD and the netlist partition is
unchanged. The label end of the bus goes above the run; below it only when
above is refused, and then only if no SOFT-or-worse finding names the bus label
(the lex ranked a label drawn down through the next rows' labels above one that
grazed a capacitor's value, on the issue's own sheet).

Ship-only, like the flip / re-pose / uncross passes it runs after
(``struck_label_flip._ship_label_flip``): no selection frame sees it, so it
cannot steer which combo is picked. ``DRAW_BUS_RUNS = False`` reproduces the
ship step without it. A sheet with no run costs one pass over the wires and is
not serialized.

Not drawn (LIMITATIONS.md): a vertical run (rows above one another), a run whose
wires jog, a run with a third pin, a run whose labels do not fit between the
rows, and a group whose names KiCad's bus syntax cannot carry.
"""
from __future__ import annotations

import copy
import re
import tempfile
from itertools import pairwise
from pathlib import Path

from . import work_bound
from .ir import BusRun, LabelGlyph, WireSeg

#: Master switch. False => the ship step as it was before this pass.
DRAW_BUS_RUNS = True
#: Fewest nets that make a run. Below this a bus costs more ink than it saves:
#: a bus adds a line, a label and two entries per net. Chosen from the corpus
#: census in the SR-3146 PR (the 2-3 net pairs are I2C / UART / SWD pairs that read
#: better as wires).
MIN_NETS = 4
#: Widest gap between the two pin rows. Past it a wire and its flag have room
#: (a flag + label pair needs 15.8-18 mm, SR-3146) and the stubs would be longer
#: than the bus: a far pair of parts wants a routed bus, which this is not.
MAX_GAP_MM = 25.4
#: Pin pitch a run's rows stand at.
PITCH_MM = 2.54
#: Bus-entry sizes tried, large first (KiCad's default is 2.54).
ENTRY_SIZES_MM = (2.54, 1.27)
#: A member label must end this far short of the bus line (per entry size). The
#: entries slant TOWARD the label end of the bus, so each one rises through its
#: own row's label band (raised text: 0.68-2.07 mm above the stub) that far from
#: the line less 0.68 mm.
_LABEL_CLEAR_MM = {2.54: 1.9, 1.27: 0.6}
#: The bus label stands this far past the run's end row. The bus line ends on
#: the last entry at the other end: it never runs past the rows there, where the
#: next pin's glyph or label stands.
_LABEL_LEAD_MM = 2.54
_GRID = 1.27
_EPS = 0.02
_VECTOR = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*?)(0|[1-9][0-9]*)$")
_GROUP_SAFE = re.compile(r"^[A-Za-z0-9_+\-.~]+$")


def _on_grid(v: float) -> bool:
    return abs(v / _GRID - round(v / _GRID)) < 1e-3


def bus_label_for(names, refs) -> tuple[str, tuple | None] | None:
    """``(label text, alias)`` naming ``names`` as a bus, or None when KiCad's bus
    syntax cannot carry them. One prefix and an integer each is the vector
    ``PREFIX[lo..hi]`` over the span of the integers; anything else is a group
    behind an alias named for the two parts (``{U1_J3}``), whose members KiCad
    leaves un-prefixed."""
    hits = [_VECTOR.match(n) for n in names]
    if all(hits) and len({m.group(1) for m in hits}) == 1:
        nums = sorted(int(m.group(2)) for m in hits)
        if len(set(nums)) == len(nums):
            return f"{hits[0].group(1)}[{nums[0]}..{nums[-1]}]", None
    if not all(_GROUP_SAFE.match(n) for n in names):
        return None
    alias = re.sub(r"[^A-Za-z0-9_]", "_", "_".join(refs))
    if alias in names:
        return None
    return "{" + alias + "}", (alias, tuple(names))


def _candidates(geometry, circuit, parts, catalog, driven_power_nets) -> dict:
    """``{(left ref, right ref, xl, xr): [(y, net name, (ref, pad) left, right)]}``
    for every net drawn as one straight horizontal tip-to-tip wire."""
    from silkroute.core.authoring.sch.net_roles import is_power_net

    from ..sch.geometry import pin_outward_unit, pin_world_position
    by_net: dict[str, list] = {}
    for w in geometry.wires:
        by_net.setdefault(w.net, []).append(w)
    barred = ({ps.net for ps in geometry.power_symbols} | set(driven_power_nets or ())
              | set(getattr(geometry, "hex_label_nets", ()) or ()))
    out: dict[tuple, list] = {}
    for net in circuit.nets:
        nodes = sorted((str(r), str(p)) for r, p in net.nodes)
        wires = by_net.get(net.name)
        if (len(nodes) != 2 or not wires or net.name in barred or is_power_net(net.name)
                or nodes[0][0] == nodes[1][0]):
            continue
        try:
            ends = [(pin_world_position(parts[r], p, catalog),
                     pin_outward_unit(parts[r], p, catalog), (r, p)) for r, p in nodes]
        except Exception:
            continue
        ends.sort(key=lambda e: e[0][0])
        (tl, ol, nl), (tr, orr, nr) = ends
        y = tl[1]
        if (abs(tr[1] - y) > _EPS or ol[0] < 0.9 or orr[0] > -0.9
                or tr[0] - tl[0] > MAX_GAP_MM + _EPS
                or not all(_on_grid(v) for v in (tl[0], tr[0], y))):
            continue
        spans = []
        for w in wires:
            if abs(w.a[1] - y) > _EPS or abs(w.b[1] - y) > _EPS:
                spans = None
                break
            spans.append((min(w.a[0], w.b[0]), max(w.a[0], w.b[0])))
        if not spans:
            continue
        spans.sort()
        reach = spans[0][0]
        if abs(reach - tl[0]) > _EPS:
            continue
        for a, b in spans:
            if a > reach + _EPS:
                reach = None
                break
            reach = max(reach, b)
        if reach is None or abs(reach - tr[0]) > _EPS:
            continue
        key = (nl[0], nr[0], round(tl[0], 3), round(tr[0], 3))
        out.setdefault(key, []).append((round(y, 3), net.name, nl, nr))
    return out


def find_runs(geometry, circuit, parts, catalog, driven_power_nets=frozenset()) -> list[dict]:
    """Every qualifying run on the sheet, top-left first: ``{refs, xl, xr, rows}``
    with ``rows = [(y, net, (ref, pad) left, (ref, pad) right)]`` top to bottom.
    One run per pair of pin rows: two buses in one column would overprint."""
    runs = []
    for (rl, rr, xl, xr), rows in _candidates(
            geometry, circuit, parts, catalog, driven_power_nets).items():
        rows.sort()
        steps = [round((b[0] - a[0]) / PITCH_MM, 3) for a, b in pairwise(rows)]
        if (len(rows) >= MIN_NETS and 1.0 in steps
                and all(abs(st - round(st)) < 1e-3 and st >= 1 for st in steps)):
            runs.append({"refs": (rl, rr), "xl": xl, "xr": xr, "rows": rows})
    runs.sort(key=lambda r: (r["rows"][0][0], r["xl"], r["refs"]))
    return runs


def _entry_size(run, hex_nets=()) -> float | None:
    """The largest entry size whose stubs carry every member label clear of the
    bus line, or None when the labels do not fit between the rows."""
    from .layer1_geometry.wire_label import _label_bbox
    xl, xr = run["xl"], run["xr"]
    xc = xl + round((xr - xl) / 2 / _GRID) * _GRID
    left = max(_label_bbox(n, (xl, 0.0), 0, "left", hex_nets)[2] for _y, n, *_ in run["rows"])
    right = min(_label_bbox(n, (xr, 0.0), 180, "right", hex_nets)[0]
                for _y, n, *_ in run["rows"])
    for e in ENTRY_SIZES_MM:
        clear = _LABEL_CLEAR_MM[e]
        if (xc - e - xl >= _GRID - _EPS and xr - xc - e >= _GRID - _EPS
                and left <= xc - clear and right >= xc + clear):
            return e
    return None


def _draw(geometry, run, entry, label, alias, *, above: bool) -> BusRun:
    """Replace the run's wires and labels with stubs, member labels and a bus."""
    xl, xr = run["xl"], run["xr"]
    xc = xl + round((xr - xl) / 2 / _GRID) * _GRID
    nets = {n for _y, n, *_ in run["rows"]}
    geometry.wires[:] = [w for w in geometry.wires if w.net not in nets]
    geometry.labels[:] = [lab for lab in geometry.labels if lab.net not in nets]
    entries = []
    rise = entry if above else -entry          # entries slant toward the label end
    for y, net, nl, nr in run["rows"]:
        geometry.wires.append(WireSeg((xl, y), (xc - entry, y), net))
        geometry.wires.append(WireSeg((xc + entry, y), (xr, y), net))
        entries.append(((xc - entry, y), (entry, -rise)))
        entries.append(((xc, y - rise), (entry, rise)))
        geometry.labels.append(LabelGlyph(at=(xl, y), net=net, rotation=0.0, owner=nl,
                                          raised=True))
        geometry.labels.append(LabelGlyph(at=(xr, y), net=net, rotation=180.0,
                                          justify="right", owner=nr, raised=True))
    _raise_column_above(geometry, [y for y, *_ in run["rows"]], (xl, xr))
    y0, y1 = run["rows"][0][0], run["rows"][-1][0]
    if above:
        at, rot = (xc, y0 - _LABEL_LEAD_MM), 90.0
        seg = (at, (xc, y1 - entry))
    else:
        at, rot = (xc, y1 + _LABEL_LEAD_MM), 270.0
        seg = ((xc, y0 + entry), at)
    bus = BusRun(segments=[seg], entries=entries, label=label, label_at=at,
                 label_rotation=rot, nets=tuple(n for _y, n, *_ in run["rows"]), alias=alias)
    geometry.buses.append(bus)
    return bus


def _raise_column_above(geometry, rows, xs) -> None:
    """Raise the other pin-tip labels of the two columns that stand directly above
    a raised one, and the ones above those: a label left on its line prints into
    the raised label a pitch below it (0.28 mm of clear ink, and the scorer's
    boxes overlap). Rows the run skips are the usual case — daq_node's SDA / SCL
    between GPIO3 and GPIO6. A horizontal plain label at a column's x only."""
    from dataclasses import replace
    for x in xs:
        at = {round(lab.at[1], 2): i for i, lab in enumerate(geometry.labels)
              if abs(lab.at[0] - x) <= _EPS and int(lab.rotation) % 180 == 0
              and not lab.raised and not lab.is_port}
        raised = {round(y, 2) for y in rows}
        for y in sorted(raised, reverse=True):
            up = round(y - PITCH_MM, 2)
            while up in at and up not in raised:
                geometry.labels[at[up]] = replace(geometry.labels[at[up]], raised=True)
                raised.add(up)
                up = round(up - PITCH_MM, 2)


def translate_buses(buses, dx: float, dy: float) -> list:
    """Rigid-translated copies (``serialize_frame._translate_geometry``)."""
    def t(p):
        return (p[0] + dx, p[1] + dy)
    return [BusRun(segments=[(t(a), t(b)) for a, b in b_.segments],
                   entries=[(t(at), size) for at, size in b_.entries],
                   label=b_.label, label_at=t(b_.label_at),
                   label_rotation=b_.label_rotation, nets=b_.nets, alias=b_.alias)
            for b_ in buses]


def bus_extent(buses) -> list[tuple]:
    """A bbox per bus covering its line, entries and label ink (page centring)."""
    from .layer1_geometry.wire_label import _label_bbox
    out = []
    for b in buses:
        pts = [p for seg in b.segments for p in seg]
        for at, size in b.entries:
            pts += [at, (at[0] + size[0], at[1] + size[1])]
        bb = _label_bbox(b.label, b.label_at, int(b.label_rotation),
                         "right" if int(b.label_rotation) in (180, 270) else "left",
                         (b.label,))
        pts += [(bb[0], bb[1]), (bb[2], bb[3])]
        out.append((min(p[0] for p in pts), min(p[1] for p in pts),
                    max(p[0] for p in pts), max(p[1] for p in pts)))
    return out


def emit_buses(buses) -> list[str]:
    """The S-expression blocks for ``buses``: alias, line, entries, global label."""
    from ..sch.emit import emit_bus_alias, emit_bus_entry, emit_bus_segment, emit_global_label
    from ..sch.uuids import deterministic_uuid
    from .serialize_grid import _snap
    lines: list[str] = []
    for i, b in enumerate(buses):
        if b.alias:
            lines.append(emit_bus_alias(*b.alias))
        for k, (p, q) in enumerate(b.segments):
            lines.append(emit_bus_segment(_snap(p), _snap(q), deterministic_uuid(f"bus/{i}/{k}")))
        for k, (at, size) in enumerate(b.entries):
            lines.append(emit_bus_entry(_snap(at), size, deterministic_uuid(f"busentry/{i}/{k}")))
        rot = int(b.label_rotation)
        lines.append(emit_global_label(
            b.label, _snap(b.label_at), deterministic_uuid(f"buslabel/{i}/{b.label}"),
            rotation_deg=rot, justify="right" if rot in (180, 270) else "left"))
    return lines


class _Sheet:
    """The sheet as it ships, read in both lenses, plus its netlist partition."""

    def __init__(self, geometry, parts, catalog, spec, driven, net_intent):
        self.geometry, self.parts, self.catalog = geometry, parts, catalog
        self.spec, self.driven, self.net_intent = spec, driven, net_intent

    def partition(self):
        from types import SimpleNamespace

        from .verification.netlist import _drop_pseudo, _partition, emitted_netlist_inprocess
        shim = SimpleNamespace(geometry=self.geometry, catalog=self.catalog, parts=self.parts)
        return _partition(_drop_pseudo(emitted_netlist_inprocess(shim, self.spec)))

    def read(self, label: str = "") -> tuple:
        """``(production lex, eyeball lex, findings naming label)`` of the golden's
        ship serialization; the last counts SOFT-or-worse eyeball findings."""
        from ...schematic_inspect import EYEBALL_SCORE_KWARGS
        from ..sch.boundary_score import score_schematic
        from .serialize import serialize
        from .verification.golden import SERIALIZE_KW, SHIP_RUNGS
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "bus_run.kicad_sch"
            # copies of both: the ship rungs move parts (#443's strip_body_repair)
            p.write_text(serialize(
                copy.deepcopy(self.geometry), dict(self.parts), self.catalog,
                net_intent=self.net_intent, **SERIALIZE_KW, destack_escape_rings=True,
                omit_invented_titles=True, driven_power_nets=self.driven, **SHIP_RUNGS))
            eye = score_schematic(p, **EYEBALL_SCORE_KWARGS)
            named = sum(1 for v in (*eye.lethal, *eye.hard, *eye.soft)
                        if label and f"'{label}'" in v.description)
            return (score_schematic(p).lex_tuple(), eye.lex_tuple(), named)


def _no_new_defect(new, old) -> bool:
    """Neither lens gains a LETHAL or a HARD."""
    return all(a <= b for lens_new, lens_old in zip(new[:2], old[:2], strict=True)
               for a, b in zip(lens_new[:2], lens_old[:2], strict=True))


@work_bound.stage("bus_run")
def draw_bus_runs(geometry, parts, catalog, circuit, spec,
                  driven_power_nets=frozenset(), net_intent=None, diag=None) -> list[dict]:
    """Redraw each qualifying run as a bus under the module docstring's rules.
    Mutates ``geometry``; returns ``[{label, nets, refs, entry_mm, side}]`` kept."""
    if not DRAW_BUS_RUNS or len(geometry.wires) < MIN_NETS:
        return []
    runs = find_runs(geometry, circuit, parts, catalog, driven_power_nets)
    if not runs:
        return []
    sheet = _Sheet(geometry, parts, catalog, spec, driven_power_nets, net_intent)
    try:
        best, base_part = sheet.read(), sheet.partition()
    except Exception:
        return []
    kept: list[dict] = []
    for run in work_bound.each("bus_run", runs):
        names = [n for _y, n, *_ in run["rows"]]
        named = bus_label_for(names, run["refs"])
        entry = _entry_size(run, getattr(geometry, "hex_label_nets", ()))
        why, new, ok = "", None, False
        if named is None:
            why = "names KiCad's bus syntax cannot carry"
        elif entry is None:
            why = "member labels do not fit between the rows"
        else:
            for above in (True, False):
                snap = (list(geometry.wires), list(geometry.labels), list(geometry.buses))
                _draw(geometry, run, entry, *named, above=above)
                try:
                    new = sheet.read(named[0])
                    ok = (_no_new_defect(new, best) and (above or not new[2])
                          and sheet.partition() == base_part)
                except Exception:
                    new, ok = None, False
                if ok:
                    best = new
                    kept.append({"label": named[0], "nets": names, "refs": list(run["refs"]),
                                 "entry_mm": entry, "side": "above" if above else "below"})
                    break
                geometry.wires[:], geometry.labels[:], geometry.buses[:] = snap
            if not ok:
                why = f"a LETHAL/HARD or a netlist change on the shipped sheet ({new})"
        if diag is not None:
            diag.record(component="bus_run", subject="/".join(run["refs"]),
                        decision="bus" if ok else "wires", rule="parallel_run",
                        rationale=(f"{len(names)} nets {names[0]}..{names[-1]} "
                                   + (f"drawn as bus {named[0]}" if ok
                                      else f"kept as wires: {why}")))
    return kept
