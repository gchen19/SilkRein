"""SR-3500 — which solder mask an antenna or a distributed element is solved under.

The 12-11 decision: with a ``fab_profile`` the default is that fab's PUBLISHED
coat (thickness and dielectric constant from the stackup catalogue, never an
invented figure); with no profile the copper stays bare and every result warns
that it was; the caller's own mask always wins, an explicit "no mask" included.

One helper (``silkroute.core.authoring.mask_default.choose_mask``) carries the
rule to every surface that builds its own board: the IFA synthesizer
(``simulate_ifa`` / ``tune_ifa`` / ``openems_synthesize_ifa``),
``synthesize_distributed_element``, ``emit_chip_antenna_board`` and the
coupled-pair coupon emitter. The surfaces that read somebody else's board (the
antenna gate, the chip-antenna check) warn when its stackup declares no mask —
KiCad's default ``F.Mask (thickness 0.01)`` with no ``epsilon_r`` included.

No solve runs here.
"""
from __future__ import annotations

import inspect
from pathlib import Path

import pytest
from silkroute.authoring.authoring import distributed_mask
from silkroute.core.analysis.tline import SolderMask, parse_stackup
from silkroute.core.authoring.board_spec_fabs import FAB_PROFILES
from silkroute.core.authoring.fab_stackup_catalog import get_stackup
from silkroute.core.authoring.mask_default import (
    RESULT_KEY,
    MaskChoice,
    board_bare_warning,
    choose_mask,
    half_declared_masks,
    is_explicit_bare,
)

from kicad_mcp.authoring.distributed_elements import (
    emit_microstrip_board,
    synthesize_distributed_element,
)
from tests.conftest import requires_openems_bindings

JLC = SolderMask(0.01524, 3.8, 0.03048)
OWN = {"thickness_mm": 0.02, "epsilon_r": 3.3}
NOTCH = {"kind": "open_stub_notch", "frequency_hz": 2.4e9, "z0_ohm": 50.0,
         "stub_z0_ohm": 50.0, "stackup": {"height_mm": 0.8, "eps_r": 4.4}}
BANDPASS = {"kind": "edge_coupled_bandpass", "frequency_hz": 2.4e9, "order": 3,
            "fractional_bw": 0.1, "z0_ohm": 50.0,
            "stackup": {"height_mm": 0.8, "eps_r": 4.4}}


def _bare_warnings(result: dict) -> list[str]:
    return [w for w in result.get("warnings", []) if w.startswith("BARE COPPER")]


def _req(base: dict, stackup: dict | None = None, **extra) -> dict:
    return {**base, **extra, "stackup": {**base["stackup"], **(stackup or {})}}


# --- the rule ----------------------------------------------------------------

def test_a_fab_profile_gives_the_coat_its_fab_publishes():
    got = choose_mask(None, "jlcpcb_2layer")
    assert got.mask == JLC and got.source == "fab_catalog" and got.warning is None
    # ... which is the catalogue's own record, not a figure written here
    assert got.mask == get_stackup("JLC-2L-1.6").mask()
    rec = got.to_dict()
    assert rec["basis"] == "masked" and rec["entry"] == "JLC-2L-1.6"
    assert rec["fab_profile"] == "jlcpcb_2layer"
    assert rec["source_url"] and rec["retrieved"] and rec["published_as"]
    assert rec["solder_mask"] == {"thickness_mm": 0.01524, "epsilon_r": 3.8,
                                  "over_laminate_mm": 0.03048}


@pytest.mark.parametrize("key", sorted(FAB_PROFILES))
def test_every_profile_gets_its_own_fabs_coat_or_none(key):
    """A profile's default is read from ITS catalogue entries: a published coat
    where the fab publishes one, bare copper and a warning where it does not."""
    profile = FAB_PROFILES[key]
    names = [*profile.default_stackup_names.values(),
             *(n for offered in profile.offered_stackups.values() for n in offered)]
    published = [m for m in (get_stackup(n).mask() for n in names) if m is not None]
    got = choose_mask(None, key)
    if published:
        assert got.mask == published[0] and got.source == "fab_catalog"
        assert all(m == published[0] for m in published)     # one record per fab
        assert got.warning is None
    else:
        assert got.mask is None and got.source == "undeclared"
        assert key in got.warning and "none is assumed" in got.warning


