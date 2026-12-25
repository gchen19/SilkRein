"""SR-707 — per-ENGINE strictness defaults at the ``build_project`` seam.

The four emit-block gates (``strict_wire_on_pin`` / ``strict_visual_short`` /
``strict_wire_on_body`` / ``strict_net_merge``) used to be engine-blind and
report-only on both engines. Since SR-710/SR-987 sch_gd is the default engine, and
it is a different emitter with a different measured floor — so the gates
measured corpus-clean on sch_gd now REFUSE by default there, while legacy stays
report-only.

The contract these tests lock:

  1. sch_gd resolves to the measured table; any other engine string to all-False.
  2. (The legacy engine this seam used to keep report-only was removed in SR-1732;
     ``engine="legacy"`` now refuses.)
  3. An explicit caller arg wins in BOTH directions.
  4. An armed gate actually refuses a violating emit, and the override lets the
     same emit through.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.emit_scans import (
    _SCH_GD_STRICT_DEFAULTS,
    _STRICT_GATES,
    resolve_strict_defaults,
)

CORPUS = Path(__file__).resolve().parent / "datasets" / "hand_authored_references"

# A trivial dict spec: single-unit, dict input, so engine="auto" -> sch_gd.
DIVIDER = {
    "parts": [
        {"ref": "R1", "value": "10k", "footprint": "0603"},
        {"ref": "R2", "value": "10k", "footprint": "0603"},
    ],
    "nets": [
        {"name": "VIN", "nodes": [["R1", "1"]]},
        {"name": "VOUT", "nodes": [["R1", "2"], ["R2", "1"]]},
        {"name": "GND", "nodes": [["R2", "2"]]},
    ],
}


def _load(fixture: str) -> dict:
    return json.loads((CORPUS / fixture / "spec.json").read_text())


# ── 1. the table itself ──────────────────────────────────────────────────────

def test_sch_gd_defaults_match_the_measured_table():
    """sch_gd arms exactly the gates measured clean on the ship frame.

    Locked explicitly rather than read from the table so that FLIPPING a gate
    requires editing this test — i.e. requires a fresh measurement, not a
    one-character edit that silently arms a refusal over a non-clean family.
    """
    assert resolve_strict_defaults("sch_gd") == {
        "strict_wire_on_pin": True,
        # OFF: measured non-zero on the ship frame (lmr33630, opamp_* et al).
        "strict_visual_short": False,
        "strict_wire_on_body": False,
        "strict_net_merge": True,
    }


def test_unknown_engine_falls_back_to_the_conservative_table():
    """Anything that is not sch_gd takes the report-only table — a gate is never
    armed by accident over an emitter nobody measured."""
    assert resolve_strict_defaults("some_future_engine") == dict.fromkeys(
        _STRICT_GATES, False)


# ── 2/3. explicit args win, in both directions ───────────────────────────────

@pytest.mark.parametrize("gate", _STRICT_GATES)
def test_explicit_true_wins_over_the_report_only_table(gate):
    """Opting IN over the report-only table works — a table is a default, not a
    ceiling."""
    assert resolve_strict_defaults("some_future_engine", **{gate: True})[gate] is True


@pytest.mark.parametrize("gate", _STRICT_GATES)
def test_explicit_false_wins_on_sch_gd(gate):
    """Opting OUT on sch_gd restores report-only — the refusal is a default, not
    a mandate. This is the escape hatch for a caller shipping a known-imperfect
    design."""
    assert resolve_strict_defaults("sch_gd", **{gate: False})[gate] is False


def test_none_means_unset_not_false():
    """The sentinel matters: ``None`` takes the engine default, an explicit
    ``False`` overrides it. If ``None`` were treated as falsey the sch_gd table
    could never arm anything through a forwarding caller."""
    armed = [g for g, v in _SCH_GD_STRICT_DEFAULTS.items() if v]
    assert armed, "table arms nothing — the rest of this suite is vacuous"
    for gate in armed:
        assert resolve_strict_defaults("sch_gd", **{gate: None})[gate] is True
        assert resolve_strict_defaults("sch_gd", **{gate: False})[gate] is False


# ── 4. the seam: resolution keys on the RESOLVED engine ──────────────────────

def test_auto_resolves_to_sch_gd_and_applies_sch_gd_defaults(tmp_path):
    res = build_project(DIVIDER, tmp_path, project_name="divider",
                        sheet_layout="search")            # #366: else a small sheet goes by rule
    assert res["engine"] == "sch_gd"
    assert res["strict_defaults"] == _SCH_GD_STRICT_DEFAULTS


def test_a_circuit_spec_under_auto_refuses_before_writing(tmp_path):
    """SR-1729: a CircuitSpec cannot go through sch_gd (it carries no ``_lib_symbols``);
    it used to fall back to the legacy writer, which SR-1732 removed. It refuses."""
    from kicad_mcp.authoring import pcb_writer
    circuit = pcb_writer.parse_spec(DIVIDER, strict=False)
    with pytest.raises(ValueError, match="got a CircuitSpec"):
        build_project(circuit, tmp_path / "auto", project_name="divider",
                      strict_footprints=False)
    assert not (tmp_path / "auto").exists()


def test_the_legacy_engine_is_gone(tmp_path):
    """SR-1732: ``engine="legacy"`` refuses with the replacement, before anything is written."""
    with pytest.raises(ValueError, match="removed"):
        build_project(DIVIDER, tmp_path / "out", project_name="divider", engine="legacy")
    assert not (tmp_path / "out").exists()


def test_caller_override_is_reported_in_strict_defaults(tmp_path):
    """The result tells the caller what it was actually held to, override
    included — otherwise 'ok' is unreadable."""
    res = build_project(DIVIDER, tmp_path, project_name="divider",
                        strict_visual_short=True)
    assert res["strict_defaults"]["strict_visual_short"] is True
    # untouched gates keep the engine default
    assert (res["strict_defaults"]["strict_wire_on_pin"]
            is _SCH_GD_STRICT_DEFAULTS["strict_wire_on_pin"])


# ── 5. refusal actually fires, and the override actually opens ───────────────

# A REAL violating emit, not a synthetic sheet: mcu_quad_decoupling with the two
# default-ON glyph/wire cleaners switched off through the public
# ``sch_gd_levers`` seam — the same stable dirty exemplar
# ``test_visual_short_emit_block`` uses (the chip-edge per-pin power-glyph
# cluster: 3 wire_over_power_glyph + 1 GND x VDD inter_net_power_symbol_overlap,
# measured 2026-09-13, ~2.5 s).
#
# SR-1622: this used to be plain ``opamp_buffer``, whose "2 overlay-kind visual
# shorts" (measured 2026-08-15) were the V+ / V- glyphs sitting on the LM358's
# OWN supply pins, scored as power_glyph_on_body. SR-1536 (e5261fa2, SR-1546) made a
# glyph on the axis of a pin of its own net COSMETIC structural — correctly; the
# render shows two rail flags on their own pins — so the emit (byte-identical)
# stopped violating and all three tests below went red. Every other cheap
# corpus fixture the 2026-08-15 table lists as violating also measures 0 on the
# ship frame now, so the fixture is pinned by LEVERS rather than by an emitter
# defect that the next cleanup will fix out from under the test again.
_VIOLATING_FIXTURE = "mcu_quad_decoupling"
_VIOLATING_LEVERS = {"glyph_pierce_refine": False, "wire_hygiene": False}


def test_strict_gate_refuses_a_violating_emit(tmp_path):
    """Explicitly arming a gate over an emit that violates it RAISES."""
    spec = _load(_VIOLATING_FIXTURE)
    with pytest.raises(ValueError, match="visual-short"):
        build_project(spec, tmp_path, project_name="ob",
                      strict_footprints=False, strict_visual_short=True,
                      sch_gd_levers=_VIOLATING_LEVERS)


def test_the_same_emit_passes_report_only(tmp_path):
    """Control for the test above: the emit itself is fine, it is the GATE that
    refuses. Without this, a raise from any unrelated cause would read as a
    passing refusal test."""
    spec = _load(_VIOLATING_FIXTURE)
    res = build_project(spec, tmp_path, project_name="ob",
                        strict_footprints=False, strict_visual_short=False,
                        sch_gd_levers=_VIOLATING_LEVERS)
    assert res["ok"]
    assert res["lethal_visual_short"]["total"] > 0, (
        "fixture no longer violates — re-point this test at a violating one")


def test_a_DEFAULT_armed_gate_refuses_without_any_explicit_arg(
        tmp_path, monkeypatch):
    """The default path reaches the raise, not just the explicit-arg path.

    Arms ``strict_visual_short`` in the sch_gd table (it ships OFF because the
    family is not corpus-clean) and builds a violating fixture passing NO strict
    argument at all (``sch_gd_levers`` selects the emit, not a gate). If
    default resolution did not reach the scan, this build would return ok.
    """
    from kicad_mcp.authoring import emit_scans
    monkeypatch.setitem(emit_scans._SCH_GD_STRICT_DEFAULTS,
                        "strict_visual_short", True)
    spec = _load(_VIOLATING_FIXTURE)
    with pytest.raises(ValueError, match="visual-short"):
        build_project(spec, tmp_path, project_name="ob",
                      strict_footprints=False,
                      sch_gd_levers=_VIOLATING_LEVERS)


# ── 6. the gates never touch geometry ───────────────────────────────────────

def test_sch_gd_emit_is_byte_identical_under_report_only_override(tmp_path):
    """Arming a gate must not change the GEOMETRY — the gates are scans over an
    already-emitted file, never inputs to placement. If this ever fails, a
    strict flag has leaked into the emitter."""
    a = tmp_path / "a"
    b = tmp_path / "b"
    build_project(DIVIDER, a, project_name="divider")
    build_project(DIVIDER, b, project_name="divider",
                  strict_wire_on_pin=False, strict_visual_short=False,
                  strict_wire_on_body=False, strict_net_merge=False)
    assert ((a / "divider.kicad_sch").read_bytes()
            == (b / "divider.kicad_sch").read_bytes())
