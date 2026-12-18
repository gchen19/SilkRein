"""SR-1286 — three more emitters hardcoded the FR4 laminate beside a chosen εr.

SR-1220 fixed ``emit_ifa_board``'s Df only. Three emitters were left writing the
literal ``(material "FR4") (loss_tangent 0.02)`` into a board whose
``epsilon_r`` **is** threaded from the caller — and ``emit_ifa_board`` itself
still wrote the constant *name*:

    emit_coupled_pair_pcb(..., eps_r=3.48)   # a Rogers 4350B coupon
    -> (material "FR4") (epsilon_r 3.48) (loss_tangent 0.02)

Three fields, of which the one the caller picked is the only true one. Rogers
4350B's datasheet Df is 0.0037, so the emitted board overstated dielectric loss
by **5.4×** while naming the wrong laminate outright.

``distributed_elements`` was worse than unparameterised: its ``_parse_stackup``
**accepted** ``loss_tangent`` and ``material`` in the request and silently
dropped both on the floor, which is the SR-766 defect class exactly — declared
intent that never reaches the consumer, with no error.

The rule these tests pin is the one the spec path already ships in
``board_features._emit_stackup_layer``, so it is an extension rather than a new
opinion: **declare only what the caller actually knows.** An unsupplied name or
Df is omitted, never defaulted to a constant. A lossless fixture and an
unnamed laminate are honest; "FR4, tan δ 0.02" on a Rogers coupon is not.
"""
from __future__ import annotations

import pathlib

import pytest

from kicad_mcp.analysis.impedance import dielectric_layer_sexpr, parse_stackup
from kicad_mcp.authoring.distributed_elements import (
    emit_microstrip_board,
    synthesize_distributed_element,
)
from kicad_mcp.openems.xtalk import (
    emit_coupled_pair_pcb,
    emit_coupled_stripline_pcb,
)
from tests.util.product_tree import product_files

ROGERS = {"material": "Rogers4350B", "eps_r": 3.48, "tan_d": 0.0037}


def _dielectrics(pcb: pathlib.Path | str) -> list[str]:
    return [ln.strip() for ln in pathlib.Path(pcb).read_text().splitlines()
            if '(layer "dielectric' in ln]


# --- the helper's omission rule ---------------------------------------------

def test_an_unsupplied_name_or_df_is_omitted_not_defaulted():
    """The whole fix in one assertion. Nothing is invented for a caller who
    only knows εr — which is every caller these emitters actually have."""
    line = dielectric_layer_sexpr("dielectric 1", thickness_mm=0.2,
                                  epsilon_r=4.4)
    assert "(epsilon_r 4.4)" in line
    assert "material" not in line
    assert "loss_tangent" not in line


def test_a_supplied_name_and_df_are_both_written():
    line = dielectric_layer_sexpr("dielectric 1", thickness_mm=0.508,
                                  epsilon_r=ROGERS["eps_r"],
                                  loss_tangent=ROGERS["tan_d"],
                                  material=ROGERS["material"])
    assert f'(material "{ROGERS["material"]}")' in line
    assert "(epsilon_r 3.48)" in line
    assert "(loss_tangent 0.0037)" in line


def test_a_zero_tangent_is_omitted_rather_than_declared():
    """A fabricated laminate is lossy, so ``tan δ = 0`` is a false claim about
    the board where silence is merely an undeclared one — the SR-1220 rule."""
    line = dielectric_layer_sexpr("dielectric 1", thickness_mm=0.2,
                                  epsilon_r=4.4, loss_tangent=0.0)
    assert "loss_tangent" not in line


