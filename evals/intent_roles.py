"""Name-independent pin-role assertions for the eval grader's intent layer (SR-3256).

``grade_intent`` compares the emitted netlist with a golden one keyed by
``(refdes, pin)``. That works for ``ne555_pwm_tht``, whose topology is one
canonical template. It cannot work where the prompt lets the agent CHOOSE the
part — "pick a real buck regulator", "one STM32", "a USB-to-UART bridge IC":
there is no ``U1.5`` to key on. Those scenarios passed their schematic on ERC
and legibility alone, so a feedback pin on the wrong node or swapped SWD lines
was a PASS.

A role file (``goldens/<name>.roles.json``) states what the PROMPT demands as
assertions over KiCad's own netlist of the delivered schematic, addressing
pins by what they are — component kind, pin name, pin electrical type — never
by net name or refdes number:

``connected``      every/any ``from`` pin reaches a ``to`` pin, on one net or
                   through at most ``through.max`` series parts of
                   ``through.kinds`` (a 22R in a data line, a ferrite in VDDA)
``not_connected``  no ``from`` pin reaches a ``to`` pin (D+ landing on D-)
``tied``           the pin's net has a part of ``kinds`` whose other terminal
                   is on ``to``: ``ground`` (a decoupler, a pull-down, a
                   divider's bottom leg), ``supply`` (a rail), ``other`` (any
                   net but ground: a pull-up) or ``any`` (a series resistor);
                   ``value_below`` counts only parts of a smaller value
                   (farads for a capacitor: a high-frequency decoupler, SR-3271);
                   ``via_zero_ohm`` also accepts a pin whose net a fitted
                   0 ohm resistor joins to a supply rail that has such a part
                   (a CH340's V3 at a 3.3 V supply); a dict there may name pins
                   the rail must ``not_with``
``on_ground``      the pin is on the ground net
``net``            ``count`` nets whose NAME matches reach (``through``) a pin
                   of every ``has`` selector and hold none of ``lacks`` — only
                   where the prompt itself names the nets (usb_hs_si's D0..D7)

Two rules keep an assertion from failing a design that follows the prompt:

* ``if_absent: "skip"`` — an assertion whose subject is found by an OPEN pin
  vocabulary (``FB`` / ``VSENSE`` / ``ADJ`` …) is reported under
  ``not_assessed`` when nothing matches, not failed. Every role file also
  carries structural anchors (an inductor between an IC and an output
  capacitor; a 10-pin connector) that fail when absent, and a layer with
  nothing assessed FAILS: a role file can never pass vacuously.
* a series search never continues THROUGH ground or a supply rail, so "the LED
  reaches a GPIO through one resistor" is not satisfied by any pull-down that
  happens to share GND with the LED.
"""
from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

_PREFIX_KIND = {
    "R": "resistor", "RN": "resistor", "RV": "resistor", "C": "capacitor",
    "L": "inductor", "FB": "ferrite", "D": "diode", "LED": "diode",
    "J": "connector", "P": "connector", "CN": "connector", "CON": "connector",
    "USB": "connector", "U": "ic", "IC": "ic", "Q": "transistor",
    "SW": "switch", "S": "switch", "BTN": "switch", "KEY": "switch",
    "F": "fuse", "Y": "crystal", "TP": "testpoint", "JP": "jumper",
}
_GROUND_PIN = re.compile(
    r"(?i)^(A|D|P|S|E)?(GND|VSS)(A|D|\d|_\w*)*$"
    r"|^(EP|PAD|EPAD|THERMAL(_PAD)?|TAB|SHIELD|SHLD|SH)$")
_GROUND_NET = re.compile(r"(?i)(^|/)((A|D|P|S)?GND(A|D|_\w+)?|VSSA?|0V)$")
_GENERIC_PIN = re.compile(r"(?i)^(pin_?)?\d*$")
_POWER_TYPES = ("power_in", "power_out")
#: A resistor value that is exactly zero. Not ``_farads``: ``0,05R`` and ``0R05``
#: are current shunts, and a ``0603`` in the Value field is a size.
_ZERO_OHM = re.compile(r"(?i)0+([.,]0+)?(r0*|ohms?|\u03a9|\u2126)?")
#: How many failing pins one assertion lists.
_SAMPLE = 8


