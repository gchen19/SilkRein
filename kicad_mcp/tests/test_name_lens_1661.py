"""SR-1661 — the NAME lens: a net's only name is not tradable for a phantom.

Measured on SR-1548's ink-ruler arm: the selector drops ``port_labels`` from 5 of 7
moved picks (i2c_bidir_ports loses SCL, same_net_doubled_wire A, max38641 SW,
mcu_decoupling_congestion IO3, tps7h4012 five names). The veto is not the label's
ink — it is a ``wire_over_power_glyph`` LETHAL plus a same-net ``label_over_label``
HARD plus an overlay short, all in the CANDIDATE frame, on a stub the final emit's
``relocate_crossing_stubs`` removes. Those tiers are never declinable, so the
selector answers by dropping the name.

The lens re-judges exactly those three dimensions on the FINAL emits when the
declined candidate recovers a net's only name. What is pinned here:

* it is SHUT under today's pinned ruler, so no pick can move before the ink half
  lands (that is what keeps this change byte-identical on ``main``);
* it opens only for a candidate that recovers a name;
* it refuses when the ARTIFACT is worse on lethal/HARD/soft or on overlay;
* ``_override_holds``'s lethal/hard switches have exactly one caller — the lens.
"""
from __future__ import annotations

import ast
from dataclasses import dataclass, field, replace

import pytest

from kicad_mcp.authoring.sch_gd import name_lens, registry, scoring
from kicad_mcp.authoring.sch_gd.registry import GuardPolicy, Lever
from kicad_mcp.authoring.sch_gd.selection import _override_holds
from tests.util.product_tree import product_files
from tests.util.rebind import rebind_everywhere


def _build(lex, *, xnet=0, overlay=0, crossing=0, res="res", combo=None):
    """A selector build tuple: (combo, RunResult, honest_area, lex, xnet, overlay,
    crossing). The candidate and the chosen must carry DIFFERENT combos — the
    final-frame stubs key on them, and giving both the same dict silently compares
    an arm with itself."""
    return ({"port_labels": True} if combo is None else combo,
            res, 0.0, tuple(lex), xnet, overlay, crossing)


@dataclass
class _Ctx:
    """The per-selection constants a lever predicate reads (registry._Ctx shape)."""
    spec: dict = field(default_factory=lambda: {"parts": []})
    circuit: object = None
    ref_map: dict = field(default_factory=dict)


@pytest.fixture
def ruler_on():
    before = scoring.SELECTOR_INK_RULER
    scoring.SELECTOR_INK_RULER = True
    yield
    scoring.SELECTOR_INK_RULER = before


@pytest.fixture
def lens_lever(monkeypatch):
    """The port_labels-shaped lever: recovers a name, declares the lens."""
    monkeypatch.setattr(name_lens, "recovers_a_name", lambda ctx, cand, chosen: True)
    return Lever("port_labels", 7, lambda ctx, chosen: True,
                 lambda ctx, chosen: [{"port_labels": True}],
                 registry.Improvement("dropped_ports → 0", lambda ctx, cand, chosen: True),
                 GuardPolicy(soft=True, soft_final_frame=True, lethal_final_frame=True))


def _final(monkeypatch, cand_lex, chosen_lex, cand_overlay=0, chosen_overlay=0):
    rebind_everywhere(monkeypatch, registry, "_diag_lex_final",
        lambda spec, combo: cand_lex if combo.get("port_labels") else chosen_lex)
    rebind_everywhere(monkeypatch, registry, "_final_frame_overlay",
        lambda spec, combo: (cand_overlay if combo.get("port_labels")
                                             else chosen_overlay))


def test_the_lens_is_shut_under_todays_pinned_ruler(monkeypatch, lens_lever):
    """No pick may move before the ink half lands — this is what makes SR-1661
    byte-identical on main."""
    monkeypatch.setattr(scoring, "SELECTOR_INK_RULER", False)
    _final(monkeypatch, (0, 0, 0, 0), (0, 0, 0, 0))
    cand = _build((1, 1, 0, 5), overlay=1)          # the phantom
    chosen = _build((0, 0, 0, 5), combo={})
    assert lens_lever.accept(_Ctx(), cand, chosen) is False


def test_the_lens_opens_when_the_artifact_holds(monkeypatch, lens_lever, ruler_on):
    _final(monkeypatch, (0, 3, 1, 5), (0, 3, 1, 5))          # i2c_bidir_ports' real numbers
    rebind_everywhere(monkeypatch, registry, "_netlist_preserved", lambda *a, **k: True)
    cand = _build((1, 1, 0, 5), overlay=1)
    chosen = _build((0, 0, 0, 5), combo={})
    assert lens_lever.accept(_Ctx(), cand, chosen) is True


def test_the_lens_refuses_when_the_artifact_is_worse(monkeypatch, lens_lever, ruler_on):
    """Re-framed, not relaxed: a candidate whose SHIPPED emit carries the defect
    is still declined."""
    _final(monkeypatch, (1, 3, 1, 5), (0, 3, 1, 5))
    cand = _build((1, 1, 0, 5), overlay=1)
    chosen = _build((0, 0, 0, 5), combo={})
    assert lens_lever.accept(_Ctx(), cand, chosen) is False