def test_the_emitted_line_still_round_trips_through_parse_stackup(tmp_path):
    """The omission rule must not cost classification: ``parse_stackup``
    decides dielectric-vs-copper on ``epsilon_r``/type/name, never on the
    material name, so dropping the name keeps the stackup readable."""
    pcb = tmp_path / "s.kicad_pcb"
    pcb.write_text(
        "(kicad_pcb\n\t(version 20241229)\n\t(generator \"t\")\n"
        "\t(setup\n\t\t(stackup\n"
        '\t\t\t(layer "F.Cu" (type "copper") (thickness 0.035))\n'
        + dielectric_layer_sexpr("dielectric 1", thickness_mm=0.2,
                                 epsilon_r=4.4) + "\n"
        '\t\t\t(layer "B.Cu" (type "copper") (thickness 0.035))\n'
        "\t\t)\n\t)\n)\n")
    stack = parse_stackup(pcb)
    assert [x.kind for x in stack] == ["copper", "dielectric", "copper"]
    assert stack[1].eps_r == pytest.approx(4.4)


# --- the two xtalk fixture emitters -----------------------------------------

@pytest.mark.parametrize("emit,geom", [
    (emit_coupled_pair_pcb, {"h_mm": 0.2}),
    (emit_coupled_stripline_pcb, {"b_mm": 0.4}),
])
def test_a_rogers_coupon_no_longer_declares_fr4(tmp_path, emit, geom):
    """The reported defect, per emitter. Before: every one of these boards
    said ``FR4`` and ``0.02`` next to the caller's 3.48."""
    pcb = emit(tmp_path / "r.kicad_pcb", eps_r=ROGERS["eps_r"],
               loss_tangent=ROGERS["tan_d"], material=ROGERS["material"],
               **geom)
    lines = _dielectrics(pcb)
    assert lines, "no dielectric layer emitted"
    for ln in lines:
        assert '(material "FR4")' not in ln, ln
        assert "(loss_tangent 0.02)" not in ln, ln
        assert f'(material "{ROGERS["material"]}")' in ln, ln
        assert "(loss_tangent 0.0037)" in ln, ln


@pytest.mark.parametrize("emit,geom", [
    (emit_coupled_pair_pcb, {"h_mm": 0.2}),
    (emit_coupled_stripline_pcb, {"b_mm": 0.4}),
])
def test_the_default_fixture_declares_no_laminate_at_all(tmp_path, emit, geom):
    """Default callers pass only εr, so the board claims only εr. This is the
    assertion that would have caught the bug: the literal is gone even when
    nothing replaces it."""
    pcb = emit(tmp_path / "d.kicad_pcb", **geom)
    lines = _dielectrics(pcb)
    assert lines
    for ln in lines:
        assert "material" not in ln, ln
        assert "loss_tangent" not in ln, ln
        assert "epsilon_r" in ln, ln


def test_the_stripline_declares_the_laminate_on_BOTH_dielectrics(tmp_path):
    """The stripline emitter writes two dielectric layers and hardcoded the
    literal twice — a fix that reached only the first would still ship a board
    that contradicts itself. (Three since issue #85: the backing core under
    the In2.Cu plane that makes the copper count even carries it too.)"""
    pcb = emit_coupled_stripline_pcb(tmp_path / "sl.kicad_pcb", b_mm=0.4,
                                     eps_r=ROGERS["eps_r"],
                                     loss_tangent=ROGERS["tan_d"],
                                     material=ROGERS["material"])
    lines = _dielectrics(pcb)
    assert len(lines) == 3, lines
    assert all("(loss_tangent 0.0037)" in ln for ln in lines), lines


def test_the_emitters_stay_deterministic(tmp_path):
    """The SR-91/SR-609 contract: identical parameters produce identical bytes."""
    kw = {"eps_r": ROGERS["eps_r"], "loss_tangent": ROGERS["tan_d"],
          "material": ROGERS["material"]}
    a = emit_coupled_pair_pcb(tmp_path / "a.kicad_pcb", **kw)
    b = emit_coupled_pair_pcb(tmp_path / "b.kicad_pcb", **kw)
    assert pathlib.Path(a).read_text() == pathlib.Path(b).read_text()


# --- the distributed-element board ------------------------------------------

_XFMR = {"kind": "quarter_wave_transformer", "frequency_hz": 5.0e9,
         "source_ohm": 50.0, "load_ohm": 100.0}


def _emit_distele(tmp_path, stackup, name):
    res = synthesize_distributed_element({**_XFMR, "stackup": stackup})
    return emit_microstrip_board(res, tmp_path / f"{name}.kicad_pcb")["path"]


