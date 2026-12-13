"""SR-100 — bias_subcircuit_spec: the bias-network descriptor emitted as real
``build_project`` parts.

The session-3 descriptor (``_bias_network``) records the divider policy; this
gate proves the emission turns it into a buildable spec fragment:

- unbuffered: R_top / R_bottom / decouple C wired parent → node → GND, the
  node net named after the rail, values ratio-exact against the descriptor;
- buffered: a unity-gain op-amp (OUT tied to −IN, +IN on the ``_SET`` divider
  node, single-supply off the parent) drives the rail net, plus a V+ bypass;
- the merged spec is accepted by ``parse_spec`` (strict) and builds an
  ERC-clean project end-to-end (the completeness gate).
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.authoring.power_synthesis import (
    bias_subcircuit_spec,
    synthesize_power_tree,
)


def _bias_rail(v_bias: float, i_load: float, v_source: float = 5.0) -> dict:
    parts = [{
        "ref": "U9", "value": "OPA333",
        "supply_spec": {"rails": [{
            "name": "VMID", "v_nom": v_bias, "role": "bias",
            "i_quiescent_a": i_load, "i_active_a": 0.0,
        }]},
    }]
    r = synthesize_power_tree(
        parts, {"name": "+5V", "v_nom": v_source, "regulated": True},
        verify=False)
    (rail,) = [x for x in r["rails"] if "bias_network" in x]
    return rail


def _net(frag: dict, name: str) -> list:
    (n,) = [n for n in frag["nets"] if n["name"] == name]
    return n["nodes"]


class TestUnbufferedEmission:
    def test_three_parts_wired_parent_node_gnd(self):
        rail = _bias_rail(2.5, 1e-7)
        assert not rail["bias_network"]["buffer_required"]
        frag = bias_subcircuit_spec(rail)
        assert len(frag["parts"]) == 3
        refs = {p["ref"] for p in frag["parts"]}
        assert refs == {"R_2V5_T", "R_2V5_B", "C_2V5"}
        # node net carries the RAIL name — consumers connect by name.
        node = _net(frag, rail["name"])
        assert sorted(map(tuple, node)) == [
            ("C_2V5", "1"), ("R_2V5_B", "1"), ("R_2V5_T", "2")]
        assert _net(frag, "+5V") == [["R_2V5_T", "1"]]
        assert sorted(map(tuple, _net(frag, "GND"))) == [
            ("C_2V5", "2"), ("R_2V5_B", "2")]

    def test_values_are_descriptor_exact(self):
        rail = _bias_rail(2.5, 1e-7)
        frag = bias_subcircuit_spec(rail)
        by_ref = {p["ref"]: p for p in frag["parts"]}
        # equal 20k legs for Vcc/2 off the 40k policy total
        assert by_ref["R_2V5_T"]["value"] == "20k"
        assert by_ref["R_2V5_B"]["value"] == "20k"
        assert by_ref["C_2V5"]["value"].endswith("F")

    def test_asymmetric_ratio(self):
        rail = _bias_rail(1.0, 1e-7)
        frag = bias_subcircuit_spec(rail)
        by_ref = {p["ref"]: p for p in frag["parts"]}
        bn = rail["bias_network"]
        # 1.0/5.0 = 0.2 → bottom 8k, top 32k of the 40k total
        assert by_ref[[r for r in by_ref if r.endswith("_B")][0]][
            "value"] == "8k"
        assert by_ref[[r for r in by_ref if r.endswith("_T")][0]][
            "value"] == "32k"
        assert bn["ratio"] == pytest.approx(0.2)

    def test_rejects_rail_without_descriptor(self):
        with pytest.raises(ValueError, match="bias_network"):
            bias_subcircuit_spec({"name": "X"})


class TestBufferedEmission:
    def test_unity_buffer_topology(self):
        # 5 mA draw >> the ~0.125 mA divider current → buffer_required.
        rail = _bias_rail(2.5, 5e-3)
        bn = rail["bias_network"]
        assert bn["buffer_required"]
        frag = bias_subcircuit_spec(rail)
        refs = {p["ref"] for p in frag["parts"]}
        assert refs == {"R_2V5_T", "R_2V5_B", "C_2V5", "U_2V5", "C_2V5_VP"}
        # divider sets the _SET node; the buffer's +IN hangs there
        set_net = _net(frag, f"{rail['name']}_SET")
        assert ["U_2V5", "3"] in set_net
        # rail net = op-amp OUT tied to −IN (unity gain)
        out = _net(frag, rail["name"])
        assert sorted(map(tuple, out)) == [("U_2V5", "1"), ("U_2V5", "2")]
        # single-supply: V+ on the parent (with bypass), V− on GND
        parent = _net(frag, "+5V")
        assert ["U_2V5", "8"] in parent and ["C_2V5_VP", "1"] in parent
        gnd = _net(frag, "GND")
        assert ["U_2V5", "4"] in gnd and ["C_2V5_VP", "2"] in gnd

    def test_unbuffered_emits_no_opamp(self):
        rail = _bias_rail(2.5, 1e-7)
        frag = bias_subcircuit_spec(rail)
        assert not any(p["ref"].startswith("U_") for p in frag["parts"])
        assert all(n["name"] != f"{rail['name']}_SET" for n in frag["nets"])


class TestBuildIntegration:
    def _merged_spec(self, rail: dict) -> dict:
        frag = bias_subcircuit_spec(rail)
        # a consumer hanging off the bias net, so the rail net has a load
        parts = frag["parts"] + [{
            "ref": "Rload", "value": "100k", "symbol": "Device:R",
            "footprint": "0402", "subsystem": "bias", "sheet": "main",
            "purpose": "Bias consumer stand-in.",
        }]
        nets = [dict(n) for n in frag["nets"]]
        (rail_net,) = [n for n in nets if n["name"] == rail["name"]]
        rail_net["nodes"] = rail_net["nodes"] + [["Rload", "1"]]
        (gnd,) = [n for n in nets if n["name"] == "GND"]
        gnd["nodes"] = gnd["nodes"] + [["Rload", "2"]]
        return {"parts": parts, "nets": nets}

    def test_fragment_parses_as_spec(self):
        from kicad_mcp.authoring.pcb_writer import parse_spec
        for i_load in (1e-7, 5e-3):
            rail = _bias_rail(2.5, i_load)
            circuit = parse_spec(self._merged_spec(rail), strict=True)
            assert {p.ref for p in circuit.parts} >= {"R_2V5_T", "R_2V5_B"}

    def test_build_project_erc_clean(self, tmp_path: Path):
        """The completeness gate: the emitted sub-circuit builds a real
        project and passes ERC with no errors (unbuffered and buffered)."""
        from kicad_mcp.authoring import build_project
        from kicad_mcp.cli import KiCadCli

        cli = KiCadCli()
        for label, i_load in (("plain", 1e-7), ("buffered", 5e-3)):
            rail = _bias_rail(2.5, i_load)
            out = tmp_path / label
            res = build_project(self._merged_spec(rail), out,
                                project_name=f"bias_{label}")
            assert res["ok"], res
            erc = cli.erc(Path(res["files"]["sch"]),
                          report_path=out / "erc.json")
            assert erc.returncode == 0, erc.stderr
            violations = [v for sheet in erc.report.get("sheets", [])
                          for v in sheet.get("violations", [])]
            errors = [v for v in violations if v["severity"] == "error"]
            assert not errors, (
                f"{label}: ERC errors: {[v['type'] for v in errors]}")
