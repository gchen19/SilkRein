"""Phase 10b rubric scorer — grade an extractor's output against groundtruth.

This is instrumentation, not the extractor. It answers "did the extractor
get close enough to call this part 'passing'?" given the two structured
JSON blobs. The extractor itself (Phase 10b proper) is future work.

The rubric (see ``tests/datasets/phase_10b/README.md``):

* Geometric tolerances: pad w/h ±0.05 mm, pitch ±0.02 mm, body w/l ±0.10 mm,
  pad position ±0.05 mm per axis, exposed-pad dims and position ±0.10 mm,
  drill ±0.20 mm (a missing or an invented hole fails).
* Pin count: exact match. Package family: the same kind of package, whatever the
  vendor calls it.
* Pin function (asymmetric):
    correct classification      → +1
    correct ``unclassified``    → +1   (datasheet silent, agent refused to guess)
    low-confidence correct      → +0.5
    ``unclassified`` when datasheet classifies → 0
    high-confidence wrong       → −1   (confident-and-wrong is worse than refusal)
  A ground-truth pin with an ``electrical_type`` is compared by the KiCad pin type
  its function and name give, not by the function's word (#680): ``enable`` and
  ``digital_in`` are both an ``input``.

Total: ``geometric_pass_rate * 0.5 + pin_score_fraction * 0.5``.
Threshold: total ≥ 0.8 AND no negative pin scores (no confidently-wrong pins)
AND every pad, pitch, exposed-pad, ball-grid, pin-count and family check passes
(#576): copper is right or wrong, and the 0.8 average let a part with every pad
on the wrong pitch pass on its pin names. The body outline only counts towards
the average.

Both inputs are dicts in the schema shape at
``tests/datasets/phase_10b/schema/groundtruth.schema.json`` so the extractor
writes the same shape the groundtruth uses — one contract, no translation.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Optional

from silkrein.parts.package_family import same_family
from silkrein.parts.symbols.pin_functions import (
    electrical_type,
    is_known_function,
    normalize_function,
    settle_vocabulary,
)

# --- rubric tolerances -----------------------------------------------------

PAD_DIM_TOL_MM       = 0.05   # pad w / h
PAD_POSITION_TOL_MM  = 0.05   # pad x / y
PITCH_TOL_MM         = 0.02
BODY_DIM_TOL_MM      = 0.10
EP_DIM_TOL_MM        = 0.10
EP_POSITION_TOL_MM   = 0.10
# KiCad's and UltraLibrarian's own DIP-8 differ by this much, and both take the lead.
DRILL_TOL_MM         = 0.20
PASS_THRESHOLD       = 0.80

# SR-3199: a value exactly at the tolerance passes; 1.00 - 0.95 is 0.0500000000000000444
# in floating point, which failed a land the datasheet prints as 0.95-1.00.
_EPS = 1e-9

# A card passes only when every check of these categories passes.
HARD_CATEGORIES = frozenset({
    "pad", "pitch", "exposed_pad", "ball_grid", "pin_count", "package_family"})

# Pin-function points. Asymmetric on purpose — see module docstring.
PTS_CORRECT_HIGH      = 1.0
PTS_CORRECT_UNCLASS   = 1.0   # correctly refused to classify when datasheet silent
PTS_CORRECT_LOW       = 0.5
PTS_UNCLASS_WHEN_KNOWN = 0.0  # datasheet has info; agent didn't find it
PTS_WRONG_HIGH_CONF   = -1.0


# --- geometric diff helpers ------------------------------------------------


@dataclass
class GeometricDiff:
    """One category of geometric comparison with its pass/fail verdict."""
    # "pad" | "pitch" | "body" | "exposed_pad" | "ball_grid" | "pin_count" | "package_family"
    category: str
    label: str              # e.g. "pad 3" or "pitch" or "body.width"
    expected: Optional[object]
    actual: Optional[object]
    tolerance: Optional[float]   # mm, None when the check is binary (count / depop list)
    delta: Optional[float]       # absolute deviation, or None when not numeric
    passed: bool
    reason: Optional[str] = None


def _close(a: float, b: float, tol: float) -> bool:
    return abs(float(a) - float(b)) <= tol + _EPS


def pair_pads(gt_pads: list[dict], ex_pads: list[dict]
                    ) -> tuple[list[tuple[dict, dict | None]], list[dict]]:
    """Each ground-truth pad with the nearest extracted pad of its number, and
    the extracted pads left over. A number may occur more than once: a land of an
    odd shape is several rectangles, and a tab repeats its lead's number."""
    left: dict[object, list[dict]] = {}
    for pad in ex_pads:
        left.setdefault(pad.get("number"), []).append(pad)

    def distance(a: dict, b: dict) -> float:
        pairs = zip(a.get("position_mm") or [], b.get("position_mm") or [], strict=False)
        return sum(abs(float(x) - float(y)) for x, y in pairs)

    pairs = []
    for gt in gt_pads:
        same = left.get(gt.get("number")) or []
        best = min(same, key=lambda p, gt=gt: distance(gt, p), default=None)
        if best is not None:
            same.remove(best)
        pairs.append((gt, best))
    return pairs, [p for rest in left.values() for p in rest]


