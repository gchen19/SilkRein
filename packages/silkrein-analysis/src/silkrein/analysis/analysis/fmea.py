"""FMEA table SKELETON (SR-2592) — OPTIONAL; a worksheet to fill in, not an
assessment.

One row per populated part x generic failure mode for its class. The only
column this module fills with content is the **local effect**, and only where
it follows mechanically from the netlist: which nets a short joins, which rail
a decoupling capacitor's short collapses and who is on that rail, which enable
pin loses its pull-up, which rail goes away when its regulator stops. Where the
effect depends on what the circuit is *for* (a drifting resistor, a stuck
output of an MCU), ``local_effect`` stays empty and ``effect_basis`` says
``not_derived``.

**Severity, occurrence and detection are blank, and there is no RPN.** They
are engineering judgments about the product and its use; a tool that typed
them in would be manufacturing an assessment. Next-level and end effects are
blank for the same reason.

The mode lists are generic part-class modes (open / short / drift / stuck …).
They are NOT failure-mode distributions: no mode ratios (alpha) from FMD-97 or
MIL-HDBK-338 are applied, and the list per class is a starting set the
engineer extends.
"""
from __future__ import annotations

from silkrein.analysis.analysis.connector_protection import _is_dnp
from silkrein.analysis.analysis.enable_tree import build_enable_tree
from silkrein.analysis.analysis.held_pins import BUCKETS
from silkrein.analysis.analysis.power_tree import build_power_tree
from silkrein.analysis.analysis.reliability import (
    _class_of_category,
    _natural,
    check_declarations,
    classify_part,
    declared_category,
)

#: part class -> generic failure modes, in table order.
FAILURE_MODES: dict[str, tuple[str, ...]] = {
    "resistor": ("open", "short", "drift"),
    "capacitor": ("short", "open", "drift"),
    "inductor": ("open", "short"),
    "diode": ("open", "short", "drift"),
    "led": ("open", "short", "degraded_output"),
    "transistor": ("open", "short", "drift"),
    "ic": ("loss_of_function", "output_stuck_high", "output_stuck_low",
           "supply_short", "parametric_drift"),
    "connector": ("open_contact", "short_between_contacts", "intermittent"),
    "switch": ("stuck_open", "stuck_closed", "intermittent"),
    "crystal": ("no_oscillation", "frequency_drift"),
    "fuse": ("open", "fails_to_open"),
    "relay": ("stuck_open", "stuck_closed", "coil_open"),
    "transformer": ("open_winding", "shorted_winding"),
    "other": ("open", "short"),
}

#: Columns left empty for the engineer. Never filled by this module.
BLANK_COLUMNS: tuple[str, ...] = (
    "next_level_effect", "end_effect", "severity", "occurrence", "detection",
    "detection_method", "compensating_provision", "notes")

FMEA_CSV_COLUMNS: list[str] = [
    "id", "ref", "value", "part_class", "failure_mode", "nets",
    "rails_affected", "enables_affected", "local_effect", "effect_basis",
    *BLANK_COLUMNS]

_TWO_TERMINAL_OPEN = {"open", "stuck_open", "no_oscillation"}
_TWO_TERMINAL_SHORT = {"short", "stuck_closed"}


