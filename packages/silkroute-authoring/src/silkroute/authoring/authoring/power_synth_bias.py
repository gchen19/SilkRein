"""Mid-supply bias divider (SR-100): descriptor and sub-circuit emission.

Split out of :mod:`power_synthesis` (SR-1667); re-exported there.
"""
from __future__ import annotations

import math
import re

from silkroute.authoring.authoring.power_synth_policy import (
    BIAS_DECOUPLE_CORNER_HZ,
    BIAS_DIVIDER_TOTAL_OHMS,
    BIAS_LOAD_CURRENT_FRACTION,
)

# ---------------------------------------------------------------------------
# Mid-supply bias divider (session 3, SR-100): descriptor, not a regulator
# ---------------------------------------------------------------------------

def _bias_network(
    rail: dict,
    parent_rail: dict,
    *,
    total_ohms: float = BIAS_DIVIDER_TOTAL_OHMS,
    corner_hz: float = BIAS_DECOUPLE_CORNER_HZ,
    load_current_fraction: float = BIAS_LOAD_CURRENT_FRACTION,
) -> dict:
    """Two-resistor divider descriptor for a ``role="bias"`` mid-supply rail.

    Textbook mid-supply reference: R_top (parent → node) and R_bottom
    (node → GND) set the DC level, a cap decouples the node. Formulas:

    * ratio ``R_bottom/(R_top+R_bottom) = V_target/V_parent`` — equal legs
      for the Vcc/2 case. The total resistance is fixed by policy; the two
      legs follow from the ratio, so the node voltage is exact.
    * divider standing current ``I_div = V_parent / (R_top+R_bottom)``.
    * decoupling cap sized to a stated RC corner against the divider's
      Thévenin resistance ``R_th = R_top‖R_bottom``: ``C = 1/(2π·R_th·f_c)``.
    * ``buffer_required`` toggles True once the consumer DC draw exceeds
      ``load_current_fraction`` of ``I_div`` — past that a resistive divider
      sags out of tolerance and a unity-gain op-amp buffer is required (that
      buffered sub-circuit is deferred; the flag is the hook).

    Descriptor only — no op-amp buffer is emitted here.
    """
    v_target = float(rail["v_target"])
    v_parent = float(parent_rail["v_nom"])
    if v_parent <= 0:
        raise ValueError(
            f"bias rail {rail['name']!r}: parent rail voltage {v_parent} V "
            "must be positive")
    if not (0.0 < v_target < v_parent):
        raise ValueError(
            f"bias rail {rail['name']!r}: target {v_target} V must lie "
            f"strictly between 0 and the parent {v_parent} V — a resistive "
            "divider can only step down")

    ratio = v_target / v_parent
    r_bottom = ratio * total_ohms          # node → GND
    r_top = total_ohms - r_bottom          # parent → node
    i_div = v_parent / total_ohms
    r_th = (r_top * r_bottom) / total_ohms  # R_top ‖ R_bottom
    c_decouple = 1.0 / (2.0 * math.pi * r_th * corner_hz)

    i_load = rail["budget"]["i_load_a"]
    buffer_threshold = load_current_fraction * i_div
    buffer_required = i_load > buffer_threshold

    rationale = [
        f"role=bias mid-supply rail → passive resistive divider off "
        f"{parent_rail['name']} (no regulator)",
        f"ratio R_bottom/(R_top+R_bottom) = {v_target:.3f}/{v_parent:.3f} = "
        f"{ratio:.4f}; total {total_ohms:.0f} Ω → R_top {r_top:.1f} Ω, "
        f"R_bottom {r_bottom:.1f} Ω"
        + (" (equal legs: Vcc/2)" if abs(ratio - 0.5) < 1e-9 else ""),
        f"divider current I_div = {v_parent:.3f} V / {total_ohms:.0f} Ω = "
        f"{i_div * 1e3:.4f} mA",
        f"decouple cap C = 1/(2π·R_th·f_c), R_th = {r_th:.1f} Ω, "
        f"f_c = {corner_hz:.1f} Hz → {c_decouple * 1e6:.4f} µF",
        (f"buffer required: consumer draw {i_load * 1e3:.4f} mA > "
         f"{load_current_fraction:.1%} of I_div "
         f"({buffer_threshold * 1e3:.4f} mA) — a unity-gain op-amp buffer is "
         "needed (deferred; descriptor sets the flag)")
        if buffer_required else
        (f"no buffer: consumer draw {i_load * 1e3:.4f} mA ≤ "
         f"{load_current_fraction:.1%} of I_div "
         f"({buffer_threshold * 1e3:.4f} mA) — divider drives the node "
         "directly"),
    ]
    return {
        "kind": "resistive_divider",
        "for_rail": rail["name"],
        "parent_rail": parent_rail["name"],
        "v_parent": v_parent,
        "v_target": v_target,
        "ratio": round(ratio, 6),
        "r_top_ohms": round(r_top, 3),
        "r_bottom_ohms": round(r_bottom, 3),
        "r_total_ohms": round(total_ohms, 3),
        "r_thevenin_ohms": round(r_th, 3),
        "i_divider_a": round(i_div, 9),
        "c_decouple_f": c_decouple,
        "decouple_corner_hz": corner_hz,
        "i_load_a": round(i_load, 9),
        "buffer_current_fraction": load_current_fraction,
        "buffer_threshold_a": round(buffer_threshold, 9),
        "buffer_required": buffer_required,
        "rationale": rationale,
    }

