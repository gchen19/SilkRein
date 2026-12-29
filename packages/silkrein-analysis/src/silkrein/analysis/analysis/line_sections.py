"""The parts of a routed net an impedance figure does not describe (#861).

``analyze_impedance`` and the RF feed rule read one width on one layer and took
the plane under it for granted. A net is graded here on every (layer, width) it
is drawn with, and on whether the copper the line model takes as its reference
is on the board. Both use this module, so both give the same answer.
"""
from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from itertools import pairwise

from .plane_cover import PourCopper, _outer, _q, layers_beside

#: A run of another width, or of no reference copper, up to this long is a pad
#: escape: listed, and not held against the net. On the repository's routed
#: boards 111 of the 159 necks at a pad are this short, and the one feed drawn
#: for 50 ohm (the BLE tag's, 6.1 mm long) has a 1.2 mm one: 20 % of it, so a
#: share of the net's length would fail a correct feed, and pass 10 mm of a
#: 100 mm net.
ESCAPE_RUN_MM = 2.0
#: ... and all such runs of a net together: one escape at each of its two ends.
ESCAPE_TOTAL_MM = 2 * ESCAPE_RUN_MM

#: ``status`` of a net or a pair whose figure needs a plane that is not there.
MISSING_PLANE = "reference_plane_missing"

GRADING_FLOOR = {
    "run_mm": ESCAPE_RUN_MM, "total_mm": ESCAPE_TOTAL_MM,
    "rule": (f"every (layer, width) of a net is read; one whose longest run is over "
             f"{ESCAPE_RUN_MM:g} mm is graded. Shorter runs are pad escapes: listed in "
             f"sections with graded: false, and held against the net only when those out "
             f"of tolerance add up to over {ESCAPE_TOTAL_MM:g} mm. Track with no reference "
             f"copper beside it is held to the same two lengths, and must be less than "
             f"half of the net")}


@dataclass
class Section:
    """All of a net's track of one width on one layer. ``run_mm`` / ``ends`` are
    its longest connected run."""
    layer: str
    width_mm: float
    length_mm: float
    run_mm: float
    ends: list


def _run_ends(tracks: list) -> list:
    """The two free ends of a connected run, the farthest apart of a branched one's."""
    met = Counter(_q(p) for t in tracks for p in (t.start, t.end))
    free = [(p, None) for p, n in met.items() if n % 2] or [(p, None) for p in met]
    ends = _outer(free)
    return [[round(v, 3) for v in p] for p, _ in (ends[0], ends[-1])]


def _runs(tracks: list) -> list[list]:
    """``tracks`` as runs joined end to end."""
    at_point: dict[tuple, list[int]] = defaultdict(list)
    for i, t in enumerate(tracks):
        for p in {_q(t.start), _q(t.end)}:
            at_point[p].append(i)
    left, out = set(range(len(tracks))), []
    while left:
        todo, run = [left.pop()], []
        while todo:
            t = tracks[todo.pop()]
            run.append(t)
            near = {j for p in (t.start, t.end) for j in at_point[_q(p)]} & left
            left -= near
            todo += near
        out.append(run)
    return out


def _length(t) -> float:
    path = t.path()
    return sum(math.dist(a, b) for a, b in pairwise(path))


def net_sections(tracks: list) -> list[Section]:
    """The :class:`Section` s of one net's tracks, longest first."""
    by: dict[tuple[str, float], list] = defaultdict(list)
    for t in tracks:
        if t.width_mm > 0:
            by[t.layer, round(t.width_mm, 4)].append(t)
    out = []
    for (layer, width), mine in by.items():
        runs = [(sum(map(_length, r)), r) for r in _runs(mine)]
        longest = max(runs, key=lambda r: r[0])
        out.append(Section(layer, width, sum(mm for mm, _ in runs), longest[0],
                           _run_ends(longest[1])))
    return sorted(out, key=lambda s: -s.length_mm)