def test_a_declared_laminate_reaches_the_distele_board(tmp_path):
    """The SR-766 half: these two keys were accepted by the request and silently
    discarded. ``_parse_stackup`` echoed back only {height_mm, eps_r,
    copper_mm} and the board said FR4/0.02 regardless."""
    pcb = _emit_distele(tmp_path, {"height_mm": 0.508,
                                   "eps_r": ROGERS["eps_r"],
                                   "material": ROGERS["material"],
                                   "loss_tangent": ROGERS["tan_d"]}, "r")
    ln = _dielectrics(pcb)[0]
    assert f'(material "{ROGERS["material"]}")' in ln, ln
    assert "(loss_tangent 0.0037)" in ln, ln
    assert '(material "FR4")' not in ln, ln


def test_a_named_laminate_resolves_its_datasheet_df(tmp_path):
    """A caller who names Rogers4350B and gives no Df gets the datasheet Df,
    matching ``StackupLayer.__post_init__`` — one resolution rule, not two."""
    pcb = _emit_distele(tmp_path, {"height_mm": 0.508,
                                   "eps_r": ROGERS["eps_r"],
                                   "material": ROGERS["material"]}, "n")
    assert "(loss_tangent 0.0037)" in _dielectrics(pcb)[0]


def test_an_explicit_df_beats_the_preset(tmp_path):
    """Same precedence as the spec path: what the caller states explicitly
    wins over what the name implies."""
    pcb = _emit_distele(tmp_path, {"height_mm": 0.508,
                                   "eps_r": ROGERS["eps_r"],
                                   "material": ROGERS["material"],
                                   "loss_tangent": 0.009}, "x")
    assert "(loss_tangent 0.009)" in _dielectrics(pcb)[0]


def test_an_unknown_material_names_itself_and_invents_no_df(tmp_path):
    """The near-miss case the issue flagged as needing a rule: an unrecognised
    name is still the caller's declared intent, so it is written — but it
    resolves no Df, and none is fabricated."""
    pcb = _emit_distele(tmp_path, {"height_mm": 1.53, "eps_r": 4.4,
                                   "material": "MysteryLam"}, "u")
    ln = _dielectrics(pcb)[0]
    assert '(material "MysteryLam")' in ln, ln
    assert "loss_tangent" not in ln, ln


def test_a_distele_caller_that_declares_nothing_gets_no_laminate(tmp_path):
    pcb = _emit_distele(tmp_path, {"height_mm": 1.53, "eps_r": 4.4}, "b")
    ln = _dielectrics(pcb)[0]
    assert "material" not in ln, ln
    assert "loss_tangent" not in ln, ln


# --- the IFA emitter's remaining constant -----------------------------------

def test_no_emitter_still_carries_the_hardcoded_literal():
    """The grep from the issue, as a gate — but structural, not textual.

    Walks each module's AST for string *literals* that would be written into a
    board, skipping docstrings (and comments, which the AST never sees) so that
    describing the bug does not trip the gate that prevents it. Any future
    emitter reaching for the constant instead of
    :func:`dielectric_layer_sexpr` fails here.
    """
    import ast

    offenders: list[str] = []
    for rel, path in product_files().items():       # moved code too (SR-3087)
        tree = ast.parse(path.read_text())
        docstrings = {
            id(node.body[0].value)
            for node in ast.walk(tree)
            if isinstance(node, (ast.Module, ast.FunctionDef,
                                 ast.AsyncFunctionDef, ast.ClassDef))
            and node.body and isinstance(node.body[0], ast.Expr)
            and isinstance(node.body[0].value, ast.Constant)
            and isinstance(node.body[0].value.value, str)
        }
        offenders.extend(
            f"{rel}:{node.lineno}"
            for node in ast.walk(tree)
            if isinstance(node, ast.Constant) and isinstance(node.value, str)
            and id(node) not in docstrings
            and "loss_tangent 0.02" in node.value)
    assert not offenders, (
        "these emit a hardcoded FR4 Df into a board whose epsilon_r the "
        f"caller chose: {offenders}")
