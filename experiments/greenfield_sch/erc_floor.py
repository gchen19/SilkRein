"""ERC + netlist-completeness FLOOR — the connectivity gate the clutter/oracle floors are
blind to. For each fixture: build (auto_build_best) → serialize → run REAL `kicad-cli sch erc`
+ netlist-equivalence (harness.electrical) → assert against a DEBT ledger.

WHY THIS EXISTS: clutter_floor / oracle_floor measure label/value clutter + floater coverage,
NOT connectivity. On 2026-06-21 all four real solar clusters passed those floors while being
ERC-broken (islanded/mis-wired parts, netlist != spec). ERC clean + netlist_ok is the
COMPLETENESS bar; this floor enforces it. See feedback: ERC is the completeness gate.

Ledger semantics (ratchet, may only IMPROVE):
  - synthetic fixtures MUST be complete: unconnected=0, shorts=0, netlist_ok=True.
  - the real clusters are CURRENTLY ERC-broken (recogniser/placer coverage gaps); their debt is
    pinned so it can only shrink. A cluster reaching unconnected=0/shorts=0/netlist_ok=True is
    the real "cluster complete" milestone.

Run from kicad_mcp/ (spawns kicad-cli per fixture — slower than the geometric floors):
    .venv/bin/python ../experiments/greenfield_sch/erc_floor.py
"""
from __future__ import annotations

import importlib.util
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch_gd._util import _catalog_for
from kicad_mcp.authoring.sch_gd.serialize import serialize
from kicad_mcp.authoring.sch_gd.verification import golden

import auto
from harness import electrical

SER_KW = dict(paper="A4", center_on_page=True, relocate_crossing_stubs=True,
              horizontal_fields=True)

SYNTH = ["i2c_bidir_ports", "mcu_quad_decoupling", "crystal_load_caps",
         "regulator_with_fb_and_indicator", "mosfet_gate_drive", "opamp_inverter",
         "powertree"]
CLUSTERS = ["cluster_u2", "cluster_u3", "cluster_u4", "cluster_u5"]

# DEBT (unconnected, shorts, netlist_ok) per fixture. Synthetics must be complete; clusters
# carry their current ERC breakage as a ratcheted debt (may only improve). Filled from the
# first measured run; tighten an entry when a recogniser/placer fix clears it.
DEBT = {
    "i2c_bidir_ports":                 {"unconnected": 0, "shorts": 0, "netlist_ok": True},
    "mcu_quad_decoupling":             {"unconnected": 0, "shorts": 0, "netlist_ok": True},
    "crystal_load_caps":               {"unconnected": 0, "shorts": 0, "netlist_ok": True},
    "regulator_with_fb_and_indicator": {"unconnected": 0, "shorts": 0, "netlist_ok": True},
    "mosfet_gate_drive":               {"unconnected": 0, "shorts": 0, "netlist_ok": True},
    "opamp_inverter":                  {"unconnected": 0, "shorts": 0, "netlist_ok": True},
    "powertree":                       {"unconnected": 0, "shorts": 0, "netlist_ok": True},
    # u2: NETLIST-WHOLE. T-junction serializer fix bonded the boost inductor rail-end (L2.2);
    # the dedupe split-at-load-bearing-point fix (K3) then bonded C10 (the 2nd +VSYS input
    # decap, whose deduped feed used to orphan its rail pin midspan). Residual unconn=1 is a
    # cosmetic 0.0635mm sliver wire (serialize artifact, present pre-K1, netlist unaffected).
    # u2: COMPLETE. unconn 1→0 — the exit-port labeller names the BQ's degree-1 IC signal pins
    # (the off-cluster exits), so the former cosmetic dangling stub now reads as a named exit.
    "cluster_u2": {"unconnected": 0, "shorts": 0, "netlist_ok": True},
    # u3: NETLIST-WHOLE. unconn 7→1 — the exit-port labeller names the BQ's degree-1 IC pins
    # (VBUS/PMID/SW/SCL/SDA/INT = off-cluster exits) instead of leaving bare stubs (KiCad counted
    # each as unconnected). Residual unconn=1 is J7 (the DNP connector's other pad). NB the
    # netlist-WHOLE measure-and-choose now vetoes the radial-fan variant whose nets MERGED (the
    # production lex didn't penalise those shorts), so the clean spread variant is always chosen.
    "cluster_u3": {"unconnected": 1, "shorts": 0, "netlist_ok": True},
    # u4: NETLIST-WHOLE & COMPLETE. control_cap now placed in the spread path (C23 EN decap was
    # dropped on the early-return), and the rail_r_pin fix wired R12's reversed RSEL/GND pads.
    "cluster_u4": {"unconnected": 0, "shorts": 0, "netlist_ok": True},
    # u5: COMPLETE. unconn 2→0 — the exit-port labeller names CC1/CC2 (the off-cluster USB-C
    # connector exits) instead of bare stubs (the two pins KiCad counted as unconnected). D4 (the
    # FAULT indicator LED, now in-cluster) is wired R27→D4→+3V0 and bound to the FAULT pin by the
    # TPS25810_FAULT_N label — stays netlist-whole.
    "cluster_u5": {"unconnected": 0, "shorts": 0, "netlist_ok": True},
}


