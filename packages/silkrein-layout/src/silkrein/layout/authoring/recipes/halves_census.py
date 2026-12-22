"""SR-1488 item 2 — score a recipe's PLACEMENT half and COPPER half apart, against
the nuisance spread rather than one build.

SR-1362's census (``scripts/recipe_margin_census.py``) scored each recipe as ONE
build per arm. SR-1720 then measured that three spacing knobs a designer would
call equivalent (``place_nuisance.NUISANCE``) move a board by more than any
placement lever on record, so a single-build delta is a coin flip until it is
set against that spread. This module is the arithmetic the census runs:

* **arms** — ``bare`` (no recipe: the shipped ``infer_decouples`` default),
  ``placement`` and ``copper`` (:func:`halves.split_recipe`), and ``full``.
  ``BOTH`` fields ride in both split arms (see ``halves``), so the placement
  and copper margins OVERLAP by construction and must not be summed.
* **members** — each arm is built once per ``nuisance_members(k)`` member; the
  arms are PAIRED on the member, so a delta compares like with like.
* **null control** — each arm against itself under the next member. That is
  what the same lever does when nothing but nuisance changes; a comparison is
  read against the wider of its two arms' largest ``|Δ|`` (the noise band).

A delta is ``win`` / ``loss`` only when every paired member agrees on its sign
AND the median clears the band; otherwise it is ``within_noise``. A recipe with
``hot_loop: null`` (the LDOs) is ``n/a`` on every loop axis — not zero-margin
(SR-1362's footnote, kept in the output so a deletion pass cannot lose it).
"""
from __future__ import annotations

import statistics
from dataclasses import dataclass

from .halves import split_recipe

#: The four arms, ``bare`` first: every other arm is scored against it.
ARMS = ("bare", "placement", "copper", "full")

#: ``(scored arm, reference arm)`` — what each reported margin compares.
#:   placement vs bare  — the placement half against inference (SR-1488 item 2)
#:   copper vs bare     — the copper half against a bare board
#:   full vs bare       — both levers against the shipped default
#:   full vs copper     — what the placement half adds ON TOP of the copper half,
#:                        i.e. what demoting it (item 3) would cost
#:   full vs placement  — what the copper half adds on top of the placement half.
#:                        Measured 2026-11-26: the copper arm ALONE scores exactly
#:                        the bare board on every row, because the recipe's
#:                        return vias are stamped per bound companion and the
#:                        companions are the placement half — so this is the only
#:                        comparison that sees what the copper earns.
COMPARISONS = (("placement", "bare"), ("copper", "bare"),
               ("full", "bare"), ("full", "copper"), ("full", "placement"))

#: Grade attribute per axis. Lower is better on all three.
AXES = {
    "placement": "hot_loop_placement_inductance_nh",
    "raw": "hot_loop_inductance_nh",
    "area": "hot_loop_area_mm2",
}


_BAD_ARM = "arm must be one of {arms}, got {got!r}"


def arm_recipe(recipe, arm: str):
    """The recipe the ``arm`` build takes — ``None`` for ``bare``."""
    if arm == "bare":
        return None
    if arm == "full":
        return recipe
    if arm in ("placement", "copper"):
        return split_recipe(recipe, arm)
    raise ValueError(_BAD_ARM.format(arms=ARMS, got=arm))


def grade_metrics(grade) -> dict[str, float]:
    """The three axes off a ``RecipeGrade``, plus the return provenance."""
    out = {axis: float(getattr(grade, attr)) for axis, attr in AXES.items()}
    out["provenance"] = grade.hot_loop_return_provenance
    return out


def reduction_pct(ref: float, val: float) -> float | None:
    """``100 (ref - val) / ref`` — positive means ``val`` is better (smaller).
    ``None`` when the reference is not positive (nothing to reduce)."""
    if ref is None or val is None or ref <= 0:
        return None
    return 100.0 * (ref - val) / ref


