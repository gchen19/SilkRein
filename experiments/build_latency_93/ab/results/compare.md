
### golden: 101 builds

| variant | passes | Δ passes | CPU s | Δ CPU s | builds run | builds with trials | trials | sheets changed | combos changed |
|---|---|---|---|---|---|---|---|---|---|
| base | 3138 | +0 | 29266 | -0 | 101 | 14 | 490 | 0  | 0 |
| skip_prior | 3111 | -27 | 29737 | +471 | 14 | 14 | 490 | 0  | 0 |

Per build with trials in any run (passes / trials):

| build | base | skip_prior | sheet = base? |
|---|---|---|---|
| i2c_bidir_ports | 98 / 64 | 81 / 64 | = = |
| i2c_pullup_pair | 54 / 32 | 44 / 32 | = = |
| lm2662 | 58 / 22 | 58 / 22 | = = |
| lmr33630 | 252 / 32 | 252 / 32 | = = |
| lt3045 | 87 / 32 | 87 / 32 | = = |
| max38641 | 208 / 16 | 208 / 16 | = = |
| mcu_decoupling_congestion | 133 / 16 | 133 / 16 | = = |
| opamp_difference | 49 / 16 | 49 / 16 | = = |
| tps25810 | 77 / 24 | 77 / 24 | = = |
| tps546c23 | 135 / 16 | 135 / 16 | = = |
| tps546c25 | 184 / 64 | 184 / 64 | = = |
| tps56a37 | 148 / 48 | 148 / 48 | = = |
| tps59124 | 221 / 64 | 221 / 64 | = = |
| tps61088 | 144 / 44 | 144 / 44 | = = |

### panel: 16 builds

| variant | passes | Δ passes | CPU s | Δ CPU s | builds run | builds with trials | trials | sheets changed | combos changed |
|---|---|---|---|---|---|---|---|---|---|
| base | 1893 | +0 | 17198 | +0 | 16 | 3 | 106 | 0  | 0 |
| skip_prior | 1639 | -254 | 14389 | -2809 | 5 | 3 | 106 | 0  | 0 |

Per build with trials in any run (passes / trials):

| build | base | skip_prior | sheet = base? |
|---|---|---|---|
| connector_constrained#1 | 693 / 62 | 439 / 62 | = = |
| respin_change_request#0 | 126 / 16 | 126 / 16 | = = |
| respin_change_request#1 | 370 / 28 | 370 / 28 | = = |

Base vs committed goldens: sheet match 101/101, combo match 101/101; errors []
