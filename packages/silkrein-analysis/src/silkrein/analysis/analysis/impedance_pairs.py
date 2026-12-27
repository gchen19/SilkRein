"""What :func:`.impedance.analyze_impedance` holds a differential pair to (#687).

A pair whose class records a target (the ``zdiff`` rule of the ``.kicad_dru``)
is graded on that target, at the gap measured from the copper, and only while
the legs run together: a Zdiff is a property of two coupled traces, so a pair
drawn as two separate tracks fails instead of reading the figure of the
geometry it was meant to have.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from silkrein.core.analysis.pair_coupling import measure_pair
from silkrein.core.analysis.tline import BASIS_MASKED
from silkrein.core.authoring.diff_pair_coupling import (
    class_pairs,
    gap_band,
    nets_by_pair_class,
    recorded_diff_classes,
)

from .line_sections import MISSING_PLANE

STATUS_NOT_COUPLED = "not_coupled"

#: Below this share of coupled length the Zdiff describes the smaller part of the
#: route, so it is reported and not graded.
MIN_COUPLED_FRACTION = 0.5

#: With no recorded gap to hold the pair to, legs up to this many times the
#: caller's spacing apart are read as a pair, at the gap they really have.
ASKED_GAP_REACH = 3.0


@dataclass(frozen=True)
class PairTarget:
    """One pair of a class with a recorded target."""
    pair: tuple[str, str]
    netclass: str
    target_ohm: float
    gap_mm: float
    max_uncoupled_mm: float


@dataclass
class RecordedPairs:
    """The board's recorded pairs, and the class nets that make no pair."""
    pairs: list[PairTarget] = field(default_factory=list)
    unpaired: list[dict] = field(default_factory=list)

    def of(self, pair: tuple[str, str]) -> PairTarget | None:
        return next((t for t in self.pairs if t.pair == pair), None)

    @property
    def legs(self) -> dict[str, tuple[str, str]]:
        return {net: t.pair for t in self.pairs for net in t.pair}


def recorded_pairs(pcb_path, net_names: list[str]) -> RecordedPairs:
    """The pairs of ``pcb_path`` whose class records a differential target."""
    out = RecordedPairs()
    recorded = recorded_diff_classes(pcb_path)
    if not recorded:
        return out
    by_class = nets_by_pair_class(pcb_path, net_names)
    out.unpaired += [{"net": cls, "why": (
        f"class {cls!r} records a {rec['target_ohm']:g} ohm differential target and the "
        f"project beside the board assigns no net of it to that class")}
        for cls, rec in recorded.items() if cls not in by_class]
    for cls, got in by_class.items():
        rec = recorded.get(cls)
        if rec is None:
            continue
        pairs, left = class_pairs(got["nets"])
        gap = float(rec["gap_mm"] or got["class"]["diff_pair_gap"])
        out.pairs += [PairTarget(p, cls, rec["target_ohm"], gap, rec["max_uncoupled_mm"])
                      for p in pairs]
        out.unpaired += [{"net": n, "why": (
            f"net {n!r} is in differential class {cls!r} ({rec['target_ohm']:g} ohm) and "
            f"no partner net was found for it")} for n in left]
    return out


def _not_coupled(got: dict, limit_mm: float | None) -> str | None:
    """Why the pair is not a coupled line, or ``None`` when it is one. With no
    recorded limit, coupled means for most of its length."""
    gap, share = got["measured_gap_mm"], got["coupled_fraction"]
    if (share >= MIN_COUPLED_FRACTION if limit_mm is None
            else share > 0 and got["uncoupled_length_mm"] <= limit_mm):
        return None
    where = ("the legs share no layer" if gap is None else
             f"the legs run {gap:g} mm apart" if share == 0 else
             f"{got['uncoupled_length_mm']:g} mm of a leg runs outside it"
             + (f" (limit {limit_mm:g} mm)" if limit_mm is not None else ""))
    return (f"not coupled within a {got['max_gap_mm']:g} mm gap: {where}, so no "
            f"differential impedance describes it")


def coupling_entry(tracks, ids: tuple[int, int], target: PairTarget | None,
                   asked_mm: float | None, read) -> tuple[dict, list[str]]:
    """``(the coupling and Zdiff keys of a pair, warnings)``. ``read(gap)`` gives
    the Zdiff keys at a gap; it is called with the MEASURED gap, and not at all
    for a pair that is not coupled. ``({}, [])`` with neither a target nor a
    spacing to look for."""
    if target is None and asked_mm is None:
        return {}, []
    reach = gap_band(target.gap_mm)[1] if target else ASKED_GAP_REACH * asked_mm
    got = measure_pair(tracks, *ids, reach)
    if got is None:
        return {}, []
    why = _not_coupled(got, target.max_uncoupled_mm if target else None)
    if why is not None:
        return {**got, "spacing_mm": got["measured_gap_mm"], "z0_diff_ohm": None,
                "status": STATUS_NOT_COUPLED, "reason": why}, []
    gap = got["measured_gap_mm"]
    notes = []
    if asked_mm is not None and abs(asked_mm - gap) > 0.01:
        notes.append(f"diff_spacing_mm {asked_mm:g} is not the gap on the board: the "
                     f"legs run {gap:g} mm apart, and the Zdiff is read there")
    return {**got, **read(gap)}, notes


