# kicad_mcp performance baseline

Project: `solar_charger` (10 tools timed).
Generated: 2026-04-22T15:57:06.

Budget formula: `max(2.0 s, 3.0 × baseline)`.
Regenerate with `UPDATE_PERF_BASELINE=1 pytest tests/test_perf_baseline.py`.

| Tool | Baseline (s) | Budget (s) | Notes |
|------|-------------:|-----------:|-------|
| `build_enable_tree` | 0.000 | 2.000 | |
| `build_power_tree` | 0.438 | 2.000 | |
| `check_floating_control_pins` | 0.000 | 2.000 | |
| `check_voltage_mismatch` | 0.000 | 2.000 | |
| `derive_layout_rules` | 0.000 | 2.000 | |
| `describe_project` | 0.454 | 2.000 | |
| `diff_boards` | 0.539 | 2.000 | |
| `enhanced_erc_report` | 0.000 | 2.000 | |
| `netgraph_annotate` | 0.436 | 2.000 | |
| `verify` | 3.636 | 10.907 | |
