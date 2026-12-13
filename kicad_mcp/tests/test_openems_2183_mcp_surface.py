"""Issue SR-2183 — the MCP ``openems_synthesize_ifa`` lagged the library: the
polish (SR-1127), the sweep window, the far-field-at-resonance switch, the
copper thickness and the Djordjevic fit window were all unreachable from the
tool surface, so an agent designing sub-GHz through the MCP got the pre-SR-1127
rig and nothing said so.

Two things are locked here. The knobs are forwarded only when set, so the
library's defaults remain the single source. And the tool's signature is
diffed against ``tune_ifa`` + ``simulate_ifa``: a library knob is either on
the tool or named below with the reason it is not, so the surface cannot
silently lag again (the SR-1686 / SR-1834 façade pattern). No solver runs.
"""
from __future__ import annotations

import inspect

import pytest

import kicad_mcp.openems.ifa as ifa_facade
import kicad_mcp.openems.server as srv
from kicad_mcp.openems.ifa_sim import simulate_ifa
from kicad_mcp.openems.ifa_tune import tune_ifa

#: Library parameters deliberately NOT on the MCP tool, with the reason. A new
#: library knob lands in this dict or on the tool — the parity test refuses a
#: third state. Entries that no longer exist in the library fail too, so the
#: list cannot rot.
NOT_EXPOSED = {
    # tune_ifa
    "arm_mm": "the tool synthesizes the starting arm; a caller does not seed it",
    "polish_res_bg_mm": "covered by `polish` (pinned to the gate's recipe, SR-2189)",
    "polish_res_fine_mm": "covered by `polish` (pinned to the gate's recipe, SR-2189)",
    "polish_mesher": "the polish grids the gate's way, by design (SR-2206)",
    "height_min_mm": "a floor (1 mm), not a brief's knob; the brief's allowance is "
                     "`height_max_mm` (SR-2272)",
    # simulate_ifa — internals of the tuner's own loop
    "track_hz": "the tuner's resonance tracking (SR-1056), set per solve",
    "feed_arc_mm": "the tuner's held tap on a fold (SR-1047), set per solve",
    "meander": "exposed as `meander_limbs` + `meander_amplitude_mm`",
    "res_fine_mm": "the tuner's cell is the trace width; the verdict cell is `polish`",
    "lambda_frac": "the tuner's background; the verdict background is `polish`",
    "mesher": "see polish_mesher",
    # simulate_ifa — rig and engine internals, reported in `best.setup`
    "edge_gap_mm": "emitter geometry (board outline past the arm), not a tuning knob",
    "edge_clearance_mm": "read off the `out_pcb` project's min_copper_edge_clearance "
                         "(KiCad's 0.5 mm when it states none), not a tuning knob (SR-3396)",
    "air_margin_frac": "rig internals; reported in `best.setup`",
    "end_criteria": "engine budget; reported in `best.setup` / `timestep_budget`",
    "nr_timesteps": "engine budget; reported in `best.setup` / `timestep_budget`",
    "excitation_multiple": "engine budget; reported in `best.setup`",
    "n_theta": "far-field grid; the metrics do not depend on it at this density",
    "n_phi": "far-field grid; the metrics do not depend on it at this density",
    "band_trace": "always on inside tune_ifa since SR-2415 (the lumped_match "
                  "arithmetic reads the retained sweep)",
    "lumped_match": "always on (arithmetic, no solve); the tool's knob is "
                    "`emit_match`, and `verify_match` is on the tool (SR-2415)",
    "verbose": "debug output",
}

#: tool parameters that are not library parameters by name
TOOL_ONLY = {"out_pcb", "meander_limbs", "meander_amplitude_mm", "polish",
             "keep_sim_dirs",   # keep_sim_dirs: MCP retention policy (SR-2199)
             "emit_match",      # SR-2415: carry the L match on the emitted board
             "detail"}          # SR-2442: compact (default) or full result view


def _lib_params() -> set[str]:
    lib = set()
    for fn in (tune_ifa, simulate_ifa):
        for name, prm in inspect.signature(fn).parameters.items():
            if prm.kind is inspect.Parameter.VAR_KEYWORD:
                continue
            lib.add(name)
    return lib