def test_the_lens_refuses_on_a_worse_final_overlay(monkeypatch, lens_lever, ruler_on):
    _final(monkeypatch, (0, 3, 1, 5), (0, 3, 1, 5), cand_overlay=2, chosen_overlay=1)
    cand = _build((1, 1, 0, 5), overlay=1)
    chosen = _build((0, 0, 0, 5), combo={})
    assert lens_lever.accept(_Ctx(), cand, chosen) is False


def test_the_lens_refuses_an_unmeasurable_final_frame(monkeypatch, lens_lever, ruler_on):
    _final(monkeypatch, None, (0, 3, 1, 5))
    cand = _build((1, 1, 0, 5), overlay=1)
    chosen = _build((0, 0, 0, 5), combo={})
    assert lens_lever.accept(_Ctx(), cand, chosen) is False


def test_the_lens_stays_shut_for_a_candidate_that_recovers_no_name(
        monkeypatch, lens_lever, ruler_on):
    monkeypatch.setattr(name_lens, "recovers_a_name", lambda ctx, cand, chosen: False)
    _final(monkeypatch, (0, 0, 0, 0), (0, 3, 1, 5))       # even a BETTER artifact
    cand = _build((1, 1, 0, 5), overlay=1)
    chosen = _build((0, 0, 0, 5), combo={})
    assert lens_lever.accept(_Ctx(), cand, chosen) is False


def test_a_lever_without_the_flag_never_reaches_the_lens(monkeypatch, ruler_on):
    monkeypatch.setattr(name_lens, "recovers_a_name", lambda ctx, cand, chosen: True)
    plain = Lever("other", 3, lambda ctx, chosen: True,
                  lambda ctx, chosen: [{}],
                  registry.Improvement("x", lambda ctx, cand, chosen: True),
                  GuardPolicy())
    _final(monkeypatch, (0, 0, 0, 0), (0, 3, 1, 5))
    assert plain.accept(_Ctx(), _build((1, 1, 0, 5), overlay=1),
                        _build((0, 0, 0, 5), combo={})) is False


def test_other_dimensions_still_decline_the_candidate(monkeypatch, lens_lever, ruler_on):
    """The lens re-frames three dimensions; a regression on any OTHER guarded
    dimension (here the geometry.wires crossing) still declines."""
    _final(monkeypatch, (0, 0, 0, 0), (0, 3, 1, 5))
    cand = _build((1, 1, 0, 5), overlay=1, xnet=3)
    chosen = _build((0, 0, 0, 5), xnet=0, combo={})
    assert lens_lever.accept(_Ctx(), cand, chosen) is False


def test_override_holds_lethal_and_hard_default_to_guarded():
    cand, chosen = _build((1, 0, 0, 0)), _build((0, 0, 0, 0), combo={})
    assert _override_holds(cand, chosen, None) is False
    assert _override_holds(cand, chosen, None, lethal=False, wofp=False, wops=False,
                           wtb=False, wob=False) is True
    hard_cand = _build((0, 1, 0, 0))
    assert _override_holds(hard_cand, chosen, None) is False
    assert _override_holds(hard_cand, chosen, None, hard=False, wofp=False, wops=False,
                           wtb=False, wob=False) is True


def test_the_lethal_switch_has_exactly_one_caller():
    """``lethal=``/``hard=`` exist for reviewed callers alone. Another caller
    means the never-declinable tiers became declinable somewhere unreviewed.

    The reviewed callers: the SR-1661 name lens, and the SR-3255 rescue guard,
    which re-judges those two tiers on the SHIPPED sheet (both lenses, tier by
    tier) and so never lets either tier rise."""
    callers = []
    for path in product_files("authoring/sch_gd").values():   # moved code too (SR-3087)
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            if name not in ("_override_holds", "holds"):
                continue
            # The pass-through inside GuardPolicy.holds forwards its own
            # parameters (Name nodes); only a call that PINS them to a literal
            # False is a caller opting a dimension out.
            if any(kw.arg in ("lethal", "hard") and isinstance(kw.value, ast.Constant)
                   and kw.value.value is False for kw in node.keywords):
                callers.append(f"{path.name}:{node.lineno}")
    files = sorted(c.split(":")[0] for c in callers)
    assert files == ["name_lens.py", "registry_rescue.py"], (
        f"expected only the SR-1661 lens and the SR-3255 rescue guard to pass "
        f"lethal=/hard=, got {callers}")


def test_port_labels_declares_the_lens_and_nothing_else_does():
    declared = [lv.name for lv in registry.LEVERS if lv.guard.lethal_final_frame]
    assert declared == ["port_labels"], (
        "the lens is opt-in per lever and measured on port_labels only (SR-1661)")


def test_guard_policy_is_still_frozen_data():
    pol = GuardPolicy(lethal_final_frame=True)
    assert replace(pol, lethal_final_frame=False).lethal_final_frame is False