def _spec(fx):
    if fx == "powertree":
        from build_powertree import make_spec
        return make_spec()
    if fx.startswith("cluster_"):
        from _validate_solar_clusters_2026_06_20 import build_subspec  # not importable (dash)
        return build_subspec(fx)[0]
    return golden.load_spec(fx)


def _erc(spec):
    cat = _catalog_for(parse_spec(spec, strict=False), spec.get("_lib_symbols", {}))
    geom, parts, _unh, _used = auto.auto_build_best(spec, cat)
    with tempfile.TemporaryDirectory() as td:
        sch = Path(td) / "p.kicad_sch"
        sch.write_text(serialize(geom, parts, cat, **SER_KW))
        e = electrical(sch, spec, Path(td), "p")
    return {"unconnected": e["unconnected"], "shorts": e["shorts"], "netlist_ok": e["netlist_ok"]}


def main():
    p = Path(__file__).resolve().parent / "_validate_solar_clusters_2026-06-20.py"
    spec = importlib.util.spec_from_file_location("_validate_solar_clusters_2026_06_20", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    sys.modules["_validate_solar_clusters_2026_06_20"] = mod

    print("=== ERC + netlist COMPLETENESS floor (debt may only improve) ===")
    fails = []
    for fx in SYNTH + CLUSTERS:
        got = _erc(_spec(fx))
        debt = DEBT[fx]
        complete = got["unconnected"] == 0 and got["shorts"] == 0 and got["netlist_ok"]
        mark = "COMPLETE" if complete else "broken  "
        print(f"  {fx:34s} unconn={got['unconnected']:<2} shorts={got['shorts']:<2} "
              f"netlist_ok={str(got['netlist_ok']):5}  [{mark}]  debt={debt}")
        # ratchet: measured may not be WORSE than debt on any axis
        if got["unconnected"] > debt["unconnected"]:
            fails.append(f"{fx}: unconnected {got['unconnected']} > {debt['unconnected']}")
        if got["shorts"] > debt["shorts"]:
            fails.append(f"{fx}: shorts {got['shorts']} > {debt['shorts']}")
        if debt["netlist_ok"] and not got["netlist_ok"]:
            fails.append(f"{fx}: netlist_ok regressed True->False")

    n_complete = sum(
        1 for fx in SYNTH + CLUSTERS
        if DEBT[fx]["unconnected"] == 0 and DEBT[fx]["shorts"] == 0 and DEBT[fx]["netlist_ok"]
    )
    print(f"\n  complete: {n_complete}/{len(SYNTH)+len(CLUSTERS)}  "
          f"(clusters broken: {sum(1 for c in CLUSTERS if not DEBT[c]['netlist_ok'])}/{len(CLUSTERS)})")
    if fails:
        print("\nERC FLOOR FAILED (connectivity regressed):")
        for f in fails:
            print("  -", f)
        sys.exit(1)
    print("\nERC FLOOR OK (no connectivity regression; cluster debt unchanged)")


if __name__ == "__main__":
    main()