class Netlist:
    """KiCad's ``kicadxml`` netlist as the three tables the checks read."""

    def __init__(self, root: ET.Element):
        libpins = {
            (lp.get("lib"), lp.get("part")): {
                p.get("num"): (p.get("name") or "", p.get("type") or "")
                for p in lp.iter("pin")}
            for lp in root.iter("libpart")}
        self.comps: dict[str, dict] = {}
        for comp in root.iter("comp"):
            src = comp.find("libsource")
            lib = (src.get("lib"), src.get("part")) if src is not None else ("", "")
            self.comps[str(comp.get("ref"))] = {
                "value": comp.findtext("value") or "", "lib": lib,
                "part": f"{lib[0]}:{lib[1]}", "pins": [],
                "dnp": any(p.get("name") == "dnp" for p in comp.findall("property"))}
        self.pins: dict[tuple[str, str], dict] = {}
        self.nets: dict[str, list[tuple[str, str]]] = {}
        for net in root.iter("net"):
            name = net.get("name") or f"<code {net.get('code')}>"
            for node in net.findall("node"):
                ref, num = str(node.get("ref")), str(node.get("pin"))
                comp = self.comps.setdefault(
                    ref, {"value": "", "lib": ("", ""), "part": ":", "pins": []})
                lib_name, lib_type = libpins.get(comp["lib"], {}).get(num, ("", ""))
                fn = node.get("pinfunction") or ""
                if fn.endswith(f"_{num}"):      # our emitter's unique pin names
                    fn = fn[: -len(num) - 1]
                pname = lib_name or fn
                self.pins[(ref, num)] = {
                    "name": "" if pname == "~" else pname, "net": name,
                    "type": (node.get("pintype") or lib_type).split("+")[0]}
                comp["pins"].append(num)
                self.nets.setdefault(name, []).append((ref, num))
        for ref, comp in self.comps.items():
            comp["kind"] = self._kind(ref, comp)
        self.ground = self._ground_nets()
        self.rails = self.ground | {
            name for name, pins in self.nets.items()
            if any(self.pins[p]["type"] in _POWER_TYPES
                   and self.comps[p[0]]["kind"] == "ic" for p in pins)}

    @staticmethod
    def _kind(ref: str, comp: dict) -> str:
        prefix = re.match(r"[A-Za-z]*", ref).group(0).upper()
        if prefix in _PREFIX_KIND:
            return _PREFIX_KIND[prefix]
        for lib, kind in (("Connector", "connector"), ("Switch", "switch")):
            if comp["lib"][0].startswith(lib):
                return kind
        return "ic" if len(comp["pins"]) > 4 else "other"

    def _ground_nets(self) -> set[str]:
        votes = {name: sum(1 for p in pins
                           if _GROUND_PIN.match(self.pins[p]["name"]))
                 for name, pins in self.nets.items() if len(pins) > 1}
        ground = {n for n in self.nets if _GROUND_NET.search(n)}
        if votes and max(votes.values()) > 0:
            ground.add(max(votes, key=lambda n: (votes[n], n)))
        return ground

    # --- selectors -------------------------------------------------------------
    def select_comps(self, sel: dict) -> list[str]:
        kinds = sel.get("kind")
        kinds = {kinds} if isinstance(kinds, str) else set(kinds or [])
        out = []
        for ref, comp in self.comps.items():
            names = [self.pins[(ref, n)]["name"] for n in comp["pins"]]
            if kinds and comp["kind"] not in kinds:
                continue
            if "part" in sel and not (re.search(sel["part"], comp["part"])
                                      or re.search(sel["part"], comp["value"])):
                continue
            if "has_pin" in sel and not any(re.search(sel["has_pin"], n) for n in names):
                continue
            if "lacks_pin" in sel and any(re.search(sel["lacks_pin"], n) for n in names):
                continue
            if not sel.get("min_pins", 0) <= len(names) <= sel.get("max_pins", 10**6):
                continue
            out.append(ref)
        return out

    def select(self, sel: dict) -> list[tuple[str, str]]:
        """The pins a selector names. Component keys (``kind``, ``part``,
        ``has_pin``, ``lacks_pin``, ``min_pins``, ``max_pins``) pick the parts;
        pin keys (``pin``, ``pin_not``, ``pin_type``, ``pin_type_not``,
        ``generic_pin_number``, ``not_ground``, ``not_rail``, ``not_with``)
        pick among their pins. ``generic_pin_number`` is the fallback for a
        connector drawn with a generic symbol (``Pin_2``): there the NUMBER is
        the only statement of which pin it is."""
        avoid = set()
        if "not_with" in sel:
            avoid = {self.pins[p]["net"] for p in self.select(sel["not_with"])}
        out = []
        for ref in self.select_comps(sel):
            for num in self.comps[ref]["pins"]:
                pin = self.pins[(ref, num)]
                generic = bool(_GENERIC_PIN.match(pin["name"])) or pin["name"] == num
                if generic and "generic_pin_number" in sel:
                    if num not in sel["generic_pin_number"]:
                        continue
                elif "pin" in sel and not re.search(sel["pin"], pin["name"]):
                    continue
                if "pin_not" in sel and re.search(sel["pin_not"], pin["name"]):
                    continue
                if "pin_type" in sel and pin["type"] not in sel["pin_type"]:
                    continue
                if pin["type"] in sel.get("pin_type_not", ()):
                    continue
                if sel.get("not_ground") and (pin["net"] in self.ground
                                              or _GROUND_PIN.match(pin["name"])):
                    continue
                if sel.get("not_rail") and pin["net"] in self.rails:
                    continue
                if pin["net"] in avoid:
                    continue
                out.append((ref, num))
        return out

    # --- topology --------------------------------------------------------------
    def reach(self, net: str, through: dict | None, *,
              two_pin_only: bool = False) -> set[str]:
        """Nets reachable from ``net`` through at most ``through.max`` series
        parts of ``through.kinds``. The search never continues from ground or a
        supply rail: everything is "connected" through those. A part with more
        than two pins (a resistor array, a common-mode choke) does not say
        which pins pair up, so it joins ALL its nets — the lenient reading,
        right for ``connected``; ``two_pin_only`` skips such parts, the strict
        reading ``not_connected`` needs so a choke is not read as a swap."""
        seen, frontier = {net}, {net}
        kinds = set((through or {}).get("kinds") or [])
        for _ in range(int((through or {}).get("max", 0))):
            nxt = set()
            for cur in frontier:
                if cur in self.rails:
                    continue
                for ref, _num in self.nets[cur]:
                    if self.comps[ref]["kind"] in kinds and not (
                            two_pin_only and len(self.comps[ref]["pins"]) > 2):
                        nxt |= {self.pins[(ref, n)]["net"]
                                for n in self.comps[ref]["pins"]}
            frontier = nxt - seen
            seen |= frontier
        return seen

    def parts_to(self, net: str, kinds: set[str], to: str) -> set[str]:
        """Refs of ``kinds`` parts on ``net`` whose other terminal is on ``to``."""
        found = set()
        for ref, num in self.nets[net]:
            if self.comps[ref]["kind"] not in kinds:
                continue
            others = {self.pins[(ref, n)]["net"]
                      for n in self.comps[ref]["pins"] if n != num} - {net}
            if ((to == "ground" and others & self.ground)
                    or (to == "supply" and others & (self.rails - self.ground))
                    or (to == "other" and others - self.ground)
                    or (to == "any" and others)):
                found.add(ref)
        return found

    def zero_ohm_rails(self, net: str) -> set[str]:
        """Supply rails one fitted two-pin 0 ohm resistor away from ``net``."""
        out = set()
        for ref in self.parts_to(net, {"resistor"}, "supply"):
            comp = self.comps[ref]
            first = (comp["value"].split() or [""])[0]
            if (len(comp["pins"]) == 2 and not comp.get("dnp")
                    and _ZERO_OHM.fullmatch(first)):
                out |= {self.pins[(ref, n)]["net"] for n in comp["pins"]} - {net}
        return out

    def label(self, pin: tuple[str, str]) -> str:
        info = self.pins[pin]
        name = f" ({info['name']})" if info["name"] else ""
        return f"{pin[0]}.{pin[1]}{name} on {info['net']}"


