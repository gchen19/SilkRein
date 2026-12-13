"""SR-3159 — the single-stub match refuses a shorted stub whose via would matter.

A shorted stub is solved for an ideal short and no via is drawn or modelled,
so the module's own ``return_loss_db_at_f0`` reads > 100 dB on any board. The
INTERIM guard (decision on SR-3159, 12-10: refuse on thick dielectrics and
recommend the open stub, until a via model exists) estimates the via to first
order and refuses the request where it reads as more than
``SHORT_STUB_MAX_VIA_DEG`` of extra stub at the design frequency.

The estimate is recomputed here from the stackup alone, and the match with
the via from the result's own lengths, so the block the tool reports is held
against the table posted on the issue and not against itself. No field solve.
"""

from __future__ import annotations

import asyncio
import json
import math

import pytest

from kicad_mcp.authoring import distributed_elements as de
from kicad_mcp.authoring.distributed_elements import (
    emit_microstrip_board,
    synthesize_distributed_element,
)

THIN = {"height_mm": 0.2, "eps_r": 4.4}
THICK = {"height_mm": 1.53, "eps_r": 4.5}
LOAD = {"r": 20.0, "x": -30.0}
ERROR = "shorted_stub_via_unmodelled"

#: The table on SR-3159: (stackup, f0, L nH, X ohm, mm, deg, RL dB with via).
#: The mm column is the via as a length of the stub's own line, so it follows
#: the line's eps_eff: the issue's 3.83 / 3.26 / 0.26 / 0.26 were on the
#: thin-strip form, these are with the copper thickness (SR-3160: +0.4 % on
#: 1.53 mm, +2 % on 0.2 mm). No other column moved.
TABLE = [
    (THICK, 2.4e9, 1.23, 18.5, 3.847, 20.3, 9.7),
    (THICK, 5.8e9, 1.23, 44.8, 3.276, 41.8, 6.1),
    (THIN, 2.4e9, 0.079, 1.2, 0.266, 1.4, 29.8),
    (THIN, 5.8e9, 0.079, 2.9, 0.266, 3.3, 22.5),
]
IDS = ["1.53mm_2g4", "1.53mm_5g8", "0.2mm_2g4", "0.2mm_5g8"]


def _req(su: dict, f0: float, stub: str = "short", **kw) -> dict:
    return {"kind": "single_stub_match", "frequency_hz": f0, "stackup": su,
            "z0_ohm": 50.0, "load": LOAD, "stub": stub, **kw}


def _via_nh(h: float, drill: float = 0.3) -> float:
    return 0.2 * h * (math.log(4.0 * h / drill) + 1.0)


def _f_at_limit(su: dict, z0: float = 50.0) -> float:
    """The frequency where the via reads as exactly the limit."""
    x = z0 * math.tan(math.radians(de.SHORT_STUB_MAX_VIA_DEG))
    return x / (2.0 * math.pi * _via_nh(su["height_mm"]) * 1e-9)


# --- the estimate is the issue's table -----------------------------------------

@pytest.mark.parametrize("su,f0,l_nh,x,mm,deg,rl", TABLE, ids=IDS)
def test_the_estimate_is_the_table_on_the_issue(su, f0, l_nh, x, mm, deg, rl):
    via = synthesize_distributed_element(_req(su, f0))["shorting_via"]
    assert via["inductance_nh"] == pytest.approx(_via_nh(su["height_mm"]), abs=1e-4)
    assert via["inductance_nh"] == pytest.approx(l_nh, abs=0.005)
    assert via["reactance_ohm"] == pytest.approx(x, abs=0.05)
    assert via["equivalent_stub_mm"] == pytest.approx(mm, abs=0.005)
    assert via["equivalent_stub_deg"] == pytest.approx(deg, abs=0.05)
    assert via["return_loss_db_at_f0_estimate"] == pytest.approx(rl, abs=0.05)
    assert via["drill_mm"] == 0.3 and via["length_mm"] == su["height_mm"]
    assert via["drawn"] is False and via["modelled"] is False
    assert via["max_equivalent_stub_deg"] == de.SHORT_STUB_MAX_VIA_DEG == 5.0
    assert via["exceeds_limit"] is (deg > 5.0)


# --- the refusing side ---------------------------------------------------------

@pytest.mark.parametrize("f0", [2.4e9, 5.8e9])
def test_thick_board_refuses_the_shorted_stub_and_recommends_open(f0):
    req = _req(THICK, f0)
    r = synthesize_distributed_element(req)
    assert r["ok"] is False and r["feasible"] is False
    assert r["error"] == ERROR
    assert r["geometry"] is None and r["verification"] is None
    assert "solutions" not in r and "best" not in r
    assert r["structure"] == "single_stub_match" and r["stub_type"] == "short"
    for word in ("via", "neither drawn nor modelled", "stub: 'open'",
                 "interim", "thinner dielectric"):
        assert word in r["reason"], word
    # the open stub of the SAME request: it can be built, and it is the one
    # a fresh call returns
    rec = r["recommendation"]
    assert rec["stub"] == "open" and rec["realizable"] is True
    assert rec["request"] == {**req, "stub": "open"}
    opened = synthesize_distributed_element(rec["request"])
    assert opened["ok"] is True and opened["geometry"]["traces"]
    assert rec["best"] == opened["best"]
    assert "shorting_via" not in opened and "recommendation" not in opened
    assert json.loads(json.dumps(r)) == r


