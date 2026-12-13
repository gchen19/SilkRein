"""Phase 17 T1 — the *pour* recipe grader (DC current-spreading, route-free).

:mod:`.grader` (D6) grades the hot-loop *placement* (loop inductance, companion
proximity); :mod:`.route_grader` (E3) grades the *routed* board. This grades the
recipe's copper **islands** — the datasheet power islands of Fig 39 (VOUT / SW
poured copper, not just a trace) — by the property they actually buy: **DC
current spreading**.

An output island is wide 2-D copper, so the rail's current spreads from the IC
pin to its caps at a far lower resistance than the single (even wide) trace the
router would otherwise lay — lower IR drop and better heat spreading, the boost
output's real layout concern. :func:`analysis.pdn.analyze_pdn` meshes the poured
island and returns that **effective** source→sink resistance (true 2-D spreading,
not a shortest path); the grader compares it against the resistance of the
equivalent straight trace at the recipe's wide-net width. That trace baseline is
**conservative** — a real route detours and the island only widens the gap — so
"island beats trace" is a floor, not a flattering best case.

Route-free + deterministic (the island ties to its own same-layer SMD pads), so
this is the same cheap placement tier as :func:`.grader.grade_recipe_compliance`.

**AC caveat — reported, never gated.** An output island's small plane capacitance
is *anti-resonant* with the bulk output caps: added to the discrete network it
*raises* the high-frequency PDN ``|Z|`` (the ``_generate_pour_zones`` /
power-plane lesson). An output island is a current-handling / thermal feature,
**not** a decoupling one — the discrete output caps own decoupling. The grader
surfaces the plane cap + an ``decoupling_anti_resonant`` flag so a reader doesn't
mistake the island for a decoupling win, but the **gate is DC spreading**, the
island's actual job.

Anti-Goodhart: ``beats_unconstrained`` requires (1) the island to actually
*connect* the IC pin to its caps (reachable — not just copper area), (2) a ground
pour on the physically adjacent layer (a real return under the island, not a
phantom), and (3) a *strictly lower* spreading resistance than the equivalent
trace. Resemblance to the figure is never the test (the sch_gd / RUDY lesson).
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional

from silkroute.analysis.analysis.pdn import COPPER_RHO_OHM_M, DEFAULT_COPPER_THICKNESS_M

from .compiler import _WIDE_INNER_LAYER
from .schema import GROUND_ROLE_ALIASES

# Copper layers top→bottom (verified KiCad-10 order); filtered to the board's
# actual stack to reason about physical layer adjacency. Extended to KiCad's
# 32-copper ceiling (SR-92 session 2) so >6-layer boards sort correctly; the
# ≤6-layer prefix is unchanged.
_STACK_ORDER = ["F.Cu"] + [f"In{i}.Cu" for i in range(1, 31)] + ["B.Cu"]

# Trace-baseline width (mm) when the recipe declares no wide_net for the island
# net — a conservative mid-width single trace (the island still wins handily).
_DEFAULT_TRACE_WIDTH_MM = 0.3
# Per-sink probe current for the spreading solve. Resistance is current-independent
# (linear network), so the value only scales the reported drop, not the R or ratio.
_PROBE_CURRENT_A = 1.0


@dataclass
class IslandGrade:
    net: str
    layers: list[str]
    reachable: bool                              # island connects the IC pin → its caps
    spreading_resistance_mohm: Optional[float]   # worst source→sink R through the island
    trace_resistance_mohm: Optional[float]       # worst equiv straight wide-trace R
    trace_width_mm: float                        # the baseline trace width compared against
    spreading_ratio: Optional[float]             # min over sinks of trace_R / island_R (>1 ⇒ win)
    over_reference_plane: bool                   # GND pour on the physically adjacent layer
    plane_cap_pf: float                          # AC caveat: realised plane capacitance
    decoupling_anti_resonant: bool               # AC caveat: the plane cap RAISES the PDN peak
    note: str = ""


@dataclass
class IslandPourGrade:
    """Pour-level electrical grade of one recipe IC on a placed+poured board."""
    ic_ref: str
    ic_value: str
    islands: list[IslandGrade] = field(default_factory=list)

    @property
    def beats_unconstrained(self) -> bool:
        """The gate: every island connects, sits over a real reference plane, and
        spreads current at strictly lower resistance than the trace it replaces."""
        return bool(self.islands) and all(
            i.reachable and i.over_reference_plane
            and i.spreading_ratio is not None and i.spreading_ratio > 1.0
            for i in self.islands)

    def summary(self) -> dict:
        return {
            "ic": self.ic_ref, "ic_value": self.ic_value,
            "island_nets": [i.net for i in self.islands],
            "beats_unconstrained": self.beats_unconstrained,
            "worst_spreading_ratio": min(
                (i.spreading_ratio for i in self.islands
                 if i.spreading_ratio is not None), default=None),
        }

    def to_dict(self) -> dict:
        return {"ic_ref": self.ic_ref, "ic_value": self.ic_value,
                "summary": self.summary(),
                "beats_unconstrained": self.beats_unconstrained,
                "islands": [asdict(i) for i in self.islands]}


# --- internals -------------------------------------------------------------


def _ground_layers(bound) -> set[str]:
    """Every copper layer the recipe pours a ground net onto."""
    out: set[str] = set()
    for pour, _net in bound.pours:
        if pour.net_role.rsplit("/", 1)[-1].upper() in GROUND_ROLE_ALIASES:
            out.update(pour.layers)
    return out


def _island_pours(bound) -> list[tuple[str, list[str]]]:
    """``(net, layers)`` for every recipe copper island to grade — both the
    explicit island pours (``pours`` with ``shape="island"``, e.g. VOUT) and the
    ``wide_nets`` dropped to a second inner layer (T2 ``inner_layer``, e.g. SW:
    an F.Cu + inner-layer island pair bridged by the via array)."""
    out = [(net, list(pour.layers))
           for pour, net in bound.pours if pour.shape == "island"]
    seen = {net for net, _ in out}
    for w, net in getattr(bound, "wide_nets", []):
        if getattr(w, "inner_layer", False) and net not in seen:
            out.append((net, ["F.Cu", _WIDE_INNER_LAYER]))
            seen.add(net)
    return out


def _adjacent_to_ground(island_layers, ground_layers, board_layers) -> bool:
    """A ground pour on a copper layer physically adjacent (in the stack) to any
    island layer? Filters :data:`_STACK_ORDER` to the board's stack, then checks
    immediate neighbours."""
    stack = [ly for ly in _STACK_ORDER if ly in set(board_layers)]
    idx = {ly: i for i, ly in enumerate(stack)}
    for ly in island_layers:
        i = idx.get(ly)
        if i is None:
            continue
        for j in (i - 1, i + 1):
            if 0 <= j < len(stack) and stack[j] in ground_layers:
                return True
    return False


def _trace_resistance_mohm(length_mm: float, width_mm: float) -> float:
    """DC resistance (mΩ) of a straight copper trace ``length_mm`` long,
    ``width_mm`` wide, 1 oz (``DEFAULT_COPPER_THICKNESS_M``) — the conservative
    baseline the island replaces."""
    if length_mm <= 0 or width_mm <= 0:
        return 0.0
    r_ohm = COPPER_RHO_OHM_M * (length_mm * 1e-3) / (
        width_mm * 1e-3 * DEFAULT_COPPER_THICKNESS_M)
    return r_ohm * 1e3


def _island_source_sinks(bound, circuit, net):
    """``(source (ref,pad), [sink (ref,pad)], trace_width_mm)`` for an island net.

    Source = the IC pad on the net (the recipe's anchor pin); sinks = the recipe's
    companions on that net, at their pad on the net. Width = the recipe's wide_net
    width for the net, else :data:`_DEFAULT_TRACE_WIDTH_MM`."""
    comps = [c for c in bound.companions if c.net == net]
    source_pad = next((c.ic_pin for c in comps if c.ic_pin), None)
    source = (bound.ic_ref, source_pad) if source_pad else None
    sinks = []
    for c in comps:
        pad = _companion_net_pad(circuit, c.ref, net)
        if pad is not None:
            sinks.append((c.ref, pad))
    width = next((w.width_mm for w, n in bound.wide_nets
                  if n == net and w.width_mm), _DEFAULT_TRACE_WIDTH_MM)
    return source, sinks, width


def _companion_net_pad(circuit, ref: str, net: str) -> Optional[str]:
    """The pad number ``ref`` has on ``net`` (mirrors the compiler helper)."""
    for n in circuit.nets:
        if n.name == net:
            for (r, pad) in n.nodes:
                if r == ref:
                    return str(pad)
    return None


def _anti_resonant(pcb_path, net, return_net) -> tuple[float, bool]:
    """``(plane_cap_pf, anti_resonant)`` — does adding the island's plane cap RAISE
    the PDN peak ``|Z|`` (an output island is not a decoupling cap)? Compares the
    AC PDN peak with vs without the plane-cap branch on the island rail."""
    from silkroute.analysis.analysis.ac_pdn import analyze_ac_pdn
    common = dict(v_ripple_v=0.05, i_transient_a=1.0, return_net=return_net)
    with_pc = analyze_ac_pdn(pcb_path, net, include_plane_cap=True, **common)
    if not with_pc.get("ok"):
        return 0.0, False
    without = analyze_ac_pdn(pcb_path, net, include_plane_cap=False, **common)
    cap_f = with_pc["branches"].get("plane_cap_f") or 0.0
    raised = (without.get("ok")
              and with_pc["peak"]["z_ohm"] > without["peak"]["z_ohm"] + 1e-9)
    return cap_f * 1e12, bool(raised)


# --- public API ------------------------------------------------------------


def grade_pour_compliance(
    pcb_path: "str | Path",
    bound,
    circuit,
    *,
    sink_current_a: float = _PROBE_CURRENT_A,
) -> IslandPourGrade:
    """Grade a placed+poured board's recipe **islands** by DC current spreading.

    For each island-shaped pour, runs :func:`~analysis.pdn.analyze_pdn` from the
    IC's pin on the island net to its companion caps and reads the effective 2-D
    spreading resistance, then compares it against the equivalent straight trace
    at the recipe's wide-net width. Records the spreading ratio, whether a ground
    plane sits on the adjacent layer, and the AC plane-cap caveat (anti-resonance).
    Deterministic + route-free — gradeable on the *placed* board.

    SR-3170: an island net the board carries under KiCad's auto-name (SR-2943) is
    analysed under that name (``board_net_names.followed_names``) and reported
    under the spec's.
    """
    from silkroute.analysis.analysis.pdn import _parse_pcb, analyze_pdn

    from ..pcb.board_net_names import followed_names

    grade = IslandPourGrade(ic_ref=bound.ic_ref, ic_value=bound.ic_value)
    islands = _island_pours(bound)
    if not islands:
        return grade

    on_board = followed_names(circuit, pcb_path)
    pcb = _parse_pcb(pcb_path)
    pads = pcb.get("pads", {})
    gnd_layers = _ground_layers(bound)
    return_net = next((net for pour, net in bound.pours
                       if pour.net_role.rsplit("/", 1)[-1].upper() in GROUND_ROLE_ALIASES),
                      "GND")

    for net, layers in islands:
        over_ref = _adjacent_to_ground(layers, gnd_layers, pcb.get("copper_layers", []))
        plane_cap_pf, anti_res = _anti_resonant(pcb_path, on_board.get(net, net),
                                                on_board.get(return_net, return_net))
        source, sinks, width = _island_source_sinks(bound, circuit, net)
        ig = IslandGrade(
            net=net, layers=layers, reachable=False,
            spreading_resistance_mohm=None, trace_resistance_mohm=None,
            trace_width_mm=width, spreading_ratio=None,
            over_reference_plane=over_ref, plane_cap_pf=round(plane_cap_pf, 4),
            decoupling_anti_resonant=anti_res)
        if not source or not sinks:
            ig.note = "no IC pin / companion pads resolved on the island net"
            grade.islands.append(ig)
            continue

        load = {"net": on_board.get(net, net),
                "source": {"ref": source[0], "pad": source[1]},
                "sinks": [{"ref": r, "pad": p, "current_a": sink_current_a}
                          for r, p in sinks]}
        res = analyze_pdn(pcb_path, load)
        src_pad = pads.get((source[0], str(source[1])))
        ratios, isl_rs, trc_rs = [], [], []
        reachable_all = bool(res.get("ok")) and bool(res.get("paths"))
        for path in res.get("paths", []):
            s = path["sink"]
            if not path.get("reachable"):
                reachable_all = False
                continue
            isl_r = path["resistance_mohm"]
            sink_pad = pads.get((s["ref"], str(s["pad"])))
            if src_pad and sink_pad:
                length = math.dist(src_pad.world_at, sink_pad.world_at)
            else:
                length = 0.0
            trc_r = _trace_resistance_mohm(length, width)
            isl_rs.append(isl_r)
            trc_rs.append(trc_r)
            if isl_r > 0:
                ratios.append(trc_r / isl_r)
        ig.reachable = reachable_all
        if isl_rs:
            ig.spreading_resistance_mohm = round(max(isl_rs), 4)
            ig.trace_resistance_mohm = round(max(trc_rs), 4)
            ig.spreading_ratio = round(min(ratios), 3) if ratios else None
        if plane_cap_pf > 0 and not over_ref:
            ig.note = ("plane cap counted from the thinnest dielectric but no GND "
                       "pour is on the adjacent layer — phantom, discounted")
        grade.islands.append(ig)

    return grade
