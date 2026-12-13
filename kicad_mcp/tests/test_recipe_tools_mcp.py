"""SR-1232 — the two recipe MCP tools: ``extract_layout_recipe`` (agent-as-VLM payload
path is hermetic; the live path degrades to ok=False without a key) and
``register_layout_recipe`` (validates, derives only for a rule-less recipe, refuses to
overwrite, reports transcribed vs derived counts)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb.toys import RECIPE_BUCK
from kicad_mcp.tools import recipes as tools_recipes

PDF = Path("/tmp/scratch"
           "/2744c931-a146-4dbf-a703-71b3cabc6ab7/scratchpad/tps62130/tps62130.pdf")


@pytest.fixture
def library(tmp_path, monkeypatch):
    from kicad_mcp.authoring.recipes import schema
    monkeypatch.setattr(schema, "_LIBRARY_DIR", tmp_path)
    return tmp_path


def _payload():
    return {"part_value_regex": "^TOYBUCK$", "figure_type": "labelled",
            "pin_map": {"VIN": "1", "SW": "2", "PGND": "3", "BOOT": "5"},
            "companions": [{"net_role": "VIN", "role": "decouple", "side_hint": "W",
                            "max_dist_mm": 1.0, "gnd_stitch": True},
                           {"net_role": "SW", "role": "inductor", "side_hint": "N"}],
            "pours": [{"net_role": "PGND"}], "currents": {"VIN": 2.0}, "notes": "toy"}


def test_extract_with_payload_is_hermetic(tmp_path):
    pdf = PDF if PDF.exists() else tmp_path / "x.pdf"
    if not PDF.exists():
        pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
    r = tools_recipes.extract_layout_recipe(str(pdf), "TOYBUCK", payload=_payload())
    assert r["ok"], r
    assert r["model"] == "agent-payload" and r["tokens"] == {"input": 0, "output": 0}
    rec = r["recipe"]
    assert rec["part_match"] == {"value_regex": "^TOYBUCK$"}
    assert rec["pin_map"]["SW"] == "2"
    hints = [(c["net_role"], c.get("side_hint")) for c in rec["companions"]]
    assert hints == [("VIN", "W"), ("SW", "N")]
    assert "layout_considerations" not in rec        # a draft never claims a § it did not read


def test_extract_drops_side_hints_for_unlabelled_figure(tmp_path):
    pdf = tmp_path / "x.pdf"
    pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
    p = _payload()
    p["figure_type"] = "artwork"
    r = tools_recipes.extract_layout_recipe(str(pdf), "TOYBUCK", payload=p)
    assert r["ok"] and all("side_hint" not in c for c in r["recipe"]["companions"])


def test_extract_without_payload_or_key_degrades(tmp_path, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    pdf = tmp_path / "x.pdf"
    pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
    r = tools_recipes.extract_layout_recipe(str(pdf), "TOYBUCK")
    assert r["ok"] is False and r["error"] and "payload=" in r["hint"]


def test_extract_missing_pdf():
    r = tools_recipes.extract_layout_recipe("/nonexistent/x.pdf", "X")
    assert r["ok"] is False and "no such PDF" in r["error"]


def test_register_rule_less_recipe_derives_and_reports(library):
    rec = {k: v for k, v in RECIPE_BUCK.items() if k != "layout_considerations"}
    r = tools_recipes.register_layout_recipe(rec, "toy_buck_x")
    assert r["ok"], r
    assert r["n_transcribed"] == 0 and r["n_derived"] == r["derived_added"] >= 1
    written = json.loads((library / "toy_buck_x.json").read_text())
    assert all(c.get("derived") for c in written["layout_considerations"])
    real_lib = Path(__file__).parents[1] / ("../packages/silkroute-layout/src/"
                                            "silkroute/layout/authoring/recipes/library")
    assert not (real_lib / "toy_buck_x.json").exists()


def test_register_transcribed_recipe_is_left_alone_and_refuses_overwrite(library):
    r = tools_recipes.register_layout_recipe(dict(RECIPE_BUCK), "toy_buck_y")
    assert r["ok"] and r["n_transcribed"] == len(RECIPE_BUCK["layout_considerations"])
    assert r["n_derived"] == 0 and any("derivation skipped" in w for w in r["warnings"])
    again = tools_recipes.register_layout_recipe(dict(RECIPE_BUCK), "toy_buck_y")
    assert again["ok"] is False and "overwrite=True" in again["error"]
    forced = tools_recipes.register_layout_recipe(dict(RECIPE_BUCK), "toy_buck_y", overwrite=True)
    assert forced["ok"]


def test_register_flags_a_transcribed_rule_without_a_cite(library):
    rec = json.loads(json.dumps(RECIPE_BUCK))
    rec["layout_considerations"][0].pop("cite", None)
    r = tools_recipes.register_layout_recipe(rec, "toy_buck_z")
    assert r["ok"] and any("has no cite" in w for w in r["warnings"])


def test_register_rejects_bad_schema_and_bad_name(library):
    assert tools_recipes.register_layout_recipe({"companions": [{}]}, "bad")["ok"] is False
    assert tools_recipes.register_layout_recipe(dict(RECIPE_BUCK), "sub/dir")["ok"] is False


def test_library_has_tps62130_with_ten_transcribed_rules():
    p = Path(__file__).parents[1] / ("../packages/silkroute-layout/src/"
                                     "silkroute/layout/authoring/recipes/library/tps62130.json")
    d = json.loads(p.read_text())
    assert d["part_match"]["value_regex"] == "TPS6213[0-3]"
    rules = d["layout_considerations"]
    assert len(rules) == 10 and all(c.get("cite") and not c.get("derived") for c in rules)
    assert d.get("split_cap_roles_by_value") is True
