"""The whole circuit of a project, read once: who is on which net, what every part is, and which
nets are supplies.

One answer for every sheet: asked per sheet, a rail is a supply here and a signal there.
"""

from __future__ import annotations

import collections
import re

from silkrein.core.authoring.sch.supply_pins import is_connector_part
from silkrein.parts.authoring.pcb.spec_parse import parse_spec
from silkrein.parts.authoring.sch.symbol_catalog import SymbolCatalog

from ..rule_layout.model import Model
from ..rule_layout.oscillator import oscillators
from ..rule_layout.reading import Reading
from ..sch.port_direction import pin_type_lookup
from ..sch.power_symbols import power_symbol_for
from ..sch.rule_bridge import layout_spec

LITTLE = (
    "resistor", "capacitor", "polarized_capacitor", "inductor", "ferrite", "fuse", "led", "diode",
    "nmos", "pmos", "npn", "pnp", "transistor",
)  # fmt: skip
UNNAMED = re.compile(r"^(Net-\(|unconnected-\(|N\$)")
_GROUND = re.compile(r"(?<![A-Z0-9])[A-Z]?GND[A-Z]?\d*(?![A-Z0-9])")
_SUPPLY = re.compile(r"[A-Z]{0,3}V(CC|DD|DDA|DDIO|BAT)[A-Z0-9]{0,3}$")
_IN_OUT = re.compile(r"P?V?_?(IN|OUT)\d*")


def without_paths(spec: dict) -> dict:
    """The spec with net names free of slashes: the layout writes the last part of ``inverter/A`` at
    a lone pin and the whole of it elsewhere, which are two nets to KiCad. The path of the sheet
    goes; a slash of the name itself (``VPP/MCLR``) becomes a line below."""
    names = [n["name"] for n in spec["nets"]]
    cut = {n: n.strip("/").split("/") for n in names if "/" in n.strip("/") and n[:5] != "Net-("}
    sheets = {str(p.get("sheet")).split("/")[-1] for p in spec["parts"]}
    often = collections.Counter(tuple(s[:k]) for s in cut.values() for k in range(1, len(s)))

    def own(name):
        said = cut.get(name)
        if not said:
            return name
        k = 0  # the parts of the path: a sheet, or what several nets begin with
        while k < len(said) - 1 and (
            said[k] in sheets or often[tuple(said[: k + 1])] > 2 or name[0] == "/"
        ):
            k += 1
        return "_".join(said[k:])

    short = collections.Counter(own(n) for n in names)
    plain = {n: own(n) for n in names if n not in cut or short[own(n)] == 1}
    taken = set(plain.values())
    for n in names:  # two would have one name: the whole path, and a number where that is taken too
        if n not in plain:
            whole = "_".join(cut[n])
            plain[n] = next(x for x in (whole, *(f"{whole}_{k}" for k in range(2, 10**6)))
                            if x not in taken)  # fmt: skip
            taken.add(plain[n])
    return {**spec, "nets": with_names(spec["nets"], plain)}


def with_names(nets: list[dict], names: dict) -> list[dict]:
    """The ``nets`` under their new names, ``{old: new}``, also where one names the other leg of its
    pair (``diff_pair_with``, #1156)."""
    out = []
    for n in nets:
        new = {**n, "name": names.get(n["name"], n["name"])}
        if (leg := n.get("diff_pair_with")) in names:
            new["diff_pair_with"] = names[leg]
        out.append(new)
    return out