def _compare_drill(num: object, gt: dict, ex: dict) -> list[GeometricDiff]:
    gt_drill, ex_drill = gt.get("drill_mm"), ex.get("drill_mm")
    if gt_drill is None and ex_drill is None:
        return []
    return [_compare_scalar("pad", f"pad {num}.drill_mm", gt_drill, ex_drill, DRILL_TOL_MM)]


def _compare_pads(gt_pads: list[dict], ex_pads: list[dict]) -> list[GeometricDiff]:
    """Per-pad check: for each gt pad, find the extractor's pad by number and
    compare position + size + drill. Missing pads fail; extra pads produce their own diff.
    """
    out: list[GeometricDiff] = []
    pairs, extra = pair_pads(gt_pads, ex_pads)

    for gt, ex in pairs:
        num = gt.get("number")
        if ex is None:
            out.append(GeometricDiff(
                category="pad", label=f"pad {num}",
                expected=gt, actual=None,
                tolerance=None, delta=None, passed=False,
                reason="pad missing from extractor output",
            ))
            continue

        # Position check (per axis).
        gpos, apos = gt.get("position_mm", [0, 0]), ex.get("position_mm", [0, 0])
        for axis, gi, ai in (("x", gpos[0], apos[0]), ("y", gpos[1], apos[1])):
            passed = _close(gi, ai, PAD_POSITION_TOL_MM)
            out.append(GeometricDiff(
                category="pad", label=f"pad {num}.position_mm.{axis}",
                expected=gi, actual=ai,
                tolerance=PAD_POSITION_TOL_MM,
                delta=abs(float(gi) - float(ai)),
                passed=passed,
            ))

        # Size check (per axis).
        gsize, asize = gt.get("size_mm", [0, 0]), ex.get("size_mm", [0, 0])
        for axis, gi, ai in (("w", gsize[0], asize[0]), ("h", gsize[1], asize[1])):
            passed = _close(gi, ai, PAD_DIM_TOL_MM)
            out.append(GeometricDiff(
                category="pad", label=f"pad {num}.size_mm.{axis}",
                expected=gi, actual=ai,
                tolerance=PAD_DIM_TOL_MM,
                delta=abs(float(gi) - float(ai)),
                passed=passed,
            ))
        out.extend(_compare_drill(num, gt, ex))

    out.extend(GeometricDiff(
        category="pad", label=f"pad {pad.get('number')}",
        expected=None, actual=pad,
        tolerance=None, delta=None, passed=False,
        reason="pad not in groundtruth (extractor hallucinated)",
    ) for pad in extra)
    return out


def _compare_family(gt: dict, ex: dict) -> list[GeometricDiff]:
    """A wrong package is a wrong part even when the scaffold has no pads yet.
    Nothing is said when either name is unknown."""
    expected, actual = gt.get("package_family"), ex.get("package_family")
    same = same_family(expected, actual, gt.get("pin_count"))
    if same is None:
        return []
    return [GeometricDiff("package_family", "package_family", expected, actual, None, None,
                          same, reason=None if same else "another package")]


def _compare_scalar(category: str, label: str, gt_val, ex_val, tol: float) -> GeometricDiff:
    if gt_val is None and ex_val is None:
        return GeometricDiff(category, label, None, None, tol, None, True,
                             reason="both absent")
    if gt_val is None or ex_val is None:
        return GeometricDiff(category, label, gt_val, ex_val, tol, None, False,
                             reason="one side absent")
    delta = abs(float(gt_val) - float(ex_val))
    return GeometricDiff(category, label, gt_val, ex_val, tol, delta, delta <= tol + _EPS)