class _Context:
    """The netlist facts the effect text is built from, computed once."""

    def __init__(self, graph):
        self.g = graph
        self.pins: dict[str, list[tuple[str, str]]] = {}
        for (ref, pin), net in graph.pin_to_net.items():
            self.pins.setdefault(ref, []).append((pin, net))
        pt = build_power_tree(graph)
        et = build_enable_tree(graph, causality=pt["causality"])
        self.rail_source = {r["name"]: r["source_component"] for r in pt["rails"]}
        self.outputs: dict[str, list[str]] = {}
        for rail, src in sorted(self.rail_source.items()):
            if src:
                self.outputs.setdefault(src, []).append(rail)
        self.pulls: dict[str, list[dict]] = {}
        for hw in (r for k in ("hw_enabled", *BUCKETS) for r in et[k]):
            for pull in hw["pulls"]:
                self.pulls.setdefault(pull["resistor"], []).append({
                    "target": hw["target"], "pin": hw["target_pin"],
                    "function": hw["function"], "rail": pull["pulled_to"],
                    "direction": pull["direction"]})
        self.enable_on_net: dict[str, list[str]] = {}
        for (ref, pin), tags in graph.pin_tags.items():
            if tags.function in ("enable", "reset"):
                net = graph.net_of(ref, pin)
                if net:
                    self.enable_on_net.setdefault(net, []).append(
                        f"{ref}.{pin} ({tags.function})")
        self.drives: dict[str, list[dict]] = {}
        for edge in et["active_edges"]:
            self.drives.setdefault(edge["driver"], []).append(edge)

    def kind(self, net: str) -> str:
        return self.g.net_kind(net) or "signal"

    def nets_of(self, ref: str) -> list[str]:
        return sorted({n for _, n in self.pins.get(ref, [])})

    def loads(self, rail: str, exclude: str | None = None) -> list[str]:
        out = {n["ref"] for n in self.g.nodes_on(rail)
               if self.g.pin_function(n["ref"], str(n["pin"])) == "power_in"
               and not _is_dnp(self.g.components.get(n["ref"], {}))}
        out.discard(exclude)
        return sorted(out, key=_natural)

    def others_on(self, net: str, exclude: str) -> list[str]:
        return sorted({n["ref"] for n in self.g.nodes_on(net)} - {exclude},
                      key=_natural)

    def still_on(self, net: str, exclude: str, limit: int = 8) -> str:
        """``"still on N: R1, U2"`` — the parts left on a net, capped."""
        rest = self.others_on(net, exclude)
        shown = ", ".join(rest[:limit]) + (
            f", … (+{len(rest) - limit})" if len(rest) > limit else "")
        return f"still on {net}: {shown or 'nothing'}"

    def rail_text(self, rail: str, exclude: str | None = None) -> str:
        src = self.rail_source.get(rail)
        loads = self.loads(rail, exclude)
        return (f"{rail} (source: {src or 'external / not identified'}; "
                f"loads: {', '.join(loads) if loads else 'none identified'})")

    def supply_rails(self, ref: str) -> list[str]:
        tagged = sorted({net for pin, net in self.pins.get(ref, [])
                         if self.kind(net) == "power"
                         and self.g.pin_function(ref, pin) == "power_in"})
        if tagged:
            return tagged
        made = set(self.outputs.get(ref, []))
        return sorted(n for n in self.nets_of(ref)
                      if self.kind(n) == "power" and n not in made)


def _effect(local: str = "", rails=(), enables=(), basis: str = "netlist"):
    if not local:
        basis = "not_derived"
    return {"local_effect": local, "rails_affected": sorted(set(rails)),
            "enables_affected": sorted(set(enables)), "effect_basis": basis}


def _enables(ctx: _Context, nets) -> list[str]:
    return [e for n in nets for e in ctx.enable_on_net.get(n, [])]


def _short_to_supply(ctx: _Context, ref: str, a: str, b: str) -> dict | None:
    """A short that involves a rail or ground on at least one side."""
    ka, kb = ctx.kind(a), ctx.kind(b)
    if {ka, kb} == {"power", "ground"}:
        rail, gnd = (a, b) if ka == "power" else (b, a)
        return _effect(f"rail {rail} shorted to {gnd} through {ref}: the rail "
                       f"collapses — {ctx.rail_text(rail, ref)}", rails=[rail])
    if ka == kb == "power":
        return _effect(f"rails {a} and {b} tied together through {ref}",
                       rails=[a, b])
    for rail, other in ((a, b), (b, a)):
        if ctx.kind(rail) in ("power", "ground") and \
                ctx.kind(other) not in ("power", "ground"):
            en = _enables(ctx, [other])
            tail = f"; holds {', '.join(en)} at that level" if en else ""
            rails = [rail] if ctx.kind(rail) == "power" else []
            return _effect(f"net {other} tied directly to {rail} through "
                           f"{ref}{tail}", rails=rails, enables=en)
    return None


def _two_terminal_short(ctx: _Context, ref: str, nets: list[str]) -> dict:
    if len(nets) == 1:
        return _effect(f"none: both terminals of {ref} are already on "
                       f"{nets[0]}")
    a, b = nets
    return _short_to_supply(ctx, ref, a, b) or _effect(
        f"nets {a} and {b} joined through {ref}",
        enables=_enables(ctx, [a, b]))


def _open_pull(ctx: _Context, ref: str) -> dict | None:
    """An open pull resistor: the enable / reset pin it biased floats."""
    pulls = ctx.pulls.get(ref, [])
    if not pulls:
        return None
    what = "; ".join(
        f"{p['target']}.{p['pin']} ({p['function']}) loses its "
        f"pull-{p['direction']} to {p['rail']}" for p in pulls)
    return _effect(
        f"{what} — the pin floats unless otherwise driven",
        rails=[p["rail"] for p in pulls if ctx.kind(p["rail"]) == "power"],
        enables=[f"{p['target']}.{p['pin']} ({p['function']})" for p in pulls])