# The buffered bias rail's op-amp symbol (#191). Its value defaults to LM358,
# so the symbol is LM358 too: gate A carries the buffer (1=OUT, 2=-IN, 3=+IN,
# 4=V-, 8=V+) and the unused gate B shows as ERC ``missing_unit`` /
# ``missing_input_pin`` warnings, as on the hand-authored LM358 references. The
# filter synthesizers use a single op-amp instead (``GENERIC_OPAMP_SYMBOL``).
BIAS_OPAMP_SYMBOL = "Amplifier_Operational:LM358"


# --- bias sub-circuit emission (SR-100: descriptor → build_project parts) -----

def _fmt_ohms(ohms: float) -> str:
    """Engineering-notation resistor value string ("50k", "220", "1.2M")."""
    for div, suffix in ((1e6, "M"), (1e3, "k"), (1.0, "")):
        if ohms >= div:
            v = ohms / div
            s = f"{v:.4g}".rstrip("0").rstrip(".") if "." in f"{v:.4g}" else f"{v:.4g}"
            return f"{s}{suffix}"
    return f"{ohms:.4g}"


def _fmt_farads(farads: float) -> str:
    """Engineering-notation capacitor value string ("100nF", "3.2uF")."""
    for div, suffix in ((1.0, "F"), (1e-3, "mF"), (1e-6, "uF"), (1e-9, "nF"),
                        (1e-12, "pF")):
        if farads >= div:
            v = farads / div
            s = f"{v:.4g}".rstrip("0").rstrip(".") if "." in f"{v:.4g}" else f"{v:.4g}"
            return f"{s}{suffix}"
    return f"{farads:.4g}F"