def test_no_profile_is_bare_copper_with_a_warning():
    got = choose_mask()
    assert got.mask is None and got.source == "undeclared" and got.basis == "bare_copper"
    assert got.warning.startswith("BARE COPPER") and "fab_profile" in got.warning
    assert "SR-3500" not in got.warning
    labelled = got.label(got.label({"warnings": ["kept"]}))
    assert labelled["warnings"] == ["kept", got.warning]       # once
    assert labelled[RESULT_KEY]["solder_mask"] is None


@pytest.mark.parametrize("profile", [None, "jlcpcb_2layer", "generic_2layer"])
def test_the_callers_mask_always_wins(profile):
    got = choose_mask(OWN, profile)
    assert got.mask == SolderMask(0.02, 3.3) and got.source == "caller"
    assert got.warning is None
    assert choose_mask(SolderMask(0.02, 3.3), profile).mask == got.mask


@pytest.mark.parametrize("spec", [False, "none", "bare", "None"])
@pytest.mark.parametrize("profile", [None, "jlcpcb_2layer"])
def test_an_explicit_no_mask_wins_too_and_is_not_warned_about(spec, profile):
    assert is_explicit_bare(spec)
    got = choose_mask(spec, profile)
    assert got.mask is None and got.source == "caller_bare"
    assert got.warning is None and "warnings" not in got.label({})


def test_none_and_a_falsy_dict_are_not_an_explicit_no_mask():
    assert not is_explicit_bare(None) and not is_explicit_bare({}) and not is_explicit_bare(0)


def test_bad_input_is_one_error_type():
    with pytest.raises(ValueError, match="fab_profile"):
        choose_mask(None, "nobody")
    with pytest.raises(ValueError, match="epsilon_r >= 1"):
        choose_mask({"thickness_mm": 0.02})
    with pytest.raises(ValueError, match="dict or None"):
        choose_mask(5)


def test_a_choice_already_made_passes_through():
    made = choose_mask(None, "jlcpcb_2layer")
    assert choose_mask(made) is made and choose_mask(made, "oshpark_2layer") is made
    assert isinstance(made, MaskChoice)


# --- distributed elements -------------------------------------------------------

def test_a_distributed_element_follows_its_fab_profile():
    bare = synthesize_distributed_element(NOTCH)
    jlc = synthesize_distributed_element(_req(NOTCH, fab_profile="jlcpcb_2layer"))
    assert bare["impedance_basis"] == "bare_copper" and "solder_mask" not in bare
    assert len(_bare_warnings(bare)) == 1 and bare[RESULT_KEY]["source"] == "undeclared"
    assert jlc["impedance_basis"] == "masked" and not _bare_warnings(jlc)
    assert jlc[RESULT_KEY]["source"] == "fab_catalog"
    assert jlc["stackup"]["solder_mask"] == jlc[RESULT_KEY]["solder_mask"]
    # the same request with the mask spelled out is the same answer
    spelled = synthesize_distributed_element(_req(NOTCH, {
        "mask_thickness_mm": 0.01524, "mask_epsilon_r": 3.8,
        "mask_over_laminate_mm": 0.03048}))
    assert spelled["through_line"] == jlc["through_line"] and spelled["stub"] == jlc["stub"]
    assert spelled[RESULT_KEY]["source"] == "caller"
    # ... and narrower than the bare line, as SR-3305 measured
    assert jlc["through_line"]["width_mm"] < bare["through_line"]["width_mm"]


