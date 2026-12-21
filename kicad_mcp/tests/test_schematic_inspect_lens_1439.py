"""SR-1439 — the MCP ``score_schematic`` / ``describe_schematic_region`` tools can
ask for the EYEBALL lens, and the two lenses are what they claim to be.

Before this, both tools scored with ``boundary_score.score_schematic``'s bare
defaults — the SELECTION frame — and offered no way to ask for the
``corpus_render.diagnose`` frame the demo-regen canary (SR-986) ratchets and
``evals/grade.py::grade_legibility`` grades. Measured on pic_programmer for one
file: production (0, 1, 86, 28) vs eyeball (0, 9, 38, 42).

Contracts:

* ``lens="production"`` (the default) is byte-for-byte the pre-SR-1439 report
  (plus the ``lens`` key), so ``refine_region``'s round-trip and every recorded
  floor keep meaning what they meant;
* ``lens="eyeball"`` equals ``corpus_render.diagnose(...)["lex"]`` on the same
  file, and the flag set is gated against the kwargs diagnose REALLY passes so
  the two cannot drift;
* an unknown lens is a structured ``{ok: False, error}``, not a raise;
* the MCP tool functions forward ``lens``.
"""
from __future__ import annotations

import inspect
import json
import tempfile
from pathlib import Path

import pytest

import kicad_mcp.tools.authoring as tools_authoring
from kicad_mcp import schematic_inspect as SI
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch_gd.verification import corpus_render

_FX = Path(__file__).parent / "datasets" / "hand_authored_references"
# The one small fixture where the two lenses measurably DISAGREE on main
# (SR-1439: production (0,0,8,13) vs eyeball (0,0,1,13) — all 8 production SOFTs
# are pin-text keepouts), so a lens that silently fell back to the other one
# would fail here rather than pass vacuously.
_FIXTURE = "bq25622_charger"


def _fn(tool):
    return tool.fn if hasattr(tool, "fn") else tool


@pytest.fixture(scope="module")
def emitted():
    from kicad_mcp.authoring.sch_gd.glue import run_on_spec
    from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file
    spec_path = _FX / _FIXTURE / "spec.json"
    if not spec_path.exists():
        pytest.skip("hand_authored_references corpus not available")
    spec = json.loads(spec_path.read_text())
    res = run_on_spec(spec)
    out = Path(tempfile.mkdtemp()) / f"{_FIXTURE}.kicad_sch"
    serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                      driven_power_nets=res.driven_power_nets)
    return spec, out


def test_eyeball_kwargs_are_exactly_what_diagnose_passes(monkeypatch):
    """The drift gate: capture the kwargs ``corpus_render.diagnose`` REALLY
    hands ``score_schematic`` and require them to equal the lens's flag set —
    a flag added to one and not the other fails here, in both directions."""
    import kicad_mcp.authoring.sch.boundary_score as BS
    seen: list[dict] = []

    class _Stub:
        lethal = hard = soft = cosmetic = ()

        def lex_tuple(self):
            return (0, 0, 0, 0)

    def capture(sch_path, spec=None, **kwargs):
        seen.append(kwargs)
        return _Stub()

    monkeypatch.setattr(BS, "score_schematic", capture)
    corpus_render.diagnose(Path("unused.kicad_sch"), spec=None)
    assert seen == [SI.EYEBALL_SCORE_KWARGS], seen
    assert all(v is True for v in SI.EYEBALL_SCORE_KWARGS.values())


def test_default_lens_is_production_and_unchanged(emitted):
    spec, sch = emitted
    rep = SI.score_schematic_report(str(sch), spec=spec)
    assert rep["lens"] == "production"
    explicit = SI.score_schematic_report(str(sch), spec=spec, lens="production")
    assert explicit["lex"] == rep["lex"] and explicit["summary"] == rep["summary"]
    # the pre-SR-1439 flags: bare scorer defaults + detect_net_merge, plus #443's
    # pin-name strip kind (the selector's frame prices it, so this lens reports it)
    from kicad_mcp.authoring.sch.boundary_score import score_schematic
    bare = score_schematic(sch, spec=parse_spec(spec, strict=False), detect_net_merge=True,
                           detect_pin_label_strip=True)
    assert rep["lex"] == list(bare.lex_tuple())


def test_eyeball_lens_equals_diagnose(emitted):
    spec, sch = emitted
    rep = SI.score_schematic_report(str(sch), spec=spec, lens="eyeball")
    assert rep["ok"] and rep["lens"] == "eyeball"
    diag = corpus_render.diagnose(sch, parse_spec(spec, strict=False))
    assert rep["lex"] == diag["lex"]


def test_the_two_lenses_disagree_on_this_fixture(emitted):
    """Guards against a lens that silently falls back to the other: the flag
    sets differ, so on a fixture with pin-text keepouts the numbers must too."""
    spec, sch = emitted
    prod = SI.score_schematic_report(str(sch), spec=spec, lens="production")["lex"]
    eye = SI.score_schematic_report(str(sch), spec=spec, lens="eyeball")["lex"]
    assert prod != eye, (prod, eye)


def test_unknown_lens_is_a_structured_error(emitted):
    _, sch = emitted
    rep = SI.score_schematic_report(str(sch), lens="reviewer")
    assert rep["ok"] is False and "reviewer" in rep["error"] and "eyeball" in rep["error"]


def test_describe_region_carries_the_lens_and_scores_in_it(emitted):
    spec, sch = emitted
    prod = SI.describe_schematic_region(str(sch), 0, 0, 500, 500, spec=spec)
    eye = SI.describe_schematic_region(str(sch), 0, 0, 500, 500, spec=spec, lens="eyeball")
    assert prod["lens"] == "production" and eye["lens"] == "eyeball"
    # the lens changes the score, not the pool
    assert prod["obstacle_count"] == eye["obstacle_count"]
    kinds = lambda d: sorted(v["kind"] for v in d["violations"])  # noqa: E731
    assert kinds(prod) != kinds(eye)
    # An unknown lens is refused before the region is built — the same
    # structured error as score_schematic_report, not a half-filled result.
    bad = SI.describe_schematic_region(str(sch), 0, 0, 500, 500, lens="reviewer")
    assert bad["ok"] is False
    assert "reviewer" in bad["error"] and "eyeball" in bad["error"]


def test_mcp_tools_expose_and_forward_lens(emitted):
    spec, sch = emitted
    for tool in (tools_authoring.score_schematic, tools_authoring.describe_schematic_region):
        params = inspect.signature(_fn(tool)).parameters
        assert "lens" in params and params["lens"].default == "production", tool
    via_tool = _fn(tools_authoring.score_schematic)(str(sch), spec=spec, lens="eyeball")
    direct = SI.score_schematic_report(str(sch), spec=spec, lens="eyeball")
    assert via_tool["lex"] == direct["lex"] and via_tool["lens"] == "eyeball"
    region = _fn(tools_authoring.describe_schematic_region)(
        str(sch), 0, 0, 500, 500, spec=spec, lens="eyeball")
    assert region["lens"] == "eyeball"
