"""Time-domain connectivity probe: exact solver model, short run, watch the
port voltages. A connected through-line shows a pulse at the far port a
propagation delay after the excitation peak; a broken one shows nothing
(and a shorted one, a giant reflection at the driven port).

~4 min on a solar-class region — the mid-price probe between the setup-only
check (~40 s) and a full solve (~30 min).

Parameterized (issue SR-301 scope 2); bare invocation = the SR-288 solar gate net.
"""
from pathlib import Path

import numpy as np

from _common import plan_and_ports, probe_parser

parser = probe_parser(__doc__)
parser.add_argument("--nrts", type=int, default=25000,
                    help="timesteps (EndCriteria disabled — fixed window)")
parser.add_argument("--work-dir", default=None,
                    help="where engine.log + port_ut_* go; yours, kept "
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
    air_margin_mm=5.0, boundary="MUR", end_criteria=0, nr_timesteps=args.nrts,
    mesh_override=plan["mesh_lines"], mesh_keep=plan["mesh_keep"],
    min_gap_mm=plan["min_gap_mm"], max_cells=12_000_000,
    region_mm=setup["region"], draw_pads=setup["draw_pads"],
    stitch_crop_nets=setup["stitch"])
assert prep["ok"], prep

# port_ut_* are read below; the dir survives only if you say so (SR-885).
path = out_dir_or_scratch(args.work_dir, prefix="kicad_mcp_td_probe_",
                          keep=args.keep or None)
kept = args.work_dir is not None or args.keep
with _redirect_fds_to(Path(path) / "engine.log"):
    prep["fdtd"].Run(str(path), cleanup=False, verbose=0)

for n in range(1, len(setup["ports"]) + 1):
    d = np.loadtxt(Path(path) / f"port_ut_{n}", comments="%")
    t, u = d[:, 0], d[:, 1]
    pk = np.argmax(np.abs(u))
    print(f"stitch={bool(setup['stitch'])} port{n}: "
          f"|u|max {abs(u[pk]):.4g} V at t={t[pk] * 1e12:.1f} ps "
          f"(last t {t[-1] * 1e12:.0f} ps), "
          f"tail|u|mean {np.abs(u[-200:]).mean():.3g}")
print("sim:", path, "" if kept else KEEP_HINT)