def test_a_distributed_elements_own_mask_and_its_no_mask_beat_the_profile():
    own = synthesize_distributed_element(_req(
        NOTCH, {"mask_thickness_mm": 0.02, "mask_epsilon_r": 3.3}, fab_profile="jlcpcb_2layer"))
    assert own["stackup"]["solder_mask"] == OWN and own[RESULT_KEY]["source"] == "caller"
    off = synthesize_distributed_element(_req(
        NOTCH, {"solder_mask": False}, fab_profile="jlcpcb_2layer"))
    plain = synthesize_distributed_element(NOTCH)
    assert off["impedance_basis"] == "bare_copper" and not _bare_warnings(off)
    assert off[RESULT_KEY]["source"] == "caller_bare"
    assert off["through_line"] == plain["through_line"] and off["stub"] == plain["stub"]
    with pytest.raises(ValueError, match="not both"):
        synthesize_distributed_element(_req(NOTCH, {"solder_mask": False,
                                                    "mask_epsilon_r": 3.8}))


def test_a_profile_that_publishes_no_coat_stays_bare_and_says_so():
    r = synthesize_distributed_element(_req(NOTCH, fab_profile="generic_2layer"))
    assert r["impedance_basis"] == "bare_copper"
    assert "generic_2layer" in _bare_warnings(r)[0]


def test_a_thickness_with_no_dk_is_bare_without_a_profile_and_the_fabs_dk_with_one():
    """What KiCad writes by default — a mask thickness, no dielectric constant
    — is solved bare and warned about; under a profile the thickness replaces
    the published one and the published dk is kept, as a board spec does."""
    half = synthesize_distributed_element(_req(NOTCH, {"mask_thickness_mm": 0.01}))
    assert half["impedance_basis"] == "bare_copper"
    assert "mask_thickness_mm and no mask_epsilon_r" in _bare_warnings(half)[0]
    got = distributed_mask.choice_for(_req(NOTCH, {"mask_thickness_mm": 0.02},
                                           fab_profile="jlcpcb_4layer"))
    assert got.mask == SolderMask(0.02, 3.8) and got.source == "fab_catalog"
    assert got.to_dict()["thickness_from"] == "request"


def test_the_emitted_board_declares_the_profiles_coat(tmp_path: Path):
    r = synthesize_distributed_element(_req(NOTCH, fab_profile="jlcpcb_2layer"))
    out = emit_microstrip_board(r, tmp_path / "notch.kicad_pcb")
    stack = parse_stackup(out["path"])
    assert stack[0].mask == JLC and stack[-1].mask == JLC
    assert board_bare_warning(out["path"]) is None
    bare = emit_microstrip_board(synthesize_distributed_element(NOTCH),
                                 tmp_path / "bare.kicad_pcb")
    assert "no solder mask" in board_bare_warning(bare["path"])


def test_a_bandpass_under_a_profile_has_its_coupled_sections_solved_under_the_coat():
    """Where this meets SR-3497: the profile's coat reaches the feed lines and
    the coupled sections alike."""
    r = synthesize_distributed_element(_req(BANDPASS, fab_profile="jlcpcb_2layer"))
    assert r["ok"] and r["impedance_basis"] == "masked"
    assert r["coupled_sections_basis"] == "masked"
    assert any("coupled section" in w and "under the declared solder mask" in w
               for w in r["warnings"])
    assert not _bare_warnings(r)
    off = synthesize_distributed_element(_req(BANDPASS, {"solder_mask": False},
                                              fab_profile="jlcpcb_2layer"))
    assert "coupled_sections_basis" not in off
    assert [s["gap_mm"] for s in off["sections"]] != [s["gap_mm"] for s in r["sections"]]


# --- the IFA ---------------------------------------------------------------------