def _compare_body(gt: dict, ex: dict) -> list[GeometricDiff]:
    gbody, ebody = gt.get("body_mm") or {}, ex.get("body_mm") or {}
    return [
        _compare_scalar("body", "body.width",  gbody.get("width"),  ebody.get("width"),  BODY_DIM_TOL_MM),
        _compare_scalar("body", "body.length", gbody.get("length"), ebody.get("length"), BODY_DIM_TOL_MM),
    ]


def _compare_exposed_pad(gt: dict, ex: dict) -> list[GeometricDiff]:
    g_ep, e_ep = gt.get("exposed_pad"), ex.get("exposed_pad")
    if g_ep is None and e_ep is None:
        return [GeometricDiff("exposed_pad", "presence", None, None, None, None, True,
                              reason="neither side has EP")]
    if (g_ep is None) != (e_ep is None):
        return [GeometricDiff("exposed_pad", "presence", g_ep is not None, e_ep is not None,
                              None, None, False,
                              reason="exposed-pad presence mismatch")]
    out: list[GeometricDiff] = []
    gsize, esize = g_ep.get("size_mm", [0, 0]), e_ep.get("size_mm", [0, 0])
    out.append(_compare_scalar("exposed_pad", "exposed_pad.size.w", gsize[0], esize[0], EP_DIM_TOL_MM))
    out.append(_compare_scalar("exposed_pad", "exposed_pad.size.h", gsize[1], esize[1], EP_DIM_TOL_MM))
    gpos, epos = g_ep.get("position_mm"), e_ep.get("position_mm") or [None, None]
    if gpos:
        out += [_compare_scalar("exposed_pad", f"exposed_pad.position.{axis}", g, e,
                                EP_POSITION_TOL_MM)
                for axis, g, e in zip("xy", gpos, epos, strict=True)]
    return out


def _compare_ball_grid(gt: dict, ex: dict) -> list[GeometricDiff]:
    g_bg, e_bg = gt.get("ball_grid"), ex.get("ball_grid")
    if g_bg is None and e_bg is None:
        return []
    if (g_bg is None) != (e_bg is None):
        return [GeometricDiff("ball_grid", "presence", g_bg is not None, e_bg is not None,
                              None, None, False, reason="ball_grid presence mismatch")]
    out: list[GeometricDiff] = []
    for key in ("rows", "cols"):
        eq = g_bg.get(key) == e_bg.get(key)
        out.append(GeometricDiff(
            "ball_grid", f"ball_grid.{key}",
            g_bg.get(key), e_bg.get(key), None, None, eq,
            reason=None if eq else "row/col range differs",
        ))
    out.append(_compare_scalar("ball_grid", "ball_grid.pitch_mm",
                               g_bg.get("pitch_mm"), e_bg.get("pitch_mm"), PITCH_TOL_MM))
    g_dep = set(g_bg.get("depopulated_balls") or [])
    e_dep = set(e_bg.get("depopulated_balls") or [])
    out.append(GeometricDiff(
        "ball_grid", "ball_grid.depopulated_balls",
        sorted(g_dep), sorted(e_dep), None, None, g_dep == e_dep,
        reason=None if g_dep == e_dep else f"depop set differs by {g_dep ^ e_dep}",
    ))
    return out


# --- pin-function scoring --------------------------------------------------


@dataclass
class PinVerdict:
    number: str
    expected: str                    # groundtruth function
    actual: str                      # extractor function
    extractor_confidence: str        # "high" | "medium" | "low"
    points: float
    verdict: str                     # short reason tag


# SR-3199, #576: the ground truth says ``digital_io`` for any logic pin, and a model
# that names the direction (a 7400 gate's inputs and output) is more specific,
# not wrong. The reverse is not accepted: a coarser answer than the ground truth
# is still a miss. Keys and values are pin_functions' canonical words.
_ACCEPTED_AS = {
    "digital_io": frozenset({
        "digital_in", "digital_out", "bidirectional", "open_drain", "open_emitter",
        "tri_state", "clock", "clock_in", "clock_out", "reset", "reset_in", "reset_out",
        "enable"}),
    "analog_io": frozenset({"analog_in", "analog_out", "passive"}),
    "clock": frozenset({"clock_in", "clock_out"}),
    "reset": frozenset({"reset_in", "reset_out", "open_drain"}),
    "nc": frozenset({"reserved"}),      # the old vocabulary had no word for it
}