# --- the reference copper ---------------------------------------------------

@dataclass
class Reference:
    """What pour copper lies on the layers a net's line model takes as its plane."""
    coverage: float
    longest_gap_mm: float
    missing_mm: float
    by_net: dict[str, float] = field(default_factory=dict)
    gap_at: list | None = None
    layers: list[str] = field(default_factory=list)
    #: the layers that hold none of it, or failing that all of :attr:`layers`
    bare_layers: list[str] = field(default_factory=list)

    @property
    def holds(self) -> bool:
        """Whether the figure describes the net: see :data:`GRADING_FLOOR`."""
        return (self.coverage > 0.5 and self.longest_gap_mm <= ESCAPE_RUN_MM
                and self.missing_mm <= ESCAPE_TOTAL_MM)

    def keys(self) -> dict:
        """The report keys of a net's row."""
        out: dict = {"reference_coverage": self.coverage}
        if self.coverage < 1.0 or len(self.by_net) > 1:
            out["reference_layers"] = self.layers
            out["reference_nets"] = self.by_net
        return out

    def note(self, what: str = "its impedance figure") -> str | None:
        """What is wrong with the plane, or ``None``."""
        on = " and ".join(self.bare_layers) or "a layer next to it"
        if self.coverage <= 0:
            return (f"no pour on {on} beside it, so {what}, which assumes a plane there, "
                    f"does not hold: add a reference pour")
        if self.coverage < 1.0:
            return (f"{self.missing_mm:.2f} mm of it has no pour on {on} beside it (longest "
                    f"{self.longest_gap_mm:.2f} mm, at {self.gap_at[0]}..{self.gap_at[1]})"
                    + ("" if self.holds else f": {what} does not hold there"))
        return None

    def notes(self) -> str | None:
        """:meth:`note` and, where two or more nets take turns as the plane, that
        the return current has to change plane; ``None`` for a whole plane."""
        return "; ".join(filter(None, (self.note(), self._split_note()))) or None

    def _split_note(self) -> str | None:
        if len(self.by_net) < 2 or len(self.layers) > 1:
            return None
        parts = ", ".join(f"{n} for {f:.0%}" for n, f in self.by_net.items())
        return (f"its reference on {self.layers[0]} is {parts} of its length: the return "
                f"path changes plane (analyze_reference_plane_crossings)")


def reference_of(pcb: dict, pours: PourCopper, stackup: list, tracks: list,
                 net_id: int) -> Reference:
    """The :class:`Reference` of one net. The layers are those
    ``tline.layer_geometry`` measures the heights to: the next copper layer for an
    outer trace, both neighbours for an inner one, which needs both. On a board
    with no stackup (the caller gave a height) a pour on either side will do.
    The net's own pours are not its reference; every other net's are. ``pours`` holds
    none that are on no net (#1069)."""
    copper = [ly.name for ly in stackup if ly.kind == "copper"]
    beside = layers_beside(copper or pcb["copper_layers"])
    tracks = [t for t in tracks if t.width_mm > 0]
    got = pours.cover(tracks, beside, skip_net=net_id, every_layer=bool(copper))
    names = pcb["net_names"]
    total = got.length_mm or 1.0
    longest = max(got.gaps, key=lambda g: g.length_mm, default=None)
    coverage = got.fraction or 0.0
    layers = list(dict.fromkeys(ly for t in tracks for ly in beside(t.layer)))
    return Reference(
        coverage=min(round(coverage, 4), 0.9999) if got.gaps else round(coverage, 4),
        longest_gap_mm=longest.length_mm if longest else 0.0,
        missing_mm=got.length_mm - got.covered_mm,
        by_net={names.get(n, str(n)): round(mm / total, 4)
                for n, mm in sorted(got.by_net.items(), key=lambda kv: -kv[1])
                if mm > 0},
        gap_at=[[round(v, 3) for v in p] for p, _ in (longest.ends[0], longest.ends[-1])]
        if longest else None,
        layers=layers,
        bare_layers=[ly for ly in layers if not got.by_layer.get(ly)] or layers)


