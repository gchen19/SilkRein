"""SR-1438 — ``sch_gd_levers`` is REACHABLE from the MCP ``build_project`` tool.

SR-1155 (PR SR-1291) added the seam to ``project_builder.build_project``,
``build_sch``, ``build_multi_sheet_project`` and ``_build_sch_via_sch_gd`` and
stopped one seam short of the MCP tool — so the demo-regen canary's
pic_programmer cell (recorded WITH ``{"interior_pin_labels": true}``, HARD 9->3
on the eyeball lens) was a number no agent driving the server could reproduce.
Same "built but unreachable" class as SR-708 (``lever_budget_seconds``) and SR-1010
(``place_intent``); this file mirrors ``test_sch_gd_708_budget_reachable.py``.

Three contracts:

* **reachable** — the MCP tool has the parameter, default ``None``, and a pinned
  lever arrives at ``run_on_spec`` verbatim;
* **inert by default** — the MCP tool's emit with the parameter omitted, with
  ``None``, and with ``{}`` are byte-identical (the call shape stays BARE, which
  is what keeps the unbudgeted combo memo);
* **validated at the boundary** — an unknown lever name returns a structured
  ``{ok: False, reason}`` naming the valid set, single-sourced from the
  pipeline's own ``_run_once`` signature (via ``gd_bridge.known_lever_names``),
  instead of a ``TypeError`` from inside.
"""
from __future__ import annotations

import inspect
import json
from pathlib import Path

import kicad_mcp.authoring.sch.gd_bridge as gd_bridge
import kicad_mcp.authoring.sch_gd.glue as glue
import kicad_mcp.tools.authoring as tools_authoring
from kicad_mcp.authoring.project_builder import build_project as lib_build_project

_FX = Path(__file__).resolve().parent / "datasets" / "hand_authored_references"
_SMALL = "opamp_inverter"   # 5 parts; the cheapest sch_gd build in the corpus

_mcp_build_project = (tools_authoring.build_project.fn
                      if hasattr(tools_authoring.build_project, "fn")
                      else tools_authoring.build_project)


def _spec(name: str = _SMALL) -> dict:
    return json.loads((_FX / name / "spec.json").read_text())


def _spy_run_on_spec(monkeypatch):
    seen: list[dict] = []
    real = glue.run_on_spec

    def spy(spec, **kwargs):
        seen.append(dict(kwargs))
        return real(spec, **kwargs)

    monkeypatch.setattr(glue, "run_on_spec", spy)
    return seen


def _sch(res: dict) -> Path:
    return Path(res["files"]["sch"])


# --- reachable ----------------------------------------------------------------

def test_mcp_build_project_exposes_sch_gd_levers_with_a_none_default():
    params = inspect.signature(_mcp_build_project).parameters
    assert "sch_gd_levers" in params, "the SR-1155 seam never reached the MCP tool"
    assert params["sch_gd_levers"].default is None


def test_a_pinned_lever_reaches_run_on_spec_from_the_mcp_tool(tmp_path, monkeypatch):
    seen = _spy_run_on_spec(monkeypatch)
    res = _mcp_build_project(_spec(), str(tmp_path), project_name="p", engine="sch_gd",
                             sch_gd_levers={"port_labels": True})
    assert res["ok"], res
    assert seen == [{"port_labels": True}], seen
    sel = res["lever_selection"]
    assert sel["reason"] == "explicit_levers" and sel["combo"] == {"port_labels": True}


def test_mcp_pinned_emit_equals_the_library_pinned_emit(tmp_path):
    """The tool adds nothing of its own: same lever, same bytes as the library
    seam the canary records with. Same STEM in two dirs (the sheet UUID is
    derived from the stem)."""
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    a = _mcp_build_project(_spec(), str(tmp_path / "a"), project_name="p", engine="sch_gd",
                           preserve_edits=False, sch_gd_levers={"port_labels": True})
    b = lib_build_project(_spec(), tmp_path / "b", project_name="p", engine="sch_gd",
                          preserve_edits=False, sch_gd_levers={"port_labels": True})
    assert _sch(a).read_bytes() == _sch(b).read_bytes()


# --- inert by default -----------------------------------------------------------

def test_default_keeps_the_run_on_spec_call_bare(tmp_path, monkeypatch):
    seen = _spy_run_on_spec(monkeypatch)
    _mcp_build_project(_spec(), str(tmp_path), project_name="p", engine="sch_gd")
    assert seen == [{}], seen


def test_omitted_none_and_empty_emit_identical_bytes(tmp_path):
    outs = []
    for i, kw in enumerate(({}, {"sch_gd_levers": None}, {"sch_gd_levers": {}})):
        d = tmp_path / str(i)
        d.mkdir()
        res = _mcp_build_project(_spec(), str(d), project_name="p", engine="sch_gd",
                                 preserve_edits=False, **kw)
        assert res["ok"], res
        outs.append(_sch(res).read_bytes())
    assert outs[0] == outs[1] == outs[2]


# --- validated at the boundary --------------------------------------------------

def test_known_lever_names_is_the_run_once_signature():
    names = gd_bridge.known_lever_names()
    for lever in ("interior_pin_labels", "port_labels", "wire_net_names",
                  "decap_anchor", "align_decaps", "label_outward_justify"):
        assert lever in names, lever
    for plumbing in ("spec", "diag", "pinned_refs", "hex_label_nets", "do_score",
                     "_orient_overrides", "_declash_seed"):
        assert plumbing not in names, plumbing
    assert names <= set(inspect.signature(glue._run_once).parameters)


def test_an_unknown_lever_is_refused_structurally_not_with_a_type_error(tmp_path):
    res = _mcp_build_project(_spec(), str(tmp_path), project_name="p", engine="sch_gd",
                             sch_gd_levers={"interior_pin_lables": True})
    assert res["ok"] is False
    assert "interior_pin_lables" in res["reason"]
    assert "interior_pin_labels" in res["reason"], "the refusal must name the valid set"
    assert not list(tmp_path.iterdir()), "a refused build must write nothing"