def _quantify(spec, passed: int, total: int) -> bool:
    if isinstance(spec, dict):
        return passed >= int(spec.get("min", 1))
    if spec == "any":
        return passed >= 1
    return total > 0 and passed == total


def _check_connected(nl: Netlist, a: dict, subject: list) -> tuple[bool, dict]:
    targets = {}
    for pin in nl.select(a["to"]):
        targets.setdefault(nl.pins[pin]["net"], set()).add(pin[0])
    good, bad = [], []
    for pin in subject:
        nets = nl.reach(nl.pins[pin]["net"], a.get("through"),
                        two_pin_only=a["check"] == "not_connected")
        hit = any(targets.get(n, set()) - {pin[0]} for n in nets)
        (good if hit else bad).append(pin)
    if a["check"] == "not_connected":
        return not good, {"connected": [nl.label(p) for p in good[:_SAMPLE]]}
    ok = _quantify(a.get("quantifier", "each"), len(good), len(subject))
    return ok, {"reached": len(good), "of": len(subject),
                "unreached": [nl.label(p) for p in bad[:_SAMPLE]]}


def _farads(text: str) -> float | None:
    """A value in farads from the first token of a Value field (``"10uF 50V"``)."""
    import kicad_mcp  # noqa: F401 — puts packages/*/src on sys.path (SR-3087)
    from silkroute.core.component_values import parse_value

    return parse_value(re.split(r"[\s/,_]+", text.strip(), maxsplit=1)[0])


