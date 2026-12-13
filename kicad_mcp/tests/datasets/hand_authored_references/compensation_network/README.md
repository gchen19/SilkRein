# compensation_network

Type-II loop compensation (SR-405) — the R+C hanging off an externally compensated
regulator's `COMP` pin. See `spec.json`'s `_comment` for the full contract.

**The fixture deliberately carries BOTH halves of an arbitration test:**

| parts | shape | who must claim it |
|---|---|---|
| `R1` / `C1` | `COMP -> Rc -> COMP_RC -> Cc -> GND` | `compensation_network` |
| `R2` / `C2` | `VSENSE -> R -> AIN -> C -> GND` | `rc_lowpass` |

The two are **structurally identical**. The only difference is the degree of the
middle node: `COMP_RC` has degree 2 (it holds `R1` and `C1` and nothing else — a
genuinely dangling node), while `AIN` has degree 3 because `U1.2` sits on it and
the filtered signal actually drives something.

That is why the negative control lives in this fixture rather than a separate one:
the discriminator is a *relative* property, and a fixture containing only the
positive case cannot demonstrate it.

`U1` pin map: 1 = COMP, 2 = VSNS (AIN), 3 = VIN, 4 = GND.
