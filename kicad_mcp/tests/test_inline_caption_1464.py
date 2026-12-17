"""SR-1464 — the ship-frame annotation repair also fixes a part's SELF-STACK.

``serialize._annotation_overrides(destack=True)`` escapes a Value that the base
pick landed on its own Reference through (1) an aggressive four-side re-search
and (2) the stack-below slot; when both are blocked it keeps the self-stack —
Reference and Value emitted at the SAME anchor, so the reader can read neither.
18 of the corpus's 26 eyeball-lens ``annotation_over_annotation`` hits were
exactly that, and the SR-656 ship-frame repair could not see them: it targeted
only HARD ``label_over_annotation``.

Now ``_annotation_repair_targets`` also yields a ``"soft"`` target for every
same-part Reference×Value overlap, and ``_try_repair_field`` walks the INLINE
slots first ("C1 4.7uF" — the Value on the Reference's row, after it, or
before it when after is blocked), then the side fan, accepting only when SOFT
strictly drops with LETHAL/HARD not rising under the full ship-frame re-score.
Score-gated, so a slot that would displace a neighbour into a new overlap is
refused by the score itself (that is why this lives here and not in the
placer: a placer-side prototype fixed C11 on tps65263 and pushed L2 into a
fresh self-stack). Sheets with no self-stack take the unchanged path.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from kicad_mcp import schematic_inspect as SI
from kicad_mcp.authoring.sch_gd import serialize as SZ
from kicad_mcp.authoring.sch_gd.verification import golden as gh
from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once

# Two corpus self-stacks (SR-1464's list): the first takes the AFTER slot, the
# second only the BEFORE slot (its after-slot is under a VIN label).
_CASES = {"mcu_dec_bank": "C3", "lt3045": "C1"}
# SR-3437: the side comb gives lt3045's C1 a slot of its own, with room for both
# captions, so the recorded sheet has no self-stack left. The case is the
# sheet built from the combo recorded before it.
_PINNED_COMBO = {"lt3045": {"open_lanes": "0"}}


def _ship(fx: str, tmp_path: Path) -> tuple[dict, Path]:
    spec = gh.load_spec(fx)
    combo = _PINNED_COMBO.get(fx) or json.loads(
        (gh.GOLDEN_DIR / f"{fx}.combo.json").read_text())["combo"]
    res = cached_run_once(spec, combo)
    out = tmp_path / f"{fx}.kicad_sch"
    SZ.serialize_to_file(res.geometry, res.parts, res.catalog, out, **gh.SERIALIZE_KW,
                         driven_power_nets=getattr(res, "driven_power_nets", frozenset()))
    return spec, out


def _field_at(txt: str, ref: str, field: str) -> tuple[float, float]:
    """``(x, y)`` of ``ref``'s ``field`` property in the emitted sheet."""
    at = r'\s*\(at ([\d.\-]+) ([\d.\-]+)'
    head = r'\(property "Reference" "' + re.escape(ref) + '"'
    tail = at if field == "Reference" else r'.*?\(property "' + field + '" "[^"]*"' + at
    m = re.search(head + tail, txt, re.DOTALL)
    assert m, f"{ref}.{field} not found"
    return float(m.group(1)), float(m.group(2))


# Named work items (the corpus floor's KNOWN_LETHAL_CARRIERS idiom, SR-1534-SR-1536,
# 2026-09-08): this test's closing ``lex[:2] == (0, 0)`` line asserts the whole
# ship frame is lethal/HARD-clean, and the ink-priced ruler found lt3045 is not
# — real ink unrelated to the inline caption under test. The caption
# assertions still run; the clean line xfails with the defect named. Fixing
# the emitter turns it into a pass and the entry is deleted.
KNOWN_LETHAL_HARD_CARRIERS: dict[str, str] = {
    "lt3045": (
        "the PGFB net label's text runs 4.03 mm² up through the feedback "
        "resistor's body (label_inside_body at (155.9, 95.0), rot 270 text zone "
        "into the body); render: renders/schematic/2026-09-08/1534-scorer-rules/"
        "m_lt3045_hard0.png. Emitter lane: justify the vertical pin label away "
        "from the body."
    ),
}