@dataclass
class AxisVerdict:
    """One comparison on one axis over the ``k`` paired members."""
    deltas: list            # per-member reduction %, paired on the member
    median: float | None
    lo: float | None
    hi: float | None
    band: float | None      # the null control's max |Δ| on this axis
    verdict: str            # win | loss | within_noise | n/a

    def as_dict(self) -> dict:
        r = lambda x: None if x is None else round(x, 2)  # noqa: E731
        return {"median": r(self.median), "lo": r(self.lo), "hi": r(self.hi),
                "band": r(self.band), "verdict": self.verdict,
                "deltas": [r(x) for x in self.deltas]}


def null_deltas(runs: list[dict], axis: str) -> list[float]:
    """The null control for one arm: member ``i`` against member ``i+1``
    (cyclic). The lever is held fixed and only the nuisance member changes, so
    this is the spread a lever delta has to beat. Fewer than two members gives
    no null."""
    k = len(runs)
    if k < 2:
        return []
    out = []
    for i in range(k):
        d = reduction_pct(runs[i][axis], runs[(i + 1) % k][axis])
        if d is not None:
            out.append(d)
    return out


def judge(deltas: list[float], band: float | None) -> str:
    """``win``/``loss`` only when every member agrees on the sign AND the median
    clears the null band. A missing band (k < 2) can never certify a verdict."""
    if not deltas:
        return "n/a"
    if band is None:
        return "within_noise"
    med = statistics.median(deltas)
    if min(deltas) > 0 and med > band:
        return "win"
    if max(deltas) < 0 and -med > band:
        return "loss"
    return "within_noise"


def score_row(metrics: dict[str, list[dict]], *, loop_applies: bool = True) -> dict:
    """Score one recipe. ``metrics[arm]`` is a list of :func:`grade_metrics`
    dicts, one per nuisance member, in the same member order for every arm (a
    member that failed to build is ``None`` and drops that pairing only).

    Returns ``{"null": {arm: {axis: {...}}}, "comparisons": {"placement_vs_bare":
    {axis: AxisVerdict.as_dict()}, ...}, "demote_placement": bool | None}``.
    """
    # The null is taken PER ARM, and a comparison is read against the wider of
    # its two arms' bands. Measured on lt8640 (2026-11-26): the bare board does
    # not move under the nuisance knobs at all while the recipe arms do, so a
    # bare-only null is 0 and would certify any consistent 0.1 % delta.
    null: dict[str, dict] = {}
    arm_band: dict[str, dict[str, float | None]] = {}
    for arm in ARMS:
        runs = [m for m in metrics[arm] if m is not None]
        null[arm], arm_band[arm] = {}, {}
        for axis in AXES:
            nd = null_deltas(runs, axis) if loop_applies else []
            band = max((abs(x) for x in nd), default=None)
            arm_band[arm][axis] = band
            null[arm][axis] = {"deltas": [round(x, 2) for x in nd],
                               "band": None if band is None else round(band, 2)}
    comps = {}
    for arm, ref in COMPARISONS:
        per_axis = {}
        for axis in AXES:
            ds = []
            if loop_applies:
                for a, b in zip(metrics[arm], metrics[ref], strict=True):
                    if a is None or b is None:
                        continue
                    d = reduction_pct(b[axis], a[axis])
                    if d is not None:
                        ds.append(d)
            bands = [arm_band[arm][axis], arm_band[ref][axis]]
            band = None if None in bands else max(bands)
            v = AxisVerdict(
                deltas=ds,
                median=statistics.median(ds) if ds else None,
                lo=min(ds) if ds else None, hi=max(ds) if ds else None,
                band=band, verdict=judge(ds, band))
            per_axis[axis] = v.as_dict()
        comps[f"{arm}_vs_{ref}"] = per_axis
    return {"loop_applies": loop_applies, "null": null, "comparisons": comps,
            "demote_placement": demote_placement(comps) if loop_applies else None}


def demote_placement(comps: dict) -> bool:
    """SR-1488 item 3's bar: the placement half LOSES to inference beyond the null
    band on every applicable axis. ``within_noise`` on any axis is not a loss."""
    verdicts = [v["verdict"] for v in comps["placement_vs_bare"].values()
                if v["verdict"] != "n/a"]
    return bool(verdicts) and all(v == "loss" for v in verdicts)
