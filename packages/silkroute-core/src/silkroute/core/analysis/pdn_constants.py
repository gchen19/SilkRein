"""Physics constants, IPC-2221 / IPC-2152 curve-fit coefficients and solver defaults.

Split out of :mod:`pdn` (SR-1666); re-exported there.
"""
from __future__ import annotations

# --- physics constants -----------------------------------------------------

# Bulk copper resistivity at the 20 °C reference (Ω·m). Reference value for
# annealed copper; copper_rho_at() scales it to other operating temperatures.
COPPER_RHO_OHM_M = 1.72e-8

# Temperature coefficient of resistance for annealed copper: ρ rises 0.393 %
# per °C above the 20 °C reference (standard IPC/IEC value, α₂₀ = 0.00393 /°C).
COPPER_ALPHA_PER_C = 0.00393

# Reference temperature (°C) at which COPPER_RHO_OHM_M is defined.
COPPER_RHO_REF_TEMP_C = 20.0


def copper_rho_at(temp_c: float) -> float:
    """Copper resistivity (Ω·m) at ``temp_c``.

    ``ρ(T) = ρ₂₀·(1 + α·(T − 20))`` with α = 0.00393 /°C — the standard linear
    model for annealed copper near room temperature. At the 20 °C reference this
    returns ``COPPER_RHO_OHM_M`` exactly, so every resistance computed with the
    default ``temp_c=20.0`` is byte-identical to the temperature-agnostic path.
    """
    return COPPER_RHO_OHM_M * (1.0 + COPPER_ALPHA_PER_C * (temp_c - COPPER_RHO_REF_TEMP_C))


# Default copper thickness if the caller doesn't specify: 1 oz per sq ft
# (standard for JLCPCB / OSH Park / most hobby fabs) ≈ 35 µm.
DEFAULT_COPPER_THICKNESS_M = 35e-6

# IPC-2221 current-carrying-capacity curve fit: I = k · ΔT^0.44 · A^0.725,
# with I in amps, ΔT in °C above ambient, and cross-section A in mils². The
# constant k derates the conductor for cooling: outer (external) layers radiate
# + convect freely (0.048); inner layers are buried in dielectric and run hotter
# for the same current (0.024). This is the universally-implemented closed form
# (its successor IPC-2152 is chart-based with board-material correction factors
# and has no single equation); we label results as IPC-2221 accordingly.
_IPC2221_K_EXTERNAL = 0.048
_IPC2221_K_INTERNAL = 0.024
_IPC2221_DT_EXP = 0.44
_IPC2221_AREA_EXP = 0.725

# --- IPC-2152 curve fit (opt-in; 2009 replacement for IPC-2221) ------------
#
# IPC-2152 ("Standard for Determining Current Carrying Capacity in Printed
# Board Design", 2009) replaced IPC-2221's single conservative curve fit with a
# family of nomographs that account for copper weight, conductor location
# (internal vs external), and — critically — the *thermal conductivity* of the
# surrounding board + substrate, which IPC-2221 ignored entirely. There is no
# single closed form in the standard itself; it is read off charts.
#
# We use Douglas Brooks & Johannes Adam's published digitization of the
# IPC-2152 universal chart (Brooks & Adam, "Who Were Preece and Onderdonk and
# Why Should We Care?" and the companion *PCB Design Magazine* / UltraCAD work,
# "Trace Currents and Temperatures Revisited", 2015–2017; the same fit is used
# in their ADAM thermal-simulation cross-checks). Their reduced universal-chart
# form keeps the IPC-2221 *shape* I = k·ΔT^b·A^c but re-fits the constants to
# the IPC-2152 data measured on a thermally representative board, then applies a
# board-thermal-conductivity correction factor read off the standard's Fig. 5-x
# nomograph (linearized about the reference air/FR-4 case).
#
#   I = K2152 · ΔT^b2152 · A^c2152 · f_loc · f_kboard
#
# with A in mils² (cross-section). The exponents below reproduce the universal
# chart to within the spread of the published digitizations (≈ ±10–15 % on
# current for a given ΔT over 1–10 oz copper, 10–100 °C rise). This is an
# APPROXIMATION of a chart-based standard: treat it as "IPC-2152-informed,"
# good for relative ranking and a less-conservative external-trace bound than
# IPC-2221 — not a substitute for the nomographs on a thermal sign-off.
#
# Reference board thermal conductivity the universal chart was characterized on
# (FR-4-dominated stack-up, still air): IPC-2152 normalizes to ~20 W/m·K
# effective in-plane (the chart's "universal" baseline). Boards with metal core
# / heavy planes / thick copper conduct better → carry more current; the
# correction factor f_kboard scales with sqrt(k_board / k_ref), the standard's
# nomograph being very nearly a square-root relationship in this regime.
_IPC2152_K = 0.065            # universal-chart amplitude (external baseline)
_IPC2152_DT_EXP = 0.45        # ΔT exponent (≈ IPC-2221's 0.44; chart is flatter)
_IPC2152_AREA_EXP = 0.69      # area exponent (chart rolls off vs 2221's 0.725)
# Location factor: external (surface, free convection) is the universal-chart
# baseline (1.0); internal conductors run hotter for the same current, so they
# carry LESS — IPC-2152 shows internal ≈ 0.6× the external current for matched
# ΔT (vs IPC-2221's harsher 0.5×). Encoded as a current-derate multiplier.
_IPC2152_F_EXTERNAL = 1.0
_IPC2152_F_INTERNAL = 0.60
# Baseline board thermal conductivity (W/m·K) the universal chart is normalized
# to, and the sqrt-law correction exponent for f_kboard.
_IPC2152_K_BOARD_REF_W_MK = 20.0
_IPC2152_KBOARD_EXP = 0.5