class Circuit:
    """Who is on which net, and what the rule layout says each part is.

    ``net_class``: ``{net: ("S", "P" or "G", its name on the sheets)}``; ``signal``: the nets of
    class ``S``; ``on``: ``{net: [(part, pin)]}``; ``nets``: ``{part: {net}}``; ``types``: ``{(part,
    pin): KiCad's type}``; ``kind``: ``{part: what it is}``; ``power_role``: ``{connector: "input"
    or "load"}`` where the spec says so (#1298)."""

    def __init__(self, spec: dict):
        reading = Reading(layout_spec(spec))
        model = Model(reading.source, reading)
        parts = reading.source["parts"]
        package = self.package = {str(p["ref"]): str(p.get("package") or p["ref"]) for p in parts}
        self.net_class = _classes(spec, reading, model)
        self.kind = {package.get(r, r): p.kind for r, p in reading.parts.items()}
        self.symbol = {p["ref"]: p.get("symbol") or "" for p in spec["parts"]}
        self.value = {p["ref"]: str(p.get("value") or "") for p in spec["parts"]}
        self.power_role = {
            p["ref"]: p["power_role"] for p in spec["parts"] if p.get("power_role")
            and is_connector_part(p["ref"], self.symbol[p["ref"]], str(p.get("footprint") or ""),
                                  p.get("role"))
        }  # fmt: skip
        self.on = {n["name"]: [(str(r), str(p)) for r, p in n["nodes"]] for n in spec["nets"]}
        self.signal = {n for n in self.on if self.net_class[n][0] == "S"}
        self.nets, self.pins = collections.defaultdict(set), collections.Counter()
        for n, nodes in self.on.items():
            for r, _p in nodes:
                self.nets[r].add(n)
                self.pins[r] += 1
        asked = pin_type_lookup(parse_spec(spec, strict=False), spec.get("_lib_symbols") or {})
        self.types = {(r, p): asked(r, p) or "" for nodes in self.on.values() for r, p in nodes}
        types = {(package.get(r, r), p): t for (r, p), t in self.types.items()}
        self.gives = {
            n: [r for r, p in self.on[n] if types.get((r, p)) == "power_out"
                or (types.get((r, p)) == "output" and "regulator" in str(self.kind.get(r)))]
            for n in self.on if n not in self.signal
        }  # fmt: skip
        self.gates = {
            n: [r for r, p in nodes if self.symbol[r].startswith("Transistor_")
                and types.get((r, p)) == "input"]
            for n, nodes in self.on.items()
        }  # fmt: skip
        self.crystals = [({package.get(r, r) for r in o.refs}, package.get(o.chip, o.chip))
                         for o in oscillators(model).values()]  # fmt: skip
        self._supply_pins = None
        self._catalog = SymbolCatalog(preloaded=spec.get("_lib_symbols") or {})

    # --- nets
    def signals(self, ref):
        return self.nets[ref] & self.signal

    def shown(self, net) -> str:
        """The name of the net on the sheets."""
        return self.net_class[net][1]

    def open_nets(self) -> list[str]:
        """Named signals that reach one pin only, and those of a crystal that no chip is on: most
        likely something is missing in the spec."""

        def alone(net):
            on = [r for r, _p in self.on[net]]
            return len(on) == 1 or (
                any(self.kind.get(r) == "crystal" for r in on)
                and not any(self.is_chip(r) or self.kind.get(r) == "resistor" for r in on)
            )

        return sorted(n for n in self.signal if not UNNAMED.match(n) and alone(n))

    # --- parts
    def title(self, ref):
        return f"{ref} {self.value[ref]}".strip()

    def is_plug(self, ref):
        return self.kind.get(ref) in ("connector", "test_point")

    def is_guard(self, ref):
        return "rotection" in self.symbol.get(ref, "") or "ESD" in self.symbol.get(ref, "")

    def is_switch(self, ref):
        return self.kind.get(ref) in ("switch", "button") or self.symbol.get(ref, "").startswith(
            "Switch:"
        )

    def is_chip(self, ref):
        return (
            self.pins[ref] > 3
            and self.kind.get(ref) not in (*LITTLE, "crystal")
            and not (self.is_plug(ref) or self.is_switch(ref) or self.is_guard(ref))
        )

    def is_capacitor(self, ref):
        return "capacitor" in str(self.kind.get(ref))

    def pin_name(self, ref, pin) -> str:
        """The name of a pin by the part's symbol, or an empty text."""
        try:
            self._catalog.ensure(self.symbol[ref])
            return self._catalog.pin_name(self.symbol[ref], pin) or ""
        except (KeyError, LookupError, ValueError):
            return ""

    def supply_pins(self) -> dict:
        """``{(part, pin): type}`` as a supply sees it. Many symbols of regulators and switches call
        IN and OUT passive, so on a chip the name of such a pin counts."""
        if self._supply_pins is None:
            self._supply_pins = out = {}
            for (ref, pin), kind in self.types.items():
                body = self.package.get(ref, ref)
                named = self.is_chip(body) and not kind.startswith("power")
                way = _IN_OUT.fullmatch(self.pin_name(ref, pin).upper()) if named else None
                out[body, pin] = {"IN": "power_in", "OUT": "power_out"}[way[1]] if way else kind
        return self._supply_pins

    def readers(self) -> dict:
        """``{(part, pin): [(chip, "U100 pin 16 (P0.27)")]}`` for the nets between two resistors
        that one or two chips measure: a divider on another sheet than its chip says there who
        reads
        it."""
        out = collections.defaultdict(list)
        for nodes in self.on.values():
            rest = [(r, p) for r, p in nodes if not re.match(r"R\d", r)]
            chips = all(re.match(r"U\d", r) for r, _p in rest)
            if len(nodes) - len(rest) != 2 or not 0 < len(rest) < 3 or not chips:
                continue
            said = []
            for r, p in rest:
                name = self.pin_name(r, p)
                more = f" ({name})" if name and name not in (p, "~") else ""
                said.append((r, f"{r} pin {p}{more}"))
            out.update(dict.fromkeys(nodes, said))
        return out


def _classes(spec, reading, model) -> dict:
    """``{net: (class, name on the sheets)}`` by the rule layout's own model of the whole
    circuit."""
    said = {n["name"]: reading.renamed.get(n["name"], n["name"]) for n in spec["nets"]}
    nodes = {n["name"]: n["nodes"] for n in spec["nets"]}
    out = {}
    for net, name in said.items():
        cls = model.c(name)
        # a +3V3 fed by an ordinary output pin is a signal to the model, but the writer still gives
        # its name a power symbol; CPVDD behind its inductor is a rail as VCC is
        if cls == "S" and (power_symbol_for(name) or (_SUPPLY.match(name) and len(nodes[net]) > 1)):
            cls = "P"
        # GND_L of a keyboard half: the model believes such a name only on a ground pin
        out[net] = ("G" if cls == "P" and _GROUND.search(name.upper()) else cls, name)
    return out
