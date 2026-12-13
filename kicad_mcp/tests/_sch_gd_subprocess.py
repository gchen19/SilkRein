"""Fingerprint the sch_gd pipeline output for each hand-authored fixture.

Run as a subprocess by ``test_pipeline_is_deterministic_across_hash_seeds`` with a
pinned ``PYTHONHASHSEED`` so determinism can be checked across seeds (the seed only
takes effect at interpreter start). For every corpus fixture it fingerprints the
core ``run_on_spec`` placement + net-render; for the densest fixture it also
fingerprints ``run_on_spec`` under the opt-in placement levers (the extra code paths
``select_best_levers`` would exercise). Prints one ``<key> <md5>`` line per check so
a regression names the offending board. (Leading underscore keeps pytest from
collecting this file.)

Usage: ``python tests/_sch_gd_subprocess.py``  → one ``<key> <md5>`` line each.
"""
import hashlib
import json
import sys
from pathlib import Path

from kicad_mcp.authoring.sch_gd.glue import run_on_spec

_FIXTURES = Path(__file__).parent / "datasets" / "hand_authored_references"

# The full scorecard/scaffold corpus (matches test_sch_gd_scorecard._FIXTURES).
_CORPUS = [
    "bq25622_charger", "crystal_load_caps", "crystal_rotated",
    "dual_ldo_power_tree", "four_sided_chip", "mcu_quad_decoupling",
    "opamp_inverter", "signal_bus_crossing",
]

# Opt-in placement levers — the extra code paths select_best_levers drives. Probed
# on the densest fixture only (these are the heaviest builds): all four levers in two
# combos so a hash-order leak in any lever path surfaces, without a full corpus×lever
# sweep (that runs ~6 min/seed).
_LEVER_PROBE_FIXTURE = "mcu_quad_decoupling"
_LEVER_COMBOS = (
    {"decap_anchor": True, "align_decaps": True},
    {"power_avoid_wires": True, "joint_power_annotation": True},
)


def _fingerprint(r) -> str:
    pos = sorted((k, round(v[0][0], 3), round(v[0][1], 3), v[1])
                 for k, v in r.positions.items())
    nets = sorted(r.net_render.items())
    return hashlib.md5((str(pos) + "|" + str(nets)).encode()).hexdigest()


def _spec(fixture: str):
    path = _FIXTURES / fixture / "spec.json"
    return json.loads(path.read_text()) if path.exists() else None


def main() -> None:
    for fixture in _CORPUS:
        spec = _spec(fixture)
        if spec is None:
            continue
        print(f"{fixture} {_fingerprint(run_on_spec(spec))}")
    spec = _spec(_LEVER_PROBE_FIXTURE)
    if spec is not None:
        for i, combo in enumerate(_LEVER_COMBOS):
            print(f"{_LEVER_PROBE_FIXTURE}#lever{i} "
                  f"{_fingerprint(run_on_spec(spec, **combo))}")


if __name__ == "__main__":
    main()