# 1 mil = 0.0254 mm. Cross-section + width conversions go through this.
_MM_PER_MIL = 0.0254

# Default allowable conductor temperature rise above ambient for the ampacity
# check. 10 °C is the common conservative target; 20–30 °C is also seen on
# power planes that can tolerate the heat.
DEFAULT_ALLOWED_TEMP_RISE_C = 10.0

# Per-via resistance. A standard 0.3 mm drill / 0.6 mm pad via with 25 µm
# barrel plating measures ~0.5 mΩ DC; tighter tolerances on fab processes
# can push this down to 0.1 mΩ but 0.5 mΩ is the IPC-2152 conservative
# default and matches what signal-integrity folklore uses. Used as the fallback
# when a via's drill geometry isn't on the board.
DEFAULT_VIA_RESISTANCE_OHM = 0.5e-3

# Electroplated barrel thickness for a finished via (25 µm / 1 mil is the
# IPC-6012 Class 2 minimum and the common fab default). Used to compute a via's
# DC barrel resistance + copper cross-section from its drill diameter.
DEFAULT_VIA_PLATING_UM = 25.0

# Fallback board thickness (mm) when the .kicad_pcb omits (general (thickness)).
_DEFAULT_BOARD_THICKNESS_MM = 1.6

# Position quantization for node equality in the conductor graph. Floating-
# point save/load through KiCad can introduce sub-nm noise on coordinates
# that were grid-aligned; round to 1 µm so track endpoints that *should*
# match in the netlist actually collapse to the same graph node.
_POS_QUANTUM_MM = 0.001

# Tolerance for pad-to-graph-node snapping. Tracks usually terminate on pad
# centers but can float up to a few grid steps off when the router
# breaks out. 0.5 mm covers every pad pitch we target + router breakout.
_PAD_SNAP_TOL_MM = 0.5

# Default copper-pour mesh resolution. The zone's copper (its fills, else its
# outline — #238) is discretized into a
# square grid at this spacing; each 4-neighbor edge carries the sheet
# resistance (the grid constant cancels for a square mesh, so resolution only
# affects how finely point-contact current-spreading is captured, not the
# rectangular edge-to-edge answer).
_DEFAULT_ZONE_RESOLUTION_MM = 1.0

# Cap on mesh nodes across every pour-layer of one net. The solve is a sparse
# LU now (#239) — measured on solar_charger's 4-layer GND fill: 20.7 k nodes in
# 0.05 s (the dense solve it replaced took 27 s), 82 k in 0.26 s, 329 k in
# 0.9 s. What costs at that size is building the networkx graph and meshing the
# fills (3 s at 82 k, 14 s at 329 k) and its memory, so the cap is set where a
# solve stays within a few seconds. It was 2,500 under the dense O(N³) solve,
# which coarsened a multi-layer plane to ~2 mm.
_MAX_MESH_NODES = 250_000

# Adaptive refinement of a filled-copper mesh (#239): when the grid broke a fill
# island apart and a terminal reads as cut off, the mesh is rebuilt at half the
# step — not below this floor, and not once this much time has gone on meshing.
_MIN_ZONE_RESOLUTION_MM = 0.25
_ZONE_REFINE_BUDGET_S = 10.0

# How far a track / via / pad may sit from a *filled* pour island and still be
# tied to it (#238). A thermal-relief via or pad sits in a hole of the fill
# and reaches the copper through spokes far narrower than the mesh grid: the
# hole is the default 0.5 mm thermal gap plus slack for the via annulus. A pad
# adds half its diagonal on top. An outline basis needs no reach — the outline
# spans every hole — and gets none.
_FILL_STITCH_TOL_MM = 1.0

# Resistance of the stitch edge that ties a track/via/pad node to the nearest
# pour-mesh node. Physically this is the thermal-spoke / direct-connect link;
# 0.1 µΩ is negligible against any real copper path but keeps the graph
# Laplacian non-singular (a true 0 Ω short → infinite conductance).
_PLANE_STITCH_OHM = 1e-7


def copper_t_for_layer(copper_thickness_m, layer: str) -> float:
    """Copper thickness (m) of ``layer``: ``copper_thickness_m`` is one number
    for every layer, or a per-layer map read off the board's stackup (SR-2554,
    :func:`kicad_mcp.analysis.board_stackup.copper_thickness_map_m`). A layer
    the map does not name reads 1 oz."""
    if isinstance(copper_thickness_m, dict):
        return copper_thickness_m.get(layer, DEFAULT_COPPER_THICKNESS_M)
    return copper_thickness_m