def _below(nl: Netlist, parts: set[str], limit: float) -> tuple[set[str], set[str]]:
    """``(kept, unread)``: the parts whose value is below ``limit`` (SR-3271), and
    those whose value cannot be read. An unread value is KEPT — a check must
    not fail a design on a Value field it cannot parse — and reported."""
    kept, unread = set(), set()
    for ref in parts:
        value = _farads(nl.comps[ref]["value"])
        if value is None:
            unread.add(ref)
        if value is None or value < limit:
            kept.add(ref)
    return kept, unread


def _linked_rail(nl: Netlist, a: dict, net: str) -> str | None:
    """The rail ``via_zero_ohm`` accepts for ``net``: 0 ohm away and itself tied
    to one of the assertion's parts."""
    rule = a.get("via_zero_ohm")
    if not rule:
        return None
    avoid = {nl.pins[p]["net"] for p in nl.select(rule["not_with"])} \
        if isinstance(rule, dict) else set()
    return next((rail for rail in sorted(nl.zero_ohm_rails(net) - avoid)
                 if nl.parts_to(rail, set(a["kinds"]), a.get("to", "ground"))), None)


def _check_tied(nl: Netlist, a: dict, subject: list) -> tuple[bool, dict]:
    kinds, to = set(a["kinds"]), a.get("to", "ground")
    alt = {nl.pins[p]["net"]: p[0] for p in nl.select(a["or_connected_to"])} \
        if a.get("or_connected_to") else {}
    per_net: dict[str, list] = {}
    for pin in subject:
        per_net.setdefault(nl.pins[pin]["net"], []).append(pin)
    good, bad, total_parts = [], [], set()
    below, unread, linked = a.get("value_below"), set(), {}
    for net, pins in per_net.items():
        parts = nl.parts_to(net, kinds, to)
        if below is not None:
            parts, skipped = _below(nl, parts, float(below))
            unread |= skipped
        total_parts |= parts
        need = int(a.get("min_parts", 1)) * (len(pins) if a.get("per_pin") else 1)
        hit = len(parts) >= need or (net in alt and alt[net] not in {p[0] for p in pins})
        if not hit and (rail := _linked_rail(nl, a, net)):
            hit, linked[net] = True, rail
        (good if hit else bad).extend(pins)
    ok = _quantify(a.get("quantifier", "each"), len(good), len(subject))
    detail = {"tied": len(good), "of": len(subject), "parts": len(total_parts),
              "untied": [nl.label(p) for p in bad[:_SAMPLE]]}
    if linked:
        detail["via_zero_ohm"] = linked
    if below is not None:
        detail["value_below"] = float(below)
        detail["unread_values"] = sorted(unread)[:_SAMPLE]
    if a.get("extra_total") is not None:
        need = len(subject) + int(a["extra_total"])
        detail["parts_needed"] = need
        ok = ok and len(total_parts) >= need
    return ok, detail