def test_the_tune_carries_one_choice_to_every_solve_and_onto_its_result(monkeypatch):
    from silkroute.em.openems.ifa import tune_ifa

    from tests.test_openems_ifa import _fake_antenna
    seen: list[dict] = []
    _fake_antenna(monkeypatch, r_ref_ohm=500.0, c_mm_hz=6.9e10)
    import silkroute.em.openems.ifa_tune as tune_mod
    inner = tune_mod.simulate_ifa

    def spy(**kw):
        seen.append({k: kw.get(k) for k in ("solder_mask", "fab_profile")})
        return inner(**kw)

    monkeypatch.setattr(tune_mod, "simulate_ifa", spy)
    for kw, source, warned in (
            ({}, "undeclared", True),
            ({"fab_profile": "jlcpcb_2layer"}, "fab_catalog", False),
            ({"fab_profile": "jlcpcb_2layer", "solder_mask": OWN}, "caller", False),
            ({"fab_profile": "jlcpcb_2layer", "solder_mask": False}, "caller_bare", False)):
        seen.clear()
        t = tune_ifa(f0_hz=2.45e9, max_iter=4, tol_pct=1.0, height_mm=5.0, **kw)
        assert t["ok"] and seen
        assert all(s == {"solder_mask": kw.get("solder_mask"),
                         "fab_profile": kw.get("fab_profile")} for s in seen)
        assert t[RESULT_KEY]["source"] == source
        assert bool(_bare_warnings(t)) is warned


@requires_openems_bindings
def test_simulate_ifa_and_the_tools_take_a_fab_profile():
    from silkroute.em.openems import server
    from silkroute.em.openems.ifa_sim import simulate_ifa
    for fn in (simulate_ifa, server.openems_synthesize_ifa, server.openems_emit_coupled_pair):
        params = inspect.signature(fn).parameters
        assert params["fab_profile"].default is None and params["solder_mask"].default is None
    # refused before any solve, as an error result
    bad = simulate_ifa(fab_profile="nobody")
    assert bad["ok"] is False and "fab_profile" in bad["error"]
    assert "fab_profile" in server.openems_synthesize_ifa.__doc__


# --- the emitters ------------------------------------------------------------------

def test_the_chip_antenna_board_declares_the_profiles_coat_and_feeds_under_it(tmp_path: Path):
    from silkroute.em.openems.chip_antenna_static import emit_chip_antenna_board
    bare = emit_chip_antenna_board("2450AT18A100", tmp_path / "bare.kicad_pcb")
    jlc = emit_chip_antenna_board("2450AT18A100", tmp_path / "jlc.kicad_pcb",
                                  fab_profile="jlcpcb_2layer")
    off = emit_chip_antenna_board("2450AT18A100", tmp_path / "off.kicad_pcb",
                                  fab_profile="jlcpcb_2layer", solder_mask=False)
    assert len(_bare_warnings(bare)) == 1 and not _bare_warnings(jlc) and not _bare_warnings(off)
    assert [ly.mask for ly in parse_stackup(jlc["path"]) if ly.kind == "copper"] == [JLC, JLC]
    assert jlc["feed_width_mm"] < bare["feed_width_mm"] == off["feed_width_mm"]
    # stating bare copper changes nothing but the record
    assert (Path(off["path"]).read_text().count("Mask")
            == Path(bare["path"]).read_text().count("Mask"))
    assert off[RESULT_KEY]["source"] == "caller_bare"


def test_the_chip_antenna_check_warns_on_a_board_that_declares_no_mask(tmp_path: Path):
    from silkroute.em.openems.chip_antenna_static import (
        emit_chip_antenna_board,
        evaluate_chip_antenna,
    )
    bare = emit_chip_antenna_board("2450AT18A100", tmp_path / "bare.kicad_pcb")
    jlc = emit_chip_antenna_board("2450AT18A100", tmp_path / "jlc.kicad_pcb",
                                  fab_profile="jlcpcb_2layer")
    assert len(_bare_warnings(evaluate_chip_antenna(
        bare["path"], "2450AT18A100", "AE1", stage="rules"))) == 1
    assert not _bare_warnings(evaluate_chip_antenna(
        jlc["path"], "2450AT18A100", "AE1", stage="rules"))