def grade_pair(entry: dict, target: PairTarget, tolerance_pct: float) -> None:
    """Add the verdict on the recorded target to a pair's ``entry``: ``False``
    for an uncoupled pair or a refused figure, ``None`` (with ``reason``) where
    less than half of the route is coupled."""
    z = entry.get("z0_diff_ohm")
    if entry.get("impedance_basis") == BASIS_MASKED:
        z = entry.get("z0_diff_masked_ohm", z)
    dev = None if z is None else (z - target.target_ohm) / target.target_ohm * 100.0
    within: bool | None = dev is not None and abs(dev) <= tolerance_pct
    if within and entry["coupled_fraction"] < MIN_COUPLED_FRACTION:
        within = None
        entry["reason"] = (f"only {entry['coupled_fraction'] * 100:.0f} % of the route is "
                           f"coupled: the Zdiff does not describe the rest")
    entry.update(netclass=target.netclass, target_ohm=target.target_ohm,
                 deviation_pct=None if dev is None else round(dev, 1),
                 within_tolerance=within)


def hold_pair(entry: dict, target: PairTarget, tolerance_pct: float,
              legs: tuple[dict, dict], read) -> None:
    """Take back a verdict the Zdiff cannot carry (#861): ``None`` with a
    ``reason`` where a leg has no reference plane, or where it runs at another
    layer or width, for longer than the pair's fan-out, that ``read(layer, width,
    gap)`` puts out of tolerance. A pair that is not coupled stays failed."""
    if entry.get("within_tolerance") is None or entry.get("z0_diff_ohm") is None:
        return
    for leg in legs:
        if leg.get("status") == MISSING_PLANE:
            entry.update(within_tolerance=None, status=MISSING_PLANE,
                         reason=f"{leg['net']}: {leg['reason']}")
            return
    if not entry["within_tolerance"]:
        return
    for leg in legs:
        for s in leg.get("sections", ()):
            if (not s["graded"] or s["length_mm"] <= entry["uncoupled_length_mm"]
                    or (s["layer"], s["width_mm"]) == (legs[0]["layer"], legs[0]["width_mm"])):
                continue
            got = read(s["layer"], s["width_mm"], entry["measured_gap_mm"]) or {}
            z = got.get("z0_diff_ohm")
            if got.get("impedance_basis") == BASIS_MASKED:
                z = got.get("z0_diff_masked_ohm", z)
            if z is None or abs(z / target.target_ohm - 1.0) * 100.0 > tolerance_pct:
                figure = "has no figure" if z is None else f"reads {z:.1f} ohm"
                entry.update(within_tolerance=None, reason=(
                    f"{s['length_mm']:g} mm of {leg['net']} is {s['width_mm']:g} mm wide on "
                    f"{s['layer']} ({s['start']}..{s['end']}), which {figure} at the "
                    f"{entry['measured_gap_mm']:g} mm gap: the Zdiff does not describe it"))
                return


def ungrade_legs(rows: list[dict], recorded: RecordedPairs) -> None:
    """Take the single-ended verdict off each net graded as half of a pair: its
    target is the pair's, not ``default_target_ohm``."""
    legs = recorded.legs
    for row in rows:
        if row["net"] not in legs:
            continue
        row.update(target_ohm=None, deviation_pct=None, within_tolerance=None,
                   suggested_width_mm=None, graded_as_pair=list(legs[row["net"]]))
        if "other_section" in row:
            row["other_section"].update(deviation_pct=None, within_tolerance=None)
        if row["status"] == "ok":        # a section's single-ended verdict
            row.pop("reason", None)
        for s in row.get("sections", ()):
            s.update(deviation_pct=None, within_tolerance=None)
            s.pop("suggested_width_mm", None)


def pair_findings(report: list[dict], recorded: RecordedPairs
                  ) -> tuple[list[bool], list[dict], list[str]]:
    """``(verdicts for the roll-up, not_checked rows, warnings)`` of the
    recorded pairs, given the ``diff_pairs`` report."""
    rows = {tuple(e["pair"]): e for e in report}
    verdicts: list[bool] = []
    not_checked, warnings = list(recorded.unpaired), []
    for t in recorded.pairs:
        name = " / ".join(t.pair)
        entry = rows.get(t.pair)
        within = entry.get("within_tolerance") if entry else None
        if within is None:
            why = (entry or {}).get("reason") or "a leg is unrouted or was not read"
            not_checked.append({"net": name, "why": (
                f"pair {name} ({t.target_ohm:g} ohm): {why}")})
            continue
        verdicts.append(within)
        if not within:
            why = entry.get("reason") or (
                f"reads {entry['deviation_pct']:+g} % off at the measured "
                f"{entry['measured_gap_mm']:g} mm gap")
            warnings.append(f"pair {name} misses its {t.target_ohm:g} ohm target: {why}")
    return verdicts, not_checked, warnings