def _check_on_ground(nl: Netlist, a: dict, subject: list) -> tuple[bool, dict]:
    bad = [p for p in subject if nl.pins[p]["net"] not in nl.ground]
    ok = _quantify(a.get("quantifier", "each"), len(subject) - len(bad), len(subject))
    return ok, {"off_ground": [nl.label(p) for p in bad[:_SAMPLE]]}


def _check_net(nl: Netlist, a: dict) -> tuple[bool, dict]:
    has = [{nl.pins[p]["net"] for p in nl.select(s)} for s in a.get("has", [])]
    lacks = [{nl.pins[p]["net"] for p in nl.select(s)} for s in a.get("lacks", [])]
    named = sorted(n for n in nl.nets if re.search(a["name"], n))
    good = [n for n in named
            if all(nl.reach(n, a.get("through")) & h for h in has)
            and not any(n in s for s in lacks)]
    return len(good) >= int(a.get("count", 1)), {
        "named": len(named), "satisfying": len(good),
        "failing": [n for n in named if n not in good][:_SAMPLE]}


_SUBJECT_KEY = {"connected": "from", "not_connected": "from", "tied": "pin",
                "on_ground": "pin"}
_CHECKS = {"connected": _check_connected, "not_connected": _check_connected,
           "tied": _check_tied, "on_ground": _check_on_ground}


_SELECTOR_KEYS = {"kind", "part", "has_pin", "lacks_pin", "min_pins", "max_pins",
                  "pin", "pin_not", "pin_type", "pin_type_not", "generic_pin_number",
                  "not_ground", "not_rail", "not_with"}
_ASSERTION_KEYS = {
    "connected": {"from", "to", "through", "quantifier", "if_absent"},
    "not_connected": {"from", "to", "through"},
    "tied": {"pin", "kinds", "to", "quantifier", "if_absent", "per_pin",
             "min_parts", "extra_total", "or_connected_to", "value_below",
             "via_zero_ohm"},
    "on_ground": {"pin", "quantifier", "if_absent"},
    "net": {"name", "count", "has", "lacks", "through"},
}
_SELECTORS_IN = ("from", "to", "pin", "or_connected_to", "not_with")


def lint_roles(assertions: list[dict]) -> list[str]:
    """Key paths no check reads. A misspelt key is not an error anywhere — the
    filter simply does not apply and the assertion passes more than it should —
    so the role files are linted the way ``RUBRIC_SCHEMA`` lints a rubric."""
    def selector(path: str, sel) -> list[str]:
        if not isinstance(sel, dict):
            return [f"{path} (not an object)"]
        bad = [f"{path}.{k}" for k in sorted(sel) if k not in _SELECTOR_KEYS]
        return bad + (selector(f"{path}.not_with", sel["not_with"])
                      if "not_with" in sel else [])

    unknown = []
    for i, a in enumerate(assertions):
        where = f"[{i}:{a.get('id', '?')}]"
        allowed = _ASSERTION_KEYS.get(a.get("check"))
        if allowed is None:
            unknown.append(f"{where}.check={a.get('check')!r}")
            continue
        unknown += [f"{where}.{k}" for k in sorted(a)
                    if k not in allowed | {"id", "check", "why"}]
        if a["check"] == "tied" and a.get("to", "ground") not in (
                "ground", "supply", "other", "any"):
            unknown.append(f"{where}.to={a['to']!r}")
        for key in _SELECTORS_IN:
            if key in a and not (key == "to" and a["check"] == "tied"):
                unknown += selector(f"{where}.{key}", a[key])
        if "via_zero_ohm" in a:
            link, path = a["via_zero_ohm"], f"{where}.via_zero_ohm"
            if isinstance(link, dict):
                unknown += [f"{path}.{k}" for k in sorted(link) if k != "not_with"]
                unknown += selector(f"{path}.not_with", link.get("not_with"))
            elif link is not True:
                unknown.append(f"{path}={link!r}")
            # A shared rail cannot show one capacitor per pin, or of a value.
            unknown += [f"{path} (with {k})" for k in (
                "per_pin", "min_parts", "extra_total", "value_below") if k in a]
        for key in ("has", "lacks"):
            for j, sel in enumerate(a.get(key, [])):
                unknown += selector(f"{where}.{key}[{j}]", sel)
    return unknown


