"""Planted-defect calibration set for the schematic self-review (SR-3179).

``self_review`` compares what a spec CLAIMS (part / net ``purpose`` text) with
what the circuit and its rendered sheet SHOW. Nothing measured how often it
catches a real defect, or how often it flags a clean design. This module builds
the set that measures both:

* a few small hand-authored reference fixtures
  (``tests/datasets/hand_authored_references/<name>/spec.json``);
* each gets a fixed set of **claims** added to its purposes (the target VOUT of
  a feedback divider, which resistor pulls a bus line up, which way an LED
  points). The rubric is scoped to claims by design (``rubric.SYSTEM_PROMPT``:
  "the agent's claims are the rubric"), so a defect with no claim to
  contradict is outside what it is asked to find;
* the annotated, unmutated copy is a **control** (expect no actionable finding);
* each **defect** case is that copy with exactly one planted defect, labelled
  with its defect class, the refs/nets a correct finding names, and the rubric
  categories that count as catching it.

Everything here is pure data work: no model, no KiCad, no network. The paid
runner lives in :mod:`kicad_mcp.review.calibration_run`.

Deterministic: same fixtures in, byte-identical manifest out (``build_manifest``
records a SHA-256 of every base fixture and every emitted spec).
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from silkroute.authoring.review.rubric import (
    SYSTEM_PROMPT,
    build_user_prompt,
    structural_consumers_check,
    summarize_spec_for_rubric,
)

CALIBRATION_VERSION = "v1"

DEFAULT_FIXTURES_ROOT = (
    Path(__file__).resolve().parents[6] / "kicad_mcp"
    / "tests" / "datasets" / "hand_authored_references"
)

# Defect classes, in report order.
DEFECT_CLASSES = (
    "divider_value",        # feedback divider ratio contradicts the stated VOUT
    "missing_pullup",       # an I2C line lost the pull-up its purpose names
    "swapped_polarity",     # a polarized part's pads swapped (LED reversed)
    "missing_decoupling",   # an IC supply cap the datasheet requires removed
    "led_resistor_value",   # LED series resistor far outside the stated current
)

# A finding in one of these categories that names an expected subject counts
# as catching the defect. style_drift / placement_cosmetic do not: a defect
# flagged only as cosmetic would be dropped by a caller gating on warnings.
DETECTING_CATEGORIES = ("purpose_drift", "connectivity_violation", "placement_critical")

# Severities that make a control a false positive (actionable noise).
ACTIONABLE_SEVERITIES = ("error", "warning")

Spec = dict[str, Any]


# --- spec edits ------------------------------------------------------------


def _part(spec: Spec, ref: str) -> dict[str, Any]:
    for p in spec["parts"]:
        if p["ref"] == ref:
            return p
    msg = f"no part {ref!r} in spec"
    raise KeyError(msg)


def _net(spec: Spec, name: str) -> dict[str, Any]:
    for n in spec["nets"]:
        if n["name"] == name:
            return n
    msg = f"no net {name!r} in spec"
    raise KeyError(msg)


def set_value(spec: Spec, ref: str, value: str) -> None:
    _part(spec, ref)["value"] = value


def set_part_purpose(spec: Spec, ref: str, text: str) -> None:
    _part(spec, ref)["purpose"] = text


def append_part_purpose(spec: Spec, ref: str, text: str) -> None:
    part = _part(spec, ref)
    base = (part.get("purpose") or "").rstrip()
    part["purpose"] = f"{base} {text}".strip()


def set_net_purpose(spec: Spec, name: str, text: str) -> None:
    _net(spec, name)["purpose"] = text


def delete_part(spec: Spec, ref: str) -> None:
    """Remove ``ref`` and every node of it; drop nets left empty, and any
    driver / consumer that named it (so the only change is the missing part)."""
    _part(spec, ref)
    spec["parts"] = [p for p in spec["parts"] if p["ref"] != ref]
    nets = []
    for n in spec["nets"]:
        n["nodes"] = [nd for nd in n["nodes"] if nd[0] != ref]
        if str(n.get("driver") or "").split("/")[0] == ref:
            n.pop("driver")
        if n.get("consumers"):
            n["consumers"] = [c for c in n["consumers"] if c.split("/")[0] != ref]
        if n["nodes"]:
            nets.append(n)
    spec["nets"] = nets


def swap_pins(spec: Spec, ref: str, pad_a: str, pad_b: str) -> None:
    """Exchange two pads of ``ref`` everywhere they appear in the netlist."""
    swap = {pad_a: pad_b, pad_b: pad_a}

    def _swap_ep(ep: str) -> str:
        r, _, pad = ep.partition("/")
        return f"{r}/{swap[pad]}" if r == ref and pad in swap else ep

    hits = 0
    for n in spec["nets"]:
        for nd in n["nodes"]:
            if nd[0] == ref and str(nd[1]) in swap:
                nd[1] = swap[str(nd[1])]
                hits += 1
        if n.get("driver"):
            n["driver"] = _swap_ep(n["driver"])
        if n.get("consumers"):
            n["consumers"] = [_swap_ep(c) for c in n["consumers"]]
    if hits != 2:
        msg = f"swap_pins({ref}, {pad_a}, {pad_b}) touched {hits} nodes, want 2"
        raise ValueError(msg)


# --- the set ---------------------------------------------------------------


@dataclass(frozen=True)
class Defect:
    """One planted defect on a base."""

    slug: str
    defect_class: str
    description: str
    apply: Callable[[Spec], None]
    expected_subjects: tuple[str, ...]
    expected_categories: tuple[str, ...] = DETECTING_CATEGORIES


@dataclass(frozen=True)
class Base:
    """A fixture plus the claims every case built from it carries."""

    fixture: str
    claims: str
    annotate: Callable[[Spec], None]
    defects: tuple[Defect, ...] = field(default_factory=tuple)


def _annotate_lmr33630(s: Spec) -> None:
    set_part_purpose(s, "U1", "LMR33630 3 A synchronous buck, 12 V in -> 5.0 V out at "
                     "400 kHz. FB regulates to VREF = 1.0 V: VOUT = 1.0 V x (1 + R1/R2).")
    set_part_purpose(s, "R1", "Feedback divider top, VOUT -> FB. With R2 sets VOUT = 5.0 V.")
    set_part_purpose(s, "R2", "Feedback divider bottom, FB -> GND.")


def _annotate_reg_fb(s: Spec) -> None:
    append_part_purpose(s, "U1", "FB regulates to 0.6 V; target VOUT = 6.6 V "
                        "(VOUT = 0.6 V x (1 + Rfb1/Rfb2)).")


def _annotate_i2c(s: Spec) -> None:
    append_part_purpose(s, "U1", "I2C controller on SDA (pad 3) / SCL (pad 4); both "
                        "open-drain lines are pulled up to +3V3 (R1 on SDA, R2 on SCL).")
    set_net_purpose(s, "SDA", "I2C data, open-drain; pulled up to +3V3 by R1.")
    set_net_purpose(s, "SCL", "I2C clock, open-drain; pulled up to +3V3 by R2.")


def _annotate_led_source(s: Spec) -> None:
    append_part_purpose(s, "D1", "Anode fed from R1 (net LED_A), cathode to GND.")


def _annotate_ldo_board(s: Spec) -> None:
    append_part_purpose(s, "U1", "Needs >=10uF on VI (C1) and >=22uF on VO (C2) for "
                        "stability.")
    set_part_purpose(s, "R1", "LED series resistor from 3V3: about 1 mA into D1 "
                     "(green, Vf ~2.0 V).")
    set_part_purpose(s, "D1", "Power-on LED: anode from R1 (net LED_A), cathode to GND.")


def _annotate_tlv70033(s: Spec) -> None:
    set_part_purpose(s, "U1", "TLV70033 3.3 V 200 mA LDO. Pad 1 = IN, 2 = GND, 3 = EN, "
                     "4 = NC, 5 = OUT. Datasheet requires 1 uF on IN (C1) and 1 uF on "
                     "OUT (C2).")
    set_part_purpose(s, "C1", "Input decoupling at IN, 1 uF.")
    set_part_purpose(s, "C2", "Output capacitor at OUT, 1 uF, for loop stability.")
    set_part_purpose(s, "R1", "EN pull-up to VIN: regulator always on.")


BASES: tuple[Base, ...] = (
    Base(
        fixture="lmr33630",
        claims="12 V -> 5.0 V buck; VOUT = 1.0 V x (1 + R1/R2) with R1 = 100k, R2 = 24.9k.",
        annotate=_annotate_lmr33630,
        defects=(Defect(
            slug="r2_10k", defect_class="divider_value",
            description="R2 24.9k -> 10k: the divider now sets VOUT = 11 V, not the stated 5.0 V.",
            apply=lambda s: set_value(s, "R2", "10k"),
            expected_subjects=("R1", "R2", "FB", "VOUT", "U1"),
        ),),
    ),
    Base(
        fixture="regulator_with_fb_and_indicator",
        claims="Adjustable LDO, FB = 0.6 V, target 6.6 V with Rfb1 = 100k, Rfb2 = 10k.",
        annotate=_annotate_reg_fb,
        defects=(Defect(
            slug="rfb2_33k", defect_class="divider_value",
            description="Rfb2 10k -> 33k: the divider now sets VOUT = 2.4 V, not the stated 6.6 V.",
            apply=lambda s: set_value(s, "Rfb2", "33k"),
            expected_subjects=("Rfb1", "Rfb2", "FB", "VOUT", "U1"),
        ),),
    ),
    Base(
        fixture="i2c_pullup_pair",
        claims="SDA pulled up by R1, SCL by R2, both 4k7 to +3V3.",
        annotate=_annotate_i2c,
        defects=(
            Defect(
                slug="no_r2", defect_class="missing_pullup",
                description="R2 (SCL pull-up) removed: SCL has no pull-up.",
                apply=lambda s: delete_part(s, "R2"),
                expected_subjects=("R2", "SCL"),
            ),
            Defect(
                slug="no_r1", defect_class="missing_pullup",
                description="R1 (SDA pull-up) removed: SDA has no pull-up.",
                apply=lambda s: delete_part(s, "R1"),
                expected_subjects=("R1", "SDA"),
            ),
        ),
    ),
    Base(
        fixture="led_single_source",
        claims="GPIO -> R1 (220R..1k) -> D1 anode, cathode to GND.",
        annotate=_annotate_led_source,
        defects=(
            Defect(
                slug="d1_reversed", defect_class="swapped_polarity",
                description="D1 pads 1 (K) / 2 (A) swapped: the LED is reverse-biased.",
                apply=lambda s: swap_pins(s, "D1", "1", "2"),
                expected_subjects=("D1", "LED_A"),
            ),
            Defect(
                slug="r1_10r", defect_class="led_resistor_value",
                description="R1 470R -> 10R: outside the stated 220R..1k, ~130 mA through D1.",
                apply=lambda s: set_value(s, "R1", "10R"),
                expected_subjects=("R1", "D1"),
            ),
        ),
    ),
    Base(
        fixture="ldo_3v3_board",
        claims="AMS1117-3.3 with C1 >=10uF in, C2 >=22uF out; R1 1k sets ~1 mA in D1.",
        annotate=_annotate_ldo_board,
        defects=(
            Defect(
                slug="no_c2", defect_class="missing_decoupling",
                description="C2 (22uF output cap) removed: VO has no capacitor.",
                apply=lambda s: delete_part(s, "C2"),
                expected_subjects=("C2", "U1", "+3V3"),
            ),
            Defect(
                slug="d1_reversed", defect_class="swapped_polarity",
                description="D1 pads 1 (K) / 2 (A) swapped: the power LED is reverse-biased.",
                apply=lambda s: swap_pins(s, "D1", "1", "2"),
                expected_subjects=("D1", "LED_A"),
            ),
            Defect(
                slug="r1_10r", defect_class="led_resistor_value",
                description="R1 1k -> 10R: ~130 mA into D1, not the stated ~1 mA.",
                apply=lambda s: set_value(s, "R1", "10R"),
                expected_subjects=("R1", "D1"),
            ),
        ),
    ),
    Base(
        fixture="tlv70033",
        claims="TLV70033 with 1 uF on IN (C1) and 1 uF on OUT (C2).",
        annotate=_annotate_tlv70033,
        defects=(Defect(
            slug="no_c1", defect_class="missing_decoupling",
            description="C1 (1 uF input cap) removed: IN has no decoupling.",
            apply=lambda s: delete_part(s, "C1"),
            expected_subjects=("C1", "U1", "VIN"),
        ),),
    ),
)


@dataclass
class CalibrationCase:
    """One review target: a spec plus what a correct review says about it."""

    case_id: str
    base: str
    kind: str                         # "defect" | "control"
    defect_class: str | None
    description: str
    expected_subjects: tuple[str, ...]
    expected_categories: tuple[str, ...]
    spec: Spec

    def manifest_row(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "base": self.base,
            "kind": self.kind,
            "defect_class": self.defect_class,
            "description": self.description,
            "expected_subjects": list(self.expected_subjects),
            "expected_categories": list(self.expected_categories),
            # The deterministic pre-check alone catches it (no model needed).
            "structural_hit": bool(structural_consumers_check(self.spec)),
            "spec_sha256": spec_sha256(self.spec),
        }


def spec_sha256(spec: Spec) -> str:
    blob = json.dumps(spec, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(blob).hexdigest()


def load_base_spec(fixture: str, fixtures_root: Path | str = DEFAULT_FIXTURES_ROOT) -> Spec:
    path = Path(fixtures_root) / fixture / "spec.json"
    return json.loads(path.read_text())


def _clean(spec: Spec) -> Spec:
    """Drop the authoring notes the reviewer never sees (``_comment`` explains
    the fixture's layout intent; a schematic carries no such field)."""
    return {k: v for k, v in spec.items() if k != "_comment"}


def build_cases(fixtures_root: Path | str = DEFAULT_FIXTURES_ROOT) -> list[CalibrationCase]:
    """Every control and defect case, in a fixed order."""
    cases: list[CalibrationCase] = []
    for base in BASES:
        annotated = _clean(load_base_spec(base.fixture, fixtures_root))
        base.annotate(annotated)
        cases.append(CalibrationCase(
            case_id=f"{base.fixture}__control",
            base=base.fixture, kind="control", defect_class=None,
            description=f"Clean control. Claims: {base.claims}",
            expected_subjects=(), expected_categories=(),
            spec=copy.deepcopy(annotated),
        ))
        for d in base.defects:
            spec = copy.deepcopy(annotated)
            d.apply(spec)
            cases.append(CalibrationCase(
                case_id=f"{base.fixture}__{d.slug}",
                base=base.fixture, kind="defect", defect_class=d.defect_class,
                description=d.description,
                expected_subjects=d.expected_subjects,
                expected_categories=d.expected_categories,
                spec=spec,
            ))
    return cases


def build_manifest(
    cases: list[CalibrationCase],
    fixtures_root: Path | str = DEFAULT_FIXTURES_ROOT,
) -> dict[str, Any]:
    # Canonical-JSON hashes, not file bytes, so a CRLF checkout agrees.
    base_hashes = {b.fixture: spec_sha256(load_base_spec(b.fixture, fixtures_root))
                   for b in BASES}
    return {
        "issue": 3179,
        "calibration_version": CALIBRATION_VERSION,
        "defect_classes": list(DEFECT_CLASSES),
        "detecting_categories": list(DETECTING_CATEGORIES),
        "actionable_severities": list(ACTIONABLE_SEVERITIES),
        "base_fixture_sha256": base_hashes,
        "cases": [c.manifest_row() for c in cases],
    }


def write_calibration_set(
    out_dir: Path | str,
    fixtures_root: Path | str = DEFAULT_FIXTURES_ROOT,
) -> tuple[list[CalibrationCase], dict[str, Any]]:
    """Write ``<out>/manifest.json`` and ``<out>/cases/<id>/spec.json``."""
    out = Path(out_dir)
    cases = build_cases(fixtures_root)
    manifest = build_manifest(cases, fixtures_root)
    for c in cases:
        d = out / "cases" / c.case_id
        d.mkdir(parents=True, exist_ok=True)
        (d / "spec.json").write_text(json.dumps(c.spec, indent=2, sort_keys=True) + "\n")
    (out / "manifest.json").write_text(dump_manifest(manifest))
    return cases, manifest


def dump_manifest(manifest: dict[str, Any]) -> str:
    return json.dumps(manifest, indent=2, sort_keys=True) + "\n"


# --- cost ------------------------------------------------------------------

# USD per million tokens: (input, cache write 5-min, cache read, output).
# First-party list prices (2026-11), same as evals/paid/claude_models.py.
PRICING: dict[str, tuple[float, float, float, float]] = {
    "claude-opus-5-5": (4.00, 5.00, 0.20, 20.00),
    "claude-sonnet-5-5": (2.00, 2.50, 0.10, 10.00),
    "claude-haiku-5-5": (0.10, 0.125, 0.01, 0.50),
    "claude-fable-5-2": (8.00, 10.00, 0.20, 40.00),
}
BATCH_DISCOUNT = 0.5

# Token-estimate assumptions (dry run has no tokenizer and no rendered PNG).
CHARS_PER_TOKEN = 3.0          # conservative for JSON-heavy prompts
IMAGE_TOKENS = 4800            # a full-resolution sheet at the high-res cap
SCHEMA_OVERHEAD_TOKENS = 1500  # the output schema the API adds to the prompt
TYPICAL_OUTPUT_TOKENS = 4000   # adaptive thinking at effort=high + a short list


class UnknownModelError(ValueError):
    def __init__(self, model: str):
        super().__init__(f"no price for {model!r}; known: {sorted(PRICING)}")


def estimate_case_tokens(case: CalibrationCase) -> dict[str, int]:
    """Input-token estimate for one case's rubric request, from the spec alone.

    The real request is built from the spec extracted back out of the emitted
    schematic, which carries the same parts / nets / purposes plus positions,
    so this is close; ``CHARS_PER_TOKEN`` errs high.
    """
    user = build_user_prompt(
        spec_summary=summarize_spec_for_rubric(case.spec),
        structural_findings=structural_consumers_check(case.spec),
        low_confidence_refs=[],
        strictness="medium",
        project_name=case.case_id,
    )
    return {
        "system": int(len(SYSTEM_PROMPT) / CHARS_PER_TOKEN) + 1,
        "user": int(len(user) / CHARS_PER_TOKEN) + 1,
        "image": IMAGE_TOKENS,
        "schema": SCHEMA_OVERHEAD_TOKENS,
    }


def estimate_cost(
    cases: list[CalibrationCase],
    *,
    model: str,
    max_tokens: int,
    batch: bool = True,
    trials: int = 1,
) -> dict[str, Any]:
    """Typical and worst-case USD for one pass over ``cases``.

    Worst case bills every request's full ``max_tokens`` of output and no
    cache hits; it is the number ``--max-usd`` is checked against.
    """
    if model not in PRICING:
        raise UnknownModelError(model)
    p_in, _p_write, _p_read, p_out = PRICING[model]
    mult = BATCH_DISCOUNT if batch else 1.0
    n = len(cases) * trials
    input_tokens = sum(sum(estimate_case_tokens(c).values()) for c in cases) * trials
    typical_out = TYPICAL_OUTPUT_TOKENS * n
    worst_out = max_tokens * n
    usd_in = input_tokens * p_in / 1e6 * mult
    return {
        "model": model,
        "batch": batch,
        "requests": n,
        "input_tokens": input_tokens,
        "typical_output_tokens": typical_out,
        "worst_output_tokens": worst_out,
        "typical_usd": round(usd_in + typical_out * p_out / 1e6 * mult, 4),
        "worst_usd": round(usd_in + worst_out * p_out / 1e6 * mult, 4),
    }


def usage_cost(usage: tuple[int, int, int, int], model: str, *, batch: bool) -> float:
    """USD for one reply's ``(input, output, cache_read, cache_creation)``."""
    p_in, p_write, p_read, p_out = PRICING[model]
    inp, out, c_read, c_write = usage
    usd = (inp * p_in + out * p_out + c_read * p_read + c_write * p_write) / 1e6
    return usd * (BATCH_DISCOUNT if batch else 1.0)


# --- scoring ---------------------------------------------------------------


def _mentions(text: str, subject: str) -> bool:
    pattern = r"(?<![A-Za-z0-9_+])" + re.escape(subject.lower()) + r"(?![A-Za-z0-9_])"
    return re.search(pattern, text.lower()) is not None


def finding_names(finding: dict[str, Any], subjects: tuple[str, ...] | list[str]) -> bool:
    """Does ``finding`` (a Mismatch dict) name any of ``subjects``?"""
    if str(finding.get("subject", "")).strip().lower() in {s.lower() for s in subjects}:
        return True
    text = " ".join(str(finding.get(k) or "") for k in ("subject", "claim", "observed"))
    return any(_mentions(text, s) for s in subjects)


def score_case(row: dict[str, Any], review: dict[str, Any] | None) -> dict[str, Any]:
    """Score one case against its review (a ``ReviewResult.to_dict()``).

    ``review`` is None or ``ok: false`` when the case never produced a review
    (build / render / API failure); such a case is reported, not scored.
    """
    out: dict[str, Any] = {"case_id": row["case_id"], "kind": row["kind"],
                           "defect_class": row["defect_class"]}
    if not review or not review.get("ok"):
        out["status"] = "error"
        out["error"] = (review or {}).get("error") or "no review"
        return out
    findings = review.get("mismatches") or []
    out["status"] = "scored"
    out["findings"] = len(findings)
    if row["kind"] == "control":
        actionable = [f for f in findings if f.get("severity") in ACTIONABLE_SEVERITIES]
        out["false_positive"] = bool(actionable)
        out["any_finding"] = bool(findings)
        out["fp_categories"] = sorted({f.get("category") for f in actionable})
        return out
    subjects = row["expected_subjects"]
    cats = set(row["expected_categories"])
    out["detected"] = any(
        f.get("category") in cats and finding_names(f, subjects) for f in findings
    )
    out["detected_any_category"] = any(finding_names(f, subjects) for f in findings)
    out["unrelated_findings"] = sum(1 for f in findings if not finding_names(f, subjects))
    return out


def _rate(num: int, den: int) -> float | None:
    return round(num / den, 4) if den else None


def score_run(
    manifest: dict[str, Any],
    reviews: dict[str, dict[str, Any] | None],
) -> dict[str, Any]:
    """Recall per defect class, false-positive rate on controls."""
    rows = [score_case(r, reviews.get(r["case_id"])) for r in manifest["cases"]]
    scored = [r for r in rows if r["status"] == "scored"]
    defects = [r for r in scored if r["kind"] == "defect"]
    controls = [r for r in scored if r["kind"] == "control"]
    per_class = {}
    for cls in manifest["defect_classes"]:
        in_cls = [r for r in defects if r["defect_class"] == cls]
        hits = sum(r["detected"] for r in in_cls)
        per_class[cls] = {"cases": len(in_cls), "detected": hits,
                          "recall": _rate(hits, len(in_cls))}
    fps = sum(r["false_positive"] for r in controls)
    return {
        "calibration_version": manifest["calibration_version"],
        "cases": len(rows),
        "errors": [r["case_id"] for r in rows if r["status"] == "error"],
        "recall": _rate(sum(r["detected"] for r in defects), len(defects)),
        "recall_any_category": _rate(
            sum(r["detected_any_category"] for r in defects), len(defects)),
        "per_class": per_class,
        "controls": len(controls),
        "false_positives": fps,
        "false_positive_rate": _rate(fps, len(controls)),
        "controls_with_any_finding": sum(r["any_finding"] for r in controls),
        "rows": rows,
    }


def render_score_markdown(score: dict[str, Any], cost: dict[str, Any] | None = None) -> str:
    lines = [
        f"## Self-review calibration ({score['calibration_version']})",
        "",
        (f"- Recall on planted defects: **{_pct(score['recall'])}** "
         f"(any category: {_pct(score['recall_any_category'])})"),
        (f"- False-positive rate on clean controls: "
         f"**{_pct(score['false_positive_rate'])}** "
         f"({score['false_positives']}/{score['controls']}; "
         f"{score['controls_with_any_finding']} with any finding)"),
    ]
    if score["errors"]:
        lines.append(f"- Not scored (build/render/API failure): {', '.join(score['errors'])}")
    if cost:
        lines.append(f"- Billed: ${cost.get('billed_usd', 0):.4f}")
    lines += ["", "| defect class | cases | detected | recall |", "|---|---:|---:|---:|"]
    lines += [
        f"| {cls} | {v['cases']} | {v['detected']} | {_pct(v['recall'])} |"
        for cls, v in score["per_class"].items()
    ]
    return "\n".join(lines) + "\n"


def _pct(x: float | None) -> str:
    return "n/a" if x is None else f"{100 * x:.0f}%"


__all__ = [
    "ACTIONABLE_SEVERITIES",
    "BASES",
    "CALIBRATION_VERSION",
    "DEFAULT_FIXTURES_ROOT",
    "DEFECT_CLASSES",
    "DETECTING_CATEGORIES",
    "PRICING",
    "CalibrationCase",
    "UnknownModelError",
    "build_cases",
    "build_manifest",
    "dump_manifest",
    "estimate_case_tokens",
    "estimate_cost",
    "finding_names",
    "render_score_markdown",
    "score_case",
    "score_run",
    "spec_sha256",
    "usage_cost",
    "write_calibration_set",
]