def bias_subcircuit_spec(rail: dict, *, opamp_value: str = "LM358") -> dict:
    """Emit the ``bias_network`` descriptor as a ``build_project`` spec
    fragment — the SR-100 slice that turns the session-3 descriptor into real
    parts (``{"parts": [...], "nets": [...]}``, mergeable into a project
    spec and accepted by :func:`..pcb_writer.parse_spec`).

    Unbuffered (``buffer_required=False``): the textbook three parts —
    R_top (parent → node), R_bottom (node → GND), decoupling C on the node.
    The bias NET carries ``rail["name"]`` so downstream consumers connect by
    name.

    Buffered: the divider sets ``<name>_SET`` and a unity-gain op-amp
    (OUT tied to −IN, +IN on the divider node, supplied from the parent
    rail) drives the ``<name>`` net, plus a V+ bypass cap. The op-amp part is
    ``Amplifier_Operational:LM358`` gate A (1=OUT, 2=−IN, 3=+IN, 4=V−, 8=V+),
    matching its default value and the hand-authored op-amp references, so
    the op-amp motifs can recognize it (#191).

    Values are the descriptor's policy-exact numbers, not E-series parts —
    snapping to purchasable values is SR-89's job (``triage_parts``), and a
    ratio-exact divider is the honest input to that step.

    Refs are namespaced by the rail name; merging two different bias rails
    into one spec cannot collide.
    """
    bn = rail.get("bias_network")
    if not bn or bn.get("kind") != "resistive_divider":
        raise ValueError(
            f"rail {rail.get('name')!r} carries no resistive_divider "
            "bias_network descriptor (role='bias' rails only)")

    name = str(bn["for_rail"])
    parent = str(bn["parent_rail"])
    # Refs must stay clean identifiers; rail NAMES keep their +/- ("+2V5"
    # is a fine net name, "R_+2V5_T" is not a fine ref).
    ref_tag = re.sub(r"[^A-Za-z0-9]", "", name) or "BIAS"
    r_top = _fmt_ohms(float(bn["r_top_ohms"]))
    r_bottom = _fmt_ohms(float(bn["r_bottom_ohms"]))
    c_dec = _fmt_farads(float(bn["c_decouple_f"]))
    buffered = bool(bn["buffer_required"])

    node_net = f"{name}_SET" if buffered else name
    parts: list[dict] = [
        {
            "ref": f"R_{ref_tag}_T", "value": r_top, "symbol": "Device:R",
            "footprint": "0402", "subsystem": "bias", "sheet": "main",
            "purpose": (f"Bias divider top leg: {parent} -> {node_net} "
                        f"({bn['v_target']:.3f} V from {bn['v_parent']:.3f} V)."),
        },
        {
            "ref": f"R_{ref_tag}_B", "value": r_bottom, "symbol": "Device:R",
            "footprint": "0402", "subsystem": "bias", "sheet": "main",
            "purpose": f"Bias divider bottom leg: {node_net} -> GND.",
        },
        {
            "ref": f"C_{ref_tag}", "value": c_dec, "symbol": "Device:C",
            "footprint": "0402", "subsystem": "bias", "sheet": "main",
            "purpose": (f"Bias node decoupling: RC corner "
                        f"{bn['decouple_corner_hz']:.0f} Hz against "
                        f"R_th = {bn['r_thevenin_ohms']:.0f} ohm."),
        },
    ]
    nets: list[dict] = [
        {"name": parent, "nodes": [[f"R_{ref_tag}_T", "1"]]},
        {"name": node_net, "nodes": [
            [f"R_{ref_tag}_T", "2"], [f"R_{ref_tag}_B", "1"], [f"C_{ref_tag}", "1"]]},
        {"name": "GND", "nodes": [[f"R_{ref_tag}_B", "2"], [f"C_{ref_tag}", "2"]]},
    ]

    if buffered:
        u = f"U_{ref_tag}"
        cvp = f"C_{ref_tag}_VP"
        parts += [
            {
                "ref": u, "value": opamp_value,
                "symbol": BIAS_OPAMP_SYMBOL, "footprint": "SOIC-8",
                "subsystem": "bias", "sheet": "main",
                "purpose": (f"Unity-gain buffer for the {name} bias node: "
                            "consumer draw exceeds the divider's stiffness "
                            "(descriptor buffer_required). Pin 1=OUT, 2=-IN, "
                            "3=+IN, 4=V-, 8=V+; only those five used."),
            },
            {
                "ref": cvp, "value": "100nF", "symbol": "Device:C",
                "footprint": "0402", "subsystem": "bias", "sheet": "main",
                "purpose": f"V+ supply bypass for {u} (pin 8).",
            },
        ]
        nets[0]["nodes"].append([u, "8"])           # parent also feeds V+
        nets[1]["nodes"].append([u, "3"])           # divider node -> +IN
        nets[2]["nodes"].append([u, "4"])           # V- to GND (single supply)
        nets[2]["nodes"].append([cvp, "2"])
        nets += [
            {"name": name, "nodes": [[u, "1"], [u, "2"]]},   # OUT tied to -IN
        ]
        # bypass cap hangs on the parent rail
        nets[0]["nodes"].append([cvp, "1"])

    return {"parts": parts, "nets": nets}