def run_assertion(nl: Netlist, a: dict) -> dict:
    """One assertion → ``{id, check, pass}`` plus its detail, or ``skipped``."""
    out = {"id": a.get("id", a["check"]), "check": a["check"]}
    if a["check"] == "net":
        ok, detail = _check_net(nl, a)
        return {**out, "pass": ok, **detail}
    if a["check"] not in _CHECKS:
        return {**out, "pass": False, "error": f"unknown check {a['check']!r}"}
    subject = nl.select(a[_SUBJECT_KEY[a["check"]]])
    if not subject:
        if a.get("if_absent") == "skip" or a["check"] == "not_connected":
            return {**out, "pass": True, "skipped": "no pin matched the subject"}
        return {**out, "pass": False, "error": "no pin matched the subject"}
    ok, detail = _CHECKS[a["check"]](nl, a, subject)
    return {**out, "pass": ok, **detail}


def evaluate(root: ET.Element, assertions: list[dict]) -> dict:
    """Run a role file's assertions over a parsed ``kicadxml`` netlist."""
    nl = Netlist(root)
    results = [run_assertion(nl, a) for a in assertions]
    assessed = [r for r in results if "skipped" not in r]
    failed = [r for r in assessed if not r["pass"]]
    out = {"pass": bool(assessed) and not failed,
           "asserted": len(assessed), "ground_nets": sorted(nl.ground),
           "not_assessed": [r["id"] for r in results if "skipped" in r],
           "failed": failed,
           "passed": [r["id"] for r in assessed if r["pass"]]}
    if (linked := {r["id"]: r["via_zero_ohm"] for r in assessed if "via_zero_ohm" in r}):
        out["via_zero_ohm"] = linked     # said, so a reader can see what was accepted
    if not assessed:
        out["error"] = "no assertion could be assessed on this schematic"
    return out


def load_roles(path: str | Path, evals_dir: Path) -> list[dict]:
    p = Path(path)
    return json.loads((p if p.is_absolute() else evals_dir / p).read_text())["assertions"]


def grade_roles(sch: Path, rubric: dict, evals_dir: Path) -> dict:
    """The ``L2_roles`` layer: ``rubric["roles"]`` is a role file path
    (evals-relative) or an inline assertion list. An oracle that could not run
    — no kicad-cli netlist, no role file — is a FAIL, never a pass."""
    import kicad_mcp  # noqa: F401 — puts packages/*/src on sys.path (SR-3087)
    from silkroute.core.authoring.netlist_partition import export_netlist

    roles = rubric["roles"]
    try:
        assertions = roles if isinstance(roles, list) else load_roles(roles, evals_dir)
    except (OSError, KeyError, ValueError) as e:
        return {"pass": False, "error": f"role file unreadable: {roles}: {e}"}
    unknown = lint_roles(assertions)
    if unknown:
        return {"pass": False, "error": "role file has keys no check reads",
                "unknown_keys": unknown}
    try:
        root = export_netlist(sch)
    except RuntimeError as e:
        return {"pass": False, "error": str(e)}
    out = evaluate(root, assertions)
    if not isinstance(roles, list):
        out["roles"] = str(roles)
    return out
