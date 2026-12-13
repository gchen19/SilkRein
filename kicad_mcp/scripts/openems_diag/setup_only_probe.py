"""Setup-only probe: build the EXACT solver mesh, create the FDTD operator
(no timestepping), and report which primitives get dropped.

The cheapest sanity check in the toolkit (~40 s on a solar-class region,
~100× cheaper than a solve): "Unused primitive" lines on the SIGNAL net mean
the excitation or launch copper never reached the operator. Caveat (measured,
SR-288): unused-primitive warnings on abutting same-property polys are
cell-attribution noise, not missing copper — verify electrically (td_probe)
before believing them.

Parameterized (issue SR-301 scope 2); bare invocation = the SR-288 solar gate net.
"""
import re
from collections import Counter
from pathlib import Path

from _common import plan_and_ports, probe_parser

parser = probe_parser(__doc__)
parser.add_argument("--work-dir", default=None,
                    help="where probe.log goes; yours, kept "
                         "(default: a scratch dir removed on exit)")
parser.add_argument("--keep", action="store_true",
                    help="keep the fallback work dir")
args = parser.parse_args()

from kicad_mcp.openems.health import _redirect_fds_to
from kicad_mcp.openems.run import _prepare_sim
from kicad_mcp.scratch_dir import KEEP_HINT, out_dir_or_scratch

setup = plan_and_ports(args)
plan = setup["plan"]
prep = _prepare_sim(
    setup["pcb"], setup["ports"], signal_layer="F.Cu",
    ref_layer=args.ref_layer, driven_port=0, f_max_hz=args.f_max,
    lambda_frac=plan["lambda_frac"], resolution_mm=plan["resolution_mm"],
    air_margin_mm=5.0, boundary="MUR", end_criteria=1e-4, nr_timesteps=100,
    mesh_override=plan["mesh_lines"], mesh_keep=plan["mesh_keep"],
    min_gap_mm=plan["min_gap_mm"], max_cells=12_000_000,
    region_mm=setup["region"], draw_pads=setup["draw_pads"],
    stitch_crop_nets=setup["stitch"])
assert prep["ok"], prep

# The log is what a human reads after the Counter — so its retention is stated
# either way, never a silent keep (SR-885).
path = out_dir_or_scratch(args.work_dir, prefix="kicad_mcp_setup_probe_",
                          keep=args.keep or None)
kept = args.work_dir is not None or args.keep
log = Path(path) / "probe.log"
with _redirect_fds_to(log):
    prep["fdtd"].Run(str(path), cleanup=False, setup_only=True)
text = log.read_text(errors="replace")
unused = re.findall(
    r"Unused primitive \(type: (\w+)\) detected in property: (\S+)!", text)
sig_token = re.sub(r"[^0-9A-Za-z]+", "_", args.net).strip("_")[-24:]
print("cells:", prep["mesh_summary"]["estimated_cells"],
      "stitch:", bool(setup["stitch"]))
print(Counter(unused))
sig_drops = [u for u in unused if sig_token and sig_token in u[1]]
print(f"signal-net drops ({sig_token}):", len(sig_drops))
print("port excite mentions:", len(re.findall(r"port", text)))
print("log:", log, "" if kept else KEEP_HINT)