@pytest.mark.parametrize("fx,ref", sorted(_CASES.items()))
def test_self_stack_becomes_an_inline_caption(fx, ref, tmp_path):
    if not (gh.CORPUS / fx / "spec.json").exists():
        pytest.skip("corpus not available")
    spec, out = _ship(fx, tmp_path)
    txt = out.read_text()
    r_at = _field_at(txt, ref, "Reference")
    v_at = _field_at(txt, ref, "Value")
    assert r_at != v_at, f"{fx} {ref}: Reference and Value still share one anchor {r_at}"
    assert abs(r_at[1] - v_at[1]) < 1e-6, (
        f"{fx} {ref}: inline means the SAME row, got {r_at} vs {v_at}")
    rep = SI.score_schematic_report(str(out), spec=spec, lens="eyeball")
    assert rep["ok"]
    own = [v for v in rep["violations"]["hard"] + rep["violations"]["soft"]
           if v["kind"] == "annotation_over_annotation"
           and any((i["name"] or "").endswith(f"] {ref}") for i in v["items_named"])]
    assert own == [], [v["description"] for v in own]
    if fx in KNOWN_LETHAL_HARD_CARRIERS:
        pytest.xfail(f"named work item: {KNOWN_LETHAL_HARD_CARRIERS[fx]}")
    assert rep["lex"][0] == 0 and rep["lex"][1] == 0, rep["lex"]


def test_the_soft_target_never_beats_a_hard_target_on_the_same_part():
    """A part with a HARD label_over_annotation target keeps the SR-656 walk;
    its self-stack is not also queued (one field at a time)."""
    from kicad_mcp.authoring.sch.boundary_score import Tier, Violation, ViolationKind

    from types import SimpleNamespace

    # The self-stacks sit at the kind's own tier — HARD since #129 (SOFT before).
    from kicad_mcp.authoring.sch.pair_classify import ANNOTATION_OVER_ANNOTATION_TIER as aoa

    Sc = SimpleNamespace(hard=[], soft=[])
    Sc.hard = [Violation(tier=Tier.HARD, kind=ViolationKind.LABEL_OVER_ANNOTATION,
                          items=("lbl/1", "sym/3/prop/value"), overlap_area_mm2=2.0,
                          location=(0.0, 0.0), description="")]
    getattr(Sc, aoa.name.lower()).extend([
        Violation(tier=aoa, kind=ViolationKind.ANNOTATION_OVER_ANNOTATION,
                  items=("sym/3/prop/reference", "sym/3/prop/value"),
                  overlap_area_mm2=4.17, location=(0.0, 0.0), description=""),
        Violation(tier=aoa, kind=ViolationKind.ANNOTATION_OVER_ANNOTATION,
                  items=("sym/4/prop/reference", "sym/4/prop/value"),
                  overlap_area_mm2=4.17, location=(0.0, 0.0), description=""),
        Violation(tier=aoa, kind=ViolationKind.ANNOTATION_OVER_ANNOTATION,
                  items=("sym/4/prop/value", "sym/5/prop/value"),
                  overlap_area_mm2=1.0, location=(0.0, 0.0), description="")])
    order = ["C1", "C2", "C3", "C4", "C5", "C6"]
    targets = SZ._annotation_repair_targets(Sc, 2, order)   # 2 subsystem boxes precede parts
    assert targets == [("C2", 1, "hard"), ("C3", 1, "soft")], targets
    # sym/3 -> C2 carries the HARD; sym/4 -> C3 is a self-stack; sym/4 x sym/5 is
    # a FOREIGN pair (not a self-stack) and is not a target.


def test_inline_candidates_bracket_the_reference_on_its_row():
    ref_box = (100.0, 49.0, 103.0, 51.0)
    cands = SZ._inline_caption_candidates(ref_box, 50.0)
    assert cands == [((103.0 + SZ._INLINE_CAPTION_GAP_MM, 50.0), "left"),
                     ((100.0 - SZ._INLINE_CAPTION_GAP_MM, 50.0), "right")]