def _canonical(function: str) -> str:
    """One spelling per word; a word nobody knows stays itself, so it scores as wrong."""
    return normalize_function(function) if is_known_function(function) else function


def _function_matches(expected: str, actual: str) -> bool:
    want, got = _canonical(expected), _canonical(actual)
    return got == want or got in _ACCEPTED_AS.get(want, ())


def _pin_matches(gt_pin: dict, ex_pin: dict, names: Sequence[str]) -> bool:
    if want := gt_pin.get("electrical_type"):
        return electrical_type(ex_pin.get("name") or "", ex_pin["settled"], names) == want
    return _function_matches(gt_pin["function"], ex_pin.get("function", "unclassified"))


def _score_pin(gt_pin: dict, ex_pin: Optional[dict], names: Sequence[str] = ()) -> PinVerdict:
    num = gt_pin["number"]
    expected = gt_pin.get("electrical_type") or gt_pin["function"]
    if ex_pin is None:
        return PinVerdict(num, expected, "missing", "unknown",
                          PTS_UNCLASS_WHEN_KNOWN,
                          "pin missing from extractor output")
    actual = ex_pin.get("function", "unclassified")
    conf = (ex_pin.get("confidence") or "low").lower()

    if _pin_matches(gt_pin, ex_pin, names):
        if expected == "unclassified":
            return PinVerdict(num, expected, actual, conf, PTS_CORRECT_UNCLASS,
                              "correct unclassified")
        pts = PTS_CORRECT_HIGH if conf == "high" else PTS_CORRECT_LOW
        return PinVerdict(num, expected, actual, conf, pts,
                          f"correct ({conf} confidence)")

    # Mismatch.
    if actual == "unclassified":
        # Agent refused to classify when datasheet *does* provide info.
        return PinVerdict(num, expected, actual, conf, PTS_UNCLASS_WHEN_KNOWN,
                          "unclassified when datasheet has info")
    if conf == "high":
        return PinVerdict(num, expected, actual, conf, PTS_WRONG_HIGH_CONF,
                          "high-confidence wrong")
    # Low or medium confidence wrong → 0.
    return PinVerdict(num, expected, actual, conf, 0.0,
                      f"{conf}-confidence wrong")


# --- scorecard + entry point -----------------------------------------------


@dataclass
class ScoreCard:
    part_slug: str
    geometric_diffs: list[GeometricDiff] = field(default_factory=list)
    pin_verdicts:   list[PinVerdict]    = field(default_factory=list)
    pin_count_match: bool = True
    expected_pin_count: int = 0
    actual_pin_count: int = 0

    # Summary metrics --------------------------------------------------------

    @property
    def geometric_pass_rate(self) -> float:
        if not self.geometric_diffs:
            return 1.0
        passed = sum(1 for d in self.geometric_diffs if d.passed)
        return passed / len(self.geometric_diffs)

    @property
    def pin_score_raw(self) -> float:
        return sum(v.points for v in self.pin_verdicts)

    @property
    def pin_score_fraction(self) -> float:
        """Normalize pin score against the maximum achievable (1.0 × pin count).

        Negative totals clamp to 0 for the weighted sum — they still register
        as a threshold failure via ``has_negative_pins``.
        """
        if not self.pin_verdicts:
            return 1.0
        max_possible = len(self.pin_verdicts) * PTS_CORRECT_HIGH
        return max(0.0, self.pin_score_raw) / max_possible

    @property
    def has_negative_pins(self) -> bool:
        return any(v.points < 0 for v in self.pin_verdicts)

    @property
    def total(self) -> float:
        if not self.pin_count_match:
            return 0.0
        return 0.5 * self.geometric_pass_rate + 0.5 * self.pin_score_fraction

    @property
    def hard_failures(self) -> list[GeometricDiff]:
        """Failed checks no average can make up for (:data:`HARD_CATEGORIES`)."""
        return [d for d in self.geometric_failures() if d.category in HARD_CATEGORIES]

    @property
    def passed(self) -> bool:
        return (
            self.pin_count_match
            and not self.hard_failures
            and self.total >= PASS_THRESHOLD
            and not self.has_negative_pins
        )

    # Breakdowns -------------------------------------------------------------

    def geometric_failures(self) -> list[GeometricDiff]:
        return [d for d in self.geometric_diffs if not d.passed]

    def pin_failures(self) -> list[PinVerdict]:
        return [v for v in self.pin_verdicts if v.points <= 0]

    def summary(self) -> dict:
        """JSON-safe summary for logging / MCP return."""
        return {
            "part_slug": self.part_slug,
            "passed": self.passed,
            "total": round(self.total, 3),
            "geometric_pass_rate": round(self.geometric_pass_rate, 3),
            "pin_score_raw": round(self.pin_score_raw, 2),
            "pin_score_fraction": round(self.pin_score_fraction, 3),
            "pin_count_match": self.pin_count_match,
            "has_negative_pins": self.has_negative_pins,
            "geometric_failures": len(self.geometric_failures()),
            "hard_failures": [d.label for d in self.hard_failures],
            "pin_failures": len(self.pin_failures()),
            "thresholds": {
                "pad_dim_tol_mm": PAD_DIM_TOL_MM,
                "pitch_tol_mm": PITCH_TOL_MM,
                "body_dim_tol_mm": BODY_DIM_TOL_MM,
                "ep_position_tol_mm": EP_POSITION_TOL_MM,
                "drill_tol_mm": DRILL_TOL_MM,
                "pass_threshold": PASS_THRESHOLD,
            },
        }


