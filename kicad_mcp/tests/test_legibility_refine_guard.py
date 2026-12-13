"""SR-217 wholesale final-frame guard for legibility_refine — decision contract.

These tests pin the guard's DISPATCH and its DECISION COMPARATOR — the subtle,
deliberately-not-lex-first rule (`design/sch_gd_217_final_frame_guard_2026-07-11.md`
"Comparison semantics"): keep the refine pass iff the SHIP-frame artifact held
(lethal, HARD) AND strictly lowered the honest aw_cost. On sonde_u the ON
artifact is lex-BETTER yet +25.9 aw_cost worse — plain lex-first would ship the
exact regression SR-217 exists to stop, so a future "simplification" to lex-first
must fail here.

The arms are STUBBED (`_run_once` / `_ship_frame_lex_cost` monkeypatched at the
glue module level, exactly where the gate resolves them), so the whole file runs
in milliseconds with no pipeline. The end-to-end behavior (sonde_u reverts,
mcu/tps61235 wins survive, bq25622 no-op is free and byte-identical) is the
committed corpus A/B in `scratchpad/guard_ab_217.py` + the design note's table.

Still DEFAULT-OFF: the 2026-08-05 default-ON enrollment was DECLINED — at the
recorded-combo frame the flip measured clean (spec-aware lens byte-neutral on
the 33-fixture floor set; sonde_u still reverts), but it also wraps every
SELECTION-sweep candidate and that unmeasured frame changes registry picks +
recorded-combo emits corpus-wide (see the flag's comment on ``_run_once`` and
issue SR-217). Two hardening contracts from that attempt stay pinned below: the
gate's re-entries must pass ``legibility_refine_guard=False`` explicitly (the
dispatch strips the flag, so under a future default-ON an implicit re-entry
recurses forever), and both arms must be scored with the SPEC-AWARE canonical
ship lens (the spec-blind pool lens hallucinated a lethal on max38641 and made
the guard ship a real body_overlap).
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.sch_gd import glue
from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics


class _Arm:
    """Sentinel RunResult stand-in — the gate only passes it around."""

    def __init__(self, name):
        self.name = name


def _install_arms(monkeypatch, *, refined, scores):
    """Stub the two collaborators the gate resolves as glue module globals.

    ``scores`` maps arm-sentinel -> (lex, cost) returned by the stubbed
    ``_ship_frame_lex_cost``. ``refined`` controls whether the ON arm emits the
    ``legibility_refine``/``refined`` diag record (the no-op short-circuit key,
    emitted by the real call site only when ``n_accepted > 0``).
    """
    on_arm, off_arm = _Arm("on"), _Arm("off")
    calls = {"run": [], "score": []}

    def fake_run_once(spec, **kw):
        diag = kw.get("diag")
        calls.setdefault("run_kw", []).append(kw)
        if kw.get("legibility_refine", True):
            if refined and diag is not None:
                diag.record(component="legibility_refine", subject="(sheet)",
                            decision="refined", rule="legibility_cost_descent",
                            rationale="stub")
            calls["run"].append("on")
            return on_arm
        calls["run"].append("off")
        return off_arm

    def fake_score(res, spec=None):
        calls["score"].append(res.name)
        calls.setdefault("score_spec", []).append(spec)
        return scores[res.name]

    monkeypatch.setattr(glue, "_run_once", fake_run_once)
    monkeypatch.setattr(glue, "_ship_frame_lex_cost", fake_score)
    return on_arm, off_arm, calls


def _gate(passthru=None, diag=None):
    return glue._gate_legibility_refine_final_frame(
        {"parts": []}, dict(passthru or {"legibility_refine": True}), diag=diag)


def test_dispatch_strips_guard_flag_and_recurses_once(monkeypatch):
    """_run_once(legibility_refine_guard=True) dispatches FIRST to the gate,
    with the guard flag / spec / diag stripped from the passthru."""
    seen = {}

    def fake_gate(spec, passthru, *, diag=None):
        seen["spec"] = spec
        seen["passthru"] = passthru
        return "gated"

    monkeypatch.setattr(glue, "_gate_legibility_refine_final_frame", fake_gate)
    sentinel_spec = {"never": "parsed"}
    out = glue._run_once(sentinel_spec, legibility_refine_guard=True)
    assert out == "gated"
    assert seen["spec"] is sentinel_spec
    assert "legibility_refine_guard" not in seen["passthru"]
    assert "spec" not in seen["passthru"]
    assert "diag" not in seen["passthru"]
    assert seen["passthru"]["legibility_refine"] is True


def test_default_is_off(monkeypatch):
    """SR-217 enrollment DECLINED (2026-08-05): the guard stays DEFAULT-OFF — a
    default flip wraps every selection-sweep candidate emit and is a
    corpus-wide selection-frame change that needs its own measurement lane
    (see module docstring), never an accident. Pinned on the signature so the
    flip can only happen as a deliberate, reviewed edit of this test."""
    import inspect
    default = inspect.signature(glue._run_once).parameters[
        "legibility_refine_guard"].default
    assert default is False


def test_gate_reentries_pass_guard_false_no_recursion(monkeypatch):
    """The gate's arm re-entries must pass ``legibility_refine_guard=False``
    EXPLICITLY: the dispatch strips the flag from the passthru, so with the
    default now True an implicit re-entry would re-default to guard-ON and
    recurse into the gate forever. Pinned on both arms."""
    _on, _off, calls = _install_arms(
        monkeypatch, refined=True,
        scores={"on": ((0, 0, 1, 1), 5.0), "off": ((0, 0, 1, 1), 9.0)})
    _gate(diag=Diagnostics())
    kws = calls["run_kw"]
    assert len(kws) == 2  # ON arm + OFF arm
    assert all(kw.get("legibility_refine_guard") is False for kw in kws), (
        f"gate re-entry left the guard flag to its default: "
        f"{[kw.get('legibility_refine_guard') for kw in kws]}")


def test_gate_scores_with_spec_aware_lens(monkeypatch):
    """The gate must hand the SPEC to ``_ship_frame_lex_cost`` so both arms are
    scored with the canonical spec-aware ship scorer (SR-628), not the spec-blind
    pool lens. Measured reason (max38641@{port_labels}): the pool lens
    hallucinates a lethal on the refined arm, and a spec-less guard then reverts
    to an artifact carrying a REAL body_overlap — flipping the corpus
    lethal/HARD floor red."""
    _on, _off, calls = _install_arms(
        monkeypatch, refined=True,
        scores={"on": ((0, 0, 8, 10), 57.29), "off": ((0, 3, 12, 13), 87.97)})
    spec = {"parts": []}
    glue._gate_legibility_refine_final_frame(spec, {"legibility_refine": True})
    assert calls["score_spec"] == [spec, spec]


def test_noop_descent_short_circuits_without_scoring(monkeypatch):
    """No ``refined`` record -> both arms identical -> ON arm returned, no
    second pipeline, no ship-frame scoring (the guard is FREE on no-op boards)."""
    on_arm, _off, calls = _install_arms(monkeypatch, refined=False, scores={})
    diag = Diagnostics()
    assert _gate(diag=diag) is on_arm
    assert calls["run"] == ["on"]
    assert calls["score"] == []


def test_win_that_survives_pipeline_is_kept(monkeypatch):
    """mcu-shaped: lethal/HARD held, aw_cost strictly down -> keep ON."""
    on_arm, _off, calls = _install_arms(
        monkeypatch, refined=True,
        scores={"on": ((0, 0, 12, 17), 33.79), "off": ((0, 1, 12, 23), 80.53)})
    diag = Diagnostics()
    assert _gate(diag=diag) is on_arm
    assert calls["run"] == ["on", "off"]
    rec = [r for r in diag.records if r.component == "legibility_refine_guard"]
    assert len(rec) == 1 and rec[0].decision == "kept"


def test_lex_better_but_cost_worse_reverts_not_lex_first(monkeypatch):
    """THE sonde_u case (SR-217's reason to exist): ON is lex-BETTER
    ((4,7,...) < (5,8,...)) yet aw_cost is WORSE -> the whole pass reverts.
    A lex-first comparator would keep it; this test kills that regression."""
    _on, off_arm, _calls = _install_arms(
        monkeypatch, refined=True,
        scores={"on": ((4, 7, 78, 64), 1781.62), "off": ((5, 8, 78, 62), 1755.74)})
    diag = Diagnostics()
    assert _gate(diag=diag) is off_arm
    rec = [r for r in diag.records if r.component == "legibility_refine_guard"]
    assert len(rec) == 1 and rec[0].decision == "reverted"


def test_flat_cost_reverts(monkeypatch):
    """esp_prog-shaped: lex equal, cost flat/epsilon-worse -> revert (the
    strict-improvement clause of the pass's own accept contract)."""
    _on, off_arm, _calls = _install_arms(
        monkeypatch, refined=True,
        scores={"on": ((0, 1, 52, 48), 690.21), "off": ((0, 1, 52, 48), 689.58)})
    assert _gate() is off_arm


def test_lethal_or_hard_rise_reverts_even_with_cost_win(monkeypatch):
    """Cost down but a lethal appeared -> revert (lethal/HARD hold clause)."""
    _on, off_arm, _calls = _install_arms(
        monkeypatch, refined=True,
        scores={"on": ((1, 0, 5, 5), 10.0), "off": ((0, 0, 5, 5), 50.0)})
    assert _gate() is off_arm


@pytest.mark.parametrize(
    "on_score,off_score,expect",
    [
        ((None, float("inf")), ((0, 0, 1, 1), 5.0), "off"),   # ON unscorable -> revert
        (((0, 0, 1, 1), 5.0), (None, float("inf")), "on"),    # OFF unscorable -> keep
        ((None, float("inf")), (None, float("inf")), "on"),   # both -> today's behavior
    ])
def test_unscorable_arm_fallbacks(monkeypatch, on_score, off_score, expect):
    on_arm, off_arm, _calls = _install_arms(
        monkeypatch, refined=True,
        scores={"on": on_score, "off": off_score})
    assert _gate() is (on_arm if expect == "on" else off_arm)
