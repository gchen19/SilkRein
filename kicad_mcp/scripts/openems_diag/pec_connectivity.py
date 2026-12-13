"""PEC rasterized-connectivity gate, CLI form (issue SR-301 scope 2).

Runs the product gate — :func:`kicad_mcp.openems.diagnose.
check_rasterized_connectivity` — on the exact solver mesh: signal net
port-to-port connected, signal NOT connected to any reference net, bridge
localization on failure. ~40 s on a solar-class region; this is the check
whose absence cost four ~30 min solves in SR-288.

Pass ``--vtp`` to only parse an existing ``PEC_dump.vtp`` and print its
graph stats (the offline half of the original toolkit).

Bare invocation = the SR-288 solar gate net.
"""
import json

from _common import plan_and_ports, probe_parser

parser = probe_parser(__doc__)
parser.add_argument("--vtp", default=None,
                    help="parse this existing PEC_dump.vtp and exit")
args = parser.parse_args()

if args.vtp:
    from kicad_mcp.openems.diagnose import parse_pec_dump, pec_component_labels

    dump = parse_pec_dump(args.vtp)
    labels = pec_component_labels(len(dump["points_mm"]), dump["edges"])
    import numpy as np
    n_comp = len(np.unique(labels))
    print(f"points {len(dump['points_mm'])}  edges {len(dump['edges'])}  "
          f"components {n_comp}")
    raise SystemExit(0)

from kicad_mcp.openems.diagnose import check_rasterized_connectivity

setup = plan_and_ports(args)
plan = setup["plan"]
r = check_rasterized_connectivity(
    setup["pcb"], args.net, ref_nets=tuple(args.ref_nets),
    ports=setup["ports"], anchor=args.anchor, ref_layer=args.ref_layer,
    f_max_hz=args.f_max, resolution_mm=plan["resolution_mm"],
    mesh_override=plan["mesh_lines"], mesh_keep=plan["mesh_keep"],
    min_gap_mm=plan["min_gap_mm"], region_mm=setup["region"],
    draw_pads=setup["draw_pads"], stitch_crop_nets=setup["stitch"])
print(json.dumps({k: v for k, v in r.items() if k not in ("mesh",)},
                 indent=1, default=str))
raise SystemExit(0 if r.get("ok") and r.get("passed") else 1)