def _open_across_rail(ctx: _Context, ref: str, cls: str, rail: str) -> dict:
    """An open part that sat between a rail and ground."""
    if cls != "capacitor":
        return _effect(f"the path from {rail} to ground through {ref} opens",
                       rails=[rail])
    left = [r for r in ctx.others_on(rail, ref)
            if classify_part(ctx.g.components[r])["part_class"] == "capacitor"]
    return _effect(f"rail {rail} loses the capacitance of {ref} ({len(left)} "
                   f"other capacitor(s) remain on {rail})", rails=[rail])


def _two_terminal_open(ctx: _Context, ref: str, cls: str,
                       nets: list[str]) -> dict:
    if len(nets) == 1:
        return _effect(f"none on connectivity: both terminals of {ref} are on "
                       f"{nets[0]}")
    a, b = nets
    ka, kb = ctx.kind(a), ctx.kind(b)
    pull = _open_pull(ctx, ref)
    if pull:
        return pull
    if {ka, kb} == {"power", "ground"}:
        return _open_across_rail(ctx, ref, cls, a if ka == "power" else b)
    if ka == kb == "power":
        return _effect(f"the connection between rails {a} and {b} through "
                       f"{ref} opens", rails=[a, b])
    en = _enables(ctx, [n for n in (a, b)
                        if ctx.kind(n) not in ("power", "ground")])
    for rail, other in ((a, b), (b, a)):
        if ctx.kind(rail) in ("power", "ground"):
            return _effect(
                f"net {other} loses its connection to {rail} through {ref}; "
                f"{ctx.still_on(other, ref)}",
                rails=[rail] if ctx.kind(rail) == "power" else [], enables=en)
    return _effect(
        f"the connection between {a} and {b} through {ref} opens; "
        f"{ctx.still_on(a, ref)}; {ctx.still_on(b, ref)}", enables=en)


def _ic_effect(ctx: _Context, ref: str, mode: str) -> dict:
    outs = ctx.outputs.get(ref, [])
    edges = ctx.drives.get(ref, [])
    driven = [f"{e['target']}.{e['target_pin']} ({e['function']}) via "
              f"{e['via_net']}" for e in edges]
    if mode == "supply_short":
        rails = ctx.supply_rails(ref)
        if not rails:
            return _effect()
        return _effect(
            f"supply of {ref} shorted to ground: "
            + "; ".join(f"rail {ctx.rail_text(r, ref)} collapses"
                        for r in rails), rails=rails)
    if mode == "loss_of_function":
        bits = [f"output rail {ctx.rail_text(r, ref)} is lost" for r in outs]
        if driven:
            bits.append("no longer drives " + ", ".join(driven))
        return _effect("; ".join(bits), rails=outs, enables=driven)
    if mode in ("output_stuck_high", "output_stuck_low") and driven:
        level = "high" if mode.endswith("high") else "low"
        return _effect(f"if the stuck output is one of these, it is held "
                       f"{level}: {', '.join(driven)}", enables=driven)
    return _effect()


def _connector_effect(ctx: _Context, ref: str, mode: str,
                      nets: list[str]) -> dict:
    if mode != "open_contact":
        return _effect()
    rails = [n for n in nets if ctx.kind(n) == "power"]
    signals = [n for n in nets if ctx.kind(n) not in ("power", "ground")]
    shown = ", ".join(signals[:8]) + (", …" if len(signals) > 8 else "")
    return _effect(
        f"one open contact disconnects one of {ref}'s nets from the outside: "
        f"rails [{', '.join(rails) or 'none'}], grounds "
        f"[{', '.join(n for n in nets if ctx.kind(n) == 'ground') or 'none'}]"
        f", signals [{shown or 'none'}]", rails=rails)


