"""Power-tree extraction (algorithm A).

Walks: power sources → regulators → output rails → consumers. Builds a
``CausalityGraph`` along the way so later algorithms (enable-tree, SCC)
share the same spine.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Optional

from .graph import CausalityGraph, NetGraph
from .regulator_lib import in_regulator_library
from .regulator_outputs import inductor_rails

REGULATOR_VALUE_PATTERNS = [
    r"BQ2\d{4,}",         # TI battery chargers (BQ25622, BQ2416x, etc.)
    r"TPS6\d{4,}",        # TI buck/boost converters
    r"TPS2\d{4,}",        # TI load switches / USB power
    r"TPS7\d{4,}",        # TI LDOs
    r"TPS22\d{3,}",       # TI load switches
    r"TPS25\d{3,}",       # TI USB-C / e-fuse
    r"MAX\d{4,}",         # Maxim / ADI regulators
    r"LT\d{4,}",          # Linear Tech
    r"LTC\d{4,}",         # Linear Tech (LTC)
    r"MP\d{4,}",          # MPS
    r"MP8\d{3}",
    r"RT\d{4,}",          # Richtek
    r"LM\d{3,}",          # TI LMxxx series
    r"AP\d{4,}",          # Diodes Inc APxxxx
    r"LDO|BUCK|BOOST|CHARGER|REGULATOR|LOAD[-_]?SWITCH",
]

_REGULATOR_RE = re.compile("|".join(REGULATOR_VALUE_PATTERNS), re.IGNORECASE)


@dataclass
class Regulator:
    ref: str
    value: str
    kind_guess: str       # "charger" | "ldo" | "boost" | "buck" | "load_switch" | "usb_power" | "unknown"
    power_in_pins: list[dict] = field(default_factory=list)   # [{pin, net_name}]
    power_out_pins: list[dict] = field(default_factory=list)
    enable_pin: Optional[dict] = None
    # Rails behind its own inductor, which no pin of the part is on (#865).
    inductor_rails: list[dict] = field(default_factory=list)  # [{net_name, inductor, switch_net}]

    def input_rails(self) -> list[str]:
        return sorted({p["net_name"] for p in self.power_in_pins})

    def output_rails(self) -> list[str]:
        return sorted({p["net_name"] for p in self.power_out_pins + self.inductor_rails})


def _guess_regulator_kind(value: str) -> str:
    v = value.upper()
    if re.search(r"(CHARGER|BQ2[45])", v): return "charger"
    if re.search(r"(BOOST|TPS61)", v): return "boost"
    if re.search(r"(BUCK|TPS62|TPS63)", v): return "buck"
    if re.search(r"(LOAD[-_]?SWITCH|TPS22)", v): return "load_switch"
    if re.search(r"(LDO|TPS7|MAX38)", v): return "ldo"
    if re.search(r"(USB|TPS25)", v): return "usb_power"
    return "unknown"


def identify_regulators(graph: NetGraph) -> list[Regulator]:
    """Find components that look like regulators/PMICs: by value pattern, or by
    a KiCad regulator symbol library (``Regulator_Linear:...``).

    Detection is name-based; a future upgrade can count power_in/power_out pins.
    """
    regs: list[Regulator] = []
    for ref, comp in graph.components.items():
        value = comp.get("value") or ""
        if not (_REGULATOR_RE.search(value) or in_regulator_library(comp)):
            continue
        reg = Regulator(ref=ref, value=value, kind_guess=_guess_regulator_kind(value))
        for pin, net_name in graph.pins_of(ref):
            fn = graph.pin_function(ref, pin)
            if fn == "power_in":
                reg.power_in_pins.append({"pin": pin, "net_name": net_name})
            elif fn == "power_out":
                reg.power_out_pins.append({"pin": pin, "net_name": net_name})
            elif fn == "enable":
                reg.enable_pin = {"pin": pin, "net_name": net_name}
        reg.inductor_rails = _inductor_rails(graph, reg)
        regs.append(reg)
    return regs


def _inductor_rails(graph: NetGraph, reg: Regulator) -> list[dict]:
    """The rails of a switcher with no output pin on them. Not for a boost, whose
    inductor is on its input, nor for a charger, whose battery feeds that net too."""
    if reg.kind_guess in ("boost", "charger"):
        return []
    named = {p["net_name"] for p in reg.power_out_pins}
    return [r for r in inductor_rails(graph, reg.ref, {p["net_name"] for p in reg.power_in_pins})
            if r["net_name"] not in named]


def build_power_tree(graph: NetGraph) -> dict:
    """Extract the power distribution tree and return JSON + a populated CausalityGraph.

    Returns::

      {
        "rails":      [{name, kind, voltage_nominal_v?, source_component?, consumer_count}],
        "regulators": [Regulator-as-dict, ...],
        "sources":    [net_name, ...],                # top-level rails with no upstream regulator
        "causality":  CausalityGraph,
      }
    """
    regulators = identify_regulators(graph)
    causality = CausalityGraph()

    # Mark rail sources based on regulator output pins.
    rail_source: dict[str, str] = {}
    for reg in regulators:
        for out in reg.power_out_pins + reg.inductor_rails:
            rail_source[out["net_name"]] = reg.ref

    # Identify all rails (power-kind nets). Update source_component tag.
    rails: list[dict] = []
    for name, tags in graph.net_tags.items():
        if tags.kind != "power":
            continue
        source = rail_source.get(name)
        if source:
            tags.source_component = source
            tags.sources["source_component"] = "rule"
        rails.append({
            "name": name,
            "kind": tags.kind,
            "voltage_nominal_v": tags.voltage_nominal_v,
            "source_component": source,
            "consumer_count": sum(
                1 for node in graph.nodes_on(name)
                if graph.pin_function(node["ref"], str(node["pin"])) == "power_in"
            ),
        })

    # Top-level sources: power rails with no regulator producing them.
    sources = sorted(r["name"] for r in rails if r["source_component"] is None)

    # Build causality edges.
    for src in sources:
        causality.add_external_entry("EXT_SOURCE", src, note=f"external supply {src}")

    for reg in regulators:
        for inp in reg.power_in_pins:
            causality.add_power_edge(inp["net_name"], reg.ref)
        for out in reg.power_out_pins + reg.inductor_rails:
            causality.add_derive_edge(reg.ref, out["net_name"])

    # Every component on a power rail depends on that rail for operation.
    for name, tags in graph.net_tags.items():
        if tags.kind != "power":
            continue
        for node in graph.nodes_on(name):
            fn = graph.pin_function(node["ref"], str(node["pin"]))
            if fn == "power_in":
                causality.add_power_edge(name, node["ref"])

    return {
        "rails": rails,
        "regulators": [_regulator_to_dict(r) for r in regulators],
        "sources": sources,
        "causality": causality,
    }


def _regulator_to_dict(r: Regulator) -> dict:
    d = asdict(r)
    d["input_rails"] = r.input_rails()
    d["output_rails"] = r.output_rails()
    return d
