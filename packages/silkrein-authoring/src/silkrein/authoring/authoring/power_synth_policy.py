"""Policy constants: headroom, efficiency, LDO, thermal and bias-divider defaults.

Split out of :mod:`power_synthesis` (SR-1667); re-exported there.
"""
from __future__ import annotations

# ---------------------------------------------------------------------------
# Policy constants (each overridable where noted)
# ---------------------------------------------------------------------------

# Headroom applied to the summed load current before sizing the regulator:
# I_budget = I_load · (1 + headroom). 30% covers the datasheet typ→max
# spread (~15%), transient peaks the flat Iq/I_active split doesn't model,
# and end-of-life drift. Overridable per call (``headroom=``).
DEFAULT_HEADROOM_FRACTION = 0.30

# LDO acceptance floor on efficiency η = Vout/Vin. Below this, at meaningful
# current, a switcher is preferred (digital) or a switcher pre-regulator is
# inserted ahead of the LDO (analog-clean). Overridable (``efficiency_floor=``).
DEFAULT_EFFICIENCY_FLOOR = 0.60

# Efficiency only matters when the current is meaningful — an always-on 5 mA
# housekeeping rail at 40% efficiency wastes single-digit milliwatts and does
# not justify a switcher's parts count. Below this current the efficiency
# floor is waived (thermal limits still apply).
EFFICIENCY_CURRENT_THRESHOLD_A = 0.05

# Worst-case dropout assumed feasible for a modern LDO. The source's *minimum*
# voltage must clear Vout by at least this much or the LDO row is infeasible.
LDO_DROPOUT_V = 0.3

# Typical LDO ground/quiescent current added to the pass current when chaining
# stage input currents. Second-order but kept explicit so totals are honest.
LDO_GROUND_CURRENT_A = 0.002

# Input margin given to a post-regulation LDO by its switcher pre-stage:
# pre-rail = Vout + this. 1.0 V clears dropout with PSRR headroom while
# keeping the LDO's dissipation (= margin · I) small by construction.
POST_LDO_INPUT_MARGIN_V = 1.0

# Thermal model for the LDO dissipation check: P_max = (Tj_max − Ta) / θJA,
# derated. θJA values are typical for the package on a two-layer board with
# the vendor-recommended copper (JEDEC-ish); the derating absorbs the gap
# between JEDEC boards and real ones. All overridable via ``policy`` if a
# future caller needs it — for now they are module policy.
T_JUNCTION_MAX_C = 125.0
# Air around the board when the caller gives no ``ambient_c``.
T_AMBIENT_C = 50.0
THERMAL_DERATING = 0.70

# (package, θJA °C/W) ordered smallest → largest. The selector picks the
# smallest package whose derated limit covers the computed dissipation.
PACKAGE_THERMAL_TABLE: list[tuple[str, float]] = [
    ("SOT-23-5", 220.0),   # derated limit ≈ 0.24 W
    ("SOT-89", 105.0),     # ≈ 0.50 W
    ("SOT-223", 62.0),     # ≈ 0.85 W
    ("TO-252", 50.0),      # (DPAK, with copper pour) ≈ 1.05 W
    ("TO-263", 30.0),      # (D2PAK) ≈ 1.75 W
]

# Documented typical efficiencies used to chain stage input currents and to
# report switcher losses for thermal sizing. Mid-load numbers: one constant per
# topology, so the loss can be understated by half (TI's TPS62840 curve reads
# 82 % at 3.6 V to 1.8 V, 700 mA: 0.28 W of loss, where 0.90 gives 0.14 W).
# That is why a switcher's loss is reported as not checked (#587).
SWITCHER_EFFICIENCY: dict[str, float] = {
    "buck": 0.90,
    "boost": 0.85,
    "buck_boost": 0.85,
    "inverting": 0.80,
}

# Noise bar written into analog-clean regulator requirements.
ANALOG_NOISE_UVRMS_MAX = 50.0
ANALOG_PSRR_1KHZ_DB_MIN = 60.0

# --- mid-supply bias-divider policy (session 3, SR-100) ---
# A ``role="bias"`` rail is a mid-supply reference node (classically Vcc/2 for
# single-supply op-amps), synthesized as a passive two-resistor divider off a
# parent rail rather than a regulator. Total divider resistance: high enough
# that the divider's own current draw is a rounding error on the parent rail,
# low enough that the mid-supply node isn't an absurdly high-impedance point.
# 40 kΩ (→ 20 kΩ per leg for Vcc/2) is the textbook default. Overridable.
BIAS_DIVIDER_TOTAL_OHMS = 40000.0
# Decoupling cap corner: the cap and the divider's Thévenin resistance form a
# first-order low-pass, f_c = 1/(2π·R_th·C). A low corner (stated here) makes
# the mid-supply node a stiff AC ground. C = 1/(2π·R_th·f_c). Overridable.
BIAS_DECOUPLE_CORNER_HZ = 100.0
# Buffer trigger: a resistive divider can only source/sink a small fraction of
# its own standing current before the mid-supply node sags out of tolerance.
# When the consumer DC draw exceeds this fraction of the divider current the
# descriptor sets ``buffer_required`` — a unity-gain op-amp buffer is then
# needed (its emission is out of scope for this slice; the flag is the hook).
BIAS_LOAD_CURRENT_FRACTION = 0.01

_RAIL_ROLES = frozenset({"digital", "analog", "core", "io", "reference", "bias"})

# Default availability block for emitted part requirements (SR-89 interchange).
_DEFAULT_AVAILABILITY = {"min_stock": 100, "lifecycle": "active"}


def package_usable_w(theta_ja: float, ambient_c: float = T_AMBIENT_C) -> float:
    """Derated continuous dissipation for a package: derate·(Tj_max−Ta)/θJA."""
    return THERMAL_DERATING * (T_JUNCTION_MAX_C - ambient_c) / theta_ja


def junction_c(p_w: float, theta_ja: float, ambient_c: float = T_AMBIENT_C) -> float:
    """Estimated junction temperature with θJA raised by the same derating, so
    a loss at :func:`package_usable_w` reads exactly ``T_JUNCTION_MAX_C``."""
    return ambient_c + p_w * theta_ja / THERMAL_DERATING