def _two_terminal_effect(ctx: _Context, ref: str, cls: str, mode: str,
                         nets: list[str]) -> dict:
    if mode in _TWO_TERMINAL_SHORT:
        return _two_terminal_short(ctx, ref, nets)
    if mode in _TWO_TERMINAL_OPEN:
        eff = _two_terminal_open(ctx, ref, cls, nets)
        if mode == "no_oscillation" and eff["local_effect"]:
            eff["local_effect"] = (f"no clock on {' / '.join(nets)}; "
                                   + eff["local_effect"])
        return eff
    if mode == "fails_to_open" and len(nets) == 2:
        return _effect(f"no overcurrent interruption between {nets[0]} and "
                       f"{nets[1]}",
                       rails=[n for n in nets if ctx.kind(n) == "power"])
    if mode == "drift" and cls == "capacitor" and \
            {ctx.kind(n) for n in nets} == {"power", "ground"}:
        rail = next(n for n in nets if ctx.kind(n) == "power")
        return _effect(f"reduced capacitance (or raised leakage) on rail "
                       f"{rail}", rails=[rail])
    return _effect()


def _row_effect(ctx: _Context, ref: str, cls: str, mode: str) -> dict:
    nets = ctx.nets_of(ref)
    if cls == "ic":
        return _ic_effect(ctx, ref, mode)
    if cls == "connector":
        return _connector_effect(ctx, ref, mode, nets)
    if len(ctx.pins.get(ref, [])) == 2 and nets:
        return _two_terminal_effect(ctx, ref, cls, mode, nets)
    return _effect()


def build_fmea_skeleton(graph, *, part_categories: dict | None = None) -> dict:
    """The FMEA worksheet for the parts in ``graph`` (an annotated
    :class:`~kicad_mcp.analysis.graph.NetGraph`).

    ``part_categories`` is the same ``{ref: category}`` map
    ``estimate_reliability`` takes; here it only decides a part's class (and so
    its mode list) where the netlist does not.
    """
    part_categories = dict(part_categories or {})
    check_declarations(graph, part_categories)
    ctx = _Context(graph)
    rows: list[dict] = []
    parts: list[dict] = []
    excluded: list[dict] = []
    for ref in sorted(graph.components, key=_natural):
        comp = {**graph.components[ref], "ref": ref}
        cls_info = classify_part(comp, len(ctx.pins.get(ref, [])))
        cls = cls_info["part_class"]
        category = (declared_category(comp, part_categories)[0]
                    or cls_info["category"])
        if category:
            cls = _class_of_category(category, cls)
        if cls == "excluded":
            excluded.append({"ref": ref, "value": comp.get("value"),
                             "reason": cls_info["reason"]})
            continue
        modes = FAILURE_MODES.get(cls, FAILURE_MODES["other"])
        parts.append({"ref": ref, "part_class": cls, "modes": len(modes)})
        nets = ctx.nets_of(ref)
        for i, mode in enumerate(modes, 1):
            rows.append({
                "id": f"{ref}-{i}", "ref": ref, "value": comp.get("value"),
                "part_class": cls, "failure_mode": mode, "nets": nets,
                **_row_effect(ctx, ref, cls, mode),
                **dict.fromkeys(BLANK_COLUMNS, "")})

    derived = sum(r["effect_basis"] == "netlist" for r in rows)
    return {
        "ok": True,
        "verdict": "skeleton",
        "assessment": False,
        "optional": True,
        "summary": (
            f"FMEA skeleton: {len(rows)} rows ({len(parts)} parts x their "
            f"class's failure modes); local effect derived from the netlist "
            f"on {derived}, left for the engineer on {len(rows) - derived}. "
            f"Severity, occurrence and detection are blank; no RPN."),
        "row_count": len(rows),
        "part_count": len(parts),
        "effect_coverage": {"netlist": derived,
                            "not_derived": len(rows) - derived},
        "failure_modes": {k: list(v) for k, v in FAILURE_MODES.items()},
        "mode_source": (
            "generic part-class modes; no failure-mode ratios (FMD-97 / "
            "MIL-HDBK-338 alpha) applied; extend per part as needed"),
        "blank_columns": list(BLANK_COLUMNS),
        "columns": list(FMEA_CSV_COLUMNS),
        "parts": parts,
        "rows": rows,
        "excluded": excluded,
        "not_included": [
            ("severity, occurrence, detection, RPN / criticality — the "
             "engineer's judgment, deliberately blank"),
            ("next-level and end effects — they depend on what the product "
             "does"),
            ("multiple simultaneous failures, common-cause failures, "
             "software, mechanical and process failure modes"),
            "which pin of a multi-pin part fails (pin-level FMEA)",
        ],
    }


__all__ = ["BLANK_COLUMNS", "FAILURE_MODES", "FMEA_CSV_COLUMNS",
           "build_fmea_skeleton"]