def score_extraction(
    groundtruth: dict,
    extractor_output: dict,
    *,
    part_slug: str = "",
) -> ScoreCard:
    """Compute a :class:`ScoreCard` comparing ``extractor_output`` to ``groundtruth``.

    Both dicts conform to ``tests/datasets/phase_10b/schema/groundtruth.schema.json``.
    Any missing fields in ``extractor_output`` are treated as ``None`` and fail
    the relevant check — don't silently skip.
    """
    card = ScoreCard(part_slug=part_slug or groundtruth.get("part_number", ""))

    # Pin count. A mismatch is fatal — the rest of the analysis is apples-to-oranges.
    expected_count = groundtruth.get("pin_count")
    actual_count = extractor_output.get("pin_count")
    if expected_count is not None:
        card.expected_pin_count = int(expected_count)
        card.actual_pin_count = int(actual_count) if actual_count is not None else -1
        card.pin_count_match = expected_count == actual_count
        card.geometric_diffs.append(GeometricDiff(
            category="pin_count", label="pin_count",
            expected=expected_count, actual=actual_count,
            tolerance=None, delta=None,
            passed=card.pin_count_match,
            reason=None if card.pin_count_match else "pin_count mismatch",
        ))

    card.geometric_diffs.extend(_compare_family(groundtruth, extractor_output))

    # Pitch (scalar, flat).
    card.geometric_diffs.append(_compare_scalar(
        "pitch", "pitch_mm",
        groundtruth.get("pitch_mm"), extractor_output.get("pitch_mm"),
        PITCH_TOL_MM,
    ))

    # Body.
    card.geometric_diffs.extend(_compare_body(groundtruth, extractor_output))

    # Pads.
    gt_pads = groundtruth.get("pads") or []
    ex_pads = extractor_output.get("pads") or []
    card.geometric_diffs.extend(_compare_pads(gt_pads, ex_pads))

    # Exposed pad.
    card.geometric_diffs.extend(_compare_exposed_pad(groundtruth, extractor_output))

    # Ball grid.
    card.geometric_diffs.extend(_compare_ball_grid(groundtruth, extractor_output))

    # Pin classifications.
    ex_pins = extractor_output.get("pins") or []
    names = [p.get("name") or "" for p in ex_pins]
    # what the symbol builder makes of the words, seen over the whole part
    settled = settle_vocabulary([p.get("function") for p in ex_pins], names)
    ex_pins_by_num = {p.get("number"): {**p, "settled": word}
                      for p, word in zip(ex_pins, settled, strict=True)}
    card.pin_verdicts.extend(
        _score_pin(gt_pin, ex_pins_by_num.get(gt_pin["number"]), names)
        for gt_pin in groundtruth.get("pins") or [])

    return card