def test_the_coupled_pair_coupon_follows_the_rule(tmp_path: Path):
    from silkroute.em.openems.server import openems_emit_coupled_pair
    from silkroute.em.openems.xtalk import emit_coupled_pair_pcb
    plain = emit_coupled_pair_pcb(tmp_path / "plain.kicad_pcb")
    off = emit_coupled_pair_pcb(tmp_path / "off.kicad_pcb", solder_mask=False,
                                fab_profile="jlcpcb_4layer")
    assert plain.read_bytes() == off.read_bytes()             # bare is what it was
    jlc = emit_coupled_pair_pcb(tmp_path / "jlc.kicad_pcb", fab_profile="jlcpcb_4layer")
    assert [ly.mask for ly in parse_stackup(jlc) if ly.kind == "copper"] == [JLC, JLC]
    tool = openems_emit_coupled_pair(str(tmp_path / "t.kicad_pcb"))
    assert tool["ok"] and len(_bare_warnings(tool)) == 1
    assert Path(tool["pcb_path"]).read_bytes() == plain.read_bytes()
    tool = openems_emit_coupled_pair(str(tmp_path / "t2.kicad_pcb"), fab_profile="jlcpcb_4layer")
    assert tool["ok"] and not _bare_warnings(tool)
    assert tool[RESULT_KEY]["entry"] == "JLC04161H-3313"
    assert openems_emit_coupled_pair(str(tmp_path / "t3.kicad_pcb"),
                                     fab_profile="nobody")["ok"] is False


# --- a board somebody else wrote ----------------------------------------------------

_KICAD_DEFAULT = """(kicad_pcb (version 20241229) (generator "pcbnew")
\t(general (thickness 1.6))
\t(layers (0 "F.Cu" signal) (2 "B.Cu" signal) (1 "F.Mask" user) (3 "B.Mask" user))
\t(setup
\t\t(stackup
\t\t\t(layer "F.Mask" (type "Top Solder Mask") (thickness 0.01){eps})
\t\t\t(layer "F.Cu" (type "copper") (thickness 0.035))
\t\t\t(layer "dielectric 1" (type "core") (thickness 1.51) (epsilon_r 4.5))
\t\t\t(layer "B.Cu" (type "copper") (thickness 0.035))
\t\t\t(layer "B.Mask" (type "Bottom Solder Mask") (thickness 0.01){eps})
\t\t)
\t)
)
"""


def test_a_kicad_default_mask_layer_is_named_as_solved_bare(tmp_path: Path):
    """KiCad writes ``F.Mask (thickness 0.01)`` with no ``epsilon_r``: that
    declares no mask (SR-3120), the solve is bare copper, and the warning says
    which layers and why."""
    from silkroute.core import sexpr
    half = tmp_path / "half.kicad_pcb"
    half.write_text(_KICAD_DEFAULT.format(eps=""))
    assert half_declared_masks(sexpr.load(half)) == {"F.Mask": 0.01, "B.Mask": 0.01}
    warning = board_bare_warning(half)
    assert warning.startswith("BARE COPPER") and "no epsilon_r" in warning
    assert "F.Mask (thickness 0.01 mm)" in warning and "KiCad" in warning
    full = tmp_path / "full.kicad_pcb"
    full.write_text(_KICAD_DEFAULT.format(eps=" (epsilon_r 3.3)"))
    assert half_declared_masks(sexpr.load(full)) == {}
    assert board_bare_warning(full) is None


def test_the_antenna_gate_warns_on_a_board_solved_bare(tmp_path: Path):
    """Both stages of the gate carry the warning: the rules-only report here,
    and the verdict — it is put on the report before either."""
    from silkroute.em.openems.antenna_gate import antenna_gate
    from silkroute.em.openems.ifa_geometry import emit_ifa_board

    from tests.test_fdtd_solder_mask_3305 import _ifa_result
    bare = emit_ifa_board(_ifa_result(None), tmp_path / "bare.kicad_pcb")
    masked = emit_ifa_board(_ifa_result(JLC), tmp_path / "masked.kicad_pcb")
    r = antenna_gate(bare["path"], antenna_ref="AE1", f0_hz=2.45e9,
                     rules_only=True, write_verdict=False)
    assert r["ok"] and len(_bare_warnings(r)) == 1
    r = antenna_gate(masked["path"], antenna_ref="AE1", f0_hz=2.45e9,
                     rules_only=True, write_verdict=False)
    assert r["ok"] and not _bare_warnings(r)