# --- the verdict -------------------------------------------------------------

@dataclass
class LineGrade:
    """The verdict on a whole net. ``sections`` is empty for a net of one width."""
    within: bool | None
    reason: str | None = None
    sections: list[dict] = field(default_factory=list)


def furthest_off(row: dict) -> dict:
    """The part of a net's report ``row`` a failure is about: its graded section
    furthest off target, or the row itself."""
    graded = [s for s in row.get("sections", ()) if s["graded"]]
    worst = max(graded, key=lambda s: abs(s.get("deviation_pct") or 0.0), default=row)
    return worst if abs(worst.get("deviation_pct") or 0.0) > abs(
        row.get("deviation_pct") or 0.0) else row


def _short_by(sections: list[dict]) -> float:
    return sum(s["length_mm"] for s in sections
               if not s["graded"] and s["within_tolerance"] is False)


def grade_line(tracks: list, headline: tuple[str, float], within: bool,
               read: Callable[[str, float], dict | None], ref: Reference) -> LineGrade:
    """Grade every (layer, width) of a net beside its ``headline`` one, whose own
    verdict is ``within``.

    ``read(layer, width)`` gives a section's ``{z0_ohm, …, deviation_pct,
    within_tolerance}``, or ``None`` where the stackup cannot say. The verdict is
    ``False`` when a section over the floor is out of tolerance, ``None`` when none
    is but a graded one could not be read or the reference copper does not hold."""
    rows: list[dict] = []
    for s in net_sections(tracks):
        lead = (s.layer, s.width_mm) == headline
        got = read(s.layer, s.width_mm)
        row = {"layer": s.layer, "width_mm": s.width_mm, "length_mm": round(s.length_mm, 3),
               "longest_run_mm": round(s.run_mm, 3), "start": s.ends[0], "end": s.ends[1],
               "graded": lead or s.run_mm > ESCAPE_RUN_MM}
        rows.append({**row, **(got or {"z0_ohm": None, "within_tolerance": None})})
        if lead:
            rows[-1]["within_tolerance"] = within
    others = [r for r in rows if r["graded"] and (r["layer"], r["width_mm"]) != headline]
    bad = [r for r in others if r["within_tolerance"] is False]
    sections = rows if len(rows) > 1 else []
    short = _short_by(rows)
    if ref.coverage <= 0:
        for r in sections:
            r["within_tolerance"] = None
        return LineGrade(None, ref.note(), sections)
    if bad or not within or short > ESCAPE_TOTAL_MM:
        why = ["; ".join(map(_say, bad))] if bad else []
        if short > ESCAPE_TOTAL_MM:
            why.append(f"{short:.2f} mm of runs too short to grade one by one is out of "
                       f"tolerance (up to {ESCAPE_TOTAL_MM:g} mm is taken as pad escapes)")
        return LineGrade(False, "; ".join(why) or None, sections)
    unread = [r for r in others if r["within_tolerance"] is None]
    if unread:
        return LineGrade(None, "; ".join(
            f"{r['length_mm']:g} mm on {r['layer']} at {r['width_mm']:g} mm has no stackup "
            f"geometry to grade it by" for r in unread), sections)
    if not ref.holds:
        return LineGrade(None, ref.note(), sections)
    return LineGrade(True, None, sections)


def _say(row: dict) -> str:
    z0 = row.get("z0_masked_ohm", row["z0_ohm"])
    if row.get("impedance_basis") != "masked":
        z0 = row["z0_ohm"]
    figure = (f"is {z0:g} ohm, {row['deviation_pct']:+g} % off target" if z0 is not None
              else f"has no figure ({row.get('reason')})")
    return (f"{row['length_mm']:g} mm at {row['width_mm']:g} mm on {row['layer']} {figure}, "
            f"at {row['start']}..{row['end']}")
