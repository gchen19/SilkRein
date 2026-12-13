# Layout rules derived from classification

## `Ground` class

- track width: **0.4 mm** · clearance: **0.15 mm** · via Ø/drill: **0.6/0.3 mm**

| Net | Why |
|-----|-----|
| `GND` | ground net — wider track for copper pour integrity |

## `Power` class

- track width: **0.3 mm** · clearance: **0.15 mm** · via Ø/drill: **0.6/0.3 mm**

| Net | Why |
|-----|-----|
| `/VIN` | power rail |
| `/VOUT` | power rail |

## `Default` class

- track width: **0.2 mm** · clearance: **0.15 mm** · via Ø/drill: **0.6/0.3 mm**

_(catch-all — no explicit assignments)_

_Summary: 4 nets · 1 ground · 0 high-current power · 2 power · 0 USB diff · 0 diff-pair · 1 default · 0 skipped._