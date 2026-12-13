# openEMS cheap diagnostics (issues SR-288 / SR-301)

Purpose-built probes that cracked the thin-trace launch-fidelity residue —
each ~100× cheaper than a full solve. Parameterized since SR-301: every probe
takes `--pcb --net --ref-nets --f-max --ref-layer --anchor --margin/--region
--stitch`; **bare invocation = the SR-288 solar gate net** (solar_charger
`MCU_LPUART_TX`), preserving the original behavior. Run with the repo venv:
`.venv/bin/python <script> [args]`.

The durable product form of the connectivity check is
`kicad_mcp.openems.diagnose.check_rasterized_connectivity` (and
`preflight=True` on `simulate_ports` / `simulate_net` /
`rf_net_sparams`) — these scripts remain the hands-on versions.

* `setup_only_probe.py` (~40 s) — builds the EXACT solver mesh + FDTD
  operator, no timestepping; prints which primitives the engine dropped.
  Gotcha: "Unused primitive" on abutting same-property polys is
  cell-attribution noise, not missing copper — verify electrically before
  believing it.
* `pec_connectivity.py` (~40 s) — the product gate as a CLI: setup-only run
  with `debug_PEC`, union-find over the Yee-edge graph, answers "signal
  connected port-to-port?" and "signal galvanically shorted to a reference
  net?", localizing bridge edges on failure (exit code 1). This is what
  proved the trace was rasterization-shorted to the coplanar pour at bend
  wedges + launch pads in every SR-91/SR-288 run. `--vtp <PEC_dump.vtp>` parses
  an existing dump offline (VTK PolyData, base64+zlib appended; header and
  data are SEPARATE b64 chunks).
* `td_probe.py [--nrts N]` (~4 min at 25k timesteps) — port voltage time
  series: a connected through-line shows a far-port pulse comparable to
  port-1 arriving ~one transit later; 3.5 % vs 70 % is what separated
  "trace broken" from "launch blocked by the grounded pour".

Full trail: `design/openems_thin_trace_launch_2026-07-17.md`.