def test_a_refused_shorted_stub_is_not_emitted(tmp_path):
    r = synthesize_distributed_element(_req(THICK, 2.4e9))
    with pytest.raises(ValueError, match="refused"):
        emit_microstrip_board(r, tmp_path / "short.kicad_pcb")
    assert not (tmp_path / "short.kicad_pcb").exists()


def test_a_line_that_cannot_be_built_is_refused_first():
    """The SR-3158 line refusal keeps its own error: the via guard never
    speaks for a structure that has no line to hang a stub on."""
    r = synthesize_distributed_element(_req(THICK, 2.4e9, z0_ohm=250.0))
    assert r["ok"] is False and r["error"] != ERROR
    assert r["refused_lines"] == ["line"] and "shorting_via" not in r


# --- the allowed side ----------------------------------------------------------

@pytest.mark.parametrize("f0", [2.4e9, 5.8e9])
def test_thin_board_draws_the_shorted_stub_with_the_warning(f0):
    r = synthesize_distributed_element(_req(THIN, f0))
    assert r["ok"] is True and "error" not in r and "recommendation" not in r
    assert r["shorting_via"]["exceeds_limit"] is False
    stub = {t["role"]: t for t in r["geometry"]["traces"]}["stub"]
    assert stub["end"][1] == pytest.approx(r["best"]["stub_length_mm"], abs=1e-3)
    warned = [w for w in r["warnings"] if "via" in w]
    assert len(warned) == 1
    assert "neither emitted nor modelled" in warned[0]
    assert f"{r['shorting_via']['equivalent_stub_deg']:.1f} deg" in warned[0]
    # the lengths are the ideal short's, as before: nothing was corrected
    assert r["best"]["return_loss_db_at_f0"] > 40.0
    assert r["best"]["open_end_correction_mm"] == 0.0


@pytest.mark.parametrize("su", [THIN, THICK])
def test_the_open_stub_is_not_touched_by_the_guard(su):
    r = synthesize_distributed_element(_req(su, 2.4e9, stub="open"))
    assert r["ok"] is True and "shorting_via" not in r
    assert not any("via" in w for w in r["warnings"])


# --- the boundary --------------------------------------------------------------

@pytest.mark.parametrize("su", [THIN, THICK], ids=["0.2mm", "1.53mm"])
def test_the_boundary_is_the_vias_electrical_length_not_a_height(su):
    """Either board is on both sides of the limit: what decides is
    atan(wL/Z0) at the design frequency against SHORT_STUB_MAX_VIA_DEG."""
    f_lim = _f_at_limit(su)
    under = synthesize_distributed_element(_req(su, f_lim * 0.99))
    over = synthesize_distributed_element(_req(su, f_lim * 1.01))
    assert under["ok"] is True and over["ok"] is False
    assert over["error"] == ERROR
    lim = de.SHORT_STUB_MAX_VIA_DEG
    assert lim * 0.98 < under["shorting_via"]["equivalent_stub_deg"] < lim
    assert lim < over["shorting_via"]["equivalent_stub_deg"] < lim * 1.02


def test_the_limit_frequencies_are_where_the_docs_say():
    # LIMITATIONS: 50 ohm, 5 deg -> 1.53 mm turns thick near 0.57 GHz,
    # 0.2 mm near 8.8 GHz.
    assert _f_at_limit(THICK) / 1e9 == pytest.approx(0.567, abs=0.005)
    assert _f_at_limit(THIN) / 1e9 == pytest.approx(8.79, abs=0.02)


def test_the_limit_is_a_module_constant(monkeypatch):
    """The guard is one number a via model replaces: raise it and the
    thick board is drawn again, warning and all."""
    monkeypatch.setattr(de, "SHORT_STUB_MAX_VIA_DEG", 25.0)
    r = synthesize_distributed_element(_req(THICK, 2.4e9))
    assert r["ok"] is True and r["geometry"]["traces"]
    assert any("via" in w for w in r["warnings"])


# --- the MCP seam --------------------------------------------------------------

def test_the_tool_returns_the_refusal_and_its_description_says_so():
    from kicad_mcp import server
    tool = {t.name: t for t in asyncio.run(server.mcp.list_tools())}[
        "synthesize_distributed_element"]
    assert len(tool.description) <= 2000            # the client cuts at 2048 (SR-2196)
    text = " ".join(tool.description.split())
    for word in (ERROR, "recommendation", "SR-3159"):
        assert word in text, word
    refused = server.synthesize_distributed_element(_req(THICK, 2.4e9))
    assert refused == synthesize_distributed_element(_req(THICK, 2.4e9))
    assert refused["ok"] is False and refused["error"] == ERROR
    assert refused["recommendation"]["realizable"] is True
    assert refused["geometry"] is None
    drawn = server.synthesize_distributed_element(_req(THIN, 2.4e9))
    assert drawn["ok"] is True and drawn["geometry"]["traces"]
    assert drawn["shorting_via"]["exceeds_limit"] is False
    for result in (refused, drawn):
        assert json.loads(json.dumps(result)) == result
