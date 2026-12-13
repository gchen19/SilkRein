"""SR-1220 — the emitted IFA board declared a laminate nobody simulated.

``emit_ifa_board`` wrote the literal ``(loss_tangent 0.02)`` into every board
it produced, whatever ``simulate_ifa``/``tune_ifa`` had actually been given.
``epsilon_r`` was threaded from the tune; the Df beside it was a constant.

That was cosmetic only for as long as nothing read the field. It stops being
cosmetic the moment a consumer grades a board on its declared laminate
(SR-1182): a tune run on Rogers at tan δ 0.0037 emitted a board claiming FR4 at
0.02, and the verdict recorded against that board would be measured on a
laminate the designer never asked for. A constant also cannot disagree with
the tune, so no staleness check built on it could ever fire.

The lossless case is a real decision, not a fallback. ``simulate_ifa``'s
default is lossless, so the normal path had a *lossless* tune emitting a
*lossy* claim. The board now declares **nothing** rather than ``0``: a
fabricated laminate is lossy, so a tan δ of 0 would be a false statement about
the physical board, where an absent Df is the same honest silence
``_emit_stackup_layer`` already emits for a stackup whose Df never resolved.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp import sexpr
from kicad_mcp.openems.ifa import emit_ifa_board

from .test_openems_ifa import _dims, _layout


def _result(loss_model: dict | None, *, eps_r: float = 4.4) -> dict:
    d = _dims()
    out = {"dims": d, "layout": _layout(d), "setup": {"eps_r": eps_r, "h_mm": 0.8}}
    if loss_model is not None:
        out["loss_model"] = loss_model
    return out


def _dielectric(path) -> dict:
    """The core layer as the FILE declares it, read back with the repo's own
    s-expression reader — the round trip has to close through the board, not
    through the emitter's return value.

    (SR-1182's branch adds ``loss_tangent`` to ``StackLayer``/``parse_stackup``;
    this reads the stackup directly so the two changes do not collide.)
    """
    setup = sexpr.first(sexpr.load(path), "setup")
    stackup = sexpr.first(setup, "stackup")
    cores = [ly for ly in stackup
             if sexpr.tag_of(ly) == "layer"
             and str(sexpr.value_of(ly, "type", "")).strip('"') == "core"]
    assert len(cores) == 1, f"expected one core layer, got {len(cores)}"
    core = cores[0]
    return {k: (float(v) if v is not None else None)
            for k, v in (("eps_r", sexpr.value_of(core, "epsilon_r")),
                         ("loss_tangent", sexpr.value_of(core, "loss_tangent")),
                         ("thickness_mm", sexpr.value_of(core, "thickness")))}


# --- a lossy tune's tan delta reaches the board -----------------------------

@pytest.mark.parametrize("tan_d", [0.02, 0.0037, 0.0009, 0.021])
def test_the_board_declares_the_tan_delta_the_tune_simulated(tmp_path, tan_d):
    """The whole issue. 0.02 is in the list on purpose: it is the value the
    old constant happened to be right about, so a fix that only special-cases
    the others would still pass every other test here."""
    out = emit_ifa_board(
        _result({"lossless": False, "loss_tangent": tan_d}),
        tmp_path / "ifa.kicad_pcb")
    assert out["laminate"]["loss_tangent"] == tan_d
    assert out["laminate"]["lossless"] is False
    assert _dielectric(out["path"])["loss_tangent"] == pytest.approx(tan_d)


def test_a_low_loss_tune_no_longer_emits_the_fr4_constant(tmp_path):
    """The regression the issue was filed on, stated as a failure: before the
    fix this board said 0.02 — a 5.4x overstatement of the loss on a laminate
    the tune never saw."""
    out = emit_ifa_board(
        _result({"lossless": False, "loss_tangent": 0.0037}, eps_r=3.48),
        tmp_path / "rogers.kicad_pcb")
    text = Path(out["path"]).read_text()
    assert "(loss_tangent 0.02)" not in text, (
        "the emitter is still writing the hardcoded FR4 Df")
    assert "(loss_tangent 0.0037)" in text


# --- the lossless decision --------------------------------------------------

@pytest.mark.parametrize("loss_model", [
    None,                                          # a result predating SR-593
    {"lossless": True, "loss_tangent": None},      # simulate_ifa's default
    {"lossless": True, "loss_tangent": 0.0},       # explicit zero
])
def test_a_lossless_tune_declares_no_loss_tangent_at_all(tmp_path, loss_model):
    """Not ``(loss_tangent 0)``. A consumer must be able to tell "this board
    declares no Df" from "this board claims a lossless laminate", because only
    the first is true of a real fabricated part."""
    out = emit_ifa_board(_result(loss_model), tmp_path / "lossless.kicad_pcb")
    text = Path(out["path"]).read_text()
    assert "loss_tangent" not in text, (
        "a lossless tune must declare nothing, not a value")
    assert out["laminate"]["lossless"] is True
    assert out["laminate"]["loss_tangent"] is None
    assert _dielectric(out["path"])["loss_tangent"] is None


def test_the_lossless_board_still_declares_its_permittivity(tmp_path):
    """The control for the test above: omitting the Df must not take the Dk
    with it, or `parse_stackup` stops classifying the layer as a
    dielectric and every impedance consumer loses the core."""
    out = emit_ifa_board(_result(None, eps_r=4.4), tmp_path / "l.kicad_pcb")
    diel = _dielectric(out["path"])
    assert diel["eps_r"] == pytest.approx(4.4)
    assert diel["thickness_mm"] == pytest.approx(0.8)


# --- the round trip ---------------------------------------------------------

def test_tune_to_emit_to_read_back_agree_on_the_laminate(tmp_path):
    """SR-1220 work item 3: the declaration has to survive the file. This is the
    loop a gate that grades on ``loss_tangent="stackup"`` will close, so it is
    asserted end to end rather than on the emitter's return value alone."""
    for tan_d in (None, 0.0037, 0.02):
        lm = {"lossless": tan_d is None, "loss_tangent": tan_d}
        out = emit_ifa_board(_result(lm), tmp_path / f"rt_{tan_d}.kicad_pcb")
        read_back = _dielectric(out["path"])["loss_tangent"]
        assert read_back == out["laminate"]["loss_tangent"] == tan_d, (
            f"tune said {tan_d}, board return said "
            f"{out['laminate']['loss_tangent']}, file said {read_back}")


def test_the_laminate_does_not_disturb_determinism(tmp_path):
    """Two emits of the same result are byte-identical, lossy or not — the
    UUIDv5 seeding contract the emitter already carried."""
    for lm in (None, {"lossless": False, "loss_tangent": 0.0037}):
        a = emit_ifa_board(_result(lm), tmp_path / "a.kicad_pcb")["path"]
        b = emit_ifa_board(_result(lm), tmp_path / "b.kicad_pcb")["path"]
        assert Path(a).read_text() == Path(b).read_text()