def test_every_library_knob_is_on_the_tool_or_named_as_not_exposed():
    tool = set(inspect.signature(srv.openems_synthesize_ifa).parameters)
    lib = _lib_params()
    missing = lib - tool - NOT_EXPOSED.keys()
    assert not missing, f"library knobs the MCP tool cannot reach: {sorted(missing)}"
    stale = NOT_EXPOSED.keys() - lib
    assert not stale, f"NOT_EXPOSED names knobs the library no longer has: {sorted(stale)}"
    both = NOT_EXPOSED.keys() & tool
    assert not both, f"on the tool AND listed as not exposed: {sorted(both)}"
    unknown = tool - lib - TOOL_ONLY
    assert not unknown, f"tool parameters with no library counterpart: {sorted(unknown)}"


def test_the_issue_s_knobs_are_on_the_tool():
    params = inspect.signature(srv.openems_synthesize_ifa).parameters
    for k in ("polish_max_iter", "band_span", "n_band", "farfield_at_resonance",
              "copper_thickness_mm", "df_band_hz", "n_poles",
              "arm_iter_per_tap", "feed_frac_bounds"):
        assert k in params, k
        # None = the library's default; the tool carries no second copy.
        assert params[k].default is None, k


@pytest.fixture
def recorded_tune(monkeypatch):
    calls: list[dict] = []

    def fake_tune(**kw):
        calls.append(kw)
        return {"ok": True, "converged": True, "best": None, "history": []}

    monkeypatch.setattr(ifa_facade, "tune_ifa", fake_tune)
    monkeypatch.setattr(srv.OpenEMSBackend, "available",
                        lambda self: {"available": True})
    return calls


def test_unset_knobs_are_absent_from_the_call(recorded_tune):
    """Absent, not re-stated: the library's default applies and nothing in
    the MCP layer can drift from it."""
    r = srv.openems_synthesize_ifa(f0_hz=868e6)
    assert r["ok"]
    (kw,) = recorded_tune
    for k in ("polish_max_iter", "band_span", "n_band", "farfield_at_resonance",
              "copper_thickness_mm", "df_band_hz", "n_poles",
              "arm_iter_per_tap", "feed_frac_bounds"):
        assert k not in kw, k


def test_set_knobs_reach_tune_ifa(recorded_tune):
    r = srv.openems_synthesize_ifa(
        f0_hz=868e6, band_span=0.45, n_band=451, farfield_at_resonance=True,
        copper_thickness_mm=0.018, df_band_hz=[1e8, 2e9], n_poles=6,
        arm_iter_per_tap=2, feed_frac_bounds=[0.1, 0.6], polish_max_iter=3,
        dielectric_model="djordjevic")
    assert r["ok"]
    (kw,) = recorded_tune
    assert kw["band_span"] == 0.45 and kw["n_band"] == 451
    assert kw["farfield_at_resonance"] is True
    assert kw["copper_thickness_mm"] == 0.018
    assert kw["df_band_hz"] == (1e8, 2e9) and kw["n_poles"] == 6
    assert kw["arm_iter_per_tap"] == 2
    assert kw["feed_frac_bounds"] == (0.1, 0.6)
    assert kw["polish_max_iter"] == 3
    # The library accepts what the tool forwards: every forwarded key is a
    # real parameter of tune_ifa or simulate_ifa.
    assert set(kw) - {"meander"} <= _lib_params()


def test_the_docstring_names_the_sub_ghz_rig_gap_and_keeps_its_head():
    doc = srv.openems_synthesize_ifa.__doc__
    assert "SR-1127" in doc and "SR-2183" in doc
    for k in ("band_span", "farfield_at_resonance", "copper_thickness_mm",
              "df_band_hz", "feed_frac_bounds"):
        assert k in doc, k
    # SR-2196: the rig warning still sits inside the first 2048 characters.
    assert "SR-2189" in doc[:2048] and "polish" in doc[:2048]
